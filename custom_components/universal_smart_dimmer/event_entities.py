"""Discover event entities and validate explicitly configured event mappings."""

from collections.abc import Mapping
import re
from typing import Any

from .const import SUPPORTED_BUTTON_COUNTS
from .domain import EventType

_BUTTON_ENTITY = re.compile(r"^(event\.[a-z0-9_]*?(?:button|taste)_)([1-9][0-9]*)(_[0-9]+)?$")
_BUTTON_MARKER = re.compile(r"(?:[._])(?:button|taste)(?:_|$)")
_SYSTEM_BUTTON_MARKER = re.compile(r"(?:[._])(?:system|diagnostic|config)_(?:button|taste)(?:_|$)")
_PRESS_EVENTS = frozenset({
    "press", "pressed", "click", "single", "single_press", "short_press",
    "initial_press", "multi_press_1",
})
_BUTTON_EVENTS = _PRESS_EVENTS | frozenset({
    "release", "released", "double", "double_press", "triple", "triple_press",
    "multi_press_2", "multi_press_3", "before_hold", "hold", "after_hold",
    "long_press", "long_release",
})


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


def suggest_button_count(hass: Any, device_id: str) -> int | None:
    """Suggest a count only for one complete, consistent numbered button group."""
    from homeassistant.helpers import entity_registry

    registry = entity_registry.async_get(hass)
    groups: dict[tuple[str, str], dict[int, set[str]]] = {}
    for entry in entity_registry.async_entries_for_device(registry, device_id):
        entity_id = entry.entity_id
        if not entity_id.startswith("event."):
            continue
        if (
            getattr(entry, "entity_category", None) in ("config", "diagnostic")
            or _SYSTEM_BUTTON_MARKER.search(entity_id)
        ):
            continue
        if not _BUTTON_MARKER.search(entity_id):
            state = hass.states.get(entity_id)
            events = advertised_events(state) if state is not None else []
            if any(
                event in _BUTTON_EVENTS or re.search(r"(?:button|taste)_[0-9]+", event)
                for event in events
            ):
                return None
            continue
        match = _BUTTON_ENTITY.fullmatch(entity_id)
        if not match or entry.disabled_by:
            return None
        state = hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable"):
            return None
        events = set(advertised_events(state))
        if not events or not events <= _BUTTON_EVENTS or not events & _PRESS_EVENTS:
            return None
        group = groups.setdefault((match[1], match[3] or ""), {})
        number = int(match[2])
        if number in group:
            return None
        group[number] = events
    if len(groups) != 1:
        return None
    group = next(iter(groups.values()))
    count = len(group)
    if (
        count not in SUPPORTED_BUTTON_COUNTS
        or set(group) != set(range(1, count + 1))
        or any(events != group[1] for events in group.values())
    ):
        return None
    return count
