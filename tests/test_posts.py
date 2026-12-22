"""Tests for polling the provider's news posts."""

from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.abfall_rp.api import Post, ScrappApiError
from custom_components.abfall_rp.const import EVENT_DISRUPTION
from custom_components.abfall_rp.posts import POLL_INTERVAL, AbfallPostsWatcher
from custom_components.abfall_rp.storage import SeenPostsStore

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def _post(post_id, *, age=timedelta(hours=1), title=None):
    return Post(
        id=post_id,
        title=title or f"Post {post_id}",
        text="Text",
        published_at=dt_util.utcnow() - age,
    )


def _watcher(hass, api):
    return AbfallPostsWatcher(hass, "e1", api, SeenPostsStore(hass, "e1"))


def _listen(hass):
    events = []
    hass.bus.async_listen(EVENT_DISRUPTION, events.append)
    return events


async def test_first_run_only_remembers_existing_posts(hass: HomeAssistant):
    events = _listen(hass)
    api = AsyncMock()
    api.get_posts.return_value = [_post(1), _post(2)]
    watcher = _watcher(hass, api)
    await watcher.async_start()
    await hass.async_block_till_done()
    assert events == []
    watcher.async_stop()


async def test_new_posts_are_published_once_in_order(hass: HomeAssistant):
    events = _listen(hass)
    api = AsyncMock()
    api.get_posts.return_value = [_post(1)]
    watcher = _watcher(hass, api)
    await watcher.async_start()

    api.get_posts.return_value = [
        _post(1),
        _post(3, age=timedelta(minutes=1)),
        _post(2, age=timedelta(minutes=5)),
    ]
    for step in (1, 2):
        async_fire_time_changed(
            hass, dt_util.utcnow() + step * POLL_INTERVAL + timedelta(seconds=1)
        )
        await hass.async_block_till_done()

    assert [event.data["title"] for event in events] == ["Post 2", "Post 3"]
    assert events[0].data["source"] == "aktuelles"
    watcher.async_stop()


async def test_posts_published_while_ha_was_down_are_reported(hass: HomeAssistant):
    events = _listen(hass)
    api = AsyncMock()
    api.get_posts.return_value = [_post(1)]
    first = _watcher(hass, api)
    await first.async_start()
    first.async_stop()

    api.get_posts.return_value = [_post(1), _post(2)]
    second = _watcher(hass, api)
    await second.async_start()
    await hass.async_block_till_done()
    assert [event.data["title"] for event in events] == ["Post 2"]
    second.async_stop()


async def test_future_post_waits_for_its_publication(hass: HomeAssistant):
    events = _listen(hass)
    api = AsyncMock()
    api.get_posts.return_value = [_post(1), _post(2, age=timedelta(hours=-1))]
    watcher = _watcher(hass, api)
    await watcher.async_start()
    assert events == []

    api.get_posts.return_value = [_post(1), _post(2)]
    await watcher.async_check()
    await hass.async_block_till_done()
    assert [event.data["title"] for event in events] == ["Post 2"]
    watcher.async_stop()


async def test_backend_error_keeps_polling(hass: HomeAssistant):
    events = _listen(hass)
    api = AsyncMock()
    api.get_posts.return_value = [_post(1)]
    watcher = _watcher(hass, api)
    await watcher.async_start()
    api.get_posts.side_effect = ScrappApiError("boom")
    await watcher.async_check()
    api.get_posts.side_effect = None
    api.get_posts.return_value = [_post(1), _post(2)]
    await watcher.async_check()
    await hass.async_block_till_done()
    assert len(events) == 1
    watcher.async_stop()


async def test_stop_ends_polling(hass: HomeAssistant):
    api = AsyncMock()
    api.get_posts.return_value = []
    watcher = _watcher(hass, api)
    await watcher.async_start()
    watcher.async_stop()
    async_fire_time_changed(
        hass, dt_util.utcnow() + POLL_INTERVAL + timedelta(seconds=1)
    )
    await hass.async_block_till_done()
    api.get_posts.assert_awaited_once()
