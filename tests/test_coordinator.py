"""Tests for the calendar coordinator."""

from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.abfall_rp.api import (
    Category,
    CollectionEvent,
    ScrappApiError,
    ScrappAuthError,
)
from custom_components.abfall_rp.const import CONF_DISTRICT_ID, CONF_STREET_ID, DOMAIN
from custom_components.abfall_rp.coordinator import AbfallCalendarCoordinator, event_end

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

REST = Category("restabfall", "Restabfall", "#717b81")
PAPER = Category("altpapier", "Altpapier", "#007dc0")


def _event(category, start, *, all_day=True):
    return CollectionEvent(
        start=start,
        end=None if all_day else start + timedelta(hours=2),
        all_day=all_day,
        category=category,
        location=None,
        tour_id=1,
        tour_title="Tour",
    )


def _entry(street_id=None):
    return MockConfigEntry(
        domain=DOMAIN, data={CONF_DISTRICT_ID: 724, CONF_STREET_ID: street_id}
    )


async def test_refresh_passes_address_and_sorts_categories(hass: HomeAssistant):
    now = dt_util.utcnow()
    api = AsyncMock()
    api.get_collection_events.return_value = [
        _event(REST, now - timedelta(days=2)),
        _event(PAPER, now + timedelta(days=1)),
        _event(REST, now + timedelta(days=3)),
        _event(REST, now + timedelta(days=17)),
    ]
    entry = _entry(street_id=3696)
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()

    api.get_collection_events.assert_awaited_once_with(724, 3696)
    assert coordinator.last_update_success is True
    assert list(coordinator.categories()) == ["restabfall", "altpapier"]
    assert coordinator.next_event_for("restabfall").start == now + timedelta(days=3)
    assert coordinator.next_event().category is PAPER
    assert coordinator.next_event_for("bioabfall") is None


async def test_all_day_event_counts_until_end_of_local_day(hass: HomeAssistant):
    today_0600 = dt_util.start_of_local_day() + timedelta(hours=6)
    event = _event(REST, dt_util.as_utc(today_0600))
    assert event_end(event) == dt_util.as_utc(
        dt_util.start_of_local_day() + timedelta(days=1)
    )
    api = AsyncMock()
    api.get_collection_events.return_value = [event]
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    # Today's collection stays "next" for the whole day, even after 06:00.
    assert coordinator.next_event_for("restabfall") is event


async def test_maintenance_keeps_last_data(hass: HomeAssistant):
    now = dt_util.utcnow()
    api = AsyncMock()
    api.get_collection_events.return_value = [_event(REST, now + timedelta(days=1))]
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    assert len(coordinator.data) == 1

    api.get_collection_events.side_effect = ScrappApiError("expected JSON, got HTML")
    api.get_is_maintenance.return_value = True
    await coordinator.async_refresh()
    assert coordinator.last_update_success is True
    assert len(coordinator.data) == 1

    api.get_is_maintenance.return_value = False
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False


async def test_listener_refreshed_at_event_end_boundary(hass: HomeAssistant):
    """Sensors must not go stale between refreshes: verify the day-boundary timer.

    Regression test for the "next collection" sensors showing a past date for
    up to one refresh interval (CoordinatorEntity only re-renders on updates).
    """
    now = dt_util.utcnow()
    boundary = now + timedelta(hours=2)
    event = CollectionEvent(
        start=now - timedelta(hours=1),
        end=boundary,
        all_day=False,
        category=REST,
        location=None,
        tour_id=1,
        tour_title="Tour",
    )
    api = AsyncMock()
    api.get_collection_events.return_value = [event]
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()

    listener = MagicMock()
    coordinator.async_add_listener(listener)

    async_fire_time_changed(hass, boundary + timedelta(seconds=1))
    await hass.async_block_till_done()

    listener.assert_called_once()
    await coordinator.async_shutdown()


async def test_auth_error_fails_update_without_reauth(hass: HomeAssistant):
    api = AsyncMock()
    api.get_collection_events.side_effect = ScrappAuthError("403")
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert "tenant_token" in str(coordinator.last_exception)
