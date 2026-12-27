"""Live validation shared by setup, options, and matrix saves."""

from copy import deepcopy
import re
from typing import Any

from .actions import contains_template, stored_actions
from .domain import EventType, validate_circuit_config


def activation_issues(hass: Any, data: dict[str, Any]) -> dict[str, set[str]]:
    """Check configuration and current references without executing actions."""
    import voluptuous as vol
    from homeassistant.core import SupportsResponse
    from homeassistant.helpers import target as target_helper

    circuit = validate_circuit_config(data)
    issues: dict[str, set[str]] = {
        "lights": set(), "services": set(), "data": set(), "targets": set(), "sources": set()
    }
    raw_buttons = {button["button_id"]: button for button in data["buttons"]}
    source = circuit.execution_parameters.get("event_source")
    event_types = circuit.execution_parameters.get("event_types")
    for button in circuit.buttons:
        dimming = circuit.resolve_dimming(button)
        if dimming is not None:
            light_state = hass.states.get(dimming.entity_id)
            if light_state is None:
                issues["lights"].add(dimming.entity_id)
            elif dimming.color_mode == "color_temp":
                attributes = getattr(light_state, "attributes", {})
                minimum = attributes.get("min_color_temp_kelvin")
                maximum = attributes.get("max_color_temp_kelvin")
                if (
                    type(minimum) is int and type(maximum) is int and minimum <= maximum
                    and any(
                        endpoint is None or not minimum <= endpoint <= maximum
                        for endpoint in (dimming.start_kelvin, dimming.end_kelvin)
                    )
                ):
                    issues["lights"].add(
                        f"{button.button_id}/hold: {dimming.entity_id} ({minimum}-{maximum} K)"
                    )
            if "turn_on" not in hass.services.async_services_for_domain("light"):
                issues["services"].add(f"{button.button_id}/hold: light.turn_on")
        assigned = dimming is not None or any(
            action.enabled for actions in button.event_actions.values() for action in actions
        )
        if assigned and not button.source_id:
            issues["sources"].add(button.button_id)
        if assigned and (
            source not in ("generic", "matter", "event_entity")
            or not isinstance(event_types, list)
            or not event_types
            or any(not isinstance(item, str) or not re.fullmatch(r"[a-zA-Z0-9_]+", item) for item in event_types)
            or len(set(event_types)) != len(event_types)
            or (source == "event_entity" and event_types != ["state_changed"])
        ):
            issues["sources"].add(f"{button.button_id}/event_source")
        if button.available_events:
            if dimming is not None:
                for event in (EventType.HOLD, EventType.AFTER_HOLD):
                    if event not in button.available_events:
                        issues["sources"].add(f"{button.button_id}/{event.value}")
            for event, actions in button.event_actions.items():
                if event not in button.available_events and any(action.enabled for action in actions):
                    issues["sources"].add(f"{button.button_id}/{event.value}")
        if source == "event_entity" and assigned and button.source_id:
            from .event_entities import configured_mapping, discover_event_entities, suppress_single_after_hold

            choices = discover_event_entities(hass, circuit.switch_id)
            advertised = choices.get(button.source_id, [])
            try:
                mapping = configured_mapping(circuit.execution_parameters, button.source_id)
                suppress_single_after_hold(circuit.execution_parameters, button.source_id)
            except ValueError:
                mapping = {}
                issues["sources"].add(button.source_id)
            if mapping is None:
                supported = {event for event in advertised if event in {item.value for item in EventType}}
            else:
                supported = set(mapping.values())
                if not set(mapping).issubset(advertised):
                    issues["sources"].add(button.source_id)
            needed = {event.value for event, actions in button.event_actions.items()
                      if any(action.enabled for action in actions)}
            if dimming is not None:
                needed.update((EventType.HOLD.value, EventType.AFTER_HOLD.value))
            if not needed.issubset(supported):
                issues["sources"].add(button.source_id)
        for event, actions in button.event_actions.items():
            raw_actions = raw_buttons[button.button_id].get("event_actions", {}).get(event.value, [])
            for index, action in enumerate(actions):
                if not action.enabled:
                    continue
                location = f"{button.button_id}/{event.value}: {action.service}"
                try:
                    stored_actions([raw_actions[index]])
                except (ValueError, TypeError):
                    issues["data"].add(location)
                    continue
                domain, name = action.service.split(".", 1)
                handler = hass.services.async_services_for_domain(domain).get(name)
                if handler is None:
                    issues["services"].add(location)
                    continue
                if handler.supports_response == SupportsResponse.ONLY:
                    issues["data"].add(location)
                    continue
                service_data = deepcopy(dict(action.data))
                service_data.update(deepcopy(dict(action.target)))
                if contains_template(service_data) or any(
                    not isinstance(value, str)
                    and not (isinstance(value, list) and all(isinstance(item, str) for item in value))
                    for key, value in service_data.items()
                    if key in ("entity_id", "device_id", "area_id", "floor_id", "label_id")
                ):
                    issues["data"].add(location)
                    continue
                try:
                    if handler.schema:
                        service_data = handler.schema(service_data)
                    target_selection = getattr(target_helper, "TargetSelection", None)
                    if target_selection is None:
                        target_selection = target_helper.TargetSelectorData
                    selected = target_helper.async_extract_referenced_entity_ids(
                        hass, target_selection(service_data), expand_group=False
                    )
                except (vol.Invalid, TypeError, ValueError):
                    issues["data"].add(location)
                    continue
                missing = {
                    entity_id for entity_id in selected.referenced
                    if entity_id not in ("all", "none") and hass.states.get(entity_id) is None
                }
                for kind in ("devices", "areas", "floors", "labels"):
                    missing.update(getattr(selected, f"missing_{kind}"))
                issues["targets"].update(f"{location}: {item}" for item in missing)
    return issues
