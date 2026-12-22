"""Persistence for the FCM registration and the already reported posts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_STORAGE_VERSION = 1

# Raise when the payload of `register_push_device` changes: devices registered by
# an older version are then replaced once. 0 stands for data without a version.
REGISTRATION_VERSION = 1


@dataclass(slots=True)
class StoredPushData:
    """What we persist between restarts."""

    credentials: dict[str, Any] | None = None
    registered_token: str | None = None
    registration_version: int = 0


class FcmCredentialStore:
    """Small wrapper around HA's Store for one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the store under `.storage/abfall_rp.fcm_<entry_id>`."""
        self._store: Store[dict[str, Any]] = Store(
            hass, _STORAGE_VERSION, f"{DOMAIN}.fcm_{entry_id}", private=True
        )
        self._data: dict[str, Any] | None = None

    async def async_load(self) -> StoredPushData:
        """Load persisted data (empty defaults on first run)."""
        self._data = await self._store.async_load() or {}
        return StoredPushData(
            credentials=self._data.get("credentials"),
            registered_token=self._data.get("registered_token"),
            registration_version=self._data.get("registration_version", 0),
        )

    async def _async_update(self, **values: Any) -> None:
        if self._data is None:
            await self.async_load()
        data = self._data or {}
        data.update(values)
        self._data = data
        await self._store.async_save(data)

    async def async_save_credentials(self, credentials: dict[str, Any]) -> None:
        """Persist the firebase-messaging credentials blob."""
        await self._async_update(credentials=credentials)

    async def async_save_registered_token(self, token: str) -> None:
        """Remember which token was successfully POSTed to the backend."""
        await self._async_update(
            registered_token=token, registration_version=REGISTRATION_VERSION
        )

    async def async_remove(self) -> None:
        """Delete the store; the credentials contain FCM key material."""
        self._data = None
        await self._store.async_remove()


class SeenPostsStore:
    """Ids of the news posts that were already reported for one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the store under `.storage/abfall_rp.posts_<entry_id>`."""
        self._store: Store[dict[str, list[int]]] = Store(
            hass, _STORAGE_VERSION, f"{DOMAIN}.posts_{entry_id}"
        )

    async def async_load(self) -> set[int] | None:
        """Return the known ids, or None if posts were never fetched before."""
        data = await self._store.async_load()
        return None if data is None else set(data["seen"])

    async def async_save(self, seen: set[int]) -> None:
        """Persist the known ids."""
        await self._store.async_save({"seen": sorted(seen)})

    async def async_remove(self) -> None:
        """Delete the store."""
        await self._store.async_remove()
