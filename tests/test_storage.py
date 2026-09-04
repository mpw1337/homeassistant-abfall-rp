"""Tests for the FCM credential store."""

from typing import TYPE_CHECKING

from custom_components.abfall_rp.storage import FcmCredentialStore, StoredPushData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def test_roundtrip(hass: HomeAssistant, hass_storage):
    store = FcmCredentialStore(hass, "e1")
    assert await store.async_load() == StoredPushData(None, None)

    await store.async_save_credentials({"fcm": {"registration": {"token": "T1"}}})
    await store.async_save_registered_token("T1")

    loaded = await FcmCredentialStore(hass, "e1").async_load()
    assert loaded.credentials == {"fcm": {"registration": {"token": "T1"}}}
    assert loaded.registered_token == "T1"  # noqa: S105
    assert "abfall_rp.fcm_e1" in hass_storage


async def test_async_remove_deletes_the_store(hass: HomeAssistant, hass_storage):
    store = FcmCredentialStore(hass, "e1")
    await store.async_save_credentials({"fcm": {"registration": {"token": "T1"}}})
    assert "abfall_rp.fcm_e1" in hass_storage

    await store.async_remove()

    assert "abfall_rp.fcm_e1" not in hass_storage
    assert await FcmCredentialStore(hass, "e1").async_load() == StoredPushData(
        None, None
    )
