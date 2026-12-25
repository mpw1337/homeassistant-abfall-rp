"""Tests for classifying and publishing provider messages."""

from typing import TYPE_CHECKING

import pytest
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from custom_components.abfall_rp.const import EVENT_DISRUPTION, signal_disruption
from custom_components.abfall_rp.messages import (
    async_publish_message,
    classify_message,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@pytest.mark.parametrize(
    ("title", "message", "expected"),
    [
        ("Störung Restabfall", "Tour fällt aus", "stoerung"),
        ("Info", "Abholung verschoben auf Freitag", "stoerung"),
        (
            "Aktueller Hinweis zur Abfallabfuhr am 22. und 23. Dezember",
            "Aufgrund betrieblicher Einschränkungen Abfuhr bis in den Abend.",
            "stoerung",
        ),
        # Push received on 2026-12-23, wording as sent.
        (
            "Nachfuhr Bioabfall",
            (
                "Die ausgebliebene Leerungen der Biotonnen in Ihrer Gemeinde finden "
                "morgen am Donnerstag statt.Bitte lassen Sie Ihren Behälter weiterhin "
                "bereitstehen. Vielen DANK"
            ),
            "stoerung",
        ),
        ("Nachfuhr Bioabfall", None, "stoerung"),
        ("Bioabfall", "Die ausgebliebene Leerung findet morgen statt", "stoerung"),
        ("Bioabfall", "Die Leerung wird morgen nachgeholt", "stoerung"),
        ("Hinweis", "Der Recyclinghof hat länger geöffnet", "hinweis"),
        (None, None, "hinweis"),
    ],
)
def test_classify_message(title, message, expected):
    assert classify_message(title, message) == expected


def test_collection_reminder_is_recognised_by_its_model():
    assert (
        classify_message("Birkenheide", "Mittwoch - Bioabfall", model="App\\Tour")
        == "erinnerung"
    )


async def test_publish_reaches_bus_and_dispatcher(hass: HomeAssistant):
    bus_events, signals = [], []
    hass.bus.async_listen(EVENT_DISRUPTION, bus_events.append)
    async_dispatcher_connect(hass, signal_disruption("e1"), signals.append)

    async_publish_message(
        hass, "e1", title="T", message="Tour fällt aus", source="aktuelles"
    )
    await hass.async_block_till_done()

    data = bus_events[0].data
    assert data["type"] == "stoerung"
    assert data["source"] == "aktuelles"
    assert data["entry_id"] == "e1"
    assert isinstance(data["received_at"], str)
    assert signals[0]["type"] == "stoerung"
    assert signals[0]["received_at"].tzinfo is not None
