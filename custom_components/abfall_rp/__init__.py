"""The abfall_rp integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo

from .api import PushAddress, ScrappApiClient, ScrappApiError
from .const import (
    CONF_CITY_ID,
    CONF_CITY_NAME,
    CONF_DISTRICT_ID,
    CONF_DISTRICT_NAME,
    CONF_PUSH_ENABLED,
    CONF_STREET_ID,
    CONF_STREET_NAME,
    DEFAULT_PUSH_ENABLED,
    DOMAIN,
    ISSUE_PUSH_REGISTRATION,
    PLATFORMS,
)
from .coordinator import AbfallCalendarCoordinator
from .posts import AbfallPostsWatcher
from .push import AbfallPushClient
from .storage import FcmCredentialStore, SeenPostsStore

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


_LOGGER = logging.getLogger(__name__)


@dataclass
class AbfallRuntimeData:
    """Objects shared by all platforms of one config entry."""

    coordinator: AbfallCalendarCoordinator
    push: AbfallPushClient | None = None
    posts: AbfallPostsWatcher | None = None
    last_message: dict[str, Any] | None = None


type AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]


def device_info(entry_id: str) -> DeviceInfo:
    """Return the shared device for all entities of one entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Abfall Rhein-Pfalz-Kreis",
        manufacturer="EBA Rhein-Pfalz-Kreis / DevLabor SCRAPP",
        configuration_url="https://rhein-pfalz-kreis.abfall-app.net",
    )


def _push_address(entry: AbfallConfigEntry) -> PushAddress:
    """Build the address the push registration is bound to from the entry data."""
    return PushAddress(
        city_id=entry.data[CONF_CITY_ID],
        city_name=entry.data[CONF_CITY_NAME],
        district_id=entry.data[CONF_DISTRICT_ID],
        district_name=entry.data[CONF_DISTRICT_NAME],
        street_id=entry.data.get(CONF_STREET_ID),
        street_name=entry.data.get(CONF_STREET_NAME),
    )


async def async_setup_entry(hass: HomeAssistant, entry: AbfallConfigEntry) -> bool:
    """Set up the coordinator, the platforms and (optionally) the message sources."""
    api = ScrappApiClient(async_get_clientsession(hass))
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = AbfallRuntimeData(coordinator=coordinator)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if entry.options.get(CONF_PUSH_ENABLED, DEFAULT_PUSH_ENABLED):
        push = AbfallPushClient(
            hass,
            entry.entry_id,
            api,
            FcmCredentialStore(hass, entry.entry_id),
            _push_address(entry),
        )
        entry.runtime_data.push = push
        entry.async_create_background_task(
            hass, push.async_start(), name=f"{DOMAIN} push start"
        )
        posts = AbfallPostsWatcher(
            hass, entry.entry_id, api, SeenPostsStore(hass, entry.entry_id)
        )
        entry.runtime_data.posts = posts
        entry.async_create_background_task(
            hass, posts.async_start(), name=f"{DOMAIN} posts start"
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AbfallConfigEntry) -> bool:
    """Unload the platforms and, only then, stop the message sources."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        if entry.runtime_data.posts is not None:
            entry.runtime_data.posts.async_stop()
        if entry.runtime_data.push is not None:
            await entry.runtime_data.push.async_stop()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: AbfallConfigEntry) -> None:
    """Unregister the device and drop stored data and any leftover repair issue."""
    store = FcmCredentialStore(hass, entry.entry_id)
    token = (await store.async_load()).registered_token
    if token is not None:
        try:
            await ScrappApiClient(async_get_clientsession(hass)).unregister_push_device(
                token
            )
        except ScrappApiError as err:
            _LOGGER.warning("Push-Gerät konnte nicht abgemeldet werden: %s", err)
    await store.async_remove()
    await SeenPostsStore(hass, entry.entry_id).async_remove()
    ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_PUSH_REGISTRATION}_{entry.entry_id}")
