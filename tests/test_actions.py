import asyncio
from types import SimpleNamespace

import pytest

from custom_components.universal_smart_dimmer import (
    async_setup_entry,
    async_unload_entry,
)
from custom_components.universal_smart_dimmer.actions import HomeAssistantActionDispatcher
from custom_components.universal_smart_dimmer.const import DOMAIN
from custom_components.universal_smart_dimmer.domain import (
    ConfigValidationError,
    EventType,
    NormalizedButtonEvent,
    create_circuit_config,
    validate_circuit_config,
)


class FakeServices:
    def __init__(self):
        self.calls = []
        self.fail = set()
        self.block = None

    async def async_call(self, domain, service, data, *, target, blocking, context):
        self.calls.append((domain, service, data, target, blocking, context))
        if service in self.fail:
            raise RuntimeError("service failed")
        if self.block is not None and service == "turn_on":
            await self.block.wait()


class FakeBus:
    def __init__(self):
        self.listeners = {}

    def async_listen(self, event_type, callback):
        self.listeners.setdefault(event_type, []).append(callback)

        def unsubscribe():
            self.listeners[event_type].remove(callback)

        return unsubscribe

    async def fire(self, event_type, data, context):
        for callback in list(self.listeners.get(event_type, [])):
            await callback(SimpleNamespace(data=data, context=context))


class FakeHass:
    def __init__(self):
        self.data = {}
        self.services = FakeServices()
        self.bus = FakeBus()

    def async_create_task(self, coro):
        return asyncio.create_task(coro)


def make_data():
    data = create_circuit_config("Living room", "switch.test", 2, "circuit").to_dict()
    data["execution_parameters"] = {"event_source": "generic", "event_types": ["test_event"]}
    data["buttons"][0]["source_id"] = "source_1"
    data["buttons"][1]["source_id"] = "source_2"
    data["buttons"][0]["event_actions"] = {
        "single_press": [
            {"service": "light.turn_on", "target": {"entity_id": "light.one"}, "data": {"brightness": 100}},
            {"service": "scene.turn_on", "target": {"entity_id": "scene.evening"}},
        ],
        "after_hold": [{"service": "light.turn_off"}],
    }
    data["buttons"][1]["event_actions"] = {
        "single_press": [{"service": "switch.toggle"}]
    }
    return data


def event(button="button_1", event_type=EventType.SINGLE_PRESS, switch="switch.test"):
    return NormalizedButtonEvent(switch, button, event_type)


def test_dispatch_executes_actions_in_order_and_passes_context():
    async def run():
        hass = FakeHass()
        dispatcher = HomeAssistantActionDispatcher(hass, validate_circuit_config(make_data()))
        context = object()
        await dispatcher.dispatch_event(event(), context)
        assert hass.services.calls == [
            ("light", "turn_on", {"brightness": 100}, {"entity_id": "light.one"}, True, context),
            ("scene", "turn_on", {}, {"entity_id": "scene.evening"}, True, context),
        ]
        await dispatcher.dispatch_event(event("button_2"), context)
        assert hass.services.calls[-1][:2] == ("switch", "toggle")
        await dispatcher.dispatch_event(event("button_2", EventType.HOLD), context)
        await dispatcher.dispatch_event(event("unknown"), context)
        await dispatcher.dispatch_event(event(switch="other"), context)
        assert len(hass.services.calls) == 3

    asyncio.run(run())


@pytest.mark.parametrize("continue_on_error,expected", [(False, 1), (True, 2)])
def test_action_failures_are_logged_and_configurably_stop_or_continue(
    continue_on_error, expected, caplog
):
    async def run():
        data = make_data()
        data["buttons"][0]["event_actions"]["single_press"][0]["continue_on_error"] = continue_on_error
        hass = FakeHass()
        hass.services.fail.add("turn_on")
        dispatcher = HomeAssistantActionDispatcher(hass, validate_circuit_config(data))
        await dispatcher.dispatch_event(event())
        assert len(hass.services.calls) == expected

    asyncio.run(run())
    assert "Action light.turn_on failed" in caplog.text


def test_disabled_action_and_inactive_circuit_do_not_call_services():
    async def run():
        data = make_data()
        data["buttons"][0]["event_actions"]["single_press"][0]["enabled"] = False
        hass = FakeHass()
        await HomeAssistantActionDispatcher(hass, validate_circuit_config(data)).dispatch_event(event())
        assert [call[:2] for call in hass.services.calls] == [("scene", "turn_on")]
        data["active"] = False
        await HomeAssistantActionDispatcher(hass, validate_circuit_config(data)).dispatch_event(event())
        assert len(hass.services.calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize("service", ["light", ".turn_on", "light.", "a.b.c", "light.TURN_ON"])
def test_invalid_action_services_are_rejected(service):
    data = make_data()
    data["buttons"][0]["event_actions"]["single_press"][0]["service"] = service
    with pytest.raises(ConfigValidationError, match="domain.service"):
        validate_circuit_config(data)


def test_event_subscription_dispatch_and_unload_isolate_entries():
    async def run():
        hass = FakeHass()
        first = SimpleNamespace(entry_id="first", data=make_data(), options={})
        second_data = make_data()
        second_data["switch_id"] = "switch.other"
        second = SimpleNamespace(entry_id="second", data=second_data, options={})
        await async_setup_entry(hass, first)
        await async_setup_entry(hass, second)
        context = object()
        await hass.bus.fire("test_event", {
            "device_id": "switch.test", "button_id": "source_1", "event": "single_press"
        }, context)
        await asyncio.sleep(0)
        assert [call[:2] for call in hass.services.calls] == [
            ("light", "turn_on"), ("scene", "turn_on")
        ]
        assert all(call[-1] is context for call in hass.services.calls)

        await async_unload_entry(hass, first)
        assert "first" not in hass.data[DOMAIN]
        assert "second" in hass.data[DOMAIN]
        await hass.bus.fire("test_event", {
            "device_id": "switch.test", "button_id": "source_1", "event": "single_press"
        }, context)
        await asyncio.sleep(0)
        assert len(hass.services.calls) == 2
        await hass.bus.fire("test_event", {
            "device_id": "switch.other", "button_id": "source_2", "event": "single_press"
        }, context)
        await asyncio.sleep(0)
        assert hass.services.calls[-1][:2] == ("switch", "toggle")
        await async_unload_entry(hass, second)

    asyncio.run(run())


def test_four_buttons_route_all_six_events_independently():
    async def run():
        hass = FakeHass()
        data = create_circuit_config("Room", "switch.test", 4, "four").to_dict()
        data["execution_parameters"] = {"event_source": "generic", "event_types": ["test_event"]}
        for number, button in enumerate(data["buttons"], 1):
            button["source_id"] = f"key_{number}"
            button["event_actions"] = {
                event_type.value: [{"service": "test.run", "data": {"marker": f"{number}:{event_type.value}"}}]
                for event_type in EventType
            }
        entry = SimpleNamespace(entry_id="four", data=data, options={})
        await async_setup_entry(hass, entry)
        expected = []
        for number in range(1, 5):
            for event_type in EventType:
                marker = f"{number}:{event_type.value}"
                await hass.bus.fire("test_event", {
                    "device_id": "switch.test", "button_id": f"key_{number}", "event": event_type.value,
                }, None)
                await asyncio.sleep(0)
                expected.append(marker)
        assert [call[2]["marker"] for call in hass.services.calls] == expected
        await async_unload_entry(hass, entry)

    asyncio.run(run())


def test_legacy_config_migrates_once_before_setup_and_reload():
    async def run():
        hass = FakeHass()
        updates = []

        def update_entry(entry, *, data, options):
            updates.append((data, options))
            entry.data = data
            entry.options = options

        hass.config_entries = SimpleNamespace(async_update_entry=update_entry)
        legacy = {
            "name": "Room", "switch_id": "switch.test",
            "buttons": {"A": {"source_id": "source_1"}, "B": {}},
            "event_mappings": {"A": {"single_press": [{"service": "light.turn_on"}]}},
        }
        entry = SimpleNamespace(entry_id="legacy", data=legacy, options={"circuit": dict(legacy), "other": 1})
        await async_setup_entry(hass, entry)
        first_id = entry.data["circuit_id"]
        assert entry.options["circuit"]["circuit_id"] == first_id
        assert entry.options["other"] == 1
        assert entry.data["buttons"][0]["source_id"] == "source_1"
        assert entry.data["buttons"][0]["event_actions"]["single_press"][0]["service"] == "light.turn_on"
        assert len(updates) == 1
        await async_unload_entry(hass, entry)
        await async_setup_entry(hass, entry)
        assert entry.data["circuit_id"] == first_id
        assert len(updates) == 1
        await async_unload_entry(hass, entry)

    asyncio.run(run())


def test_invalid_legacy_migration_does_not_update_entry():
    async def run():
        hass = FakeHass()
        updates = []
        hass.config_entries = SimpleNamespace(async_update_entry=lambda *args, **kwargs: updates.append(kwargs))
        legacy = {
            "name": "Room", "switch_id": "switch.test",
            "buttons": {"A": {"unknown": "must survive"}, "B": {}},
        }
        entry = SimpleNamespace(entry_id="legacy", data=legacy, options={})
        with pytest.raises(ConfigValidationError):
            await async_setup_entry(hass, entry)
        assert updates == []
        assert entry.data is legacy

    asyncio.run(run())


@pytest.mark.parametrize("legacy_in_options", [False, True])
def test_mixed_version_migration_preserves_existing_circuit_identity(legacy_in_options):
    async def run():
        hass = FakeHass()
        updates = []

        def update_entry(entry, *, data, options):
            updates.append((data, options))
            entry.data = data
            entry.options = options

        hass.config_entries = SimpleNamespace(async_update_entry=update_entry)
        legacy = {"name": "Room", "switch_id": "switch.test", "buttons": ["A", "B"]}
        current = create_circuit_config("Room", "switch.test", 2, "stable-id").to_dict()
        entry = SimpleNamespace(
            entry_id="legacy",
            data=current if legacy_in_options else legacy,
            options={"circuit": legacy if legacy_in_options else current},
        )
        await async_setup_entry(hass, entry)
        assert entry.data["circuit_id"] == "stable-id"
        assert entry.options["circuit"]["circuit_id"] == "stable-id"
        assert len(updates) == 1
        await async_unload_entry(hass, entry)

    asyncio.run(run())


def test_migration_rejects_mismatched_circuit_ids_without_update():
    async def run():
        hass = FakeHass()
        updates = []
        hass.config_entries = SimpleNamespace(async_update_entry=lambda *args, **kwargs: updates.append(kwargs))
        data = create_circuit_config("Room", "switch.test", 2, "one").to_dict()
        options = {"circuit": {"id": "two", "name": "Room", "switch_id": "switch.test"}}
        entry = SimpleNamespace(entry_id="legacy", data=data, options=options)
        with pytest.raises(ValueError, match="different circuit IDs"):
            await async_setup_entry(hass, entry)
        assert not updates
        assert entry.options == options

    asyncio.run(run())


def test_release_action_is_not_blocked_and_unload_cancels_pending_actions():
    async def run():
        hass = FakeHass()
        hass.services.block = asyncio.Event()
        entry = SimpleNamespace(entry_id="first", data=make_data(), options={})
        await async_setup_entry(hass, entry)
        for event_name in ("single_press", "after_hold"):
            await hass.bus.fire("test_event", {
                "device_id": "switch.test", "button_id": "source_1", "event": event_name
            }, object())
            await asyncio.sleep(0)
        assert [call[:2] for call in hass.services.calls] == [
            ("light", "turn_on"), ("light", "turn_off")
        ]
        tasks = tuple(hass.data[DOMAIN]["first"]["tasks"])
        await async_unload_entry(hass, entry)
        assert all(task.done() for task in tasks)
        assert len(hass.services.calls) == 2

    asyncio.run(run())
