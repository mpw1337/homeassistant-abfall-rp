# tests/test_config_flow.py
"""Tests for the config and options flows."""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import City, District, ScrappApiError, Street
from custom_components.abfall_rp.const import (
    CONF_CITY_ID,
    CONF_DISTRICT_ID,
    CONF_PUSH_ENABLED,
    CONF_STREET_ID,
    CONF_STREET_NAME,
    CONF_UPDATE_INTERVAL_HOURS,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CITIES = [City(60, "Bobenheim-Roxheim"), City(84, "Schifferstadt")]
DISTRICTS = {
    60: [District(724, 60, "Bobenheim-Roxheim", "67240", 0)],
    84: [District(759, 84, "Schifferstadt", "67105", 239)],
}
STREETS = [Street(3696, 759, "Adelheid-Braun-Straße"), Street(3697, 759, "Akazienweg")]


@pytest.fixture
def api():
    api = AsyncMock()
    api.get_cities.return_value = CITIES
    api.get_districts.side_effect = lambda city_id: DISTRICTS[city_id]
    api.get_streets.return_value = STREETS
    with (
        patch(
            "custom_components.abfall_rp.config_flow.ScrappApiClient", return_value=api
        ),
        patch(
            "custom_components.abfall_rp.async_setup_entry",
            return_value=True,
            create=True,
        ),
    ):
        yield api


async def test_district_without_streets_skips_street_step(hass: HomeAssistant, api):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_ID: "60"}
    )
    assert result["step_id"] == "district"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DISTRICT_ID: "724"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "67240 Bobenheim-Roxheim"
    assert result["data"][CONF_DISTRICT_ID] == 724
    assert result["data"][CONF_STREET_ID] is None
    assert result["result"].unique_id == "724-0"
    api.get_streets.assert_not_awaited()


@pytest.mark.usefixtures("api")
async def test_district_with_streets_asks_for_street(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_ID: "84"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DISTRICT_ID: "759"}
    )
    assert result["step_id"] == "street"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STREET_ID: "3697"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Schifferstadt, Akazienweg"
    assert result["data"][CONF_STREET_ID] == 3697
    assert result["data"][CONF_STREET_NAME] == "Akazienweg"
    assert result["result"].unique_id == "759-3697"


@pytest.mark.usefixtures("api")
async def test_duplicate_address_aborts(hass: HomeAssistant):
    MockConfigEntry(domain=DOMAIN, unique_id="724-0", data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_ID: "60"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DISTRICT_ID: "724"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_backend_error_aborts_with_cannot_connect(hass: HomeAssistant, api):
    api.get_cities.side_effect = ScrappApiError("expected JSON")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


@pytest.mark.usefixtures("api")
async def test_options_flow_roundtrip(hass: HomeAssistant):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="724-0", data={CONF_DISTRICT_ID: 724}
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_UPDATE_INTERVAL_HOURS: 12, CONF_PUSH_ENABLED: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_UPDATE_INTERVAL_HOURS: 12, CONF_PUSH_ENABLED: False}
