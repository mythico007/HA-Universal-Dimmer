"""Options-flow tests with small Home Assistant API doubles."""

import asyncio
from copy import deepcopy
import importlib
import json
import sys
import types
from types import SimpleNamespace

import pytest

from custom_components.universal_smart_dimmer import async_setup_entry, async_unload_entry
from custom_components.universal_smart_dimmer.domain import create_circuit_config, validate_circuit_config


@pytest.fixture
def options_flow(monkeypatch):
    class Flow:
        def __init_subclass__(cls, **kwargs):
            super().__init_subclass__()

        def async_show_menu(self, **kwargs):
            return {"type": "menu", **kwargs}

        def async_show_form(self, **kwargs):
            return {"type": "form", **kwargs}

        def async_create_entry(self, **kwargs):
            return {"type": "create_entry", **kwargs}

        async def async_set_unique_id(self, unique_id):
            self.unique_id = unique_id

        def _abort_if_unique_id_configured(self):
            pass

    class Marker(str):
        def __new__(cls, name, **kwargs):
            result = super().__new__(cls, name)
            result.default = kwargs.get("default")
            return result

    vol = types.ModuleType("voluptuous")
    vol.Schema = lambda schema: schema
    vol.Required = Marker
    vol.Optional = Marker
    vol.In = lambda values: values

    homeassistant = types.ModuleType("homeassistant")
    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigFlow = Flow
    config_entries.OptionsFlowWithReload = Flow
    config_entries.ConfigEntry = object
    homeassistant.config_entries = config_entries
    data_entry_flow = types.ModuleType("homeassistant.data_entry_flow")
    data_entry_flow.FlowResult = dict
    helpers = types.ModuleType("homeassistant.helpers")
    selector = types.ModuleType("homeassistant.helpers.selector")
    selector.TextSelector = lambda config: SimpleNamespace(kind="text", config=config)
    selector.SelectSelector = lambda config: SimpleNamespace(kind="select", config=config)
    selector.ActionSelector = lambda: SimpleNamespace(kind="action")
    selector.DeviceSelector = lambda: SimpleNamespace(kind="device")
    helpers.selector = selector
    for name, module in {
        "voluptuous": vol,
        "homeassistant": homeassistant,
        "homeassistant.config_entries": config_entries,
        "homeassistant.data_entry_flow": data_entry_flow,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.selector": selector,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    module_name = "custom_components.universal_smart_dimmer.config_flow"
    monkeypatch.delitem(sys.modules, module_name, raising=False)
    module = importlib.import_module(module_name)
    flow = module.UniversalSmartDimmerOptionsFlow()
    flow.config_entry = SimpleNamespace(
        entry_id="test",
        data=create_circuit_config("Room", "switch.test", 2, "circuit").to_dict(),
        options={},
    )
    yield flow
    sys.modules.pop(module_name, None)


def save(flow, result):
    assert result["type"] == "create_entry"
    flow.config_entry.options = result["data"]


def default_for(schema, field):
    return next(key.default for key in schema if key == field)


@pytest.mark.parametrize("device_id,switch_id,expected", [
    ("device123", "", "device123"),
    ("", "switch.custom", "switch.custom"),
    ("", "", None),
    ("device123", "switch.custom", None),
])
def test_setup_accepts_one_device_or_manual_identifier(options_flow, device_id, switch_id, expected):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        form = await flow.async_step_user()
        assert form["data_schema"]["device_id"].kind == "device"
        result = await flow.async_step_user({
            "name": "Room", "device_id": device_id, "switch_id": switch_id, "button_count": 2
        })
        if expected is None:
            assert result["errors"]["base"] == "invalid_input"
            assert default_for(result["data_schema"], "name") == "Room"
            assert default_for(result["data_schema"], "switch_id") == switch_id
        else:
            assert result["data"]["switch_id"] == expected

    asyncio.run(run())


def test_source_and_button_assignment_validate_and_preserve_existing_options(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.options = {"other": "retained"}
        form = await flow.async_step_source()
        assert form["data_schema"]["event_types"].config == {"multiple": True}
        assert form["data_schema"]["event_source"].kind == "select"
        invalid = await flow.async_step_source({"event_source": "generic", "event_types": ["a", "a"]})
        assert invalid["errors"]["base"] == "invalid_event_types"
        assert flow.config_entry.options == {"other": "retained"}

        save(flow, await flow.async_step_source({
            "event_source": "generic", "event_types": ["test_event", " other_event "]
        }))
        await flow.async_step_button({"button": "button_1"})
        save(flow, await flow.async_step_button_source({"source_id": "key_1"}))
        await flow.async_step_button({"button": "button_2"})
        duplicate = await flow.async_step_button_source({"source_id": "key_1"})
        assert duplicate["errors"]["base"] == "duplicate_source"
        save(flow, await flow.async_step_button_source({"source_id": "key_2"}))
        data = flow.config_entry.options["circuit"]
        assert flow.config_entry.options["other"] == "retained"
        assert data["execution_parameters"]["event_types"] == ["test_event", "other_event"]
        assert [button["source_id"] for button in data["buttons"]] == ["key_1", "key_2"]

        await flow.async_step_button({"button": "button_1"})
        save(flow, await flow.async_step_button_source({"source_id": ""}))
        assert flow.config_entry.options["circuit"]["buttons"][0]["source_id"] is None

    asyncio.run(run())


def test_action_editor_round_trips_legacy_and_editor_metadata(options_flow):
    async def run():
        flow = options_flow
        legacy = {
            "service": "light.turn_on", "target": {"entity_id": ["light.one", "light.two"]},
            "data": {"brightness_pct": 45}, "enabled": False, "continue_on_error": True,
            "alias": "My action", "metadata": {"source": {"id": "test"}},
        }
        flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] = [legacy]
        form = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        assert form["data_schema"]["actions"].kind == "action"
        editor_value = default_for(form["data_schema"], "actions")
        assert editor_value == [{**{k: v for k, v in legacy.items() if k != "service"}, "action": "light.turn_on"}]
        edited = [{"action": "scene.turn_on", "target": {"entity_id": "scene.relax"}}, *editor_value]
        save(flow, await flow.async_step_action_list({"actions": edited}))
        stored = flow.config_entry.options["circuit"]["buttons"][0]["event_actions"]["single_press"]
        assert stored == [{"service": "scene.turn_on", "target": {"entity_id": "scene.relax"}}, legacy]
        round_trip = validate_circuit_config(flow.config_entry.options["circuit"]).to_dict()
        restored = round_trip["buttons"][0]["event_actions"]["single_press"][1]
        assert restored == legacy
        form = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        assert default_for(form["data_schema"], "actions") == edited

    asyncio.run(run())


@pytest.mark.parametrize("legacy", [
    {"service": "light.turn_on", "extra": {"must": "remain"}},
    {"service": "light.turn_on", "data": {"brightness": "{{ states('sensor.x') }}"}},
])
def test_action_editor_preserves_unsupported_existing_fields_without_saving(options_flow, legacy):
    async def run():
        flow = options_flow
        flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] = [legacy]
        form = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        edited = default_for(form["data_schema"], "actions")
        assert edited == [{**{k: v for k, v in legacy.items() if k != "service"}, "action": "light.turn_on"}]
        assert form["errors"]["base"] == "unsupported_existing_actions"
        assert "replace_unsupported" in form["data_schema"]
        result = await flow.async_step_action_list({"actions": [{"action": "light.turn_on"}]})
        assert result["errors"]["base"] == "unsupported_existing_actions"
        assert flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] == [legacy]
        assert flow.config_entry.options == {}
        result = await flow.async_step_action_list({"actions": [], "replace_unsupported": False})
        assert result["errors"]["base"] == "unsupported_existing_actions"
        assert flow.config_entry.options == {}
        result = await flow.async_step_action_list({
            "actions": edited, "replace_unsupported": True
        })
        assert result["errors"]["base"] == "invalid_actions"
        assert flow.config_entry.options == {}
        save(flow, await flow.async_step_action_list({
            "actions": [{"action": "light.turn_on"}], "replace_unsupported": True
        }))
        assert flow.config_entry.options["circuit"]["buttons"][0]["event_actions"]["single_press"] == [
            {"service": "light.turn_on"}
        ]
        assert flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] == [legacy]

    asyncio.run(run())


@pytest.mark.parametrize("actions", [
    "not-a-list", {}, [{"action": "bad"}],
    [{"action": "light.turn_on", "target": []}],
    [{"action": "light.turn_on", "unknown": "data"}],
    [{"action": "light.turn_on", "continue_on_error": "yes"}],
    [{"delay": 2}], [{"device_id": "id", "domain": "light", "type": "turn_on"}],
    [{"action": "light.turn_on", "service": "light.turn_off"}],
    [{"action": "light.turn_on", "data": {"brightness": "{{ states('sensor.x') }}"}}],
    [{"action": "light.turn_on", "metadata": "bad"}],
    [{"action": "light.turn_on", "metadata": None}],
    [{"action": "light.turn_on", "alias": None}],
    [{"delay": 2, "enabled": False}],
    [{"action": "light.turn_on", "response_variable": "result"}],
    [{"action": "light.turn_on", "data_template": {"brightness": 100}}],
    [{"action": "light.turn_on"}, {"if": [], "then": [{"action": "light.turn_off"}]}],
    [{"action": "light.turn_on"}, {"event": "test_event"}],
])
def test_action_editor_rejects_invalid_input_without_saving(options_flow, actions):
    async def run():
        existing = {
            "other": "retained",
            "circuit": deepcopy(options_flow.config_entry.data),
        }
        existing["circuit"]["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "scene.turn_on", "target": {"entity_id": "scene.saved"}}
        ]
        options_flow.config_entry.options = deepcopy(existing)
        await options_flow.async_step_action({"button": "button_1", "event": "single_press"})
        result = await options_flow.async_step_action_list({"actions": actions})
        assert result["type"] == "form"
        assert result["errors"]["base"] == "invalid_actions"
        assert default_for(result["data_schema"], "actions") == actions
        assert options_flow.config_entry.options == existing

    asyncio.run(run())


def test_action_editor_preserves_other_assignments_and_supports_clear(options_flow):
    async def run():
        flow = options_flow
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        save(flow, await flow.async_step_action_list({"actions": [
            {"action": "light.turn_on"},
            {"action": "scene.turn_on", "continue_on_error": True},
        ]}))
        await flow.async_step_action({"button": "button_2", "event": "hold"})
        save(flow, await flow.async_step_action_list({"actions": [{"action": "switch.toggle"}]}))
        data = flow.config_entry.options["circuit"]
        assert [action["service"] for action in data["buttons"][0]["event_actions"]["single_press"]] == [
            "light.turn_on", "scene.turn_on"
        ]
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        save(flow, await flow.async_step_action_list({"actions": []}))
        data = flow.config_entry.options["circuit"]
        assert data["buttons"][0]["event_actions"]["single_press"] == []
        assert data["buttons"][1]["event_actions"]["hold"][0]["service"] == "switch.toggle"

    asyncio.run(run())


def test_dimming_editor_validates_conflicts_and_preserves_other_assignments(options_flow):
    async def run():
        flow = options_flow
        await flow.async_step_action({"button": "button_1", "event": "hold"})
        save(flow, await flow.async_step_action_list({"actions": [{"action": "light.turn_on"}]}))
        await flow.async_step_dimming({"button": "button_1"})
        invalid = await flow.async_step_dimming_settings({
            "settings": '{"entity_id":"light.room","direction":"brighten"}'
        })
        assert invalid["errors"]["base"] == "invalid_dimming"
        assert flow.config_entry.options["circuit"]["buttons"][0]["dimming"] is None

        await flow.async_step_action({"button": "button_1", "event": "hold"})
        save(flow, await flow.async_step_action_list({"actions": []}))
        await flow.async_step_dimming({"button": "button_1"})
        save(flow, await flow.async_step_dimming_settings({
            "settings": '{"entity_id":"light.room","direction":"brighten","max_hold_seconds":5}'
        }))
        await flow.async_step_action({"button": "button_1", "event": "hold"})
        conflict = await flow.async_step_action_list({"actions": [{"action": "light.turn_on"}]})
        assert conflict["errors"]["base"] == "dimming_conflict"
        assert flow.config_entry.options["circuit"]["buttons"][0]["dimming"]["max_hold_seconds"] == 5

        await flow.async_step_dimming({"button": "button_1"})
        save(flow, await flow.async_step_dimming_settings({"settings": "null"}))
        assert flow.config_entry.options["circuit"]["buttons"][0]["dimming"] is None

    asyncio.run(run())


def test_profile_editor_preserves_references_and_rejects_removing_used_profile(options_flow):
    async def run():
        flow = options_flow
        profile = {"room": {
            "entity_id": "light.room",
            "color_mode": "rgb",
            "start_rgb": [0, 0, 255],
            "end_rgb": [255, 0, 0],
        }}
        save(flow, await flow.async_step_profiles({"profiles": json.dumps(profile)}))
        for button, direction in (("button_1", "brighten"), ("button_2", "dim")):
            await flow.async_step_dimming({"button": button})
            save(flow, await flow.async_step_dimming_settings({
                "settings": json.dumps({"profile_id": "room", "direction": direction})
            }))
        result = await flow.async_step_profiles({"profiles": "{}"})
        assert result["errors"]["base"] == "invalid_profiles"
        assert "room" in flow.config_entry.options["circuit"]["dimming_profiles"]
        profile["room"]["duration"] = 20
        save(flow, await flow.async_step_profiles({"profiles": json.dumps(profile)}))
        assert flow.config_entry.options["circuit"]["dimming_profiles"]["room"]["duration"] == 20
        assert flow.config_entry.options["circuit"]["buttons"][1]["dimming"]["profile_id"] == "room"

    asyncio.run(run())


def test_saved_options_route_events_after_entry_reload(options_flow):
    async def run():
        flow = options_flow
        save(flow, await flow.async_step_source({"event_source": "generic", "event_types": ["test_event"]}))
        await flow.async_step_button({"button": "button_1"})
        save(flow, await flow.async_step_button_source({"source_id": "key_1"}))
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        save(flow, await flow.async_step_action_list({"actions": [
            {
                "action": "light.turn_on", "target": {"entity_id": "light.room"},
                "data": {"brightness": 100}, "continue_on_error": True, "metadata": {},
            },
            {"action": "switch.toggle", "enabled": False},
            {"action": "scene.turn_on", "target": {"entity_id": "scene.relax"}},
        ]}))

        calls = []
        listeners = []

        class Bus:
            def async_listen(self, event_type, callback):
                assert event_type == "test_event"
                listeners.append(callback)
                return lambda: listeners.remove(callback)

        class Services:
            async def async_call(self, domain, service, data, **kwargs):
                calls.append((domain, service, data, kwargs["target"]))
                if domain == "light":
                    raise RuntimeError("Simulated service failure")

        hass = SimpleNamespace(
            data={}, bus=Bus(), services=Services(), async_create_task=asyncio.create_task
        )
        entry = flow.config_entry
        await async_setup_entry(hass, entry)
        await listeners[0](SimpleNamespace(
            data={"device_id": "switch.test", "button_id": "key_1", "event": "single_press"},
            context=object(),
        ))
        await asyncio.sleep(0)
        assert calls == [
            ("light", "turn_on", {"brightness": 100}, {"entity_id": "light.room"}),
            ("scene", "turn_on", {}, {"entity_id": "scene.relax"}),
        ]
        await async_unload_entry(hass, entry)
        assert listeners == []

    asyncio.run(run())
