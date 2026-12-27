"""Discover event entities and validate explicitly configured event mappings."""

from collections.abc import Mapping
from typing import Any

from .domain import EventType


def advertised_events(state: Any) -> list[str]:
    """Return the raw event names advertised by a live event entity."""
    event_types = state.attributes.get("event_types")
    if not isinstance(event_types, (list, tuple)):
        return []
    return list(dict.fromkeys(item for item in event_types if isinstance(item, str) and item))


def configured_mapping(parameters: Mapping[str, object], entity_id: str) -> dict[str, str] | None:
    """Validate a stored per-entity map; None means legacy exact-name behavior."""
    mappings = parameters.get("event_entity_mappings", {})
    if not isinstance(mappings, Mapping):
        raise ValueError("Event entity mappings must be an object")
    if entity_id not in mappings:
        return None
    raw_mapping = mappings[entity_id]
    if not isinstance(raw_mapping, Mapping):
        raise ValueError("Event entity mapping must be an object")
    result = {}
    for raw, normalized in raw_mapping.items():
        if not isinstance(raw, str) or not raw or not isinstance(normalized, str):
            raise ValueError("Invalid event entity mapping")
        try:
            result[raw] = EventType(normalized).value
        except ValueError as err:
            raise ValueError("Invalid normalized event") from err
    return result


def suppress_single_after_hold(parameters: Mapping[str, object], entity_id: str) -> bool:
    """Read an explicitly enabled per-entity post-hold filter."""
    settings = parameters.get("event_entity_suppress_after_hold", {})
    if not isinstance(settings, Mapping) or any(
        not isinstance(key, str) or not isinstance(value, bool)
        for key, value in settings.items()
    ):
        raise ValueError("Post-hold filters must map entity IDs to booleans")
    return settings.get(entity_id, False)


def discover_event_entities(hass: Any, device_id: str) -> dict[str, list[str]]:
    """List usable event entities registered to the selected device."""
    from homeassistant.helpers import entity_registry

    registry = entity_registry.async_get(hass)
    choices = {}
    for entry in entity_registry.async_entries_for_device(registry, device_id):
        if not entry.entity_id.startswith("event.") or entry.disabled_by:
            continue
        state = hass.states.get(entry.entity_id)
        if state is None:
            continue
        events = advertised_events(state)
        if events:
            choices[entry.entity_id] = events
    return choices
