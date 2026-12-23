"""Classify provider messages and publish them inside Home Assistant."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import EVENT_DISRUPTION, signal_disruption

if TYPE_CHECKING:
    from typing import Literal

EVENT_TYPE_STOERUNG = "stoerung"
EVENT_TYPE_HINWEIS = "hinweis"
EVENT_TYPE_ERINNERUNG = "erinnerung"

SOURCE_PUSH = "push"
SOURCE_POSTS = "aktuelles"

# `data.model` of the collection reminders, captured on 2026-12-22.
_REMINDER_MODEL = "App\\Tour"

_DISRUPTION_KEYWORDS = (
    "störung",
    "stoerung",
    "ausfall",
    "fällt aus",
    "entfällt",
    "verschoben",
    "verschiebung",
    "verschiebt",
    "verspät",
    "verzöger",
    "einschränkung",
    "nachholtermin",
    "nachgeholt",
    "nachfuhr",
    "ausgeblieben",
    "nicht abgeholt",
)


def classify_message(
    title: str | None, message: str | None, *, model: str | None = None
) -> str:
    """Return the event type: 'erinnerung', 'stoerung' or 'hinweis'."""
    if model == _REMINDER_MODEL:
        return EVENT_TYPE_ERINNERUNG
    text = f"{title or ''} {message or ''}".lower()
    if any(keyword in text for keyword in _DISRUPTION_KEYWORDS):
        return EVENT_TYPE_STOERUNG
    return EVENT_TYPE_HINWEIS


@callback
def async_publish_message(  # noqa: PLR0913 - keyword-only message fields
    hass: HomeAssistant,
    entry_id: str,
    *,
    title: str | None,
    message: str | None,
    source: Literal["push", "aktuelles"],
    category: str | None = None,
    model: str | None = None,
) -> None:
    """Fire the bus event and notify the entities of one entry."""
    payload = {
        "title": title,
        "message": message,
        "category": category,
        "type": classify_message(title, message, model=model),
        "source": source,
    }
    received_at = dt_util.utcnow()
    hass.bus.async_fire(
        EVENT_DISRUPTION,
        {**payload, "received_at": received_at.isoformat(), "entry_id": entry_id},
    )
    async_dispatcher_send(
        hass, signal_disruption(entry_id), {**payload, "received_at": received_at}
    )
