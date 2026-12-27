"""The Universal Smart Dimmer integration."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import config_validation as cv

from .actions import HomeAssistantActionDispatcher
from .const import DOMAIN
from .dimming import DimmingCoordinator
from .domain import (
    DimmerController,
    EventSequencer,
    EventSourceNormalizer,
    EventType,
    NormalizedButtonEvent,
    validate_circuit_config,
)
from .event_adapter import HomeAssistantButtonEventAdapter
from .event_entities import configured_mapping, suppress_single_after_hold

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import Context, HomeAssistant

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: "HomeAssistant", config: dict[str, Any]) -> bool:
    """Set up the integration."""
    hass.data.setdefault(DOMAIN, {})
    from .matrix import async_setup_matrix

    await async_setup_matrix(hass)
    return True


async def async_setup_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Set up one circuit configuration."""
    data = deepcopy(dict(entry.data))
    options = deepcopy(dict(entry.options))
    migrate_data = "schema_version" not in data
    raw_options = options.get("circuit")
    migrate_options = isinstance(raw_options, dict) and "schema_version" not in raw_options
    if migrate_data:
        if "circuit_id" not in data and "id" not in data and isinstance(raw_options, dict):
            option_id = raw_options.get("circuit_id", raw_options.get("id"))
            if option_id is not None:
                data["circuit_id"] = option_id
        data = validate_circuit_config(data).to_dict()
    if migrate_options:
        if "circuit_id" not in raw_options and "id" not in raw_options:
            raw_options["circuit_id"] = validate_circuit_config(data).circuit_id
        options["circuit"] = validate_circuit_config(raw_options).to_dict()
    if migrate_data or migrate_options:
        circuit = validate_circuit_config(dict(options.get("circuit", data)))
        if raw_options is not None and validate_circuit_config(data).circuit_id != circuit.circuit_id:
            raise ValueError("Legacy data and options have different circuit IDs")
        hass.config_entries.async_update_entry(entry, data=data, options=options)
    else:
        circuit = validate_circuit_config(dict(options.get("circuit", data)))
    domain_data = hass.data.setdefault(DOMAIN, {})
    if "_dimming_coordinator" not in domain_data:
        domain_data["_dimming_coordinator"] = DimmingCoordinator(hass)
    dimming = domain_data["_dimming_coordinator"]
    dimming_assignments = {
        button.button_id: circuit.resolve_dimming(button) for button in circuit.buttons
    }
    controllers = {
        button.button_id: DimmerController(circuit.circuit_id)
        for button in circuit.buttons
    }

    source_normalizer = EventSourceNormalizer()
    # Keep aliases for existing Matter bus configurations; new setups cannot select them.
    source_normalizer.register_source(
        "matter",
        {
            "initial_press": EventType.SINGLE_PRESS,
            "double_press": EventType.DOUBLE_PRESS,
            "triple_press": EventType.TRIPLE_PRESS,
            "before_hold": EventType.BEFORE_HOLD,
            "long_press": EventType.HOLD,
            "hold": EventType.HOLD,
            "release": EventType.AFTER_HOLD,
            "long_release": EventType.AFTER_HOLD,
        },
    )
    source_normalizer.register_source(
        "generic",
        {event_type.value: event_type for event_type in EventType},
    )

    source_name = str(
        circuit.execution_parameters.get("event_source", "generic")
    )
    mappings = {
        button.source_id: configured_mapping(circuit.execution_parameters, button.source_id)
        for button in circuit.buttons if button.source_id
    } if source_name == "event_entity" else {}
    filtered_entities = {
        button.source_id for button in circuit.buttons
        if button.source_id and suppress_single_after_hold(circuit.execution_parameters, button.source_id)
    } if source_name == "event_entity" else set()
    event_adapter = HomeAssistantButtonEventAdapter(
        source_normalizer, source_name, mappings, filtered_entities
    )
    sequencer = EventSequencer()
    dispatcher = HomeAssistantActionDispatcher(hass, circuit)
    tasks: set[asyncio.Task[None]] = set()

    def handle_event(event: NormalizedButtonEvent, context: Context) -> None:
        if not circuit.active:
            return
        if not sequencer.accept(event):
            return
        controller = controllers.get(event.button_id)
        if controller is not None:
            if event.event_type in (EventType.BEFORE_HOLD, EventType.HOLD):
                controller.start(event)
                assignment = dimming_assignments[event.button_id]
                if event.event_type == EventType.HOLD and assignment is not None:
                    dimming.start(entry.entry_id, event, assignment, context)
            elif event.event_type == EventType.AFTER_HOLD:
                dimming.release(entry.entry_id, event)
                controller.stop(event)
            task = hass.async_create_task(dispatcher.dispatch_event(event, context))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    subscriptions: list[object] = []
    event_types = tuple(
        str(event_type)
        for event_type in circuit.execution_parameters.get("event_types", ())
        if isinstance(event_type, str)
    )
    button_source_ids = {
        str(button.source_id): button.button_id
        for button in circuit.buttons
        if button.source_id
    }
    if event_types and button_source_ids:
        unsubscribe = event_adapter.async_subscribe(
            hass,
            event_types,
            handle_event,
            circuit.switch_id,
            button_source_ids,
        )
        subscriptions.append(unsubscribe)

    domain_data[entry.entry_id] = {
        "circuit": circuit,
        "controllers": controllers,
        "event_adapter": event_adapter,
        "subscriptions": subscriptions,
        "tasks": tasks,
    }
    if "_matrix" in domain_data:
        from .matrix import async_show_matrix

        try:
            await async_show_matrix(hass)
        except Exception:
            domain_data.pop(entry.entry_id)
            for unsubscribe in subscriptions:
                unsubscribe()
            raise
    return True


async def async_unload_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Unload one circuit without affecting other circuits."""
    domain_data = hass.data[DOMAIN]
    runtime = domain_data.pop(entry.entry_id)
    for unsubscribe in runtime["subscriptions"]:
        unsubscribe()
    await domain_data["_dimming_coordinator"].async_stop_entry(entry.entry_id)
    tasks = tuple(runtime["tasks"])
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    return True


async def async_remove_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> None:
    """Remove the shared panel after the final entry is deleted."""
    domain_data = hass.data.get(DOMAIN, {})
    if "_matrix" in domain_data and not any(
        other.entry_id != entry.entry_id
        for other in hass.config_entries.async_entries(DOMAIN)
    ):
        from .matrix import hide_matrix

        hide_matrix(hass)
