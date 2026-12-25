"""Per-category 'next collection' sensors and the last-push-message sensor."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AbfallConfigEntry, device_info
from .const import CATEGORY_ICONS, DEFAULT_CATEGORY_ICON, signal_disruption
from .coordinator import AbfallCalendarCoordinator
from .messages import EVENT_TYPE_ERINNERUNG

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - HA platform signature
    entry: AbfallConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one sensor per category present in the schedule plus the message sensor."""
    coordinator = entry.runtime_data.coordinator
    entities: list[SensorEntity] = [
        AbfallNextCollectionSensor(coordinator, entry.entry_id, slug)
        for slug in coordinator.categories()
    ]
    entities.append(AbfallLastMessageSensor(entry))
    async_add_entities(entities)


class AbfallNextCollectionSensor(
    CoordinatorEntity[AbfallCalendarCoordinator], SensorEntity
):
    """Timestamp of the next collection of one waste category."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, coordinator: AbfallCalendarCoordinator, entry_id: str, slug: str
    ) -> None:
        """Bind to one category slug."""
        super().__init__(coordinator)
        self._slug = slug
        category = coordinator.categories().get(slug)
        self._attr_name = category.title if category else slug
        self._attr_unique_id = f"{entry_id}_{slug}"
        self._attr_device_info = device_info(entry_id)
        self._attr_icon = CATEGORY_ICONS.get(slug, DEFAULT_CATEGORY_ICON)

    @property
    def native_value(self) -> datetime | None:
        """Return the start of the next collection."""
        nxt = self.coordinator.next_event_for(self._slug)
        return nxt.start if nxt else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose category colour, location and all-day flag."""
        nxt = self.coordinator.next_event_for(self._slug)
        if nxt is None:
            return {}
        return {
            "category": nxt.category.title,
            "color": nxt.category.color,
            "location": nxt.location,
            "all_day": nxt.all_day,
            "tour": nxt.tour_title,
        }


class AbfallLastMessageSensor(SensorEntity):
    """Time of the last provider message, with title/text as attributes.

    The daily collection reminders are left out: they repeat the calendar and
    would hide the last real message within a day.
    """

    _attr_has_entity_name = True
    _attr_name = "Letzte Meldung"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:bell-alert"

    def __init__(self, entry: AbfallConfigEntry) -> None:
        """Bind to the entry whose runtime data holds the last message."""
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_last_message"
        self._attr_device_info = device_info(entry.entry_id)

    async def async_added_to_hass(self) -> None:
        """Subscribe to push messages of this entry."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_disruption(self._entry.entry_id), self._handle_message
            )
        )

    @callback
    def _handle_message(self, message: dict[str, Any]) -> None:
        if message["type"] == EVENT_TYPE_ERINNERUNG:
            return
        self._entry.runtime_data.last_message = message
        self.async_write_ha_state()

    @property
    def native_value(self) -> datetime | None:
        """Return when the last message arrived."""
        message = self._entry.runtime_data.last_message
        return message["received_at"] if message else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the message content."""
        message = self._entry.runtime_data.last_message
        if not message:
            return {}
        return {
            "title": message.get("title"),
            "message": message.get("message"),
            "category": message.get("category"),
            "source": message.get("source"),
        }
