# custom_components/abfall_rp/calendar.py
"""Calendar entity exposing the collection schedule."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import AbfallConfigEntry, device_info
from .coordinator import AbfallCalendarCoordinator, event_end

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .api import CollectionEvent


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - HA platform signature
    entry: AbfallConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the single calendar entity."""
    async_add_entities(
        [AbfallCalendarEntity(entry.runtime_data.coordinator, entry.entry_id)]
    )


def to_calendar_event(event: CollectionEvent) -> CalendarEvent:
    """Map a backend event to an HA CalendarEvent (all-day where applicable)."""
    summary = event.category.title
    if event.location:
        summary = f"{event.category.title} ({event.location})"
    if event.all_day:
        day = dt_util.as_local(event.start).date()
        return CalendarEvent(
            start=day,
            end=day + timedelta(days=1),
            summary=summary,
            location=event.location,
        )
    return CalendarEvent(
        start=event.start,
        end=event_end(event),
        summary=summary,
        location=event.location,
    )


class AbfallCalendarEntity(
    CoordinatorEntity[AbfallCalendarCoordinator], CalendarEntity
):
    """One calendar with all collection dates of the configured address."""

    _attr_has_entity_name = True
    _attr_name = "Abfuhrtermine"

    def __init__(self, coordinator: AbfallCalendarCoordinator, entry_id: str) -> None:
        """Bind to the coordinator and the shared device."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_calendar"
        self._attr_device_info = device_info(entry_id)

    @property
    def event(self) -> CalendarEvent | None:
        """Return the next upcoming collection."""
        nxt = self.coordinator.next_event()
        return to_calendar_event(nxt) if nxt else None

    async def async_get_events(
        self,
        hass: HomeAssistant,  # noqa: ARG002 - HA signature
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return all collections overlapping the requested window."""
        return [
            to_calendar_event(event)
            for event in self.coordinator.data or []
            if event.start < end_date and event_end(event) > start_date
        ]
