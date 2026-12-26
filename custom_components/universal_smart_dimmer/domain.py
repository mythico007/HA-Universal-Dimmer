"""Vendor-independent domain model for Universal Smart Dimmer."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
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
        if not isinstance(target, Mapping) or not isinstance(data, Mapping):
            raise ConfigValidationError("Action target and data must be objects")
        if not isinstance(enabled, bool):
            raise ConfigValidationError("Action enabled must be boolean")
        if not isinstance(continue_on_error, bool):
            raise ConfigValidationError("Action continue_on_error must be boolean")
        return cls(
            service=service,
            target=dict(target),
            data=dict(data),
            enabled=enabled,
            continue_on_error=continue_on_error,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "service": self.service,
            "target": dict(self.target),
            "data": dict(self.data),
            "enabled": self.enabled,
            "continue_on_error": self.continue_on_error,
        }


@dataclass(frozen=True)
class ButtonConfig:
    """Configuration for one physical or logical button."""

    button_id: str
    name: str
    event_actions: Mapping[EventType, tuple[ActionConfig, ...]]
    source_id: str | None = None
    available_events: tuple[EventType, ...] = ()

    def __post_init__(self) -> None:
        if not self.button_id.strip():
            raise ConfigValidationError("button_id must not be empty")
        if not self.name.strip():
            raise ConfigValidationError("Button name must not be empty")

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

        return cls(
            button_id=button_id,
            name=name,
            event_actions=event_actions,
            source_id=source_id,
            available_events=available_events,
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

    return CircuitConfig(
        schema_version=CONFIG_VERSION,
        circuit_id=circuit_id,
        name=name,
        switch_id=switch_id,
        buttons=buttons,
        dimmer_profile_refs=tuple(raw_profiles),
        execution_parameters=dict(execution_parameters),
        active=active,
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
        "execution_parameters",
        "active",
    }
    unknown_keys = set(value) - known_keys
    if unknown_keys:
        raise ConfigValidationError(
            "Legacy configuration contains unsupported fields: "
            + ", ".join(sorted(unknown_keys))
        )

    circuit_id = value.get("circuit_id", value.get("id"))
    name = value.get("name", value.get("title"))
    switch_id = value.get("switch_id")
    if not isinstance(circuit_id, str) or not circuit_id.strip():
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
    else:
        raw_button_ids = ("A", "B")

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

        nested_mappings = {
            legacy_id: event_mappings.get(legacy_id)
            for legacy_id in normalized_legacy_ids
            if isinstance(event_mappings.get(legacy_id), Mapping)
        }
        if nested_mappings:
            legacy_events = nested_mappings.get(legacy_id, {})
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

        for event_key, raw_list in mappings_to_process:
            if not isinstance(raw_list, list):
                raise ConfigValidationError(
                    f"Legacy actions for '{legacy_id}/{event_key}' must be a list"
                )
            actions = tuple(
                ActionConfig.from_dict(action)
                for action in raw_list
                if isinstance(action, Mapping)
            )
            if len(actions) != len(raw_list):
                raise ConfigValidationError("Every legacy action must be an object")
            event_actions[EventType.from_value(event_key)] = actions

        button_name = raw_for_button.get("name")
        if not isinstance(button_name, str) or not button_name.strip():
            button_name = legacy_id

        buttons.append(
            ButtonConfig(
                button_id=f"button_{index}",
                name=button_name,
                event_actions=event_actions,
            )
        )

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

    return CircuitConfig(
        schema_version=CONFIG_VERSION,
        circuit_id=circuit_id,
        name=name,
        switch_id=switch_id,
        buttons=tuple(buttons),
        dimmer_profile_refs=tuple(raw_profiles),
        execution_parameters=dict(execution_parameters),
        active=active,
    )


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
        if event.event_type in (EventType.BEFORE_HOLD, EventType.HOLD):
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
