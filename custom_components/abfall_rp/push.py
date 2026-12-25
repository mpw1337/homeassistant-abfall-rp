"""Headless FCM client that receives the provider's push messages."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from firebase_messaging import FcmRegisterConfig
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .api import ScrappApiError
from .const import (
    DOMAIN,
    FIREBASE_API_KEY,
    FIREBASE_APP_ID,
    FIREBASE_PROJECT_ID,
    FIREBASE_SENDER_ID,
    ISSUE_PUSH_REGISTRATION,
)
from .fcm_client import RobustFcmPushClient
from .messages import SOURCE_PUSH, async_publish_message
from .storage import REGISTRATION_VERSION

if TYPE_CHECKING:
    from datetime import datetime

    from .api import PushAddress, ScrappApiClient
    from .storage import FcmCredentialStore, StoredPushData

_LOGGER = logging.getLogger(__name__)

_RETRY_INITIAL_SECONDS = 60
_RETRY_MAX_SECONDS = 3600

# The library gives up for good after about three minutes without a connection.
WATCHDOG_INTERVAL = timedelta(minutes=5)

_REGISTER_CONFIG = FcmRegisterConfig(
    project_id=FIREBASE_PROJECT_ID,
    app_id=FIREBASE_APP_ID,
    api_key=FIREBASE_API_KEY,
    messaging_sender_id=FIREBASE_SENDER_ID,
)


def parse_fcm_payload(raw: dict[str, Any]) -> dict[str, Any]:
    r"""Extract title/message/category/model from the decrypted FCM envelope.

    FCM delivers `{"notification": {"title", "body"}, "data": {...}, ...}`; some
    senders put everything into `data`. Unknown shapes degrade to a raw message.
    `data.model` names the backend object, e.g. `App\Tour` for a reminder.
    """
    notification = raw.get("notification")
    data = raw.get("data")
    notification = notification if isinstance(notification, dict) else {}
    data = data if isinstance(data, dict) else {}
    title = notification.get("title") or data.get("title")
    message = notification.get("body") or data.get("body") or data.get("message")
    if message is None and not notification and "message" in raw:
        message = str(raw["message"])
    category = data.get("category") or data.get("tour_category") or data.get("type")
    model = data.get("model")
    return {
        "title": str(title) if title is not None else None,
        "message": str(message) if message is not None else None,
        "category": str(category) if category is not None else None,
        "model": str(model) if model is not None else None,
    }


class AbfallPushClient:
    """Register with FCM and the backend, forward messages onto the HA bus."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        api: ScrappApiClient,
        store: FcmCredentialStore,
        address: PushAddress,
    ) -> None:
        """Keep references; nothing is started yet."""
        self._hass = hass
        self._entry_id = entry_id
        self._api = api
        self._store = store
        self._address = address
        self._client: RobustFcmPushClient | None = None
        self._started = False
        self._stopping = False
        self._retry_delay = _RETRY_INITIAL_SECONDS
        self._cancel_retry: CALLBACK_TYPE | None = None
        self._cancel_watchdog: CALLBACK_TYPE | None = None
        self._not_connected_before = False

    @property
    def _issue_id(self) -> str:
        return f"{ISSUE_PUSH_REGISTRATION}_{self._entry_id}"

    async def async_start(self) -> None:
        """Start listening; on any failure log, raise a repair issue and retry later."""
        self._stopping = False
        self._cancel_timers()
        try:
            await self._async_connect()
        except Exception as err:  # noqa: BLE001 - resilience boundary of a background task
            if self._stopping:
                _LOGGER.debug(
                    "Verbindungsversuch nach async_stop() abgebrochen (%s)", err
                )
                return
            _LOGGER.warning(
                "Push-Client konnte nicht starten (%s); neuer Versuch in %s s",
                err,
                self._retry_delay,
            )
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                self._issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_PUSH_REGISTRATION,
                translation_placeholders={"error": str(err)},
            )
            self._cancel_retry = async_call_later(
                self._hass, self._retry_delay, self._async_retry
            )
            self._retry_delay = min(self._retry_delay * 2, _RETRY_MAX_SECONDS)
            return
        if self._stopping:
            # async_stop() ran while we were still connecting. _async_connect
            # already stopped whatever it had started, so only the bookkeeping
            # is left to undo here.
            self._started = False
            self._client = None
            return
        ir.async_delete_issue(self._hass, DOMAIN, self._issue_id)
        self._retry_delay = _RETRY_INITIAL_SECONDS
        self._not_connected_before = False
        self._cancel_watchdog = async_track_time_interval(
            self._hass, self._async_watchdog, WATCHDOG_INTERVAL
        )

    @callback
    def _cancel_timers(self) -> None:
        if self._cancel_retry is not None:
            self._cancel_retry()
            self._cancel_retry = None
        if self._cancel_watchdog is not None:
            self._cancel_watchdog()
            self._cancel_watchdog = None

    async def _async_connect(self) -> None:
        stored = await self._store.async_load()
        if self._stopping:
            return
        client = RobustFcmPushClient(
            self._on_notification,
            _REGISTER_CONFIG,
            stored.credentials,
            self._on_credentials_updated,
            http_client_session=async_get_clientsession(self._hass),
        )
        self._client = client
        token = await client.checkin_or_register()
        if self._stopping:
            return
        if (
            token != stored.registered_token
            or stored.registration_version != REGISTRATION_VERSION
        ):
            await self._async_register(token, stored)
        if self._stopping:
            return
        await client.start()
        if self._stopping:
            # async_stop() ran while start() was in flight. `self._client` may
            # already be cleared by then, so stop via the local reference
            # instead of relying on the (possibly nulled) instance attribute.
            await client.stop()
            self._started = False
            self._client = None
            return
        self._started = True
        _LOGGER.debug("FCM-Push-Client gestartet")

    async def _async_register(self, token: str, stored: StoredPushData) -> None:
        """Replace the backend's record of this device."""
        slugs = await self._api.get_tour_category_slugs()
        if self._stopping:
            return
        if stored.registered_token is not None:
            try:
                await self._api.unregister_push_device(stored.registered_token)
            except ScrappApiError as err:
                _LOGGER.debug("Alter Geräte-Eintrag nicht gelöscht: %s", err)
        if self._stopping:
            return
        await self._api.register_push_device(token, self._address, slugs)
        # Saved even when stopping: the record exists at the backend now.
        await self._store.async_save_registered_token(token)
        _LOGGER.info("FCM-Token beim Abfall-Backend registriert")

    async def _async_watchdog(self, _now: datetime) -> None:
        """Restart a client that gave up or hangs without a connection."""
        client = self._client
        if client is None or not self._started:
            return
        not_connected = not client.is_started()
        if not client.is_dead and not (not_connected and self._not_connected_before):
            self._not_connected_before = not_connected
            return
        _LOGGER.warning("Push-Client nicht mehr verbunden, wird neu gestartet")
        self._cancel_timers()
        self._started = False
        await client.stop()
        if not self._stopping:
            await self.async_start()

    async def _async_retry(self, _now: datetime) -> None:
        await self.async_start()

    async def async_stop(self) -> None:
        """Cancel retries and stop the listener if it was started (or is starting)."""
        self._stopping = True
        self._cancel_timers()
        if self._client is not None and self._started:
            await self._client.stop()
        self._started = False
        self._client = None
        # Nothing retries any more, so a registration warning would outlive its
        # cause (the issue is non-persistent but survives a reload).
        ir.async_delete_issue(self._hass, DOMAIN, self._issue_id)

    def _on_credentials_updated(self, credentials: dict[str, Any]) -> None:
        self._hass.async_create_task(self._store.async_save_credentials(credentials))

    @callback
    def _on_notification(
        self, notification: dict[str, Any], persistent_id: str, _context: Any | None
    ) -> None:
        """Handle one decrypted FCM message (called by firebase-messaging)."""
        _LOGGER.debug("FCM-Nachricht %s: %s", persistent_id, notification)
        async_publish_message(
            self._hass,
            self._entry_id,
            source=SOURCE_PUSH,
            **parse_fcm_payload(notification),
        )
