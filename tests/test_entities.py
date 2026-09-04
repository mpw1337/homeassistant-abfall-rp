"""Tests for the calendar and sensor entities."""

from datetime import date, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from homeassistant.components.calendar import CalendarEvent
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import Category, CollectionEvent
from custom_components.abfall_rp.calendar import AbfallCalendarEntity
from custom_components.abfall_rp.const import CONF_DISTRICT_ID, DOMAIN
from custom_components.abfall_rp.coordinator import AbfallCalendarCoordinator
from custom_components.abfall_rp.sensor import AbfallNextCollectionSensor

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

PAPER = Category("altpapier", "Altpapier", "#007dc0")
HAZMAT = Category("schadstoffmobil", "Schadstoffmobil", "#e30027")


def _event(category, start, *, all_day=True, location=None):
    return CollectionEvent(
        start=start,
        end=None if all_day else start + timedelta(hours=3),
        all_day=all_day,
        category=category,
        location=location,
        tour_id=1,
        tour_title="Tour",
    )


async def _coordinator(hass, events):
    api = AsyncMock()
    api.get_collection_events.return_value = events
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_DISTRICT_ID: 724})
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    return coordinator


async def test_calendar_event_is_next_upcoming_all_day(hass: HomeAssistant):
    start = dt_util.as_utc(dt_util.start_of_local_day() + timedelta(days=2, hours=6))
    coordinator = await _coordinator(hass, [_event(PAPER, start)])
    entity = AbfallCalendarEntity(coordinator, "e1")
    event = entity.event
    assert isinstance(event, CalendarEvent)
    assert event.summary == "Altpapier"
    assert event.all_day is True
    assert event.start == (dt_util.now() + timedelta(days=2)).date()
    assert event.end == event.start + timedelta(days=1)
    assert entity.unique_id == "e1_calendar"
    assert entity.device_info["identifiers"] == {(DOMAIN, "e1")}


async def test_calendar_timed_event_keeps_time_and_location(hass: HomeAssistant):
    start = dt_util.utcnow() + timedelta(days=1)
    coordinator = await _coordinator(
        hass, [_event(HAZMAT, start, all_day=False, location="Parkplatz Rathaus")]
    )
    event = AbfallCalendarEntity(coordinator, "e1").event
    assert event.all_day is False
    assert event.start == start
    assert event.end == start + timedelta(hours=3)
    assert event.location == "Parkplatz Rathaus"
    assert event.summary == "Schadstoffmobil (Parkplatz Rathaus)"


async def test_get_events_filters_window(hass: HomeAssistant):
    now = dt_util.utcnow()
    coordinator = await _coordinator(
        hass,
        [
            _event(PAPER, now + timedelta(days=1)),
            _event(PAPER, now + timedelta(days=40)),
        ],
    )
    got = await AbfallCalendarEntity(coordinator, "e1").async_get_events(
        hass, now, now + timedelta(days=7)
    )
    assert len(got) == 1
    assert isinstance(got[0].start, date)


async def test_get_events_window_includes_all_day_event_before_its_local_start_time(
    hass: HomeAssistant,
):
    """The window test must use the local-midnight start, not the 06:00 backend time."""
    day = dt_util.start_of_local_day() + timedelta(days=2)
    backend_start = dt_util.as_utc(day + timedelta(hours=6))
    coordinator = await _coordinator(hass, [_event(PAPER, backend_start)])

    got = await AbfallCalendarEntity(coordinator, "e1").async_get_events(
        hass, dt_util.as_utc(day), dt_util.as_utc(day + timedelta(hours=6))
    )

    assert len(got) == 1
    assert got[0].start == day.date()


async def test_next_collection_sensor(hass: HomeAssistant):
    now = dt_util.utcnow()
    coordinator = await _coordinator(
        hass,
        [
            _event(PAPER, now - timedelta(days=3)),
            _event(PAPER, now + timedelta(days=4)),
        ],
    )
    sensor = AbfallNextCollectionSensor(coordinator, "e1", "altpapier")
    assert sensor.unique_id == "e1_altpapier"
    assert sensor.name == "Altpapier"
    assert sensor.icon == "mdi:newspaper-variant-multiple"
    assert sensor.native_value == now + timedelta(days=4)
    assert sensor.extra_state_attributes["color"] == "#007dc0"
    assert sensor.extra_state_attributes["all_day"] is True
