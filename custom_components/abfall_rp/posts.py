"""Poll the provider's news posts, which are not always sent as a push."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .api import ScrappApiError
from .messages import SOURCE_POSTS, async_publish_message

if TYPE_CHECKING:
    from datetime import datetime

    from .api import ScrappApiClient
    from .storage import SeenPostsStore

_LOGGER = logging.getLogger(__name__)

POLL_INTERVAL = timedelta(minutes=30)


class AbfallPostsWatcher:
    """Publish every post once, as soon as its publication time has passed."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        api: ScrappApiClient,
        store: SeenPostsStore,
    ) -> None:
        """Keep references; nothing is started yet."""
        self._hass = hass
        self._entry_id = entry_id
        self._api = api
        self._store = store
        self._cancel_interval: CALLBACK_TYPE | None = None

    async def async_start(self) -> None:
        """Start the interval and check once right away."""
        self._cancel_interval = async_track_time_interval(
            self._hass, self.async_check, POLL_INTERVAL
        )
        await self.async_check()

    @callback
    def async_stop(self) -> None:
        """Stop polling."""
        if self._cancel_interval is not None:
            self._cancel_interval()
            self._cancel_interval = None

    async def async_check(self, _now: datetime | None = None) -> None:
        """Publish posts that are not known yet; the first run only records them."""
        try:
            posts = await self._api.get_posts()
        except ScrappApiError as err:
            _LOGGER.debug("Aktuelles konnte nicht abgerufen werden: %s", err)
            return
        now = dt_util.utcnow()
        published = [post for post in posts if post.published_at <= now]
        seen = await self._store.async_load()
        new = (
            [] if seen is None else [post for post in published if post.id not in seen]
        )
        if seen is not None and not new:
            return
        # Saved first: a failing save must not repeat the messages forever.
        await self._store.async_save((seen or set()) | {post.id for post in published})
        for post in sorted(new, key=lambda post: post.published_at):
            async_publish_message(
                self._hass,
                self._entry_id,
                title=post.title,
                message=post.text,
                source=SOURCE_POSTS,
            )
