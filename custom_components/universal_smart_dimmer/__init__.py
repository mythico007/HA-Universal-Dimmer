"""The Universal Smart Dimmer integration."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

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

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import Context, HomeAssistant


async def async_setup(hass: "HomeAssistant", config: dict[str, Any]) -> bool:
    """Set up the integration."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Set up one circuit configuration."""
    circuit = validate_circuit_config(dict(entry.options.get("circuit", entry.data)))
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
    event_adapter = HomeAssistantButtonEventAdapter(
        source_normalizer,
        source_name,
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
    return True


async def async_unload_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Unload one circuit without affecting other circuits."""
    domain_data = hass.data[DOMAIN]
    runtime = domain_data.pop(entry.entry_id)
    for unsubscribe in runtime["subscriptions"]:
        unsubscribe()
    domain_data["_dimming_coordinator"].stop_entry(entry.entry_id)
    tasks = tuple(runtime["tasks"])
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    return True
