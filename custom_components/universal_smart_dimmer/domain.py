"""Vendor-independent domain model for Universal Smart Dimmer."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
import math
import re
from typing import Iterable, Mapping, Protocol, Sequence
import uuid

SUPPORTED_BUTTON_COUNTS = (1, 2, 4)
CONFIG_VERSION = 1


class ConfigValidationError(ValueError):
    """Raised when circuit configuration is invalid."""


class EventType(str, Enum):
    """Normalized button event types."""

    SINGLE_PRESS = "single_press"
    DOUBLE_PRESS = "double_press"
    TRIPLE_PRESS = "triple_press"
    BEFORE_HOLD = "before_hold"
    HOLD = "hold"
    AFTER_HOLD = "after_hold"

    @classmethod
    def from_value(cls, value: str) -> "EventType":
        try:
            return cls(value)
        except ValueError as err:
            raise ConfigValidationError(
                f"Unknown button event '{value}'"
            ) from err


@dataclass(frozen=True)
class NormalizedButtonEvent:
    """One vendor-independent button event."""

    switch_id: str
    button_id: str
    event_type: EventType
    sequence: int | None = None

    def __post_init__(self) -> None:
        if not self.switch_id.strip():
            raise ConfigValidationError("switch_id must not be empty")
        if not self.button_id.strip():
            raise ConfigValidationError("button_id must not be empty")


class ConcurrentPressPolicy(str, Enum):
    """Policy for simultaneous button holds."""

    BOTH_STOP = "both_stop"
    FIRST_WINS = "first_wins"
    LAST_WINS = "last_wins"


@dataclass(frozen=True)
class PhysicalButton:
    """A physical button discovered or mapped to a logical button."""

    source_id: str
    name: str
    available_events: tuple[EventType, ...] = ()
    assigned_button_id: str | None = None

    def __post_init__(self) -> None:
        if not self.source_id.strip():
            raise ConfigValidationError("Physical button source_id must not be empty")
        if not self.name.strip():
            raise ConfigValidationError("Physical button name must not be empty")


class EventSourceNormalizer:
    """Normalizes explicit vendor event names through a source registry."""

    def __init__(self) -> None:
        self._aliases: dict[str, dict[str, EventType]] = {}

    def register_source(
        self,
        source: str,
        aliases: Mapping[str, str | EventType],
    ) -> None:
        if not source.strip():
            raise ConfigValidationError("Event source must not be empty")
        normalized: dict[str, EventType] = {}
        for vendor_name, event_name in aliases.items():
            event_type = (
                event_name
                if isinstance(event_name, EventType)
                else EventType.from_value(str(event_name))
            )
            normalized[str(vendor_name).lower()] = event_type
        self._aliases[source.lower()] = normalized

    def normalize(
        self,
        source: str,
        vendor_event_name: str,
    ) -> EventType | None:
        aliases = self._aliases.get(source.lower(), {})
        return aliases.get(vendor_event_name.lower())


@dataclass(frozen=True)
class ActionConfig:
    """One Home Assistant action in a configured action list."""

    service: str
    target: Mapping[str, object] = field(default_factory=dict)
    data: Mapping[str, object] = field(default_factory=dict)
    enabled: bool = True
    continue_on_error: bool = False
    alias: str | None = None
    metadata: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", self.service):
            raise ConfigValidationError(
                "Action service must use the format domain.service"
            )

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> "ActionConfig":
        service = value.get("service")
        if not isinstance(service, str) or not service.strip():
            raise ConfigValidationError("Action service is required")
        target = value.get("target", {})
        data = value.get("data", {})
        enabled = value.get("enabled", True)
        continue_on_error = value.get("continue_on_error", False)
        alias = value.get("alias")
        metadata = value.get("metadata")
        if not isinstance(target, Mapping) or not isinstance(data, Mapping):
            raise ConfigValidationError("Action target and data must be objects")
        if not isinstance(enabled, bool):
            raise ConfigValidationError("Action enabled must be boolean")
        if not isinstance(continue_on_error, bool):
            raise ConfigValidationError("Action continue_on_error must be boolean")
        if ("alias" in value and alias is None) or (
            alias is not None and not isinstance(alias, str)
        ):
            raise ConfigValidationError("Action alias must be a string")
        if ("metadata" in value and metadata is None) or (
            metadata is not None and not isinstance(metadata, Mapping)
        ):
            raise ConfigValidationError("Action metadata must be an object")
        return cls(
            service=service,
            target=dict(target),
            data=dict(data),
            enabled=enabled,
            continue_on_error=continue_on_error,
            alias=alias,
            metadata=dict(metadata) if metadata is not None else None,
        )

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "service": self.service,
            "target": dict(self.target),
            "data": dict(self.data),
            "enabled": self.enabled,
            "continue_on_error": self.continue_on_error,
        }
        if self.alias is not None:
            result["alias"] = self.alias
        if self.metadata is not None:
            result["metadata"] = dict(self.metadata)
        return result


@dataclass(frozen=True)
class DimmingConfig:
    """A bounded hold-to-dim assignment for one light."""

    entity_id: str
    direction: str
    duration: float = 10.0
    min_brightness: int = 1
    max_brightness: int = 255
    update_interval: float = 0.2
    max_hold_seconds: float = 30.0
    color_mode: str = "brightness"
    start_kelvin: int | None = None
    end_kelvin: int | None = None
    start_rgb: tuple[int, int, int] | None = None
    end_rgb: tuple[int, int, int] | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> DimmingConfig:
        allowed = {
            "entity_id", "direction", "duration", "min_brightness",
            "max_brightness", "update_interval", "max_hold_seconds",
            "color_mode", "start_kelvin", "end_kelvin", "start_rgb", "end_rgb",
        }
        if set(value) - allowed:
            raise ConfigValidationError("Unknown dimming settings")
        entity_id = value.get("entity_id")
        direction = value.get("direction")
        if not isinstance(entity_id, str) or not re.fullmatch(r"light\.[a-z0-9_]+", entity_id):
            raise ConfigValidationError("Dimming requires a valid light entity ID")
        if direction not in ("brighten", "dim"):
            raise ConfigValidationError("Dimming direction must be brighten or dim")
        numbers = {}
        for key, default, minimum, maximum in (
            ("duration", 10.0, 0.1, 3600.0),
            ("update_interval", 0.2, 0.1, 60.0),
            ("max_hold_seconds", 30.0, 0.1, 3600.0),
        ):
            number = value.get(key, default)
            if (
                isinstance(number, bool)
                or not isinstance(number, (int, float))
                or not minimum <= number <= maximum
                or not math.isfinite(number)
            ):
                raise ConfigValidationError(f"Invalid dimming {key}")
            numbers[key] = float(number)
        lower = value.get("min_brightness", 1)
        upper = value.get("max_brightness", 255)
        if (
            type(lower) is not int
            or type(upper) is not int
            or not 1 <= lower < upper <= 255
        ):
            raise ConfigValidationError("Invalid dimming brightness limits")
        color_mode = value.get("color_mode", "brightness")
        color_keys = {"start_kelvin", "end_kelvin", "start_rgb", "end_rgb"}
        start_kelvin = end_kelvin = None
        start_rgb = end_rgb = None
        if color_mode == "brightness":
            if color_keys & set(value):
                raise ConfigValidationError("Brightness mode cannot specify color endpoints")
        elif color_mode == "color_temp":
            if {"start_rgb", "end_rgb"} & set(value):
                raise ConfigValidationError("Color temperature mode cannot specify RGB endpoints")
            start_kelvin, end_kelvin = value.get("start_kelvin"), value.get("end_kelvin")
            if any(type(kelvin) is not int or not 1 <= kelvin <= 100000 for kelvin in (start_kelvin, end_kelvin)):
                raise ConfigValidationError("Color temperature endpoints must be positive Kelvin values")
        elif color_mode == "rgb":
            if {"start_kelvin", "end_kelvin"} & set(value):
                raise ConfigValidationError("RGB mode cannot specify color temperature endpoints")
            rgb_values = []
            for key in ("start_rgb", "end_rgb"):
                color = value.get(key)
                if (
                    not isinstance(color, (list, tuple))
                    or len(color) != 3
                    or any(type(channel) is not int or not 0 <= channel <= 255 for channel in color)
                ):
                    raise ConfigValidationError(f"Invalid {key} color")
                rgb_values.append(tuple(color))
            start_rgb, end_rgb = rgb_values
        else:
            raise ConfigValidationError("Unsupported color mode")
        return cls(
            entity_id=entity_id,
            direction=direction,
            duration=numbers["duration"],
            min_brightness=lower,
            max_brightness=upper,
            update_interval=numbers["update_interval"],
            max_hold_seconds=numbers["max_hold_seconds"],
            color_mode=color_mode,
            start_kelvin=start_kelvin,
            end_kelvin=end_kelvin,
            start_rgb=start_rgb,
            end_rgb=end_rgb,
        )

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "entity_id": self.entity_id,
            "direction": self.direction,
            "duration": self.duration,
            "min_brightness": self.min_brightness,
            "max_brightness": self.max_brightness,
            "update_interval": self.update_interval,
            "max_hold_seconds": self.max_hold_seconds,
            "color_mode": self.color_mode,
        }
        if self.color_mode == "color_temp":
            result.update(start_kelvin=self.start_kelvin, end_kelvin=self.end_kelvin)
        elif self.color_mode == "rgb":
            result.update(start_rgb=list(self.start_rgb), end_rgb=list(self.end_rgb))
        return result


@dataclass(frozen=True)
class DimmingReference:
    """A button's direction and reference to a reusable profile."""

    profile_id: str
    direction: str

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> DimmingReference:
        profile_id = value.get("profile_id")
        direction = value.get("direction")
        if set(value) != {"profile_id", "direction"}:
            raise ConfigValidationError("A profile reference requires only profile_id and direction")
        if not isinstance(profile_id, str) or not re.fullmatch(r"[a-z0-9_]+", profile_id):
            raise ConfigValidationError("Invalid dimming profile ID")
        if direction not in ("brighten", "dim"):
            raise ConfigValidationError("Dimming direction must be brighten or dim")
        return cls(profile_id=profile_id, direction=direction)

    def to_dict(self) -> dict[str, object]:
        return {"profile_id": self.profile_id, "direction": self.direction}


@dataclass(frozen=True)
class ButtonConfig:
    """Configuration for one physical or logical button."""

    button_id: str
    name: str
    event_actions: Mapping[EventType, tuple[ActionConfig, ...]]
    source_id: str | None = None
    available_events: tuple[EventType, ...] = ()
    dimming: DimmingConfig | DimmingReference | None = None

    def __post_init__(self) -> None:
        if not self.button_id.strip():
            raise ConfigValidationError("button_id must not be empty")
        if not self.name.strip():
            raise ConfigValidationError("Button name must not be empty")
        if self.dimming is not None and any(
            action.enabled for action in self.event_actions.get(EventType.HOLD, ())
        ):
            raise ConfigValidationError("Dimming cannot be combined with hold actions")

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> "ButtonConfig":
        button_id = value.get("button_id")
        name = value.get("name")
        if not isinstance(button_id, str) or not button_id.strip():
            raise ConfigValidationError("button_id is required")
        if not isinstance(name, str) or not name.strip():
            raise ConfigValidationError("Button name is required")
        source_id = value.get("source_id")
        if source_id is not None and (
            not isinstance(source_id, str) or not source_id.strip()
        ):
            raise ConfigValidationError("source_id must be a non-empty string")
        raw_available_events = value.get("available_events", [])
        if not isinstance(raw_available_events, list):
            raise ConfigValidationError("available_events must be a list")
        available_events = tuple(
            EventType.from_value(str(raw_event))
            for raw_event in raw_available_events
        )

        raw_actions = value.get("event_actions", {})
        if not isinstance(raw_actions, Mapping):
            raise ConfigValidationError("event_actions must be an object")

        event_actions: dict[EventType, tuple[ActionConfig, ...]] = {}
        for raw_event, raw_list in raw_actions.items():
            event_type = EventType.from_value(str(raw_event))
            if not isinstance(raw_list, list):
                raise ConfigValidationError(
                    f"Actions for '{event_type.value}' must be a list"
                )
            actions = tuple(
                ActionConfig.from_dict(action)
                for action in raw_list
                if isinstance(action, Mapping)
            )
            if len(actions) != len(raw_list):
                raise ConfigValidationError("Every action must be an object")
            event_actions[event_type] = actions

        raw_dimming = value.get("dimming")
        if raw_dimming is not None and not isinstance(raw_dimming, Mapping):
            raise ConfigValidationError("Dimming settings must be an object")

        return cls(
            button_id=button_id,
            name=name,
            event_actions=event_actions,
            source_id=source_id,
            available_events=available_events,
            dimming=(
                DimmingReference.from_dict(raw_dimming)
                if raw_dimming is not None and "profile_id" in raw_dimming
                else DimmingConfig.from_dict(raw_dimming) if raw_dimming is not None else None
            ),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "button_id": self.button_id,
            "name": self.name,
            "event_actions": {
                event_type.value: [action.to_dict() for action in actions]
                for event_type, actions in self.event_actions.items()
            },
            "source_id": self.source_id,
            "available_events": [
                event_type.value for event_type in self.available_events
            ],
            "dimming": self.dimming.to_dict() if self.dimming is not None else None,
        }


@dataclass(frozen=True)
class CircuitConfig:
    """Versioned configuration for one switch circuit."""

    schema_version: int
    circuit_id: str
    name: str
    switch_id: str
    buttons: tuple[ButtonConfig, ...]
    dimmer_profile_refs: tuple[str, ...] = ()
    execution_parameters: Mapping[str, object] = field(default_factory=dict)
    active: bool = True
    dimming_profiles: Mapping[str, DimmingConfig] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.schema_version != CONFIG_VERSION:
            raise ConfigValidationError(
                f"Unsupported configuration version {self.schema_version}"
            )
        if not self.circuit_id.strip():
            raise ConfigValidationError("circuit_id must not be empty")
        if not self.name.strip():
            raise ConfigValidationError("Circuit name must not be empty")
        if not self.switch_id.strip():
            raise ConfigValidationError("switch_id must not be empty")
        if len(self.buttons) not in SUPPORTED_BUTTON_COUNTS:
            raise ConfigValidationError(
                f"Button count must be one of {SUPPORTED_BUTTON_COUNTS}"
            )

        button_ids = [button.button_id for button in self.buttons]
        if len(button_ids) != len(set(button_ids)):
            raise ConfigValidationError("Button IDs must be unique")
        source_ids = [button.source_id for button in self.buttons if button.source_id is not None]
        if len(source_ids) != len(set(source_ids)):
            raise ConfigValidationError("Button source IDs must be unique")
        for button in self.buttons:
            if isinstance(button.dimming, DimmingReference) and button.dimming.profile_id not in self.dimming_profiles:
                raise ConfigValidationError(f"Unknown dimming profile: {button.dimming.profile_id}")

    def resolve_dimming(self, button: ButtonConfig) -> DimmingConfig | None:
        if isinstance(button.dimming, DimmingReference):
            return replace(
                self.dimming_profiles[button.dimming.profile_id],
                direction=button.dimming.direction,
            )
        return button.dimming

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "circuit_id": self.circuit_id,
            "name": self.name,
            "switch_id": self.switch_id,
            "buttons": [button.to_dict() for button in self.buttons],
            "dimmer_profile_refs": list(self.dimmer_profile_refs),
            "execution_parameters": dict(self.execution_parameters),
            "active": self.active,
            "dimming_profiles": {
                profile_id: {key: value for key, value in profile.to_dict().items() if key != "direction"}
                for profile_id, profile in self.dimming_profiles.items()
            },
        }


def create_circuit_config(
    name: str,
    switch_id: str,
    button_count: int,
    circuit_id: str | None = None,
) -> CircuitConfig:
    """Create a valid empty circuit configuration."""
    if button_count not in SUPPORTED_BUTTON_COUNTS:
        raise ConfigValidationError(
            f"Button count must be one of {SUPPORTED_BUTTON_COUNTS}"
        )
    if not name.strip():
        raise ConfigValidationError("Circuit name must not be empty")
    if not switch_id.strip():
        raise ConfigValidationError("switch_id must not be empty")

    return CircuitConfig(
        schema_version=CONFIG_VERSION,
        circuit_id=circuit_id or str(uuid.uuid4()),
        name=name,
        switch_id=switch_id,
        buttons=tuple(
            ButtonConfig(
                button_id=f"button_{index}",
                name=f"Button {index}",
                event_actions={},
            )
            for index in range(1, button_count + 1)
        ),
    )


def validate_circuit_config(value: Mapping[str, object]) -> CircuitConfig:
    """Validate and deserialize a versioned circuit configuration."""
    if not isinstance(value, Mapping):
        raise ConfigValidationError("Configuration must be an object")

    if "schema_version" not in value:
        return migrate_legacy_config(value)

    schema_version = value.get("schema_version")
    if schema_version != CONFIG_VERSION:
        raise ConfigValidationError(
            f"Unsupported configuration version {schema_version}"
        )

    circuit_id = value.get("circuit_id", value.get("id"))
    name = value.get("name")
    switch_id = value.get("switch_id")
    raw_buttons = value.get("buttons")

    if not isinstance(circuit_id, str) or not circuit_id.strip():
        raise ConfigValidationError("circuit_id is required")
    if not isinstance(name, str) or not name.strip():
        raise ConfigValidationError("Circuit name is required")
    if not isinstance(switch_id, str) or not switch_id.strip():
        raise ConfigValidationError("switch_id is required")
    if not isinstance(raw_buttons, list):
        raise ConfigValidationError("buttons must be a list")

    buttons = tuple(
        ButtonConfig.from_dict(button)
        for button in raw_buttons
        if isinstance(button, Mapping)
    )
    if len(buttons) != len(raw_buttons):
        raise ConfigValidationError("Every button must be an object")

    raw_profile_refs = value.get("dimmer_profile_refs", [])
    if not isinstance(raw_profile_refs, list) or not all(
        isinstance(profile, str) for profile in raw_profile_refs
    ):
        raise ConfigValidationError("dimmer_profile_refs must be a string list")

    raw_profiles = value.get("dimming_profiles", {})
    if not isinstance(raw_profiles, Mapping):
        raise ConfigValidationError("dimming_profiles must be an object")
    profiles: dict[str, DimmingConfig] = {}
    for profile_id, raw_profile in raw_profiles.items():
        if not isinstance(profile_id, str) or not re.fullmatch(r"[a-z0-9_]+", profile_id):
            raise ConfigValidationError("Invalid dimming profile ID")
        if not isinstance(raw_profile, Mapping) or "direction" in raw_profile or "profile_id" in raw_profile:
            raise ConfigValidationError("Invalid dimming profile")
        profiles[profile_id] = DimmingConfig.from_dict({**raw_profile, "direction": "brighten"})

    execution_parameters = value.get("execution_parameters", {})
    if not isinstance(execution_parameters, Mapping):
        raise ConfigValidationError("execution_parameters must be an object")

    active = value.get("active", True)
    if not isinstance(active, bool):
        raise ConfigValidationError("active must be boolean")

    return CircuitConfig(
        schema_version=CONFIG_VERSION,
        circuit_id=circuit_id,
        name=name,
        switch_id=switch_id,
        buttons=buttons,
        dimmer_profile_refs=tuple(raw_profile_refs),
        execution_parameters=dict(execution_parameters),
        active=active,
        dimming_profiles=profiles,
    )


def migrate_legacy_config(value: Mapping[str, object]) -> CircuitConfig:
    """Migrate legacy A/B configuration without silently dropping mappings."""
    known_keys = {
        "id",
        "circuit_id",
        "name",
        "title",
        "switch_id",
        "buttons",
        "event_mappings",
        "dimmer_profile_refs",
        "dimming_profiles",
        "execution_parameters",
        "active",
    }
    unknown_keys = set(value) - known_keys
    if unknown_keys:
        raise ConfigValidationError(
            "Legacy configuration contains unsupported fields: "
            + ", ".join(sorted(unknown_keys))
        )

    if "circuit_id" in value and "id" in value and value["circuit_id"] != value["id"]:
        raise ConfigValidationError("Conflicting legacy circuit IDs")
    if "name" in value and "title" in value and value["name"] != value["title"]:
        raise ConfigValidationError("Conflicting legacy circuit names")

    circuit_id = value.get("circuit_id", value.get("id"))
    name = value.get("name", value.get("title"))
    switch_id = value.get("switch_id")
    if not isinstance(circuit_id, str) or not circuit_id.strip():
        if "circuit_id" in value or "id" in value:
            raise ConfigValidationError("Legacy circuit ID must not be empty")
        circuit_id = str(uuid.uuid4())
    if not isinstance(name, str) or not name.strip():
        raise ConfigValidationError("Legacy circuit name is required")
    if not isinstance(switch_id, str) or not switch_id.strip():
        raise ConfigValidationError("Legacy switch_id is required")

    legacy_buttons = value.get("buttons")
    if isinstance(legacy_buttons, Mapping):
        raw_button_ids: Sequence[object] = tuple(legacy_buttons.keys())
    elif isinstance(legacy_buttons, list):
        raw_button_ids = tuple(legacy_buttons)
    elif legacy_buttons is None:
        raw_button_ids = ("A", "B")
    else:
        raise ConfigValidationError("Legacy buttons must be a list or object")

    normalized_legacy_ids: list[str] = []
    for raw_id in raw_button_ids:
        legacy_id = str(raw_id)
        if legacy_id not in ("A", "B"):
            raise ConfigValidationError(
                f"Legacy button '{legacy_id}' cannot be migrated safely"
            )
        normalized_legacy_ids.append(legacy_id)
    if normalized_legacy_ids not in (["A"], ["A", "B"]):
        raise ConfigValidationError(
            "Only legacy one-button or A/B two-button configurations are supported"
        )

    event_mappings = value.get("event_mappings", {})
    if not isinstance(event_mappings, Mapping):
        raise ConfigValidationError("Legacy event_mappings must be an object")
    nested = any(isinstance(item, Mapping) for item in event_mappings.values())
    if nested and (
        set(event_mappings) - set(normalized_legacy_ids)
        or any(not isinstance(item, Mapping) for item in event_mappings.values())
    ):
        raise ConfigValidationError("Legacy event mappings mix incompatible or unknown buttons")
    if not nested:
        for key in event_mappings:
            if not isinstance(key, str):
                raise ConfigValidationError("Legacy event names must be strings")
            if "__" in key and key.split("__", 1)[0] not in normalized_legacy_ids:
                raise ConfigValidationError(f"Unknown legacy button in event mapping: {key}")

    buttons: list[ButtonConfig] = []
    for index, legacy_id in enumerate(normalized_legacy_ids, start=1):
        event_actions: dict[EventType, tuple[ActionConfig, ...]] = {}
        legacy_button = (
            legacy_buttons.get(legacy_id)
            if isinstance(legacy_buttons, Mapping)
            else None
        )

        raw_for_button: Mapping[str, object] = {}
        if isinstance(legacy_button, Mapping):
            raw_for_button = legacy_button
        elif isinstance(legacy_button, str):
            raw_for_button = {"name": legacy_button}
        elif legacy_button is not None:
            raise ConfigValidationError(f"Invalid legacy button '{legacy_id}'")
        allowed_button_fields = {"name", "source_id", "available_events", "dimming", "event_actions"}
        if set(raw_for_button) - allowed_button_fields:
            raise ConfigValidationError(f"Legacy button '{legacy_id}' contains unsupported fields")

        if nested:
            legacy_events = event_mappings.get(legacy_id, {})
            if not isinstance(legacy_events, Mapping):
                raise ConfigValidationError(
                    f"Legacy event mappings for '{legacy_id}' must be an object"
                )
            mappings_to_process = tuple(legacy_events.items())
        else:
            mappings_to_process = tuple()
            for raw_event, raw_list in event_mappings.items():
                event_key = str(raw_event)
                if "__" in event_key:
                    button_key, event_key = event_key.split("__", 1)
                    if button_key != legacy_id:
                        continue
                mappings_to_process += ((event_key, raw_list),)

        nested_actions = raw_for_button.get("event_actions")
        if nested_actions is not None:
            if not isinstance(nested_actions, Mapping) or mappings_to_process:
                raise ConfigValidationError(f"Conflicting legacy actions for '{legacy_id}'")
            mappings_to_process = tuple(nested_actions.items())

        for event_key, raw_list in mappings_to_process:
            if not isinstance(raw_list, list):
                raise ConfigValidationError(
                    f"Legacy actions for '{legacy_id}/{event_key}' must be a list"
                )
            supported_action_fields = {"service", "target", "data", "enabled", "continue_on_error", "alias", "metadata"}
            if any(
                not isinstance(action, Mapping) or set(action) - supported_action_fields
                for action in raw_list
            ):
                raise ConfigValidationError("Legacy actions contain unsupported fields")
            actions = tuple(
                ActionConfig.from_dict(action)
                for action in raw_list
                if isinstance(action, Mapping)
            )
            if len(actions) != len(raw_list):
                raise ConfigValidationError("Every legacy action must be an object")
            event_type = EventType.from_value(event_key)
            if event_type in event_actions:
                raise ConfigValidationError(f"Duplicate legacy event mapping for '{legacy_id}/{event_key}'")
            event_actions[event_type] = actions

        button_name = raw_for_button.get("name")
        if not isinstance(button_name, str) or not button_name.strip():
            if "name" in raw_for_button:
                raise ConfigValidationError(f"Legacy button '{legacy_id}' has an invalid name")
            button_name = legacy_id

        buttons.append(ButtonConfig.from_dict({
            "button_id": f"button_{index}",
            "name": button_name,
            "source_id": raw_for_button.get("source_id"),
            "available_events": raw_for_button.get("available_events", []),
            "dimming": raw_for_button.get("dimming"),
            "event_actions": {
                event_type.value: [action.to_dict() for action in actions]
                for event_type, actions in event_actions.items()
            },
        }))

    raw_profiles = value.get("dimmer_profile_refs", [])
    if not isinstance(raw_profiles, list) or not all(
        isinstance(profile, str) for profile in raw_profiles
    ):
        raise ConfigValidationError("dimmer_profile_refs must be a string list")
    execution_parameters = value.get("execution_parameters", {})
    if not isinstance(execution_parameters, Mapping):
        raise ConfigValidationError("execution_parameters must be an object")
    active = value.get("active", True)
    if not isinstance(active, bool):
        raise ConfigValidationError("active must be boolean")

    return validate_circuit_config({
        "schema_version": CONFIG_VERSION,
        "circuit_id": circuit_id,
        "name": name,
        "switch_id": switch_id,
        "buttons": [button.to_dict() for button in buttons],
        "dimmer_profile_refs": raw_profiles,
        "dimming_profiles": value.get("dimming_profiles", {}),
        "execution_parameters": dict(execution_parameters),
        "active": active,
    })


class DimmerState(str, Enum):
    IDLE = "idle"
    PREPARING = "preparing"
    BRIGHTENING = "brightening"
    DIMMING = "dimming"
    STOPPING = "stopping"
    ERROR = "error"


class TransitionEngine:
    """Small state-transition guard for a single controller."""

    _allowed = {
        DimmerState.IDLE: {DimmerState.PREPARING, DimmerState.STOPPING},
        DimmerState.PREPARING: {DimmerState.BRIGHTENING, DimmerState.DIMMING, DimmerState.STOPPING, DimmerState.ERROR},
        DimmerState.BRIGHTENING: {DimmerState.STOPPING, DimmerState.ERROR},
        DimmerState.DIMMING: {DimmerState.STOPPING, DimmerState.ERROR},
        DimmerState.STOPPING: {DimmerState.IDLE, DimmerState.ERROR},
        DimmerState.ERROR: {DimmerState.IDLE},
    }

    def can_transition(self, source: DimmerState, target: DimmerState) -> bool:
        return target in self._allowed[source]


class LightAdapter(Protocol):
    async def set_brightness(self, brightness: int) -> None: ...

    async def stop(self) -> None: ...


class ButtonEventAdapter:
    """Normalizes vendor-independent event payload names."""

    _aliases = {
        "single_press": EventType.SINGLE_PRESS,
        "double_press": EventType.DOUBLE_PRESS,
        "triple_press": EventType.TRIPLE_PRESS,
        "before_hold": EventType.BEFORE_HOLD,
        "hold": EventType.HOLD,
        "after_hold": EventType.AFTER_HOLD,
    }

    def normalize(
        self,
        switch_id: str,
        button_id: str,
        event_name: str,
        sequence: int | None = None,
    ) -> NormalizedButtonEvent | None:
        event_type = self._aliases.get(event_name)
        if event_type is None:
            return None
        return NormalizedButtonEvent(
            switch_id=switch_id,
            button_id=button_id,
            event_type=event_type,
            sequence=sequence,
        )


class ActionDispatcher(Protocol):
    async def dispatch(self, actions: Iterable[ActionConfig]) -> None: ...


class EventSequencer:
    """Filters repeated holds and stale release events per button."""

    def __init__(self) -> None:
        self._latest: dict[tuple[str, str], int] = {}

    def accept(self, event: NormalizedButtonEvent) -> bool:
        if event.sequence is None:
            return True

        key = (event.switch_id, event.button_id)
        latest = self._latest.get(key)
        if event.event_type == EventType.HOLD:
            if latest is not None and event.sequence <= latest:
                return False
            self._latest[key] = event.sequence
            return True
        if event.event_type == EventType.AFTER_HOLD:
            if latest is not None and event.sequence < latest:
                return False
            self._latest[key] = event.sequence
        return True


class PhysicalButtonDiscovery:
    """Maps available event sources to logical buttons without vendor logic."""

    def discover(
        self,
        physical_buttons: Iterable[PhysicalButton],
        button_count: int,
    ) -> tuple[PhysicalButton, ...]:
        discovered = tuple(physical_buttons)
        if len(discovered) > button_count:
            raise ConfigValidationError(
                "Discovered physical buttons exceed the configured button count"
            )

        assigned: list[PhysicalButton] = []
        for index, physical in enumerate(discovered, start=1):
            assigned_button_id = physical.assigned_button_id or f"button_{index}"
            assigned.append(
                PhysicalButton(
                    source_id=physical.source_id,
                    name=physical.name,
                    available_events=physical.available_events,
                    assigned_button_id=assigned_button_id,
                )
            )

        assigned_ids = [physical.assigned_button_id for physical in assigned]
        if len(assigned_ids) != len(set(assigned_ids)):
            raise ConfigValidationError(
                "Physical button assignments must be unique"
            )
        return tuple(assigned)


@dataclass
class DimmerController:
    """Coordinates state for one circuit without owning vendor hardware."""

    circuit_id: str
    state: DimmerState = DimmerState.IDLE
    active_button_id: str | None = None
    transition_engine: TransitionEngine = field(default_factory=TransitionEngine)
    concurrent_policy: ConcurrentPressPolicy = ConcurrentPressPolicy.FIRST_WINS
    latest_sequence: dict[tuple[str, str, str], int] = field(
        default_factory=dict
    )

    def start(self, event: NormalizedButtonEvent) -> bool:
        if event.event_type not in (EventType.BEFORE_HOLD, EventType.HOLD):
            return False
        sequence_key = (event.switch_id, event.button_id)
        latest_sequence = self.latest_sequence.get(
            (*sequence_key, "hold")
        )
        if event.sequence is not None:
            if latest_sequence is not None and event.sequence <= latest_sequence:
                return False

        replacing_active_hold = False
        if (
            self.active_button_id is not None
            and self.active_button_id != event.button_id
        ):
            if self.concurrent_policy == ConcurrentPressPolicy.FIRST_WINS:
                return False
            if self.concurrent_policy == ConcurrentPressPolicy.BOTH_STOP:
                self.state = DimmerState.STOPPING
                self.active_button_id = None
                if self.transition_engine.can_transition(
                    DimmerState.STOPPING, DimmerState.IDLE
                ):
                    self.state = DimmerState.IDLE
                return False
            replacing_active_hold = True
        elif (
            self.active_button_id is not None
            and self.active_button_id == event.button_id
        ):
            return False
        if (
            not replacing_active_hold
            and not self.transition_engine.can_transition(
                self.state, DimmerState.PREPARING
            )
        ):
            return False
        self.state = DimmerState.PREPARING
        self.active_button_id = event.button_id
        if event.sequence is not None:
            self.latest_sequence[(*sequence_key, "hold")] = event.sequence
        return True

    def stop(self, event: NormalizedButtonEvent) -> bool:
        if event.event_type != EventType.AFTER_HOLD:
            return False
        if self.active_button_id != event.button_id:
            return False
        sequence_key = (event.switch_id, event.button_id)
        latest_sequence = self.latest_sequence.get(
            (*sequence_key, "hold")
        )
        if event.sequence is not None:
            if latest_sequence is not None and event.sequence < latest_sequence:
                return False
            self.latest_sequence[(*sequence_key, "hold")] = event.sequence
        if not self.transition_engine.can_transition(
            self.state, DimmerState.STOPPING
        ):
            return False
        self.state = DimmerState.STOPPING
        self.active_button_id = None
        if self.transition_engine.can_transition(
            DimmerState.STOPPING, DimmerState.IDLE
        ):
            self.state = DimmerState.IDLE
        return True
