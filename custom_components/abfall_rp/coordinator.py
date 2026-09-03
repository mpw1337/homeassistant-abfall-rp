"""Daily coordinator that resolves the address to its collection schedule."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    Category,
    CollectionEvent,
    ScrappApiClient,
    ScrappApiError,
    ScrappAuthError,
)
from .const import (
    CONF_DISTRICT_ID,
    CONF_STREET_ID,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

_TIMED_EVENT_FALLBACK_DURATION = timedelta(hours=1)


def event_end(event: CollectionEvent) -> datetime:
    """Return when an event stops being 'upcoming' (aware datetime)."""
    if event.end is not None:
        return event.end
    if event.all_day:
        local_day = dt_util.as_local(event.start).date()
        return dt_util.as_utc(dt_util.start_of_local_day(local_day + timedelta(days=1)))
    return event.start + _TIMED_EVENT_FALLBACK_DURATION


class AbfallCalendarCoordinator(DataUpdateCoordinator[list[CollectionEvent]]):
    """Fetch and hold the list of collection events for one address."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, api: ScrappApiClient
    ) -> None:
        """Read the address and interval from the entry."""
        hours = entry.options.get(
            CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(hours=hours),
        )
        self._api = api
        self._district_id: int = entry.data[CONF_DISTRICT_ID]
        self._street_id: int | None = entry.data.get(CONF_STREET_ID)

    async def _async_update_data(self) -> list[CollectionEvent]:
        """Fetch the schedule; keep old data while the backend is in maintenance."""
        try:
            return await self._api.get_collection_events(
                self._district_id, self._street_id
            )
        except ScrappAuthError as err:
            msg = (
                "tenant_token ungültig (HTTP 403) - ein Update der Abfall-App könnte "
                "den Token geändert haben; TENANT_TOKEN in const.py prüfen"
            )
            raise UpdateFailed(msg) from err
        except ScrappApiError as err:
            if self.data is not None and await self._is_maintenance():
                _LOGGER.warning(
                    "Abfall-Backend im Wartungsmodus (is_maintenance=1); "
                    "behalte letzte Termine"
                )
                return self.data
            raise UpdateFailed(str(err)) from err

    async def _is_maintenance(self) -> bool:
        """Ask the settings endpoint; treat its own failure as 'not maintenance'."""
        try:
            return await self._api.get_is_maintenance()
        except ScrappApiError:
            return False

    def categories(self) -> dict[str, Category]:
        """Return slug -> category in order of first appearance."""
        result: dict[str, Category] = {}
        for event in self.data or []:
            result.setdefault(event.category.slug, event.category)
        return result

    def _upcoming(self) -> list[CollectionEvent]:
        now = dt_util.utcnow()
        return [event for event in self.data or [] if event_end(event) > now]

    def next_event_for(self, slug: str) -> CollectionEvent | None:
        """Return the next upcoming event of one category."""
        for event in self._upcoming():
            if event.category.slug == slug:
                return event
        return None

    def next_event(self) -> CollectionEvent | None:
        """Return the next upcoming event of any category."""
        upcoming = self._upcoming()
        return upcoming[0] if upcoming else None
