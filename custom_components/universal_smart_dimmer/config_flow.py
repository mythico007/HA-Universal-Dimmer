"""Config and options flows for Universal Smart Dimmer."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import CONFIG_VERSION, DOMAIN, SUPPORTED_BUTTON_COUNTS
from .domain import (
    ActionConfig,
    ConfigValidationError,
    DimmingConfig,
    DimmingReference,
    EventType,
    create_circuit_config,
    validate_circuit_config,
)


class UniversalSmartDimmerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create a circuit; its event sources and actions are configured in options."""

    VERSION = CONFIG_VERSION

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> UniversalSmartDimmerOptionsFlow:
        return UniversalSmartDimmerOptionsFlow()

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
            except ValueError:
                errors["base"] = "invalid_input"
            else:
                await self.async_set_unique_id(circuit.circuit_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=circuit.name, data=circuit.to_dict())

        schema = vol.Schema(
            {
                vol.Required("name"): str,
                vol.Required("switch_id"): str,
                vol.Required("button_count", default=2): vol.In(SUPPORTED_BUTTON_COUNTS),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)


class UniversalSmartDimmerOptionsFlow(config_entries.OptionsFlowWithReload):
    """Edit one source, button mapping, or event assignment at a time."""

    def _data(self) -> dict[str, Any]:
        return deepcopy(dict(self.config_entry.options.get("circuit", self.config_entry.data)))

    def _save(self, data: dict[str, Any]) -> FlowResult:
        validate_circuit_config(data)
        options = dict(self.config_entry.options)
        options["circuit"] = data
        return self.async_create_entry(title="", data=options)

    def _button_choices(self) -> dict[str, str]:
        return {
            button.button_id: button.name
            for button in validate_circuit_config(self._data()).buttons
        }

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(
            step_id="init", menu_options=["source", "button", "action", "dimming", "profiles"]
        )

    async def async_step_source(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        params = data.get("execution_parameters", {})
        errors: dict[str, str] = {}
        if user_input is not None:
            names = [name.strip() for name in user_input["event_types"].split(",")]
            if (
                not names
                or any(not re.fullmatch(r"[a-zA-Z0-9_]+", name) for name in names)
                or len(set(names)) != len(names)
            ):
                errors["base"] = "invalid_event_types"
            elif user_input["event_source"] not in ("generic", "matter"):
                errors["base"] = "invalid_input"
            else:
                params = dict(params)
                params.update(event_source=user_input["event_source"], event_types=names)
                data["execution_parameters"] = params
                return self._save(data)

        schema = vol.Schema(
            {
                vol.Required(
                    "event_source",
                    default=(user_input or {}).get("event_source", params.get("event_source", "generic")),
                ): vol.In(["generic", "matter"]),
                vol.Required(
                    "event_types",
                    default=(user_input or {}).get("event_types", ", ".join(params.get("event_types", []))),
                ): str,
            }
        )
        return self.async_show_form(step_id="source", data_schema=schema, errors=errors)

    async def async_step_button(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        choices = self._button_choices()
        if user_input is not None and user_input["button"] in choices:
            self._button_id = user_input["button"]
            return await self.async_step_button_source()
        return self.async_show_form(
            step_id="button",
            data_schema=vol.Schema({vol.Required("button"): vol.In(choices)}),
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_button_source(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        button = next(item for item in data["buttons"] if item["button_id"] == self._button_id)
        errors: dict[str, str] = {}
        if user_input is not None:
            source_id = user_input.get("source_id", "").strip()
            if source_id and any(
                item["button_id"] != self._button_id and item.get("source_id") == source_id
                for item in data["buttons"]
            ):
                errors["base"] = "duplicate_source"
            else:
                button["source_id"] = source_id or None
                return self._save(data)
        schema = vol.Schema(
            {vol.Optional("source_id", default=(user_input or {}).get("source_id", button.get("source_id") or "")): str}
        )
        return self.async_show_form(step_id="button_source", data_schema=schema, errors=errors)

    async def async_step_action(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        choices = self._button_choices()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["button"] in choices and user_input["event"] in {event.value for event in EventType}:
                self._button_id = user_input["button"]
                self._event_type = user_input["event"]
                return await self.async_step_action_list()
            errors["base"] = "invalid_input"
        schema = vol.Schema(
            {
                vol.Required("button"): vol.In(choices),
                vol.Required("event"): vol.In([event.value for event in EventType]),
            }
        )
        return self.async_show_form(step_id="action", data_schema=schema, errors=errors)

    async def async_step_action_list(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        button = next(item for item in data["buttons"] if item["button_id"] == self._button_id)
        mappings = button.setdefault("event_actions", {})
        current = json.dumps(mappings.get(self._event_type, []), indent=2, ensure_ascii=False)
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                actions = json.loads(user_input["actions"])
                if not isinstance(actions, list):
                    raise ValueError("Actions must be a list")
                for action in actions:
                    if not isinstance(action, dict) or set(action) - {
                        "service", "target", "data", "enabled", "continue_on_error"
                    }:
                        raise ValueError("Unsupported action fields")
                    ActionConfig.from_dict(action)
            except (ValueError, TypeError, ConfigValidationError):
                errors["base"] = "invalid_actions"
                current = user_input["actions"]
            else:
                mappings[self._event_type] = actions
                try:
                    return self._save(data)
                except ConfigValidationError:
                    errors["base"] = "dimming_conflict"
                    current = user_input["actions"]
        schema = vol.Schema(
            {vol.Required("actions", default=current): selector.TextSelector({"multiline": True})}
        )
        return self.async_show_form(step_id="action_list", data_schema=schema, errors=errors)

    async def async_step_dimming(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        choices = self._button_choices()
        if user_input is not None and user_input["button"] in choices:
            self._button_id = user_input["button"]
            return await self.async_step_dimming_settings()
        return self.async_show_form(
            step_id="dimming",
            data_schema=vol.Schema({vol.Required("button"): vol.In(choices)}),
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_dimming_settings(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        button = next(item for item in data["buttons"] if item["button_id"] == self._button_id)
        current = json.dumps(button.get("dimming"), indent=2, ensure_ascii=False)
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = json.loads(user_input["settings"])
                if settings is not None:
                    if not isinstance(settings, dict):
                        raise ValueError("Dimming settings must be an object")
                    if "profile_id" in settings:
                        DimmingReference.from_dict(settings)
                    else:
                        DimmingConfig.from_dict(settings)
                button["dimming"] = settings
                return self._save(data)
            except (ValueError, TypeError):
                errors["base"] = "invalid_dimming"
                current = user_input["settings"]
        schema = vol.Schema(
            {vol.Required("settings", default=current): selector.TextSelector({"multiline": True})}
        )
        return self.async_show_form(step_id="dimming_settings", data_schema=schema, errors=errors)

    async def async_step_profiles(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        current = json.dumps(data.get("dimming_profiles", {}), indent=2, ensure_ascii=False)
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                profiles = json.loads(user_input["profiles"])
                if not isinstance(profiles, dict):
                    raise ValueError("Profiles must be an object")
                data["dimming_profiles"] = profiles
                return self._save(data)
            except (ValueError, TypeError):
                errors["base"] = "invalid_profiles"
                current = user_input["profiles"]
        schema = vol.Schema(
            {vol.Required("profiles", default=current): selector.TextSelector({"multiline": True})}
        )
        return self.async_show_form(step_id="profiles", data_schema=schema, errors=errors)
