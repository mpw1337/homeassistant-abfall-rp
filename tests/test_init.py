"""Integration tests: set up a real entry with a mocked backend."""

from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import Category, CollectionEvent, ScrappApiError
from custom_components.abfall_rp.const import (
    CONF_CITY_ID,
    CONF_CITY_NAME,
    CONF_DISTRICT_ID,
    CONF_DISTRICT_NAME,
    CONF_PUSH_ENABLED,
    CONF_STREET_ID,
    CONF_STREET_NAME,
    DOMAIN,
    signal_disruption,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

REST = Category("restabfall", "Restabfall", "#717b81")


def _entry(**options):
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="724-0",
        title="67240 Bobenheim-Roxheim",
        data={
            CONF_CITY_ID: 60,
            CONF_CITY_NAME: "Bobenheim-Roxheim",
            CONF_DISTRICT_ID: 724,
            CONF_DISTRICT_NAME: "Bobenheim-Roxheim",
            CONF_STREET_ID: None,
            CONF_STREET_NAME: None,
        },
        options={CONF_PUSH_ENABLED: False, **options},
    )


async def test_setup_creates_entities_and_unloads(hass: HomeAssistant):
    start = (dt_util.utcnow() + timedelta(days=2)).replace(microsecond=0)
    events = [
        CollectionEvent(
            start=start,
            end=None,
            all_day=True,
            category=REST,
            location=None,
            tour_id=1528,
            tour_title="Tour 6 - 2026 - Restabfall",
        )
    ]
    entry = _entry()
    entry.add_to_hass(hass)

    with patch("custom_components.abfall_rp.ScrappApiClient") as api_cls:
        api_cls.return_value.get_collection_events = AsyncMock(return_value=events)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.push is None
    calendar = hass.states.get("calendar.abfall_rhein_pfalz_kreis_abfuhrtermine")
    assert calendar is not None
    assert calendar.attributes["message"] == "Restabfall"
    sensor = hass.states.get("sensor.abfall_rhein_pfalz_kreis_restabfall")
    assert sensor is not None
    assert sensor.state == start.isoformat()
    assert (
        hass.states.get("sensor.abfall_rhein_pfalz_kreis_letzte_meldung").state
        == "unknown"
    )
    assert (
        hass.states.get("event.abfall_rhein_pfalz_kreis_storungsmeldung").state
        == "unknown"
    )

    async_dispatcher_send(
        hass,
        signal_disruption(entry.entry_id),
        {
            "title": "Störung",
            "message": "Tour fällt aus",
            "category": None,
            "type": "stoerung",
            "source": "push",
            "received_at": dt_util.utcnow(),
        },
    )
    await hass.async_block_till_done()
    assert (
        hass.states.get("sensor.abfall_rhein_pfalz_kreis_letzte_meldung").attributes[
            "title"
        ]
        == "Störung"
    )
    event_state = hass.states.get("event.abfall_rhein_pfalz_kreis_storungsmeldung")
    assert event_state.attributes["event_type"] == "stoerung"
    assert event_state.attributes["message"] == "Tour fällt aus"

    # The daily reminder fires the event entity but must not hide the last
    # real message in the sensor.
    async_dispatcher_send(
        hass,
        signal_disruption(entry.entry_id),
        {
            "title": "Birkenheide",
            "message": "Mittwoch - Bioabfall",
            "category": None,
            "type": "erinnerung",
            "source": "push",
            "received_at": dt_util.utcnow(),
        },
    )
    await hass.async_block_till_done()
    event_state = hass.states.get("event.abfall_rhein_pfalz_kreis_storungsmeldung")
    assert event_state.attributes["event_type"] == "erinnerung"
    assert (
        hass.states.get("sensor.abfall_rhein_pfalz_kreis_letzte_meldung").attributes[
            "title"
        ]
        == "Störung"
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_starts_push_when_enabled(hass: HomeAssistant):
    entry = _entry(**{CONF_PUSH_ENABLED: True})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.abfall_rp.ScrappApiClient") as api_cls,
        patch(
            "custom_components.abfall_rp.push.AbfallPushClient.async_start",
            new=AsyncMock(),
        ) as start,
        patch(
            "custom_components.abfall_rp.push.AbfallPushClient.async_stop",
            new=AsyncMock(),
        ) as stop,
    ):
        api_cls.return_value.get_collection_events = AsyncMock(return_value=[])
        api_cls.return_value.get_posts = AsyncMock(return_value=[])
        api_cls.return_value.unregister_push_device = AsyncMock()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data.push is not None
        start.assert_awaited_once()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        stop.assert_awaited_once()


async def test_remove_entry_deletes_the_fcm_credential_store(
    hass: HomeAssistant, hass_storage
):
    """Removing the entry must not orphan FCM key material in `.storage`."""
    entry = _entry(**{CONF_PUSH_ENABLED: True})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.abfall_rp.ScrappApiClient") as api_cls,
        patch(
            "custom_components.abfall_rp.push.AbfallPushClient.async_start",
            new=AsyncMock(),
        ),
        patch(
            "custom_components.abfall_rp.push.AbfallPushClient.async_stop",
            new=AsyncMock(),
        ),
    ):
        api_cls.return_value.get_collection_events = AsyncMock(return_value=[])
        api_cls.return_value.get_posts = AsyncMock(return_value=[])
        api_cls.return_value.unregister_push_device = AsyncMock()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        await entry.runtime_data.push._store.async_save_credentials(
            {"fcm": {"registration": {"token": "T1"}}}
        )
        storage_key = f"abfall_rp.fcm_{entry.entry_id}"
        await entry.runtime_data.push._store.async_save_registered_token("T1")
        posts_key = f"abfall_rp.posts_{entry.entry_id}"
        assert storage_key in hass_storage
        assert posts_key in hass_storage

        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()

    assert storage_key not in hass_storage
    assert posts_key not in hass_storage
    api_cls.return_value.unregister_push_device.assert_awaited_once_with("T1")


async def test_backend_failure_on_setup_retries(hass: HomeAssistant):
    entry = _entry()
    entry.add_to_hass(hass)
    with patch("custom_components.abfall_rp.ScrappApiClient") as api_cls:
        api_cls.return_value.get_collection_events = AsyncMock(
            side_effect=ScrappApiError("boom")
        )
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
