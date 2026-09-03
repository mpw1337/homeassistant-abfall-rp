"""Event entity that fires on incoming push messages."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import AbfallConfigEntry, device_info
from .const import signal_disruption

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

EVENT_TYPE_STOERUNG = "stoerung"
EVENT_TYPE_HINWEIS = "hinweis"

_DISRUPTION_KEYWORDS = (
    "störung",
    "stoerung",
    "ausfall",
    "fällt aus",
    "entfällt",
    "verschoben",
    "verschiebung",
    "verschiebt",
    "nachholtermin",
    "nicht abgeholt",
)


def classify_message(title: str | None, message: str | None) -> str:
    """Return 'stoerung' if the text mentions a disruption, otherwise 'hinweis'."""
    text = f"{title or ''} {message or ''}".lower()
    if any(keyword in text for keyword in _DISRUPTION_KEYWORDS):
        return EVENT_TYPE_STOERUNG
    return EVENT_TYPE_HINWEIS


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - HA platform signature
    entry: AbfallConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the single event entity."""
    async_add_entities([AbfallDisruptionEvent(entry.entry_id)])


class AbfallDisruptionEvent(EventEntity):
    """Fires once per received push message; the primary automation trigger."""

    _attr_has_entity_name = True
    _attr_name = "Störungsmeldung"
    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, entry_id: str) -> None:
        """Bind to the entry's dispatcher signal and shared device."""
        self._entry_id = entry_id
        self._attr_event_types = [EVENT_TYPE_STOERUNG, EVENT_TYPE_HINWEIS]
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
            classify_message(message.get("title"), message.get("message")),
            {
                "title": message.get("title"),
                "message": message.get("message"),
                "category": message.get("category"),
            },
        )
        self.async_write_ha_state()
