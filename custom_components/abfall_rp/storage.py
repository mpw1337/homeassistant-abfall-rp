"""Persistence for the FCM registration (credentials + last registered token)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_STORAGE_VERSION = 1


@dataclass(slots=True)
class StoredPushData:
    """What we persist between restarts."""

    credentials: dict[str, Any] | None = None
    registered_token: str | None = None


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
        )

    async def _async_update(self, key: str, value: Any) -> None:
        if self._data is None:
            await self.async_load()
        data = self._data or {}
        data[key] = value
        self._data = data
        await self._store.async_save(data)

    async def async_save_credentials(self, credentials: dict[str, Any]) -> None:
        """Persist the firebase-messaging credentials blob."""
        await self._async_update("credentials", credentials)

    async def async_save_registered_token(self, token: str) -> None:
        """Remember which token was successfully POSTed to the backend."""
        await self._async_update("registered_token", token)

    async def async_remove(self) -> None:
        """Delete the store; the credentials contain FCM key material."""
        self._data = None
        await self._store.async_remove()
