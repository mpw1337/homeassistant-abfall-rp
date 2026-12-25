"""Tests for the headless FCM push client."""

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.abfall_rp.api import PushAddress, ScrappApiError
from custom_components.abfall_rp.const import (
    DOMAIN,
    EVENT_DISRUPTION,
    signal_disruption,
)
from custom_components.abfall_rp.push import (
    WATCHDOG_INTERVAL,
    AbfallPushClient,
    parse_fcm_payload,
)
from custom_components.abfall_rp.storage import REGISTRATION_VERSION, StoredPushData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

ADDRESS = PushAddress(
    city_id=84,
    city_name="Schifferstadt",
    district_id=759,
    district_name="Schifferstadt",
    street_id=3696,
    street_name="Adelheid-Braun-Straße",
)


@pytest.fixture
def fcm():
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="FCMTOKEN123")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.is_dead = False
    client.is_started.return_value = True
    with patch(
        "custom_components.abfall_rp.push.RobustFcmPushClient", return_value=client
    ) as cls:
        yield cls


SLUGS = ["restabfall", "bioabfall"]


def _api():
    api = AsyncMock()
    api.get_tour_category_slugs.return_value = SLUGS
    return api


def _store(registered_token=None, registration_version=REGISTRATION_VERSION):
    store = AsyncMock()
    store.async_load.return_value = StoredPushData(
        {"fcm": {}} if registered_token else None,
        registered_token,
        registration_version if registered_token else 0,
    )
    return store


async def test_start_registers_new_token_and_listens(hass: HomeAssistant, fcm):
    api = _api()
    store = _store()
    push = AbfallPushClient(hass, "e1", api, store, ADDRESS)
    await push.async_start()

    api.register_push_device.assert_awaited_once_with("FCMTOKEN123", ADDRESS, SLUGS)
    store.async_save_registered_token.assert_awaited_once_with("FCMTOKEN123")
    fcm.return_value.start.assert_awaited_once()
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, "push_registration_failed_e1")
        is None
    )
    await push.async_stop()
    fcm.return_value.stop.assert_awaited_once()


async def test_start_skips_registration_for_known_token(hass: HomeAssistant, fcm):
    api = _api()
    push = AbfallPushClient(
        hass,
        "e1",
        api,
        _store(registered_token="FCMTOKEN123"),  # noqa: S106
        ADDRESS,
    )
    await push.async_start()
    api.register_push_device.assert_not_awaited()
    api.unregister_push_device.assert_not_awaited()
    fcm.return_value.start.assert_awaited_once()
    await push.async_stop()


async def test_registration_failure_creates_issue_and_schedules_retry(
    hass: HomeAssistant, fcm
):
    api = _api()
    api.register_push_device.side_effect = ScrappApiError("push_devices: HTTP 422")
    push = AbfallPushClient(hass, "e1", api, _store(), ADDRESS)
    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        await push.async_start()
    fcm.return_value.start.assert_not_awaited()
    call_later.assert_called_once()
    assert call_later.call_args.args[1] == 60
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "push_registration_failed_e1")
    assert issue is not None
    assert "422" in issue.translation_placeholders["error"]
    await push.async_stop()  # must not call FcmPushClient.stop() before start()
    fcm.return_value.stop.assert_not_awaited()


async def test_stop_before_start_is_safe(hass: HomeAssistant, fcm):
    push = AbfallPushClient(hass, "e1", AsyncMock(), _store(), ADDRESS)
    await push.async_stop()
    fcm.return_value.stop.assert_not_awaited()


@pytest.mark.usefixtures("fcm")
async def test_notification_fires_event_and_signal(hass: HomeAssistant):
    bus_events = []
    hass.bus.async_listen(EVENT_DISRUPTION, bus_events.append)
    signals = []
    async_dispatcher_connect(hass, signal_disruption("e1"), signals.append)

    push = AbfallPushClient(hass, "e1", AsyncMock(), _store(), ADDRESS)
    push._on_notification(
        {
            "from": "1051701371513",
            "notification": {
                "title": "Bioabfall",
                "body": "Abholung verschiebt sich auf Freitag.",
            },
            "data": {"category": "bioabfall"},
            "fcmMessageId": "abc",
        },
        "persistent-1",
        None,
    )
    await hass.async_block_till_done()

    assert bus_events[0].data["title"] == "Bioabfall"
    assert bus_events[0].data["category"] == "bioabfall"
    assert bus_events[0].data["entry_id"] == "e1"
    assert isinstance(bus_events[0].data["received_at"], str)
    assert signals[0]["message"] == "Abholung verschiebt sich auf Freitag."
    assert signals[0]["received_at"].tzinfo is not None


@pytest.mark.usefixtures("fcm")
async def test_backoff_escalates_and_caps(hass: HomeAssistant):
    api = _api()
    api.register_push_device.side_effect = ScrappApiError("boom")
    push = AbfallPushClient(hass, "e1", api, _store(), ADDRESS)

    delays = []
    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        for _ in range(8):
            await push.async_start()
            delays.append(call_later.call_args.args[1])

    assert delays == [60, 120, 240, 480, 960, 1920, 3600, 3600]


@pytest.mark.usefixtures("fcm")
async def test_success_resets_backoff_and_clears_issue(hass: HomeAssistant):
    api = _api()
    api.register_push_device.side_effect = ScrappApiError("boom")
    push = AbfallPushClient(hass, "e1", api, _store(), ADDRESS)

    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        await push.async_start()
        await push.async_start()
    assert call_later.call_args.args[1] == 120
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, "push_registration_failed_e1")
        is not None
    )

    api.register_push_device.side_effect = None
    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        await push.async_start()
    call_later.assert_not_called()
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, "push_registration_failed_e1")
        is None
    )

    api.register_push_device.side_effect = ScrappApiError("boom-again")
    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        await push.async_start()
    assert call_later.call_args.args[1] == 60

    await push.async_stop()


async def test_stop_during_inflight_connect_prevents_start(hass: HomeAssistant, fcm):
    api = _api()
    unblock = asyncio.Event()

    async def _blocked_checkin():
        await unblock.wait()
        return "FCMTOKEN123"

    fcm.return_value.checkin_or_register = AsyncMock(side_effect=_blocked_checkin)
    push = AbfallPushClient(hass, "e1", api, _store(), ADDRESS)

    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        start_task = hass.async_create_task(push.async_start())
        await asyncio.sleep(0)
        await push.async_stop()
        unblock.set()
        await start_task

    api.register_push_device.assert_not_awaited()
    fcm.return_value.start.assert_not_awaited()
    call_later.assert_not_called()


async def test_stop_during_client_start_stops_client(hass: HomeAssistant, fcm):
    api = _api()
    unblock = asyncio.Event()

    async def _blocked_start():
        await unblock.wait()

    fcm.return_value.start = AsyncMock(side_effect=_blocked_start)
    push = AbfallPushClient(hass, "e1", api, _store(), ADDRESS)

    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        start_task = hass.async_create_task(push.async_start())
        await asyncio.sleep(0)
        await push.async_stop()
        unblock.set()
        await start_task

    fcm.return_value.start.assert_awaited_once()
    fcm.return_value.stop.assert_awaited_once()
    call_later.assert_not_called()

    # a subsequent start must work normally again (no leftover leaked state)
    fcm.return_value.start = AsyncMock()
    fcm.return_value.stop.reset_mock()
    api.register_push_device.reset_mock()
    await push.async_start()
    api.register_push_device.assert_awaited_once_with("FCMTOKEN123", ADDRESS, SLUGS)
    fcm.return_value.start.assert_awaited_once()
    await push.async_stop()
    fcm.return_value.stop.assert_awaited_once()


@pytest.mark.usefixtures("fcm")
async def test_start_cancels_pending_retry(hass: HomeAssistant):
    api = _api()
    api.register_push_device.side_effect = ScrappApiError("boom")
    push = AbfallPushClient(hass, "e1", api, _store(), ADDRESS)

    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        await push.async_start()
        pending_cancel = call_later.return_value
        api.register_push_device.side_effect = None
        await push.async_start()

    pending_cancel.assert_called_once()
    await push.async_stop()


def test_parse_fcm_payload_variants():
    assert parse_fcm_payload({"notification": {"title": "T", "body": "B"}}) == {
        "title": "T",
        "message": "B",
        "category": None,
        "model": None,
    }
    assert parse_fcm_payload(
        {"data": {"title": "T", "message": "B", "category": "restabfall"}}
    ) == {
        "title": "T",
        "message": "B",
        "category": "restabfall",
        "model": None,
    }
    assert parse_fcm_payload({"message": b"raw"}) == {
        "title": None,
        "message": "b'raw'",
        "category": None,
        "model": None,
    }


def test_parse_real_reminder_payload():
    """Captured from the live backend on 2026-12-22."""
    assert parse_fcm_payload(
        {
            "priority": "normal",
            "from": "1051701371513",
            "data": {
                "click_action": "FLUTTER_NOTIFICATION_CLICK",
                "icon": "",
                "body": "Mittwoch, 23.12.2026 - Bioabfall",
                "sound": "default",
                "model": "App\\Tour",
                "model_id": "1547",
                "title": "Birkenheide",
            },
            "notification": {
                "body": "Mittwoch, 23.12.2026 - Bioabfall",
                "title": "Birkenheide",
            },
        }
    ) == {
        "title": "Birkenheide",
        "message": "Mittwoch, 23.12.2026 - Bioabfall",
        "category": None,
        "model": "App\\Tour",
    }


@pytest.mark.usefixtures("fcm")
async def test_outdated_registration_is_replaced(hass: HomeAssistant):
    """Installations that registered with the wrong payload must re-register."""
    api = _api()
    store = _store(registered_token="FCMTOKEN123", registration_version=0)  # noqa: S106
    push = AbfallPushClient(hass, "e1", api, store, ADDRESS)
    await push.async_start()

    names = [call[0] for call in api.mock_calls]
    assert names.index("unregister_push_device") < names.index("register_push_device")
    api.unregister_push_device.assert_awaited_once_with("FCMTOKEN123")
    store.async_save_registered_token.assert_awaited_once_with("FCMTOKEN123")
    await push.async_stop()


@pytest.mark.usefixtures("fcm")
async def test_changed_token_removes_the_old_device(hass: HomeAssistant):
    api = _api()
    api.unregister_push_device.side_effect = ScrappApiError("HTTP 404")
    push = AbfallPushClient(
        hass,
        "e1",
        api,
        _store(registered_token="OLD"),  # noqa: S106
        ADDRESS,
    )
    await push.async_start()
    api.unregister_push_device.assert_awaited_once_with("OLD")
    # A failed cleanup must not prevent the new registration.
    api.register_push_device.assert_awaited_once_with("FCMTOKEN123", ADDRESS, SLUGS)
    await push.async_stop()


async def _tick(hass, count):
    async_fire_time_changed(
        hass, dt_util.utcnow() + count * WATCHDOG_INTERVAL + timedelta(seconds=1)
    )
    await hass.async_block_till_done()


async def test_watchdog_leaves_a_healthy_client_alone(hass: HomeAssistant, fcm):
    push = AbfallPushClient(hass, "e1", _api(), _store(), ADDRESS)
    await push.async_start()
    await _tick(hass, 1)
    await _tick(hass, 2)
    fcm.return_value.start.assert_awaited_once()
    await push.async_stop()


async def test_watchdog_restarts_a_dead_client(hass: HomeAssistant, fcm):
    push = AbfallPushClient(hass, "e1", _api(), _store(), ADDRESS)
    await push.async_start()
    fcm.return_value.is_dead = True
    await _tick(hass, 1)
    assert fcm.return_value.start.await_count == 2
    await push.async_stop()


async def test_watchdog_restarts_a_client_stuck_connecting(hass: HomeAssistant, fcm):
    push = AbfallPushClient(hass, "e1", _api(), _store(), ADDRESS)
    await push.async_start()
    fcm.return_value.is_started.return_value = False
    await _tick(hass, 1)
    fcm.return_value.start.assert_awaited_once()
    await _tick(hass, 2)
    assert fcm.return_value.start.await_count == 2
    await push.async_stop()


async def test_no_watchdog_after_stop(hass: HomeAssistant, fcm):
    push = AbfallPushClient(hass, "e1", _api(), _store(), ADDRESS)
    await push.async_start()
    await push.async_stop()
    fcm.return_value.is_dead = True
    await _tick(hass, 1)
    fcm.return_value.start.assert_awaited_once()
