import asyncio
from types import SimpleNamespace

import pytest

from custom_components.universal_smart_dimmer import async_setup_entry, async_unload_entry
from custom_components.universal_smart_dimmer.dimming import DimmingCoordinator, brightness_at
from custom_components.universal_smart_dimmer.domain import (
    ConfigValidationError,
    DimmingConfig,
    EventSequencer,
    EventType,
    NormalizedButtonEvent,
    create_circuit_config,
    validate_circuit_config,
)


def event(button="button_1", kind=EventType.HOLD, sequence=None):
    return NormalizedButtonEvent("switch.test", button, kind, sequence)


def config(**overrides):
    return DimmingConfig.from_dict({
        "entity_id": "light.room",
        "direction": "brighten",
        "duration": 0.5,
        "update_interval": 0.1,
        "max_hold_seconds": 1.0,
        **overrides,
    })


class FakeStates:
    def __init__(self):
        self.values = {}

    def add(self, entity_id, brightness=100, modes=("brightness",), state="on"):
        self.values[entity_id] = SimpleNamespace(
            state=state,
            attributes={"brightness": brightness, "supported_color_modes": modes},
        )

    def get(self, entity_id):
        return self.values.get(entity_id)


class FakeServices:
    def __init__(self):
        self.calls = []
        self.called = asyncio.Event()
        self.block = None

    async def async_call(self, domain, service, data, *, target, blocking, context):
        self.calls.append((domain, service, data["brightness"], target, context))
        self.called.set()
        if self.block:
            await self.block.wait()


class FakeBus:
    def __init__(self):
        self.listeners = {}

    def async_listen(self, event_type, callback):
        self.listeners.setdefault(event_type, []).append(callback)
        return lambda: self.listeners[event_type].remove(callback)

    async def fire(self, name, data):
        for callback in list(self.listeners.get(name, [])):
            await callback(SimpleNamespace(data=data, context=None))


class FakeHass:
    def __init__(self):
        self.data = {}
        self.states = FakeStates()
        self.states.add("light.room")
        self.services = FakeServices()
        self.bus = FakeBus()

    def async_create_task(self, coro):
        return asyncio.create_task(coro)


@pytest.mark.parametrize("direction,initial,elapsed,expected", [
    ("brighten", 51, 0, 51),
    ("brighten", 51, 5, 151),
    ("brighten", 151, 2.5, 201),
    ("brighten", 51, 100, 251),
    ("dim", 201, 5, 101),
    ("dim", 201, 100, 51),
])
def test_time_based_progress_respects_limits(direction, initial, elapsed, expected):
    settings = config(
        direction=direction, duration=10, min_brightness=51, max_brightness=251
    )
    assert brightness_at(settings, initial, elapsed) == expected


@pytest.mark.parametrize("overrides", [
    {"entity_id": "switch.room"},
    {"direction": "left"},
    {"duration": 0},
    {"duration": float("nan")},
    {"duration": 10**400},
    {"max_hold_seconds": float("inf")},
    {"update_interval": 0.01},
    {"min_brightness": 100, "max_brightness": 100},
    {"min_brightness": True},
    {"unexpected": True},
])
def test_invalid_dimming_settings_are_rejected(overrides):
    with pytest.raises(ConfigValidationError):
        config(**overrides)


def test_hold_and_release_stop_new_dimming_commands():
    async def run():
        hass = FakeHass()
        manager = DimmingCoordinator(hass)
        assert manager.start("one", event(), config(), None)
        assert not manager.start("one", event(), config(), None)
        await asyncio.wait_for(hass.services.called.wait(), 1)
        assert hass.services.calls[0][:2] == ("light", "turn_on")
        assert hass.services.calls[0][2] > 100
        manager.release("one", event(kind=EventType.AFTER_HOLD))
        count = len(hass.services.calls)
        await asyncio.sleep(0.25)
        assert len(hass.services.calls) == count
        assert manager.start("one", event(), config(), None)
        manager.stop_entry("one")

    asyncio.run(run())


def test_timeout_prevents_repeated_hold_until_release_even_with_blocked_service():
    async def run():
        hass = FakeHass()
        hass.services.block = asyncio.Event()
        manager = DimmingCoordinator(hass)
        settings = config(max_hold_seconds=0.25)
        assert manager.start("one", event(), settings, None)
        await asyncio.wait_for(hass.services.called.wait(), 1)
        await asyncio.sleep(0.25)
        assert len(hass.services.calls) == 1
        assert not manager.start("one", event(), settings, None)
        manager.release("one", event(kind=EventType.AFTER_HOLD))
        assert manager.start("one", event(), settings, None)
        manager.stop_entry("one")
        hass.services.block.set()
        await asyncio.sleep(0)

    asyncio.run(run())


def test_same_light_first_hold_wins_but_other_lights_are_independent():
    async def run():
        hass = FakeHass()
        hass.states.add("light.other")
        manager = DimmingCoordinator(hass)
        assert manager.start("one", event(sequence=10), config(), None)
        assert not manager.start("two", event("button_2"), config(), None)
        assert manager.start("two", event("button_3"), config(entity_id="light.other"), None)
        manager.release("one", event(kind=EventType.AFTER_HOLD, sequence=9))
        assert not manager.start("two", event("button_2"), config(), None)
        manager.release("one", event(kind=EventType.AFTER_HOLD, sequence=10))
        assert not manager.start("two", event("button_2"), config(), None)
        manager.release("two", event("button_2", EventType.AFTER_HOLD))
        assert manager.start("two", event("button_2"), config(), None)
        manager.stop_entry("two")

    asyncio.run(run())


def test_stopped_new_hold_does_not_send_after_slow_previous_command():
    async def run():
        hass = FakeHass()
        hass.services.block = asyncio.Event()
        manager = DimmingCoordinator(hass)
        assert manager.start("one", event(), config(), None)
        await asyncio.wait_for(hass.services.called.wait(), 1)
        manager.release("one", event(kind=EventType.AFTER_HOLD))
        assert manager.start("two", event("button_2"), config(), None)
        await asyncio.sleep(0.15)
        manager.release("two", event("button_2", EventType.AFTER_HOLD))
        hass.services.block.set()
        await asyncio.sleep(0.25)
        assert len(hass.services.calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize("state,modes,brightness", [
    ("off", ("brightness",), 100),
    ("on", ("onoff",), 100),
    ("on", ("brightness",), None),
])
def test_unavailable_or_non_dimmable_light_does_not_send_commands(state, modes, brightness, caplog):
    async def run():
        hass = FakeHass()
        hass.states.add("light.room", brightness=brightness, modes=modes, state=state)
        manager = DimmingCoordinator(hass)
        assert manager.start("one", event(), config(), None)
        await asyncio.sleep(0.05)
        assert not hass.services.calls
        assert not manager.start("one", event(), config(), None)
        manager.release("one", event(kind=EventType.AFTER_HOLD))

    asyncio.run(run())
    assert "Dimming failed" in caplog.text


def test_before_hold_does_not_hide_hold_with_same_sequence():
    sequencer = EventSequencer()
    assert sequencer.accept(event(kind=EventType.BEFORE_HOLD, sequence=7))
    assert sequencer.accept(event(sequence=7))
    assert not sequencer.accept(event(sequence=7))
    assert sequencer.accept(event(kind=EventType.AFTER_HOLD, sequence=7))


def test_dimming_configuration_rejects_enabled_hold_actions():
    data = create_circuit_config("Room", "switch.test", 1, "id").to_dict()
    data["buttons"][0]["dimming"] = {"entity_id": "light.room", "direction": "dim"}
    data["buttons"][0]["event_actions"] = {"hold": [{"service": "light.turn_on"}]}
    with pytest.raises(ConfigValidationError, match="hold actions"):
        validate_circuit_config(data)


def test_real_event_pipeline_starts_stops_and_unloads_dimming():
    async def run():
        hass = FakeHass()
        data = create_circuit_config("Room", "switch.test", 1, "id").to_dict()
        data["execution_parameters"] = {"event_source": "generic", "event_types": ["test_event"]}
        data["buttons"][0]["source_id"] = "key_1"
        data["buttons"][0]["dimming"] = {
            "entity_id": "light.room", "direction": "dim", "duration": 0.5,
            "update_interval": 0.1, "max_hold_seconds": 1,
        }
        entry = SimpleNamespace(entry_id="entry", data=data, options={})
        await async_setup_entry(hass, entry)
        payload = {"device_id": "switch.test", "button_id": "key_1"}
        await hass.bus.fire("test_event", {**payload, "event": "hold"})
        await asyncio.wait_for(hass.services.called.wait(), 1)
        assert hass.services.calls[0][2] < 100
        await hass.bus.fire("test_event", {**payload, "event": "after_hold"})
        count = len(hass.services.calls)
        await asyncio.sleep(0.25)
        assert len(hass.services.calls) == count
        await async_unload_entry(hass, entry)
        assert not hass.bus.listeners["test_event"]

    asyncio.run(run())


def test_event_entity_vendor_mapping_drives_hold_dimming_and_release():
    async def run():
        hass = FakeHass()
        settings = config(
            direction="dim", duration=10, update_interval=0.1, max_hold_seconds=3,
        )
        hass.data = {}
        data = create_circuit_config("Room", "device123", 1, "id").to_dict()
        data["active"] = True
        data["execution_parameters"] = {
            "event_source": "event_entity",
            "event_types": ["state_changed"],
            "event_entity_mappings": {
                "event.left": {
                    "long_press": EventType.HOLD.value,
                    "long_release": EventType.AFTER_HOLD.value,
                }
            },
        }
        data["buttons"][0]["source_id"] = "event.left"
        data["buttons"][0]["available_events"] = [
            EventType.HOLD.value, EventType.AFTER_HOLD.value,
        ]
        data["buttons"][0]["dimming"] = settings.to_dict()
        entry = SimpleNamespace(entry_id="entry", data=data, options={})
        await async_setup_entry(hass, entry)
        callback = hass.bus.listeners["state_changed"][0]

        def state(timestamp, event_type):
            return SimpleNamespace(
                state=timestamp, attributes={"event_type": event_type}
            )

        await callback(SimpleNamespace(
            data={
                "entity_id": "event.left",
                "old_state": state("2026-01-01T00:00:00+00:00", "multi_press_1"),
                "new_state": state("2026-01-01T00:00:03+00:00", "long_press"),
            },
            context=None,
        ))
        await asyncio.wait_for(hass.services.called.wait(), 1)
        assert hass.services.calls[0][:2] == ("light", "turn_on")
        assert hass.services.calls[0][2] < 100

        await callback(SimpleNamespace(
            data={
                "entity_id": "event.left",
                "old_state": state("2026-01-01T00:00:03+00:00", "long_press"),
                "new_state": state("2026-01-01T00:00:04+00:00", "long_release"),
            },
            context=None,
        ))
        await callback(SimpleNamespace(
            data={
                "entity_id": "event.left",
                "old_state": state("2026-01-01T00:00:04+00:00", "long_release"),
                "new_state": state("2026-01-01T00:00:05+00:00", "multi_press_1"),
            },
            context=None,
        ))
        call_count = len(hass.services.calls)
        await asyncio.sleep(0.25)
        assert len(hass.services.calls) == call_count
        await async_unload_entry(hass, entry)

    asyncio.run(run())


def test_configured_post_hold_filter_prevents_single_action_after_dimming():
    async def run():
        hass = FakeHass()
        data = create_circuit_config("Room", "device123", 1, "id").to_dict()
        data["active"] = True
        data["execution_parameters"] = {
            "event_source": "event_entity",
            "event_types": ["state_changed"],
            "event_entity_mappings": {
                "event.left": {"long_press": "hold", "long_release": "after_hold", "multi_press_1": "single_press"}
            },
            "event_entity_suppress_after_hold": {"event.left": True},
        }
        data["buttons"][0].update(
            source_id="event.left",
            dimming=config(direction="dim").to_dict(),
            event_actions={"single_press": [{"service": "light.turn_on", "data": {"brightness": 23}}]},
        )
        entry = SimpleNamespace(entry_id="entry", data=data, options={})
        await async_setup_entry(hass, entry)
        callback = hass.bus.listeners["state_changed"][0]

        async def send(old_time, new_time, raw):
            await callback(SimpleNamespace(data={
                "entity_id": "event.left",
                "old_state": SimpleNamespace(state=old_time, attributes={}),
                "new_state": SimpleNamespace(state=new_time, attributes={"event_type": raw}),
            }, context=None))

        await send("unknown", "2026-01-01T00:00:01+00:00", "long_press")
        await asyncio.wait_for(hass.services.called.wait(), 1)
        await send("2026-01-01T00:00:01+00:00", "2026-01-01T00:00:02+00:00", "long_release")
        await send("2026-01-01T00:00:02+00:00", "2026-01-01T00:00:03+00:00", "multi_press_1")
        await asyncio.sleep(0)
        assert all(call[2] != 23 for call in hass.services.calls)
        await send("2026-01-01T00:00:03+00:00", "2026-01-01T00:00:04+00:00", "multi_press_1")
        await asyncio.sleep(0)
        assert any(call[2] == 23 for call in hass.services.calls)
        await async_unload_entry(hass, entry)

    asyncio.run(run())


@pytest.mark.parametrize("stored_in_options", [False, True])
def test_existing_matter_bus_source_still_dispatches_legacy_alias(stored_in_options):
    async def run():
        hass = FakeHass()
        data = create_circuit_config("Room", "switch.test", 1, "id").to_dict()
        data["active"] = True
        data["execution_parameters"] = {"event_source": "matter", "event_types": ["legacy_event"]}
        data["buttons"][0].update(
            source_id="key_1",
            event_actions={"single_press": [{"service": "light.turn_on", "data": {"brightness": 23}}]},
        )
        if stored_in_options:
            initial = create_circuit_config("Room", "switch.test", 1, "id").to_dict()
            entry = SimpleNamespace(entry_id="entry", data=initial, options={"circuit": data})
        else:
            entry = SimpleNamespace(entry_id="entry", data=data, options={})
        await async_setup_entry(hass, entry)
        await hass.bus.fire("legacy_event", {
            "device_id": "switch.test", "button_id": "key_1", "event": "initial_press",
        })
        await asyncio.wait_for(hass.services.called.wait(), 1)
        assert hass.services.calls[0][2] == 23
        assert (entry.options.get("circuit") or entry.data) == data
        await async_unload_entry(hass, entry)

    asyncio.run(run())


def test_unload_awaits_hold_cancellation_and_reload_does_not_duplicate_listeners():
    async def run():
        hass = FakeHass()
        data = create_circuit_config("Room", "switch.test", 1, "id").to_dict()
        data["execution_parameters"] = {"event_source": "generic", "event_types": ["test_event"]}
        data["buttons"][0]["source_id"] = "key_1"
        data["buttons"][0]["dimming"] = {
            "entity_id": "light.room", "direction": "brighten", "update_interval": 0.1,
        }
        entry = SimpleNamespace(entry_id="entry", data=data, options={})
        await async_setup_entry(hass, entry)
        await hass.bus.fire("test_event", {
            "device_id": "switch.test", "button_id": "key_1", "event": "hold",
        })
        coordinator = hass.data["universal_smart_dimmer"]["_dimming_coordinator"]
        hold_task = coordinator._holds["light.room"].task
        await async_unload_entry(hass, entry)
        assert hold_task.done()
        assert not coordinator._holds
        assert not hass.bus.listeners["test_event"]
        await async_setup_entry(hass, entry)
        assert len(hass.bus.listeners["test_event"]) == 1
        await async_unload_entry(hass, entry)

    asyncio.run(run())


def test_deactivation_reload_stops_dimming_and_preserves_assignments():
    async def run():
        hass = FakeHass()
        data = create_circuit_config("Room", "switch.test", 1, "id").to_dict()
        data["execution_parameters"] = {"event_source": "generic", "event_types": ["test_event"]}
        data["buttons"][0]["source_id"] = "key_1"
        data["buttons"][0]["dimming"] = {
            "entity_id": "light.room", "direction": "brighten", "update_interval": 0.1,
        }
        entry = SimpleNamespace(entry_id="entry", data=data, options={})
        await async_setup_entry(hass, entry)
        payload = {"device_id": "switch.test", "button_id": "key_1", "event": "hold"}
        await hass.bus.fire("test_event", payload)
        coordinator = hass.data["universal_smart_dimmer"]["_dimming_coordinator"]
        hold_task = coordinator._holds["light.room"].task
        await async_unload_entry(hass, entry)
        entry.options = {"circuit": {**data, "active": False}}
        await async_setup_entry(hass, entry)
        assert hold_task.done()
        await hass.bus.fire("test_event", payload)
        assert not coordinator._holds
        assert entry.options["circuit"]["buttons"] == data["buttons"]
        assert len(hass.bus.listeners["test_event"]) == 1
        await async_unload_entry(hass, entry)

    asyncio.run(run())
