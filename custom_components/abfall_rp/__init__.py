# custom_components/abfall_rp/__init__.py
"""The abfall_rp integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import AbfallCalendarCoordinator
    from .push import AbfallPushClient

_LOGGER = logging.getLogger(__name__)


@dataclass
class AbfallRuntimeData:
    """Objects shared by all platforms of one config entry."""

    coordinator: AbfallCalendarCoordinator
    push: AbfallPushClient | None = None
    last_message: dict[str, Any] | None = None


type AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]


def device_info(entry_id: str) -> DeviceInfo:
    """Return the shared device for all entities of one entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Abfall Rhein-Pfalz-Kreis",
        manufacturer="EBA Rhein-Pfalz-Kreis / DevLabor SCRAPP",
        configuration_url="https://rhein-pfalz-kreis.abfall-app.net",
    )
