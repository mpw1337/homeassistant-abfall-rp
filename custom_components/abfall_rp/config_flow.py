# custom_components/abfall_rp/config_flow.py
"""Config flow: city -> district -> (street, only where the district has streets)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import City, District, ScrappApiClient, ScrappApiError, Street
from .const import (
    CONF_CITY_ID,
    CONF_CITY_NAME,
    CONF_DISTRICT_ID,
    CONF_DISTRICT_NAME,
    CONF_PUSH_ENABLED,
    CONF_STREET_ID,
    CONF_STREET_NAME,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_PUSH_ENABLED,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    DOMAIN,
)

_MAX_INTERVAL_HOURS = 168


def _dropdown(key: str, options: dict[str, str]) -> vol.Schema:
    """Build a one-field schema with a sorted dropdown."""
    return vol.Schema(
        {
            vol.Required(key): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=value, label=label)
                        for value, label in options.items()
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                    sort=True,
                )
            )
        }
    )


def _district_label(district: District) -> str:
    return f"{district.postcode} {district.name}".strip()


class AbfallConfigFlow(ConfigFlow, domain=DOMAIN):
    """Guided address selection."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise flow state."""
        self._api: ScrappApiClient | None = None
        self._cities: dict[int, City] = {}
        self._districts: dict[int, District] = {}
        self._streets: dict[int, Street] = {}
        self._city: City | None = None
        self._district: District | None = None

    def _client(self) -> ScrappApiClient:
        if self._api is None:
            self._api = ScrappApiClient(async_get_clientsession(self.hass))
        return self._api

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the city."""
        if user_input is not None:
            self._city = self._cities[int(user_input[CONF_CITY_ID])]
            return await self.async_step_district()
        try:
            cities = await self._client().get_cities()
        except ScrappApiError:
            return self.async_abort(reason="cannot_connect")
        self._cities = {city.id: city for city in cities}
        return self.async_show_form(
            step_id="user",
            data_schema=_dropdown(CONF_CITY_ID, {str(c.id): c.name for c in cities}),
        )

    async def async_step_district(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the district; continue to the street step only if it has streets."""
        if self._city is None:
            return self.async_abort(reason="unknown")
        if user_input is not None:
            self._district = self._districts[int(user_input[CONF_DISTRICT_ID])]
            if self._district.streets_count > 0:
                return await self.async_step_street()
            return await self._async_create(street=None)
        try:
            districts = await self._client().get_districts(self._city.id)
        except ScrappApiError:
            return self.async_abort(reason="cannot_connect")
        self._districts = {district.id: district for district in districts}
        return self.async_show_form(
            step_id="district",
            data_schema=_dropdown(
                CONF_DISTRICT_ID, {str(d.id): _district_label(d) for d in districts}
            ),
            description_placeholders={"city": self._city.name},
        )

    async def async_step_street(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the street (Schifferstadt only)."""
        if self._district is None:
            return self.async_abort(reason="unknown")
        if user_input is not None:
            return await self._async_create(
                street=self._streets[int(user_input[CONF_STREET_ID])]
            )
        try:
            streets = await self._client().get_streets(self._district.id)
        except ScrappApiError:
            return self.async_abort(reason="cannot_connect")
        self._streets = {street.id: street for street in streets}
        return self.async_show_form(
            step_id="street",
            data_schema=_dropdown(CONF_STREET_ID, {str(s.id): s.name for s in streets}),
            description_placeholders={"district": self._district.name},
        )

    async def _async_create(self, *, street: Street | None) -> ConfigFlowResult:
        """Set the unique id and create the entry."""
        if self._city is None or self._district is None:
            return self.async_abort(reason="unknown")
        await self.async_set_unique_id(
            f"{self._district.id}-{street.id if street else 0}"
        )
        self._abort_if_unique_id_configured()
        title = (
            f"{self._district.name}, {street.name}"
            if street
            else _district_label(self._district)
        )
        return self.async_create_entry(
            title=title,
            data={
                CONF_CITY_ID: self._city.id,
                CONF_CITY_NAME: self._city.name,
                CONF_DISTRICT_ID: self._district.id,
                CONF_DISTRICT_NAME: self._district.name,
                CONF_STREET_ID: street.id if street else None,
                CONF_STREET_NAME: street.name if street else None,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:  # noqa: ARG004 - HA signature
        """Return the options flow handler."""
        return AbfallOptionsFlow()


class AbfallOptionsFlow(OptionsFlowWithReload):
    """Update interval and push toggle; the entry reloads automatically on change."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and store the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_UPDATE_INTERVAL_HOURS,
                        default=options.get(
                            CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
                        ),
                    ): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=_MAX_INTERVAL_HOURS)
                    ),
                    vol.Required(
                        CONF_PUSH_ENABLED,
                        default=options.get(CONF_PUSH_ENABLED, DEFAULT_PUSH_ENABLED),
                    ): bool,
                }
            ),
        )
