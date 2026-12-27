"""Config and options flows for Universal Smart Dimmer."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import SupportsResponse
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import device_registry, selector

from .actions import (
    HomeAssistantActionDispatcher,
    selector_actions as _selector_actions,
    stored_actions as _stored_actions,
)
from .const import CONFIG_VERSION, DOMAIN, SUPPORTED_BUTTON_COUNTS
from .domain import (
    ConfigValidationError,
    DimmingConfig,
    DimmingReference,
    EventType,
    NormalizedButtonEvent,
    create_circuit_config,
    validate_circuit_config,
)
from .event_entities import configured_mapping, discover_event_entities, suggest_button_count, suppress_single_after_hold
from .validation import activation_issues as _activation_issues


def _markdown_text(value: str) -> str:
    value = value.replace("\r", " ").replace("\n", " ")
    return re.sub(r"([\\`*_{}\[\]()#+.!|<>-])", r"\\\1", value)


def _button_source_summary(data: dict[str, Any]) -> str:
    return "\n".join(
        f"- {_markdown_text(button['name'])}: {_markdown_text(button.get('source_id') or '-')}"
        for button in data["buttons"]
    )


def _source_suggestions(
    data: dict[str, Any], template_button: str, template_source: str,
    choices: dict[str, list[str]],
) -> list[tuple[str, str]]:
    """Propose unassigned sources only when their numbering position is unambiguous."""
    button_match = re.fullmatch(r"button_([1-9][0-9]*)", template_button)
    if not button_match:
        return []
    template_events = choices.get(template_source)
    mappings = data.get("execution_parameters", {}).get("event_entity_mappings", {})
    if not template_events or not isinstance(mappings, dict):
        return []
    if any(event not in template_events for event in mappings.get(template_source, {})):
        return []
    used = {button.get("source_id") for button in data["buttons"]}
    possible = []
    for token in re.finditer(r"(?<=_)[0-9]+(?=_|$)", template_source):
        if int(token.group()) != int(button_match[1]):
            continue
        prefix, suffix = template_source[:token.start()], template_source[token.end():]
        numbered: dict[int, list[str]] = {}
        for source in choices:
            match = re.fullmatch(re.escape(prefix) + r"([0-9]+)" + re.escape(suffix), source)
            if match:
                numbered.setdefault(int(match[1]), []).append(source)
        if len(numbered.get(int(button_match[1]), [])) != 1:
            continue
        suggestions = []
        has_other_source = False
        for button in data["buttons"]:
            match = re.fullmatch(r"button_([1-9][0-9]*)", button["button_id"])
            if not match or button["button_id"] == template_button:
                continue
            candidates = numbered.get(int(match[1]), [])
            if len(candidates) != 1:
                continue
            source = candidates[0]
            if set(choices[source]) != set(template_events):
                continue
            has_other_source = True
            if button.get("source_id") or source in used or source in mappings:
                continue
            suggestions.append((button["button_id"], source))
        if has_other_source:
            possible.append(suggestions)
    return possible[0] if len(possible) == 1 else []


def _dimming_settings(values: dict[str, Any], direction: str, color_mode: str) -> dict[str, Any]:
    settings = {
        "entity_id": values["entity_id"],
        "direction": direction,
        "color_mode": color_mode,
        "duration": values["duration"],
        "update_interval": values["update_interval"],
        "max_hold_seconds": values["max_hold_seconds"],
    }
    keys = ["min_brightness", "max_brightness"]
    if color_mode == "color_temp":
        keys += ["start_kelvin", "end_kelvin"]
    for key in keys:
        number = values[key]
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not float(number).is_integer():
            raise ValueError(f"{key} must be a whole number")
        settings[key] = int(number)
    if color_mode == "rgb":
        settings["start_rgb"] = values["start_rgb"]
        settings["end_rgb"] = values["end_rgb"]
    DimmingConfig.from_dict(settings)
    return settings


def _dimming_fields(values: dict[str, Any], color_mode: str) -> dict[Any, Any]:
    def number_field(key: str, default: float, minimum: float, maximum: float, step: float) -> tuple[Any, Any]:
        return (
            vol.Required(key, default=values.get(key, default)),
            selector.NumberSelector({"min": minimum, "max": maximum, "step": step, "mode": "box"}),
        )

    fields: dict[Any, Any] = {
        vol.Required("entity_id", **({"default": values["entity_id"]} if values.get("entity_id") else {})):
            selector.EntitySelector({"domain": "light"}),
    }
    fields.update(dict((
        number_field("duration", 10, 0.1, 3600, 0.1),
        number_field("min_brightness", 1, 1, 254, 1),
        number_field("max_brightness", 255, 2, 255, 1),
        number_field("update_interval", 0.2, 0.1, 60, 0.1),
        number_field("max_hold_seconds", 30, 0.1, 3600, 0.1),
    )))
    if color_mode == "color_temp":
        fields.update(dict((
            number_field("start_kelvin", 2700, 1, 100000, 1),
            number_field("end_kelvin", 6500, 1, 100000, 1),
        )))
    elif color_mode == "rgb":
        fields[vol.Required("start_rgb", default=values.get("start_rgb", [0, 0, 255]))] = selector.ColorRGBSelector()
        fields[vol.Required("end_rgb", default=values.get("end_rgb", [255, 0, 0]))] = selector.ColorRGBSelector()
    return fields


class _CircuitEditor:
    """Shared native editors for initial setup and options."""

    def _data(self) -> dict[str, Any]:
        raise NotImplementedError

    def _save(self, data: dict[str, Any]) -> FlowResult:
        raise NotImplementedError

    def _button_choices(self) -> dict[str, str]:
        return {
            button.button_id: button.name
            for button in validate_circuit_config(self._data()).buttons
        }

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "source", "button", "overview", "action", "guided_dimming",
                "dimming", "profile_manager", "profiles", "activation",
            ],
        )

    async def async_step_source(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        params = data.get("execution_parameters", {})
        source_options = ["generic", "event_entity"]
        if params.get("event_source") == "matter":
            source_options.append("matter")
        errors: dict[str, str] = {}
        if user_input is not None:
            raw_names = user_input.get("event_types")
            names = [name.strip() for name in raw_names] if (
                isinstance(raw_names, list) and all(isinstance(name, str) for name in raw_names)
            ) else []
            source = user_input.get("event_source")
            if source == "event_entity":
                names = ["state_changed"]
            if (
                not names
                or any(not re.fullmatch(r"[a-zA-Z0-9_]+", name) for name in names)
                or len(set(names)) != len(names)
            ):
                errors["base"] = "invalid_event_types"
            elif source not in source_options:
                errors["base"] = "invalid_input"
            else:
                params = dict(params)
                params.update(event_source=user_input["event_source"], event_types=names)
                data["execution_parameters"] = params
                return self._save(data)

        selected_source = (user_input or {}).get("event_source", params.get("event_source", "generic"))
        if selected_source not in source_options:
            selected_source = params.get("event_source", "generic")
        schema = vol.Schema(
            {
                vol.Required(
                    "event_source",
                    default=selected_source,
                ): selector.SelectSelector({"options": source_options, "translation_key": "event_source"}),
                vol.Optional(
                    "event_types",
                    default=(user_input or {}).get("event_types", params.get("event_types", [])),
                ): selector.TextSelector({"multiple": True}),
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
            data_schema=vol.Schema({vol.Required("button"): selector.SelectSelector({
                "options": [{"value": key, "label": name} for key, name in choices.items()]
            })}),
            description_placeholders={"summary": _button_source_summary(self._data())},
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_button_source(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        button = next(item for item in data["buttons"] if item["button_id"] == self._button_id)
        is_entity = data.get("execution_parameters", {}).get("event_source") == "event_entity"
        choices = discover_event_entities(self.hass, data["switch_id"]) if is_entity else {}
        used_sources = {
            item.get("source_id") for item in data["buttons"]
            if item["button_id"] != self._button_id and item.get("source_id")
        }
        selectable = {source: events for source, events in choices.items() if source not in used_sources}
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("back_to_buttons") is True:
                return await self.async_step_button()
            if user_input.get("clear_source") is True:
                button["source_id"] = None
                if is_entity:
                    button["available_events"] = []
                return self._save(data)
            manual = user_input.get("source_id", "").strip()
            selected = user_input.get("discovered_entity", "")
            source_id = manual or selected
            if selected and selected not in choices:
                errors["base"] = "invalid_input"
            elif manual and selected and selected not in (manual, button.get("source_id")):
                errors["base"] = "invalid_input"
            elif is_entity and source_id and source_id not in choices:
                errors["base"] = "unknown_event_entity"
            elif source_id and source_id in used_sources:
                errors["base"] = "duplicate_source"
            elif not errors:
                button["source_id"] = source_id or None
                if is_entity:
                    if source_id:
                        self._entity_mapping_base = self._data()
                        self._entity_mapping_data = data
                        self._entity_mapping_source = source_id
                        self._entity_mapping_form_events = None
                        return await self.async_step_event_entity_mapping()
                    button["available_events"] = []
                return self._save(data)
        current = button.get("source_id") or ""
        fields = {
            vol.Optional(
                "source_id",
                default=(user_input or {}).get("source_id", "" if current in selectable else current),
            ): str,
            vol.Optional("clear_source", default=False): bool,
            vol.Optional("back_to_buttons", default=False): bool,
        }
        if selectable:
            selected = (user_input or {}).get("discovered_entity", current)
            default = {"default": selected} if selected in selectable else {}
            fields[vol.Optional("discovered_entity", **default)] = selector.SelectSelector({
                "options": [{"value": entity_id, "label": f"{entity_id} ({', '.join(events)})"}
                            for entity_id, events in sorted(selectable.items())]
            })
        schema = vol.Schema(fields)
        return self.async_show_form(
            step_id="button_source", data_schema=schema,
            description_placeholders={"summary": _button_source_summary(self._data())},
            errors=errors,
        )

    async def async_step_event_entity_mapping(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Map advertised raw event names explicitly for one entity."""
        data = self._entity_mapping_data
        source_id = self._entity_mapping_source
        choices = discover_event_entities(self.hass, data["switch_id"])
        advertised = choices.get(source_id, [])
        params = data.get("execution_parameters", {})
        errors: dict[str, str] = {}
        try:
            current = configured_mapping(params, source_id)
            current_suppression = suppress_single_after_hold(params, source_id)
        except ValueError:
            return self.async_show_form(
                step_id="event_entity_mapping", data_schema=vol.Schema({}),
                description_placeholders={"summary": "-"}, errors={"base": "invalid_event_mapping"},
            )
        if not advertised:
            errors["base"] = "unknown_event_entity"
        if current is None:
            current = {name: name for name in advertised if name in {event.value for event in EventType}}
        names = list(dict.fromkeys([*advertised, *current]))
        revision = (tuple(advertised), tuple(names))
        if user_input is not None and self._entity_mapping_form_events != revision:
            errors["base"] = "event_types_changed"
            user_input = None
        self._entity_mapping_form_events = revision
        keys = [f"event_{index + 1}" for index in range(len(names))]
        options = ["ignore", *[event.value for event in EventType]]
        if user_input is not None and not errors:
            if (
                set(user_input) - {"suggest_other_buttons", "suppress_after_hold"} != set(keys)
                or any(user_input[key] not in options for key in keys)
                or not isinstance(user_input.get("suggest_other_buttons", False), bool)
                or not isinstance(user_input.get("suppress_after_hold", current_suppression), bool)
            ):
                errors["base"] = "invalid_event_mapping"
            else:
                mapping = {name: user_input[key] for key, name in zip(keys, names)
                           if user_input[key] != "ignore"}
                params = dict(params)
                mappings = dict(params.get("event_entity_mappings", {}))
                mappings[source_id] = mapping
                params["event_entity_mappings"] = mappings
                suppressions = dict(params.get("event_entity_suppress_after_hold", {}))
                if user_input.get("suppress_after_hold", current_suppression):
                    suppressions[source_id] = True
                else:
                    suppressions.pop(source_id, None)
                if suppressions:
                    params["event_entity_suppress_after_hold"] = suppressions
                else:
                    params.pop("event_entity_suppress_after_hold", None)
                data["execution_parameters"] = params
                button = next(item for item in data["buttons"] if item["button_id"] == self._button_id)
                button["available_events"] = [
                    event.value for event in EventType if event.value in mapping.values()
                ]
                if user_input.get("suggest_other_buttons", False):
                    self._source_suggestion_data = data
                    self._source_suggestion_template = source_id
                    self._source_suggestion_events = set(advertised)
                    self._source_suggestion_revision = None
                    self._source_suggestion_invalid = False
                    return await self.async_step_source_suggestions()
                return self._save(data)
        fields = {
            vol.Required(key, default=(user_input or {}).get(key, current.get(name, "ignore"))):
                selector.SelectSelector({"options": options, "translation_key": "event_mapping"})
            for key, name in zip(keys, names)
        }
        fields[vol.Optional("suggest_other_buttons", default=False)] = bool
        fields[vol.Optional(
            "suppress_after_hold",
            default=(user_input or {}).get("suppress_after_hold", current_suppression),
        )] = bool
        summary = "\n".join(
            f"- {key}: {_markdown_text(name)}{' (!)' if name not in advertised else ''}"
            for key, name in zip(keys, names)
        ) or "-"
        return self.async_show_form(
            step_id="event_entity_mapping", data_schema=vol.Schema(fields),
            description_placeholders={"summary": summary}, errors=errors,
        )

    async def async_step_source_suggestions(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Review and explicitly confirm unassigned source suggestions."""
        data = self._source_suggestion_data
        choices = discover_event_entities(self.hass, data["switch_id"])
        template = self._source_suggestion_template
        problem = None
        if self._data() != self._entity_mapping_base:
            problem = "source_suggestions_conflict"
        elif set(choices.get(template, [])) != self._source_suggestion_events:
            problem = "source_suggestions_template_changed"
        if self._source_suggestion_invalid:
            return await self.async_step_button()
        if problem:
            self._source_suggestion_invalid = True
            return self.async_show_form(
                step_id="source_suggestions", data_schema=vol.Schema({}),
                description_placeholders={"summary": "-", "mapping": "-"},
                errors={"base": problem},
            )
        suggestions = _source_suggestions(data, self._button_id, template, choices)
        errors: dict[str, str] = {}
        if user_input is not None and suggestions != self._source_suggestion_revision:
            errors["base"] = "source_suggestions_changed"
            user_input = None
        if user_input is not None:
            if not isinstance(user_input.get("apply_suggestions"), bool):
                errors["base"] = "invalid_input"
            elif user_input["apply_suggestions"] and not suggestions:
                errors["base"] = "no_source_suggestions"
            else:
                if user_input["apply_suggestions"]:
                    mappings = data["execution_parameters"]["event_entity_mappings"]
                    mapping = mappings[template]
                    for button_id, source in suggestions:
                        button = next(item for item in data["buttons"] if item["button_id"] == button_id)
                        button["source_id"] = source
                        button["available_events"] = [
                            event.value for event in EventType if event.value in mapping.values()
                        ]
                        mappings[source] = dict(mapping)
                return self._save(data)
        self._source_suggestion_revision = suggestions
        names = {button["button_id"]: button["name"] for button in data["buttons"]}
        summary = "\n".join(
            f"- {_markdown_text(names[button])}: {_markdown_text(source)}"
            for button, source in suggestions
        ) or "-"
        mapping = data["execution_parameters"]["event_entity_mappings"][template]
        mapping_summary = "\n".join(
            f"- {_markdown_text(event)}: {_markdown_text(mapping.get(event, 'ignore'))}"
            for event in choices[template]
        ) or "-"
        return self.async_show_form(
            step_id="source_suggestions",
            data_schema=vol.Schema({vol.Required("apply_suggestions", default=False): bool}),
            description_placeholders={"summary": summary, "mapping": mapping_summary},
            errors=errors,
        )

    async def async_step_action(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        choices = self._button_choices()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["button"] in choices and user_input["event"] in {event.value for event in EventType}:
                self._button_id = user_input["button"]
                self._event_type = user_input["event"]
                self._action_draft = None
                self._action_base = None
                self._action_approved_draft = None
                self._action_replace_unsupported = False
                self._action_recheck_notice = False
                return await self.async_step_action_list()
            errors["base"] = "invalid_input"
        schema = vol.Schema(
            {
                vol.Required("button"): selector.SelectSelector({
                    "options": [{"value": key, "label": name} for key, name in choices.items()]
                }),
                vol.Required("event"): selector.SelectSelector({
                    "options": [event.value for event in EventType], "translation_key": "event_type"
                }),
            }
        )
        return self.async_show_form(step_id="action", data_schema=schema, errors=errors)

    async def async_step_overview(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        circuit = validate_circuit_config(self._data())
        choices: dict[str, tuple[str, str]] = {}
        options = []
        rows = []
        for index, button in enumerate(circuit.buttons):
            cells = []
            for event in EventType:
                actions = button.event_actions.get(event, ())
                names = [
                    (action.alias or action.service) + ("" if action.enabled else " [off]")
                    for action in actions
                ]
                if button.dimming is not None and event == EventType.HOLD:
                    names.insert(0, "[D]")
                if button.dimming is not None and event == EventType.AFTER_HOLD:
                    names.insert(0, "[S]")
                if button.available_events and event not in button.available_events:
                    names.insert(0, "[!]")
                label = f"{button.name} - {event.value.replace('_', ' ')} - {', '.join(names) or '-'}"
                key = f"{index}:{event.value}"
                choices[key] = (button.button_id, event.value)
                options.append({"value": key, "label": label})
                cells.append(_markdown_text(", ".join(names) or "-"))
            rows.append("| " + " | ".join([_markdown_text(button.name), *cells]) + " |")
        if user_input is not None and user_input.get("assignment") in choices:
            self._button_id, self._event_type = choices[user_input["assignment"]]
            self._action_draft = None
            self._action_base = None
            self._action_approved_draft = None
            self._action_replace_unsupported = False
            self._action_recheck_notice = False
            return await self.async_step_action_list()
        return self.async_show_form(
            step_id="overview",
            data_schema=vol.Schema({vol.Required("assignment"): selector.SelectSelector({"options": options})}),
            description_placeholders={"summary": "\n".join(rows)},
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_activation(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        issues = {"lights": set(), "services": set(), "data": set(), "targets": set(), "sources": set()}
        errors: dict[str, str] = {}
        if user_input is not None and isinstance(user_input.get("active"), bool):
            if user_input["active"]:
                issues = _activation_issues(self.hass, data)
            if any(issues.values()):
                errors["base"] = "activation_invalid"
            else:
                data["active"] = user_input["active"]
                return self._save(data)
        elif user_input is not None:
            errors["base"] = "invalid_input"
        def display(values: set[str]) -> str:
            return ", ".join(_markdown_text(value) for value in sorted(values)) or "-"
        return self.async_show_form(
            step_id="activation",
            data_schema=vol.Schema({
                vol.Required("active", default=(user_input or {}).get("active", data.get("active", True))): bool
            }),
            description_placeholders={key: display(values) for key, values in issues.items()},
            errors=errors,
        )

    async def async_step_action_list(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        button = next((item for item in data["buttons"] if item["button_id"] == self._button_id), None)
        if button is None:
            if user_input is not None and user_input.get("reload_existing") is True:
                self._action_draft = None
                return await self.async_step_action()
            if user_input is not None:
                self._action_draft = deepcopy(user_input["actions"])
            return self.async_show_form(
                step_id="action_list",
                data_schema=vol.Schema({
                    vol.Required("actions", default=deepcopy(self._action_draft or [])): selector.ActionSelector(),
                    vol.Optional("reload_existing", default=False): bool,
                }),
                errors={"base": "action_edit_conflict"},
            )
        mappings = button.setdefault("event_actions", {})
        existing = mappings.get(self._event_type, [])
        if self._action_base is None:
            self._action_base = deepcopy(existing)
        if user_input is not None and user_input.get("reload_existing") is True:
            self._action_base = deepcopy(existing)
            self._action_draft = None
            self._action_approved_draft = None
            self._action_replace_unsupported = False
            self._action_recheck_notice = False
            return await self.async_step_action_list()
        current = _selector_actions(existing)
        errors: dict[str, str] = {}
        try:
            _stored_actions(current)
            unsupported_existing = False
        except (ValueError, TypeError):
            unsupported_existing = True
            errors["base"] = "unsupported_existing_actions"

        if user_input is None and getattr(self, "_action_draft", None) is not None:
            current = deepcopy(self._action_draft)
        conflict = existing != self._action_base
        if user_input is not None:
            self._action_draft = deepcopy(user_input["actions"])
            self._action_replace_unsupported = user_input.get("replace_unsupported") is True
            if conflict:
                errors["base"] = "action_edit_conflict"
                self._action_recheck_notice = False
                current = user_input["actions"]
            elif user_input.get("remove_one") is True:
                if not isinstance(self._action_draft, list) or not all(
                    isinstance(item, dict) for item in self._action_draft
                ):
                    errors["base"] = "invalid_actions"
                    current = user_input["actions"]
                elif not self._action_draft:
                    errors["base"] = "action_remove_empty"
                    current = user_input["actions"]
                else:
                    prior = self._action_approved_draft
                    if prior is None:
                        prior = _selector_actions(self._action_base)
                    self._action_remove_needs_save_confirm = len(self._action_draft) < len(prior)
                    self._action_approved_draft = None
                    return await self.async_step_action_remove()
            elif unsupported_existing and not self._action_replace_unsupported:
                current = user_input["actions"]
            else:
                try:
                    actions = _stored_actions(user_input["actions"])
                except (ValueError, TypeError):
                    errors["base"] = "invalid_actions"
                    current = user_input["actions"]
                else:
                    mappings[self._event_type] = actions
                    try:
                        circuit = validate_circuit_config(data)
                        if user_input.get("test_only", False):
                            self._action_draft = deepcopy(user_input["actions"])
                            selected = next(item for item in circuit.buttons if item.button_id == self._button_id)
                            event_type = EventType.from_value(self._event_type)
                            event = NormalizedButtonEvent(circuit.switch_id, self._button_id, event_type)
                            dispatcher = HomeAssistantActionDispatcher(self.hass, circuit)
                            selected_actions = selected.event_actions.get(event_type, ())
                            if not any(action.enabled for action in selected_actions):
                                errors["base"] = "action_test_empty"
                            elif await dispatcher.execute_actions(selected_actions, event):
                                return await self.async_step_action_test_success()
                            else:
                                errors["base"] = "action_test_failed"
                            current = user_input["actions"]
                        elif len(actions) < len(self._action_base) and (
                            user_input["actions"] != self._action_approved_draft
                        ):
                            self._action_save_revision = deepcopy(user_input["actions"])
                            return await self.async_step_action_save_confirm()
                        else:
                            result = self._save(data)
                            if result.get("step_id") == "save_inactive":
                                self._pending_action_base = self._data()
                            else:
                                self._action_draft = None
                            return result
                    except ConfigValidationError:
                        errors["base"] = "dimming_conflict"
                        current = user_input["actions"]
        if conflict:
            errors["base"] = "action_edit_conflict"
        elif getattr(self, "_action_recheck_notice", False):
            errors["base"] = "action_data_changed"
            self._action_recheck_notice = False
        fields: dict[Any, Any] = {
            vol.Required("actions", default=current): selector.ActionSelector(),
            vol.Optional("test_only", default=False): bool,
            vol.Optional("remove_one", default=False): bool,
        }
        if conflict:
            fields[vol.Optional("reload_existing", default=False)] = bool
        if unsupported_existing:
            fields[vol.Optional(
                "replace_unsupported",
                default=(user_input or {}).get("replace_unsupported", self._action_replace_unsupported),
            )] = bool
        schema = vol.Schema(fields)
        return self.async_show_form(step_id="action_list", data_schema=schema, errors=errors)

    def _action_base_matches(self) -> bool:
        button = next(
            (item for item in self._data()["buttons"] if item["button_id"] == self._button_id), None
        )
        return button is not None and button.get("event_actions", {}).get(self._event_type, []) == self._action_base

    async def async_step_action_remove(
        self, user_input: dict[str, Any] | None = None, *, error: str | None = None
    ) -> FlowResult:
        if not self._action_base_matches():
            return await self.async_step_action_list()
        if user_input is not None:
            if user_input.get("back_to_editor") is True:
                return await self.async_step_action_list()
            selection = user_input.get("action_index")
            valid = {str(index): index for index in range(len(self._action_draft))}
            if selection in valid:
                self._action_remove_index = valid[selection]
                self._action_remove_revision = deepcopy(self._action_draft)
                return await self.async_step_action_remove_confirm()
            error = "invalid_input"
        options = [
            {"value": str(index), "label": f"{index + 1}: {action.get('alias') or action.get('action') or action.get('service') or '-'}"}
            for index, action in enumerate(self._action_draft)
        ]
        return self.async_show_form(
            step_id="action_remove",
            data_schema=vol.Schema({
                vol.Optional("action_index"): selector.SelectSelector({"options": options}),
                vol.Optional("back_to_editor", default=False): bool,
            }),
            errors={"base": error} if error else {},
        )

    async def async_step_action_remove_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if not self._action_base_matches():
            return await self.async_step_action_list()
        if self._action_draft != self._action_remove_revision:
            return await self.async_step_action_remove(error="action_remove_changed")
        if user_input is not None and isinstance(user_input.get("confirm"), bool):
            if user_input["confirm"]:
                self._action_draft.pop(self._action_remove_index)
                if not self._action_remove_needs_save_confirm:
                    self._action_approved_draft = deepcopy(self._action_draft)
            return await self.async_step_action_list()
        action = self._action_draft[self._action_remove_index]
        label = action.get("alias") or action.get("action") or action.get("service") or "-"
        return self.async_show_form(
            step_id="action_remove_confirm",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            description_placeholders={"action": _markdown_text(f"{self._action_remove_index + 1}: {label}")},
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_action_save_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if not self._action_base_matches():
            return await self.async_step_action_list()
        if self._action_draft != self._action_save_revision:
            return await self.async_step_action_list()
        if user_input is not None and isinstance(user_input.get("confirm"), bool):
            if user_input["confirm"]:
                self._action_approved_draft = deepcopy(self._action_draft)
                return await self.async_step_action_list({
                    "actions": deepcopy(self._action_draft),
                    "replace_unsupported": self._action_replace_unsupported,
                })
            return await self.async_step_action_list()
        return self.async_show_form(
            step_id="action_save_confirm",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_action_test_success(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            return await self.async_step_action_list()
        return self.async_show_form(step_id="action_test_success", data_schema=vol.Schema({}))

    async def async_step_guided_dimming(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        choices = self._button_choices()
        if user_input is not None and user_input.get("button") in choices:
            self._button_id = user_input["button"]
            return await self.async_step_guided_dimming_mode()
        return self.async_show_form(
            step_id="guided_dimming",
            data_schema=vol.Schema({vol.Required("button"): selector.SelectSelector({
                "options": [{"value": key, "label": name} for key, name in choices.items()]
            })}),
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_guided_dimming_mode(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        button = next(item for item in self._data()["buttons"] if item["button_id"] == self._button_id)
        current = button.get("dimming") or {}
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("direction") in ("brighten", "dim") and user_input.get("color_mode") in (
                "brightness", "color_temp", "rgb"
            ):
                self._guided_direction = user_input["direction"]
                self._guided_color_mode = user_input["color_mode"]
                return await self.async_step_guided_dimming_settings()
            errors["base"] = "invalid_dimming"
        values = user_input or current
        schema = vol.Schema({
            vol.Required("direction", default=values.get("direction", "brighten")):
                selector.SelectSelector({"options": ["brighten", "dim"], "translation_key": "direction"}),
            vol.Required("color_mode", default=values.get("color_mode", "brightness")):
                selector.SelectSelector({"options": ["brightness", "color_temp", "rgb"], "translation_key": "color_mode"}),
        })
        return self.async_show_form(step_id="guided_dimming_mode", data_schema=schema, errors=errors)

    async def async_step_guided_dimming_settings(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        button = next(item for item in data["buttons"] if item["button_id"] == self._button_id)
        existing = button.get("dimming") or {}
        if "profile_id" in existing:
            existing = {}
        values = user_input if user_input is not None else existing
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = _dimming_settings(user_input, self._guided_direction, self._guided_color_mode)
                if self.hass.states.get(settings["entity_id"]) is None:
                    errors["base"] = "unknown_light"
                else:
                    button["dimming"] = settings
                    return self._save(data)
            except (KeyError, ValueError, TypeError, OverflowError):
                errors["base"] = "invalid_dimming"

        return self.async_show_form(
            step_id="guided_dimming_settings",
            data_schema=vol.Schema(_dimming_fields(values, self._guided_color_mode)),
            errors=errors,
        )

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

    async def async_step_profile_manager(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(
            step_id="profile_manager",
            menu_options=["profile_create", "profile_edit", "profile_assign", "profile_delete"],
        )

    async def async_step_profile_create(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        profiles = self._data().get("dimming_profiles", {})
        errors: dict[str, str] = {}
        if user_input is not None:
            profile_id = user_input.get("profile_id")
            if not isinstance(profile_id, str) or not re.fullmatch(r"[a-z0-9_]+", profile_id):
                errors["base"] = "invalid_profile_id"
            elif profile_id in profiles:
                errors["base"] = "duplicate_profile"
            else:
                self._profile_id = profile_id
                self._profile_is_new = True
                return await self.async_step_profile_mode()
        return self.async_show_form(
            step_id="profile_create",
            data_schema=vol.Schema({
                vol.Required("profile_id", default=(user_input or {}).get("profile_id", "")): str
            }),
            errors=errors,
        )

    async def async_step_profile_edit(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        profiles = self._data().get("dimming_profiles", {})
        if not profiles:
            return await self.async_step_profile_empty()
        if user_input is not None and user_input.get("profile_id") in profiles:
            self._profile_id = user_input["profile_id"]
            self._profile_is_new = False
            return await self.async_step_profile_mode()
        return self.async_show_form(
            step_id="profile_edit",
            data_schema=vol.Schema({
                vol.Required("profile_id"): selector.SelectSelector({"options": list(profiles)})
            }),
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_profile_empty(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            return await self.async_step_profile_manager()
        return self.async_show_form(step_id="profile_empty", data_schema=vol.Schema({}))

    async def async_step_profile_mode(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        current = self._data().get("dimming_profiles", {}).get(self._profile_id, {})
        if user_input is not None and user_input.get("color_mode") in ("brightness", "color_temp", "rgb"):
            self._profile_color_mode = user_input["color_mode"]
            return await self.async_step_profile_settings()
        return self.async_show_form(
            step_id="profile_mode",
            data_schema=vol.Schema({
                vol.Required("color_mode", default=(user_input or current).get("color_mode", "brightness")):
                    selector.SelectSelector({
                        "options": ["brightness", "color_temp", "rgb"], "translation_key": "color_mode"
                    })
            }),
            errors={"base": "invalid_input"} if user_input is not None else {},
        )

    async def async_step_profile_settings(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        profiles = data.setdefault("dimming_profiles", {})
        values = user_input if user_input is not None else profiles.get(self._profile_id, {})
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                if self._profile_is_new == (self._profile_id in profiles):
                    raise ValueError("Profile changed while editing")
                settings = _dimming_settings(user_input, "brighten", self._profile_color_mode)
                if self.hass.states.get(settings["entity_id"]) is None:
                    errors["base"] = "unknown_light"
                else:
                    del settings["direction"]
                    profiles[self._profile_id] = settings
                    return self._save(data)
            except (KeyError, ValueError, TypeError, OverflowError):
                errors["base"] = "invalid_profiles"
        return self.async_show_form(
            step_id="profile_settings",
            data_schema=vol.Schema(_dimming_fields(values, self._profile_color_mode)),
            errors=errors,
        )

    async def async_step_profile_assign(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        profiles = data.get("dimming_profiles", {})
        choices = self._button_choices()
        options = ["remove"] + [f"profile:{profile_id}" for profile_id in profiles]
        errors: dict[str, str] = {}
        if user_input is not None:
            button_id = user_input.get("button")
            selection = user_input.get("profile")
            direction = user_input.get("direction")
            if button_id not in choices or not isinstance(selection, str):
                errors["base"] = "invalid_input"
            elif selection == "remove":
                button = next(item for item in data["buttons"] if item["button_id"] == button_id)
                button["dimming"] = None
                return self._save(data)
            elif selection.startswith("profile:") and selection[8:] in profiles and direction in ("brighten", "dim"):
                button = next(item for item in data["buttons"] if item["button_id"] == button_id)
                button["dimming"] = {"profile_id": selection[8:], "direction": direction}
                try:
                    return self._save(data)
                except ConfigValidationError:
                    errors["base"] = "invalid_dimming"
            else:
                errors["base"] = "invalid_input"
        return self.async_show_form(
            step_id="profile_assign",
            data_schema=vol.Schema({
                vol.Required("button"): selector.SelectSelector({
                    "options": [{"value": key, "label": name} for key, name in choices.items()]
                }),
                vol.Required("profile"): selector.SelectSelector({
                    "options": options, "translation_key": "profile_assignment"
                }),
                vol.Required("direction", default="brighten"): selector.SelectSelector({
                    "options": ["brighten", "dim"], "translation_key": "direction"
                }),
            }),
            errors=errors,
        )

    async def async_step_profile_delete(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        profiles = data.get("dimming_profiles", {})
        if not profiles:
            return await self.async_step_profile_empty()
        errors: dict[str, str] = {}
        if user_input is not None:
            profile_id = user_input.get("profile_id")
            if profile_id not in profiles:
                errors["base"] = "invalid_input"
            elif profile_id in data.get("dimmer_profile_refs", []) or any(
                isinstance(button.get("dimming"), dict)
                and button["dimming"].get("profile_id") == profile_id
                for button in data["buttons"]
            ):
                errors["base"] = "profile_in_use"
            else:
                del profiles[profile_id]
                return self._save(data)
        return self.async_show_form(
            step_id="profile_delete",
            data_schema=vol.Schema({
                vol.Required("profile_id"): selector.SelectSelector({"options": list(profiles)})
            }),
            errors=errors,
        )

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


class UniversalSmartDimmerOptionsFlow(_CircuitEditor, config_entries.OptionsFlowWithReload):
    """Edit a saved circuit."""

    def _data(self) -> dict[str, Any]:
        return deepcopy(dict(self.config_entry.options.get("circuit", self.config_entry.data)))

    def _save(self, data: dict[str, Any]) -> FlowResult:
        self._pending_action_base = None
        validate_circuit_config(data)
        if data.get("active", True):
            issues = _activation_issues(self.hass, data)
            if any(issues.values()):
                self._pending_data = deepcopy(data)
                return self.async_show_form(
                    step_id="save_inactive",
                    data_schema=vol.Schema({vol.Required("save_inactive", default=False): bool}),
                    description_placeholders={
                        key: ", ".join(_markdown_text(item) for item in sorted(values)) or "-"
                        for key, values in issues.items()
                    },
                    errors={"base": "activation_invalid"},
                )
        options = dict(self.config_entry.options)
        options["circuit"] = data
        return self.async_create_entry(title="", data=options)

    async def async_step_save_inactive(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None and user_input.get("save_inactive") is True:
            if self._pending_action_base is not None and self._data() != self._pending_action_base:
                self._pending_action_base = None
                self._action_recheck_notice = True
                return await self.async_step_action_list()
            data = deepcopy(self._pending_data)
            data["active"] = False
            return self._save(data)
        if user_input is not None:
            self._pending_action_base = None
            return await self.async_step_init()
        return self._save(self._pending_data)


class UniversalSmartDimmerConfigFlow(_CircuitEditor, config_entries.ConfigFlow, domain=DOMAIN):
    """Guide the user through a circuit draft before creating an entry."""

    VERSION = CONFIG_VERSION

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> UniversalSmartDimmerOptionsFlow:
        return UniversalSmartDimmerOptionsFlow()

    def _data(self) -> dict[str, Any]:
        return deepcopy(self._draft)

    def _save(self, data: dict[str, Any]) -> FlowResult:
        validate_circuit_config(data)
        self._draft = deepcopy(data)
        if self._setup_stage == "source":
            self._setup_stage = "buttons"
        return self._setup_menu()

    def _setup_menu(self) -> FlowResult:
        menus = {
            "buttons": ("setup_buttons", ["button", "setup_actions"]),
            "actions": ("setup_actions", ["action", "setup_dimming", "setup_buttons"]),
            "dimming": (
                "setup_dimming",
                ["guided_dimming", "profile_create", "profile_edit", "profile_assign",
                 "profile_delete", "setup_review", "setup_actions"],
            ),
        }
        step_id, options = menus[self._setup_stage]
        kwargs: dict[str, Any] = {}
        if step_id == "setup_buttons":
            kwargs["description_placeholders"] = {"summary": _button_source_summary(self._data())}
        return self.async_show_menu(step_id=step_id, menu_options=options, **kwargs)

    def _summary(self) -> str:
        data = self._data()
        lines = [
            f"- {_markdown_text(data['name'])}: {_markdown_text(data['switch_id'])}",
            f"- Event source: {_markdown_text(str(data['execution_parameters'].get('event_source', '-')))}",
            "- Event types: " + _markdown_text(", ".join(data["execution_parameters"].get("event_types", [])) or "-"),
        ]
        for button in data["buttons"]:
            lines.append(f"- {_markdown_text(button['name'])}: {_markdown_text(button.get('source_id') or '-')}")
            for event, actions in button.get("event_actions", {}).items():
                if actions:
                    details = json.dumps(actions, ensure_ascii=False, sort_keys=True)
                    lines.append(f"  - {_markdown_text(event)}: {_markdown_text(details)}")
            if button.get("dimming") is not None:
                details = json.dumps(button["dimming"], ensure_ascii=False, sort_keys=True)
                lines.append(f"  - Dimming: {_markdown_text(details)}")
        if data.get("dimming_profiles"):
            details = json.dumps(data["dimming_profiles"], ensure_ascii=False, sort_keys=True)
            lines.append(f"- Profiles: {_markdown_text(details)}")
        return "\n".join(lines)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                name = user_input["name"]
                switch_id = user_input.get("switch_id", "").strip()
                device_id = user_input.get("device_id", "")
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("A name is required")
                if bool(switch_id) == bool(device_id):
                    raise ValueError("Choose a device or enter a switch ID")
                if device_id and device_registry.async_get(self.hass).async_get(device_id) is None:
                    errors["base"] = "unknown_device"
                else:
                    self._initial_selection = {
                        "name": name, "device_id": device_id, "switch_id": switch_id,
                    }
                    self._button_count_suggestion = (
                        suggest_button_count(self.hass, device_id) if device_id else None
                    )
                    return await self.async_step_button_count()
            except (KeyError, ValueError, TypeError):
                errors["base"] = "invalid_input"
        values = user_input if user_input is not None else getattr(self, "_initial_selection", {})
        schema = vol.Schema(
            {
                vol.Required("name", default=values.get("name", "")): str,
                vol.Optional("device_id", **(
                    {"default": values["device_id"]} if values.get("device_id") else {}
                )): selector.DeviceSelector(),
                vol.Optional("switch_id", default=values.get("switch_id", "")): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_button_count(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("back_to_device") is True:
                return await self.async_step_user()
            count = user_input.get("button_count")
            selection = self._initial_selection
            if type(count) is not int or count not in SUPPORTED_BUTTON_COUNTS:
                errors["base"] = "invalid_button_count"
            elif selection["device_id"] and device_registry.async_get(self.hass).async_get(selection["device_id"]) is None:
                errors["base"] = "unknown_device"
            else:
                circuit = create_circuit_config(
                    name=selection["name"],
                    switch_id=selection["device_id"] or selection["switch_id"],
                    button_count=count,
                )
                self._draft = circuit.to_dict()
                self._setup_device_id = selection["device_id"]
                await self.async_set_unique_id(circuit.circuit_id)
                self._abort_if_unique_id_configured()
                return await self.async_step_setup_source()
        selected = (user_input or {}).get("button_count", self._button_count_suggestion or 2)
        if type(selected) is not int or selected not in SUPPORTED_BUTTON_COUNTS:
            selected = self._button_count_suggestion or 2
        return self.async_show_form(
            step_id="button_count",
            data_schema=vol.Schema({
                vol.Required("button_count", default=selected): vol.In(SUPPORTED_BUTTON_COUNTS),
                vol.Optional("back_to_device", default=False): bool,
            }),
            description_placeholders={"suggestion": str(self._button_count_suggestion or "-")},
            errors=errors,
        )

    async def async_step_setup_source(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._setup_stage = "source"
        return await self.async_step_source(user_input)

    async def async_step_setup_buttons(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._setup_stage = "buttons"
        return self._setup_menu()

    async def async_step_setup_actions(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._setup_stage = "actions"
        return self._setup_menu()

    async def async_step_setup_dimming(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._setup_stage = "dimming"
        return self._setup_menu()

    async def async_step_profile_manager(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return await self.async_step_setup_dimming()

    async def async_step_setup_review(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(
            step_id="setup_review",
            menu_options=[
                "setup_finish", "setup_switch", "setup_source", "setup_buttons", "setup_actions", "setup_dimming"
            ],
            description_placeholders={"summary": self._summary()},
        )

    async def async_step_setup_switch(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                switch_id = user_input.get("switch_id", "").strip()
                device_id = user_input.get("device_id", "")
                if bool(switch_id) == bool(device_id):
                    raise ValueError("Choose a device or enter a switch ID")
                if device_id and device_registry.async_get(self.hass).async_get(device_id) is None:
                    errors["base"] = "unknown_device"
                else:
                    data["name"] = user_input["name"]
                    data["switch_id"] = device_id or switch_id
                    validate_circuit_config(data)
                    self._draft = data
                    self._setup_device_id = device_id
                    return await self.async_step_setup_review()
            except (ValueError, TypeError):
                errors["base"] = "invalid_input"
        values = user_input if user_input is not None else {
            "name": data["name"], "device_id": self._setup_device_id,
            "switch_id": "" if self._setup_device_id else data["switch_id"],
        }
        return self.async_show_form(
            step_id="setup_switch",
            data_schema=vol.Schema({
                vol.Required("name", default=values.get("name", "")): str,
                vol.Optional("device_id", **(
                    {"default": values["device_id"]} if values.get("device_id") else {}
                )): selector.DeviceSelector(),
                vol.Optional("switch_id", default=values.get("switch_id", "")): str,
            }),
            errors=errors,
        )

    async def async_step_setup_finish(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        data = self._data()
        issues: dict[str, set[str]] = {
            "lights": set(), "services": set(), "data": set(), "targets": set(), "sources": set()
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("review_again"):
                return await self.async_step_setup_review()
            if not isinstance(user_input.get("active"), bool):
                errors["base"] = "invalid_input"
            else:
                issues.update(_activation_issues(self.hass, data))
                if self._setup_device_id and device_registry.async_get(self.hass).async_get(self._setup_device_id) is None:
                    issues["sources"].add(self._setup_device_id)
                circuit = validate_circuit_config(data)
                for profile_id, profile in circuit.dimming_profiles.items():
                    if self.hass.states.get(profile.entity_id) is None:
                        issues["lights"].add(f"{profile_id}: {profile.entity_id}")
                if any(issues.values()):
                    errors["base"] = "activation_invalid"
                else:
                    data["active"] = user_input["active"]
                    validate_circuit_config(data)
                    return self.async_create_entry(title=data["name"], data=data)
        return self.async_show_form(
            step_id="setup_finish",
            data_schema=vol.Schema({
                vol.Required("active", default=(user_input or {}).get("active", True)): bool,
                vol.Optional("review_again", default=False): bool,
            }),
            description_placeholders={
                "summary": self._summary(),
                **{key: ", ".join(_markdown_text(value) for value in sorted(values)) or "-"
                   for key, values in issues.items()},
            },
            errors=errors,
        )
