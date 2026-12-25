"""Event entity that fires on incoming provider messages."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import AbfallConfigEntry, device_info
from .const import signal_disruption
from .messages import EVENT_TYPE_ERINNERUNG, EVENT_TYPE_HINWEIS, EVENT_TYPE_STOERUNG

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - HA platform signature
    entry: AbfallConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the single event entity."""
    async_add_entities([AbfallDisruptionEvent(entry.entry_id)])


class AbfallDisruptionEvent(EventEntity):
    """Fires once per received message; the primary automation trigger."""

    _attr_has_entity_name = True
    _attr_name = "Störungsmeldung"
    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, entry_id: str) -> None:
        """Bind to the entry's dispatcher signal and shared device."""
        self._entry_id = entry_id
        self._attr_event_types = [
            EVENT_TYPE_STOERUNG,
            EVENT_TYPE_HINWEIS,
            EVENT_TYPE_ERINNERUNG,
        ]
        self._attr_unique_id = f"{entry_id}_disruption"
        self._attr_device_info = device_info(entry_id)

    async def async_added_to_hass(self) -> None:
        """Subscribe to push messages of this entry."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_disruption(self._entry_id), self._handle
            )
        )

    @callback
    def _handle(self, message: dict[str, Any]) -> None:
        self._trigger_event(
            message["type"],
            {
                "title": message.get("title"),
                "message": message.get("message"),
                "category": message.get("category"),
                "source": message.get("source"),
            },
        )
        self.async_write_ha_state()
