"""Config flow for Universal Smart Dimmer."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult

from .const import CONFIG_VERSION, DOMAIN, SUPPORTED_BUTTON_COUNTS
from .domain import create_circuit_config


class UniversalSmartDimmerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a basic setup flow."""

    VERSION = CONFIG_VERSION

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                circuit = create_circuit_config(
                    name=user_input["name"],
                    switch_id=user_input["switch_id"],
                    button_count=user_input["button_count"],
                )
            except ValueError as err:
                errors["base"] = str(err)
            else:
                await self.async_set_unique_id(circuit.circuit_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=circuit.name,
                    data=circuit.to_dict(),
                )

        schema = vol.Schema(
            {
                vol.Required("name"): str,
                vol.Required("switch_id"): str,
                vol.Required("button_count", default=2): vol.In(
                    SUPPORTED_BUTTON_COUNTS
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

async def async_get_options_flow(
    config_entry: config_entries.ConfigEntry,
) -> config_entries.OptionsFlow:
    """Return the options flow placeholder."""
    return config_entries.OptionsFlow()
