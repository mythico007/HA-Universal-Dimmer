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
    vol.Invalid = type("Invalid", (Exception,), {})

    homeassistant = types.ModuleType("homeassistant")
    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigFlow = Flow
    config_entries.OptionsFlowWithReload = Flow
    config_entries.ConfigEntry = object
    homeassistant.config_entries = config_entries
    core = types.ModuleType("homeassistant.core")
    core.SupportsResponse = SimpleNamespace(ONLY="only")
    core.ServiceCall = lambda domain, service, data: SimpleNamespace(
        domain=domain, service=service, data=data
    )
    data_entry_flow = types.ModuleType("homeassistant.data_entry_flow")
    data_entry_flow.FlowResult = dict
    helpers = types.ModuleType("homeassistant.helpers")
    device_registry = types.ModuleType("homeassistant.helpers.device_registry")
    device_registry.async_get = lambda hass: SimpleNamespace(
        async_get=lambda device_id: object() if device_id == "device123" else None
    )
    helpers.device_registry = device_registry
    entity_registry = types.ModuleType("homeassistant.helpers.entity_registry")
    entity_registry.async_get = lambda hass: SimpleNamespace()
    entity_registry.async_entries_for_device = lambda registry, device_id: []
    helpers.entity_registry = entity_registry
    selector = types.ModuleType("homeassistant.helpers.selector")
    selector.TextSelector = lambda config: SimpleNamespace(kind="text", config=config)
    selector.SelectSelector = lambda config: SimpleNamespace(kind="select", config=config)
    selector.ActionSelector = lambda: SimpleNamespace(kind="action")
    selector.DeviceSelector = lambda: SimpleNamespace(kind="device")
    selector.EntitySelector = lambda config: SimpleNamespace(kind="entity", config=config)
    selector.NumberSelector = lambda config: SimpleNamespace(kind="number", config=config)
    selector.ColorRGBSelector = lambda: SimpleNamespace(kind="color_rgb")
    helpers.selector = selector
    target_helper = types.ModuleType("homeassistant.helpers.target")
    target_helper.TargetSelection = lambda data: SimpleNamespace(data=data)
    def extract(hass, selection, expand_group):
        data = selection.data
        entities = data.get("entity_id", [])
        if isinstance(entities, str):
            entities = [entities]
        missing = {
            f"missing_{kind}": set(data.get(f"missing_{kind}", []))
            for kind in ("devices", "areas", "floors", "labels")
        }
        return SimpleNamespace(referenced=set(entities), **missing)
    target_helper.async_extract_referenced_entity_ids = extract
    helpers.target = target_helper
    service_helper = types.ModuleType("homeassistant.helpers.service")
    helpers.service = service_helper
    for name, module in {
        "voluptuous": vol,
        "homeassistant": homeassistant,
        "homeassistant.config_entries": config_entries,
        "homeassistant.core": core,
        "homeassistant.data_entry_flow": data_entry_flow,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.device_registry": device_registry,
        "homeassistant.helpers.entity_registry": entity_registry,
        "homeassistant.helpers.selector": selector,
        "homeassistant.helpers.target": target_helper,
        "homeassistant.helpers.service": service_helper,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    module_name = "custom_components.universal_smart_dimmer.config_flow"
    monkeypatch.delitem(sys.modules, module_name, raising=False)
    module = importlib.import_module(module_name)
    flow = module.UniversalSmartDimmerOptionsFlow()
    flow.hass = SimpleNamespace(states=SimpleNamespace(
        get=lambda entity_id: object() if entity_id == "light.room" else None
    ))
    flow.config_entry = SimpleNamespace(
        entry_id="test",
        data=create_circuit_config("Room", "switch.test", 2, "circuit").to_dict(),
        options={},
    )
    flow.config_entry.data["active"] = False
    yield flow
    sys.modules.pop(module_name, None)


def save(flow, result):
    assert result["type"] == "create_entry"
    flow.config_entry.options = result["data"]


def default_for(schema, field):
    return next(key.default for key in schema if key == field)


async def start_setup(flow, values):
    values = dict(values)
    count = values.pop("button_count")
    result = await flow.async_step_user(values)
    if result["step_id"] != "button_count":
        return result
    return await flow.async_step_button_count({"button_count": count})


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
        flow.hass = options_flow.hass
        form = await flow.async_step_user()
        assert form["data_schema"]["device_id"].kind == "device"
        result = await start_setup(flow, {
            "name": "Room", "device_id": device_id, "switch_id": switch_id, "button_count": 2
        })
        if expected is None:
            assert result["errors"]["base"] == "invalid_input"
            assert default_for(result["data_schema"], "name") == "Room"
            assert default_for(result["data_schema"], "switch_id") == switch_id
        else:
            assert result["step_id"] == "source"
            assert flow._draft["switch_id"] == expected

    asyncio.run(run())


@pytest.mark.parametrize("entities,expected", [
    ([("event.remote_button_1", "ready", ["single_press"], False)], 1),
    ([(f"event.remote_button_{i}", "ready", ["press", "release"], False) for i in range(1, 3)], 2),
    ([(f"event.push_button_battery_powered_taste_{i}_2", "ready",
       ["multi_press_1", "multi_press_2", "multi_press_3", "long_press", "long_release"], False)
      for i in range(1, 5)], 4),
    ([(f"event.remote_button_{i}", "ready", ["press"], False) for i in range(1, 4)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_button_3", "ready", ["press"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_button_2", "unavailable", ["press"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_button_2", "unknown", ["press"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_button_2", None, ["press"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_button_2", "ready", ["press"], True)], None),
    ([("event.remote_button_1", "ready", ["press", "system_restart"], False)], None),
    ([("event.remote_button_1", "ready", ["button_1", "button_2"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_button_2", "ready", ["hold"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_button_left", "ready", ["press"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_taste_1", "ready", ["press"], False)], None),
    ([("event.remote_action", "ready", ["button_1", "button_2"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_system", "ready", ["restart"], False)], 1),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_action", "ready", ["button_1", "button_2"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_action", "ready", ["single_press"], False)], None),
    ([("event.remote_system_button_1", "ready", ["press"], False)], None),
    ([("event.remote_button_1", "ready", ["press"], False),
      ("event.remote_system_button_1", "ready", ["press"], False)], 1),
])
def test_button_count_suggestion_is_conservative(options_flow, monkeypatch, entities, expected):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id=entity_id, disabled_by="user" if disabled else None)
            for entity_id, _, _, disabled in entities
        ] if device_id == "device123" else [])
        states = {
            entity_id: SimpleNamespace(state=state, attributes={"event_types": events})
            for entity_id, state, events, _ in entities if state is not None
        }
        options_flow.hass.states.get = states.get
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        initial = await flow.async_step_user()
        assert "button_count" not in initial["data_schema"]
        form = await flow.async_step_user({"name": "Room", "device_id": "device123"})
        assert form["step_id"] == "button_count"
        assert form["description_placeholders"]["suggestion"] == (str(expected) if expected else "-")
        assert default_for(form["data_schema"], "button_count") == (expected or 2)

    asyncio.run(run())


def test_diagnostic_entities_are_not_counted_as_buttons(options_flow, monkeypatch):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.remote_button_1", disabled_by=None, entity_category=None),
            SimpleNamespace(entity_id="event.remote_button_2", disabled_by=None, entity_category="diagnostic"),
        ])
        options_flow.hass.states.get = lambda entity_id: SimpleNamespace(
            state="ready", attributes={"event_types": ["single_press"]}
        )
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        form = await flow.async_step_user({"name": "Room", "device_id": "device123"})
        assert form["description_placeholders"]["suggestion"] == "1"

    asyncio.run(run())


def test_button_count_can_be_corrected_and_preserves_selection(options_flow, monkeypatch):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id=f"event.remote_button_{i}", disabled_by=None)
            for i in range(1, 5)
        ])
        options_flow.hass.states.get = lambda entity_id: SimpleNamespace(
            state="ready", attributes={"event_types": ["single_press"]}
        )
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        form = await flow.async_step_user({"name": "Room", "device_id": "device123"})
        assert default_for(form["data_schema"], "button_count") == 4
        invalid = await flow.async_step_button_count({"button_count": 3})
        assert invalid["errors"]["base"] == "invalid_button_count"
        assert not hasattr(flow, "_draft")
        form = await flow.async_step_button_count({"back_to_device": True})
        assert default_for(form["data_schema"], "device_id") == "device123"
        assert default_for(form["data_schema"], "name") == "Room"
        await flow.async_step_user({"name": "Room", "device_id": "device123"})
        result = await flow.async_step_button_count({"button_count": 2})
        assert result["step_id"] == "source"
        assert len(flow._draft["buttons"]) == 2
        assert flow._draft["switch_id"] == "device123"
        await flow.async_step_setup_source({"event_source": "event_entity"})
        result = await flow.async_step_setup_finish({"active": False})
        assert len(result["data"]["buttons"]) == 2

    asyncio.run(run())


def test_missing_device_during_count_selection_does_not_create_draft(options_flow, monkeypatch):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        await flow.async_step_user({"name": "Room", "device_id": "device123"})
        monkeypatch.setattr(module.device_registry, "async_get", lambda hass: SimpleNamespace(
            async_get=lambda device_id: None
        ))
        result = await flow.async_step_button_count({"button_count": 2})
        assert result["errors"]["base"] == "unknown_device"
        assert not hasattr(flow, "_draft")
        form = await flow.async_step_button_count({"back_to_device": True})
        assert default_for(form["data_schema"], "device_id") == "device123"

    asyncio.run(run())


def test_manual_switch_id_has_no_inferred_count(options_flow):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        result = await flow.async_step_user({"name": "Room", "switch_id": "manual.switch"})
        assert result["description_placeholders"]["suggestion"] == "-"
        assert default_for(result["data_schema"], "button_count") == 2
        await flow.async_step_button_count({"button_count": 1})
        assert flow._draft["switch_id"] == "manual.switch"
        assert len(flow._draft["buttons"]) == 1

    asyncio.run(run())


def test_guided_setup_creates_reviewed_configuration_with_shared_editors(options_flow):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "turn_on": SimpleNamespace(schema=None, supports_response=None)
        } if domain == "light" else {})
        result = await start_setup(flow, {
            "name": "Room", "switch_id": "switch.custom", "button_count": 2
        })
        assert result["step_id"] == "source"
        result = await flow.async_step_source({"event_source": "generic", "event_types": ["remote_event"]})
        assert result["step_id"] == "setup_buttons"
        assert (await flow.async_step_button({"button": "button_1"}))["step_id"] == "button_source"
        assert (await flow.async_step_button_source({"source_id": "left"}))["step_id"] == "setup_buttons"
        await flow.async_step_setup_actions()
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        result = await flow.async_step_action_list({"actions": [{
            "action": "light.turn_on", "target": {"entity_id": "light.room"},
            "data": {"brightness": 120},
        }]})
        assert result["step_id"] == "setup_actions"
        await flow.async_step_setup_dimming()
        await flow.async_step_profile_create({"profile_id": "room"})
        await flow.async_step_profile_mode({"color_mode": "brightness"})
        result = await flow.async_step_profile_settings({
            "entity_id": "light.room", "duration": 8, "min_brightness": 1,
            "max_brightness": 255, "update_interval": 0.2, "max_hold_seconds": 30,
        })
        assert result["step_id"] == "setup_dimming"
        assert (await flow.async_step_profile_assign({
            "button": "button_1", "profile": "profile:room", "direction": "dim"
        }))["step_id"] == "setup_dimming"
        review = await flow.async_step_setup_review()
        assert review["type"] == "menu"
        assert "switch\\.custom" in review["description_placeholders"]["summary"]
        assert "light\\.turn\\_on" in review["description_placeholders"]["summary"]
        assert "profile\\_id" in review["description_placeholders"]["summary"]
        result = await flow.async_step_setup_finish({"active": True})
        assert result["type"] == "create_entry"
        data = result["data"]
        assert data["active"] is True
        assert data["execution_parameters"]["event_types"] == ["remote_event"]
        assert data["buttons"][0]["source_id"] == "left"
        assert data["buttons"][0]["event_actions"]["single_press"][0]["service"] == "light.turn_on"
        assert data["buttons"][0]["dimming"] == {"profile_id": "room", "direction": "dim"}
        assert validate_circuit_config(data).resolve_dimming(validate_circuit_config(data).buttons[0]).entity_id == "light.room"
        listeners = []
        calls = []

        class Bus:
            def async_listen(self, event_type, callback):
                assert event_type == "remote_event"
                listeners.append(callback)
                return lambda: listeners.remove(callback)

        async def service_call(domain, service, service_data, **kwargs):
            calls.append((domain, service, service_data, kwargs["target"]))

        hass = SimpleNamespace(
            data={}, bus=Bus(), async_create_task=asyncio.create_task,
            services=SimpleNamespace(async_call=service_call),
        )
        entry = SimpleNamespace(entry_id="wizard", data=data, options={})
        await async_setup_entry(hass, entry)
        await listeners[0](SimpleNamespace(
            data={"switch_id": "switch.custom", "button_id": "left", "event": "single_press"},
            context=object(),
        ))
        await asyncio.sleep(0)
        assert calls == [("light", "turn_on", {"brightness": 120}, {"entity_id": "light.room"})]
        await async_unload_entry(hass, entry)
        assert listeners == []

    asyncio.run(run())


def test_guided_setup_reports_invalid_references_and_keeps_draft_for_correction(options_flow):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {})
        await start_setup(flow, {"name": "Room", "switch_id": "manual", "button_count": 2})
        await flow.async_step_source({"event_source": "generic", "event_types": ["remote_event"]})
        await flow.async_step_setup_actions()
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        await flow.async_step_action_list({"actions": [{"action": "light.turn_on"}]})
        before = deepcopy(flow._draft)
        result = await flow.async_step_setup_finish({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "button\\_1" in result["description_placeholders"]["sources"]
        assert "light\\.turn\\_on" in result["description_placeholders"]["services"]
        assert flow._draft == before
        assert (await flow.async_step_setup_finish({"active": True, "review_again": True}))["step_id"] == "setup_review"
        await flow.async_step_setup_buttons()
        await flow.async_step_button({"button": "button_1"})
        await flow.async_step_button_source({"source_id": "left"})
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "turn_on": SimpleNamespace(schema=None, supports_response=None)
        })
        result = await flow.async_step_setup_finish({"active": False})
        assert result["type"] == "create_entry"
        assert result["data"]["active"] is False
        assert result["data"]["buttons"][0]["source_id"] == "left"

    asyncio.run(run())


def test_guided_setup_rejects_missing_selected_device_and_dimming_conflict(options_flow):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        assert (await start_setup(flow, {
            "name": "Room", "device_id": "missing", "button_count": 2
        }))["errors"]["base"] == "unknown_device"
        await start_setup(flow, {"name": "Room", "device_id": "device123", "button_count": 2})
        await flow.async_step_source({"event_source": "generic", "event_types": ["remote_event"]})
        await flow.async_step_setup_actions()
        await flow.async_step_action({"button": "button_1", "event": "hold"})
        await flow.async_step_action_list({"actions": [{"action": "light.turn_on"}]})
        await flow.async_step_setup_dimming()
        await flow.async_step_guided_dimming({"button": "button_1"})
        await flow.async_step_guided_dimming_mode({"direction": "brighten", "color_mode": "brightness"})
        before = deepcopy(flow._draft)
        result = await flow.async_step_guided_dimming_settings({
            "entity_id": "light.room", "duration": 8, "min_brightness": 1,
            "max_brightness": 255, "update_interval": 0.2, "max_hold_seconds": 30,
        })
        assert result["errors"]["base"] == "invalid_dimming"
        assert flow._draft == before

    asyncio.run(run())


def test_guided_setup_rechecks_device_and_edits_switch_without_losing_draft(options_flow, monkeypatch):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        await start_setup(flow, {"name": "Room", "device_id": "device123", "button_count": 2})
        await flow.async_step_source({"event_source": "generic", "event_types": ["remote_event"]})
        await flow.async_step_button({"button": "button_1"})
        await flow.async_step_button_source({"source_id": "left"})
        circuit_id = flow._draft["circuit_id"]
        monkeypatch.setattr(module.device_registry, "async_get", lambda hass: SimpleNamespace(
            async_get=lambda device_id: None
        ))
        result = await flow.async_step_setup_finish({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "device123" in result["description_placeholders"]["sources"]
        result = await flow.async_step_setup_switch({
            "name": "Renamed", "switch_id": "manual.switch",
        })
        assert result["step_id"] == "setup_review"
        assert flow._draft["circuit_id"] == circuit_id
        assert flow._draft["buttons"][0]["source_id"] == "left"
        assert flow._draft["switch_id"] == "manual.switch"
        assert (await flow.async_step_setup_finish({"active": False}))["data"]["name"] == "Renamed"

    asyncio.run(run())


def test_guided_setup_rechecks_unused_profile_light_before_saving(options_flow):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        await start_setup(flow, {"name": "Room", "switch_id": "manual", "button_count": 1})
        await flow.async_step_source({"event_source": "generic", "event_types": ["remote_event"]})
        await flow.async_step_setup_dimming()
        await flow.async_step_profile_create({"profile_id": "room"})
        await flow.async_step_profile_mode({"color_mode": "brightness"})
        await flow.async_step_profile_settings({
            "entity_id": "light.room", "duration": 8, "min_brightness": 1,
            "max_brightness": 255, "update_interval": 0.2, "max_hold_seconds": 30,
        })
        flow.hass.states = SimpleNamespace(get=lambda entity_id: None)
        result = await flow.async_step_setup_finish({"active": False})
        assert result["errors"]["base"] == "activation_invalid"
        assert "room: light\\.room" in result["description_placeholders"]["lights"]
        assert flow._draft["dimming_profiles"]["room"]["entity_id"] == "light.room"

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


def test_new_setup_does_not_offer_or_accept_matter_bus_source(options_flow):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        flow = module.UniversalSmartDimmerConfigFlow()
        flow.hass = options_flow.hass
        form = await start_setup(flow, {"name": "Room", "switch_id": "manual", "button_count": 1})
        assert form["data_schema"]["event_source"].config["options"] == ["generic", "event_entity"]
        original = deepcopy(flow._draft)
        rejected = await flow.async_step_source({"event_source": "matter", "event_types": ["remote_event"]})
        assert rejected["errors"]["base"] == "invalid_input"
        assert default_for(rejected["data_schema"], "event_source") == "generic"
        assert flow._draft == original
        assert (await flow.async_step_source({"event_source": "event_entity"}))["step_id"] == "setup_buttons"
        assert flow._draft["execution_parameters"]["event_types"] == ["state_changed"]

    asyncio.run(run())


@pytest.mark.parametrize("stored_in_options", [False, True])
def test_existing_matter_source_can_be_retained_but_not_reselected(options_flow, stored_in_options):
    async def run():
        flow = options_flow
        data = deepcopy(flow.config_entry.data)
        data["execution_parameters"] = {
            "event_source": "matter", "event_types": ["old_event"], "other": "retained",
        }
        data["buttons"][0]["source_id"] = "key_1"
        if stored_in_options:
            flow.config_entry.options = {"circuit": data, "other": "retained"}
        else:
            flow.config_entry.data = data
        form = await flow.async_step_source()
        assert form["data_schema"]["event_source"].config["options"] == ["generic", "event_entity", "matter"]
        assert default_for(form["data_schema"], "event_source") == "matter"
        save(flow, await flow.async_step_source({"event_source": "matter", "event_types": ["old_event"]}))
        assert flow.config_entry.options["circuit"] == data
        save(flow, await flow.async_step_source({"event_source": "generic", "event_types": ["other_event"]}))
        current = deepcopy(flow.config_entry.options)
        assert current["circuit"]["buttons"] == data["buttons"]
        assert current["circuit"]["execution_parameters"]["other"] == "retained"
        form = await flow.async_step_source()
        assert form["data_schema"]["event_source"].config["options"] == ["generic", "event_entity"]
        rejected = await flow.async_step_source({"event_source": "matter", "event_types": ["old_event"]})
        assert rejected["errors"]["base"] == "invalid_input"
        assert flow.config_entry.options == current

    asyncio.run(run())


def test_active_legacy_matter_configuration_can_still_be_saved(options_flow):
    async def run():
        flow = options_flow
        data = flow.config_entry.data
        data["active"] = True
        data["execution_parameters"] = {"event_source": "matter", "event_types": ["old_event"]}
        data["buttons"][0]["source_id"] = "key_1"
        data["buttons"][0]["event_actions"]["single_press"] = [{"service": "light.turn_on"}]
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "turn_on": SimpleNamespace(schema=None, supports_response=None)
        } if domain == "light" else {})
        original = deepcopy(data)
        save(flow, await flow.async_step_source({"event_source": "matter", "event_types": ["old_event"]}))
        assert flow.config_entry.options["circuit"] == original

    asyncio.run(run())


@pytest.mark.parametrize("wizard", [False, True])
def test_source_conflict_can_be_corrected_after_accepting_suggestions(options_flow, monkeypatch, wizard):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        choices = {
            "event.switch_1": ["press"],
            "event.switch_2": ["press"],
            "event.switch_3": ["press"],
        }
        monkeypatch.setattr(module, "discover_event_entities", lambda hass, device: choices)
        if wizard:
            flow = module.UniversalSmartDimmerConfigFlow()
            flow.hass = options_flow.hass
            await start_setup(flow, {"name": "Room", "device_id": "device123", "button_count": 2})
            await flow.async_step_source({"event_source": "event_entity"})
        else:
            flow = options_flow
            flow.config_entry.data["switch_id"] = "device123"
            save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        await flow.async_step_button({"button": "button_1"})
        await flow.async_step_button_source({"discovered_entity": "event.switch_1"})
        await flow.async_step_event_entity_mapping({
            "event_1": "single_press", "suggest_other_buttons": True,
        })
        result = await flow.async_step_source_suggestions({"apply_suggestions": True})
        if not wizard:
            save(flow, result)
        before = flow._data()
        form = await flow.async_step_button({"button": "button_1"})
        assert default_for(form["data_schema"], "discovered_entity") == "event.switch_1"
        assert default_for(form["data_schema"], "source_id") == ""
        assert {item["value"] for item in form["data_schema"]["discovered_entity"].config["options"]} == {
            "event.switch_1", "event.switch_3"
        }
        result = await flow.async_step_button_source({"source_id": "event.switch_2"})
        assert result["errors"]["base"] == "duplicate_source"
        assert flow._data() == before
        assert default_for(result["data_schema"], "back_to_buttons") is False
        result = await flow.async_step_button_source({
            "source_id": "event.switch_2", "back_to_buttons": True
        })
        assert result["step_id"] == "button"
        assert flow._data() == before
        await flow.async_step_button({"button": "button_2"})
        result = await flow.async_step_button_source({"clear_source": True})
        if not wizard:
            save(flow, result)
        data = flow._data()
        assert data["buttons"][0] == before["buttons"][0]
        assert data["buttons"][1]["source_id"] is None
        assert data["buttons"][1]["available_events"] == []
        form = await flow.async_step_button({"button": "button_1"})
        assert "event.switch_2" in {
            item["value"] for item in form["data_schema"]["discovered_entity"].config["options"]
        }
        result = await flow.async_step_button_source({"discovered_entity": "event.switch_2"})
        assert result["step_id"] == "event_entity_mapping"
        assert flow._data()["buttons"][0]["source_id"] == "event.switch_1"
        result = await flow.async_step_event_entity_mapping({"event_1": "single_press"})
        if not wizard:
            save(flow, result)
        assert flow._data()["buttons"][0]["source_id"] == "event.switch_2"

    asyncio.run(run())


def test_editing_assigned_discovered_source_allows_manual_replacement(options_flow, monkeypatch):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        monkeypatch.setattr(module, "discover_event_entities", lambda hass, device: {
            "event.switch_1": ["press"], "event.switch_3": ["press"]
        })
        flow = options_flow
        flow.config_entry.data["switch_id"] = "device123"
        flow.config_entry.data["buttons"][0]["source_id"] = "event.switch_1"
        save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        await flow.async_step_button({"button": "button_1"})
        result = await flow.async_step_button_source({
            "source_id": "event.switch_3", "discovered_entity": "event.switch_1"
        })
        assert result["step_id"] == "event_entity_mapping"
        assert flow._entity_mapping_source == "event.switch_3"

    asyncio.run(run())


def test_clearing_source_on_active_circuit_requires_inactive_confirmation(options_flow):
    async def run():
        flow = options_flow
        data = flow.config_entry.data
        data["active"] = True
        data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
        data["buttons"][0]["source_id"] = "key_1"
        data["buttons"][0]["event_actions"] = {"single_press": [{
            "service": "light.turn_on", "target": {"entity_id": "light.room"}
        }]}
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "turn_on": SimpleNamespace(schema=None, supports_response=None)
        })
        before = deepcopy(data)
        await flow.async_step_button({"button": "button_1"})
        result = await flow.async_step_button_source({"clear_source": True})
        assert result["step_id"] == "save_inactive"
        assert result["errors"]["base"] == "activation_invalid"
        assert flow.config_entry.options == {}
        assert data == before
        result = await flow.async_step_save_inactive({"save_inactive": True})
        save(flow, result)
        updated = flow._data()
        assert updated["active"] is False
        assert updated["buttons"][0]["source_id"] is None
        assert updated["buttons"][0]["event_actions"] == before["buttons"][0]["event_actions"]

    asyncio.run(run())


def test_discovery_offers_live_registered_event_entities_for_explicit_mapping(options_flow, monkeypatch):
    async def run():
        flow = options_flow
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.left", disabled_by=None),
            SimpleNamespace(entity_id="event.other", disabled_by=None),
            SimpleNamespace(entity_id="event.disabled", disabled_by="user"),
            SimpleNamespace(entity_id="sensor.temperature", disabled_by=None),
        ] if device_id == "device123" else [])
        states = {
            "event.left": SimpleNamespace(attributes={"event_types": ["single_press", "hold", "vendor_event"]}),
            "event.other": SimpleNamespace(attributes={"event_types": ["vendor_event"]}),
            "event.disabled": SimpleNamespace(attributes={"event_types": ["single_press"]}),
        }
        flow.hass.states.get = states.get
        flow.config_entry.data["switch_id"] = "device123"
        save(flow, await flow.async_step_source({"event_source": "event_entity", "event_types": []}))
        assert flow.config_entry.options["circuit"]["execution_parameters"]["event_types"] == ["state_changed"]
        form = await flow.async_step_button({"button": "button_1"})
        assert form["data_schema"]["discovered_entity"].config["options"] == [
            {"value": "event.left", "label": "event.left (single_press, hold, vendor_event)"},
            {"value": "event.other", "label": "event.other (vendor_event)"},
        ]
        result = await flow.async_step_button_source({"discovered_entity": "event.missing", "source_id": ""})
        assert result["errors"]["base"] == "invalid_input"
        result = await flow.async_step_button_source({"source_id": "event.missing"})
        assert result["errors"]["base"] == "unknown_event_entity"
        mapping = await flow.async_step_button_source({"discovered_entity": "event.left", "source_id": ""})
        assert mapping["step_id"] == "event_entity_mapping"
        assert default_for(mapping["data_schema"], "event_1") == "single_press"
        assert default_for(mapping["data_schema"], "event_2") == "hold"
        assert default_for(mapping["data_schema"], "event_3") == "ignore"
        save(flow, await flow.async_step_event_entity_mapping({
            "event_1": "single_press", "event_2": "hold", "event_3": "ignore"
        }))
        button = flow.config_entry.options["circuit"]["buttons"][0]
        assert button["source_id"] == "event.left"
        assert button["available_events"] == ["single_press", "hold"]
        assert flow.config_entry.options["circuit"]["execution_parameters"]["event_entity_mappings"] == {
            "event.left": {"single_press": "single_press", "hold": "hold"}
        }

    asyncio.run(run())


def test_vendor_event_mapping_is_explicit_and_preserves_unadvertised_mappings(options_flow, monkeypatch):
    async def run():
        flow = options_flow
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.left", disabled_by=None)
        ])
        state = SimpleNamespace(attributes={"event_types": [
            "multi_press_1", "multi_press_2", "multi_press_3", "long_press", "long_release"
        ]})
        flow.hass.states.get = lambda entity_id: state if entity_id == "event.left" else None
        flow.config_entry.data["switch_id"] = "device123"
        save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        await flow.async_step_button({"button": "button_1"})
        mapping = await flow.async_step_button_source({"source_id": "event.left"})
        assert all(default_for(mapping["data_schema"], f"event_{i}") == "ignore" for i in range(1, 6))
        invalid = await flow.async_step_event_entity_mapping({"event_1": "single_press"})
        assert invalid["errors"]["base"] == "invalid_event_mapping"
        save(flow, await flow.async_step_event_entity_mapping({
            "event_1": "single_press", "event_2": "ignore", "event_3": "ignore",
            "event_4": "ignore", "event_5": "ignore",
        }))
        data = flow.config_entry.options["circuit"]
        assert data["execution_parameters"]["event_entity_mappings"]["event.left"] == {
            "multi_press_1": "single_press"
        }
        assert data["buttons"][0]["available_events"] == ["single_press"]
        state.attributes["event_types"] = ["multi_press_2"]
        await flow.async_step_button({"button": "button_1"})
        mapping = await flow.async_step_button_source({"source_id": "event.left"})
        assert "multi\\_press\\_1 (!)" in mapping["description_placeholders"]["summary"]
        assert default_for(mapping["data_schema"], "event_2") == "single_press"
        save(flow, await flow.async_step_event_entity_mapping({
            "event_1": "ignore", "event_2": "single_press"
        }))
        assert flow.config_entry.options["circuit"]["execution_parameters"]["event_entity_mappings"]["event.left"] == {
            "multi_press_1": "single_press"
        }

    asyncio.run(run())


def test_post_hold_filter_is_opt_in_and_can_be_removed(options_flow, monkeypatch):
    async def run():
        flow = options_flow
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.left", disabled_by=None)
        ])
        flow.hass.states.get = lambda entity_id: SimpleNamespace(
            attributes={"event_types": ["press", "hold", "release"]}
        ) if entity_id == "event.left" else None
        flow.config_entry.data["switch_id"] = "device123"
        save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        await flow.async_step_button({"button": "button_1"})
        form = await flow.async_step_button_source({"source_id": "event.left"})
        assert default_for(form["data_schema"], "suppress_after_hold") is False
        mapping = {"event_1": "single_press", "event_2": "hold", "event_3": "after_hold"}
        save(flow, await flow.async_step_event_entity_mapping({**mapping, "suppress_after_hold": True}))
        params = flow.config_entry.options["circuit"]["execution_parameters"]
        assert params["event_entity_suppress_after_hold"] == {"event.left": True}
        await flow.async_step_button({"button": "button_1"})
        form = await flow.async_step_button_source({"source_id": "event.left"})
        assert default_for(form["data_schema"], "suppress_after_hold") is True
        save(flow, await flow.async_step_event_entity_mapping({**mapping, "suppress_after_hold": False}))
        assert "event_entity_suppress_after_hold" not in flow.config_entry.options["circuit"]["execution_parameters"]

    asyncio.run(run())


def test_mapping_rejects_reordered_advertised_events_during_edit(options_flow, monkeypatch):
    async def run():
        flow = options_flow
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.left", disabled_by=None)
        ])
        state = SimpleNamespace(attributes={"event_types": ["first", "second"]})
        flow.hass.states.get = lambda entity_id: state if entity_id == "event.left" else None
        flow.config_entry.data["switch_id"] = "device123"
        save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        before = deepcopy(flow.config_entry.options)
        await flow.async_step_button({"button": "button_1"})
        await flow.async_step_button_source({"source_id": "event.left"})
        state.attributes["event_types"] = ["second", "first"]
        form = await flow.async_step_event_entity_mapping({"event_1": "single_press", "event_2": "ignore"})
        assert form["errors"]["base"] == "event_types_changed"
        assert default_for(form["data_schema"], "event_1") == "ignore"
        assert "- event_1: second" in form["description_placeholders"]["summary"]
        assert flow.config_entry.options == before

    asyncio.run(run())


@pytest.mark.parametrize("wizard", [False, True])
@pytest.mark.parametrize("accept", [False, True])
def test_reviewed_source_suggestions_copy_only_when_confirmed(options_flow, monkeypatch, wizard, accept):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        choices = {
            "event.switch_1": ["press", "release"],
            "event.switch_2": ["release", "press"],
            "event.switch_3": ["press", "release"],
            "event.switch_4": ["press", "release"],
        }
        monkeypatch.setattr(module, "discover_event_entities", lambda hass, device: choices)
        if wizard:
            flow = module.UniversalSmartDimmerConfigFlow()
            flow.hass = options_flow.hass
            await start_setup(flow, {"name": "Room", "device_id": "device123", "button_count": 4})
            menu = await flow.async_step_source({"event_source": "event_entity"})
            assert "summary" in menu["description_placeholders"]
            data = flow._draft
        else:
            flow = options_flow
            flow.config_entry.data = create_circuit_config("Room", "device123", 4, "circuit").to_dict()
            flow.config_entry.data["active"] = False
            save(flow, await flow.async_step_source({"event_source": "event_entity"}))
            data = flow.config_entry.options["circuit"]
        data["buttons"][2]["source_id"] = "event.switch_3"
        data["execution_parameters"]["event_entity_mappings"] = {"event.switch_4": {}}
        before = deepcopy(data)
        form = await flow.async_step_button()
        assert "event\\.switch\\_3" in form["description_placeholders"]["summary"]
        form = await flow.async_step_button({"button": "button_1"})
        assert "event\\.switch\\_3" in form["description_placeholders"]["summary"]
        await flow.async_step_button_source({"source_id": "event.switch_1"})
        review = await flow.async_step_event_entity_mapping({
            "event_1": "hold", "event_2": "ignore", "suggest_other_buttons": True,
        })
        assert flow._data() == before
        assert review["step_id"] == "source_suggestions"
        assert default_for(review["data_schema"], "apply_suggestions") is False
        assert "event\\.switch\\_2" in review["description_placeholders"]["summary"]
        assert "event\\.switch\\_3" not in review["description_placeholders"]["summary"]
        assert "event\\.switch\\_4" not in review["description_placeholders"]["summary"]
        assert "press: hold" in review["description_placeholders"]["mapping"]
        assert "release: ignore" in review["description_placeholders"]["mapping"]
        result = await flow.async_step_source_suggestions({"apply_suggestions": accept})
        if not wizard:
            save(flow, result)
        data = flow._data()
        assert data["buttons"][0]["source_id"] == "event.switch_1"
        assert data["buttons"][1]["source_id"] == ("event.switch_2" if accept else None)
        assert data["buttons"][2]["source_id"] == "event.switch_3"
        mappings = data["execution_parameters"]["event_entity_mappings"]
        assert mappings["event.switch_4"] == {}
        assert mappings["event.switch_1"] == {"press": "hold"}
        if accept:
            assert mappings["event.switch_2"] == {"press": "hold"}
            assert data["buttons"][1]["available_events"] == ["hold"]
        else:
            assert "event.switch_2" not in mappings

    asyncio.run(run())


def test_suggestions_exclude_ambiguous_mismatched_and_saved_sources(options_flow):
    module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
    data = create_circuit_config("Room", "device123", 4, "circuit").to_dict()
    data["buttons"][0]["source_id"] = "event.switch_1"
    data["execution_parameters"]["event_entity_mappings"] = {
        "event.switch_1": {"press": "single_press"}, "event.switch_4": {},
    }
    choices = {
        "event.switch_1": ["press"], "event.switch_2": ["press"],
        "event.switch_02": ["press"], "event.switch_3": ["other"],
        "event.switch_4": ["press"],
    }
    assert module._source_suggestions(data, "button_1", "event.switch_1", choices) == []
    choices.pop("event.switch_02")
    assert module._source_suggestions(data, "button_1", "event.switch_1", choices) == [
        ("button_2", "event.switch_2")
    ]
    choices["event.switch_01"] = ["press"]
    assert module._source_suggestions(data, "button_1", "event.switch_1", choices) == []
    choices.pop("event.switch_01")
    data["execution_parameters"]["event_entity_mappings"]["event.switch_1"]["old"] = "hold"
    assert module._source_suggestions(data, "button_1", "event.switch_1", choices) == []


def test_suggestions_reject_ambiguous_number_positions(options_flow):
    module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
    data = create_circuit_config("Room", "device123", 4, "circuit").to_dict()
    data["buttons"][1]["source_id"] = "event.switch_2_2"
    data["execution_parameters"]["event_entity_mappings"] = {
        "event.switch_2_2": {"press": "single_press"},
    }
    choices = {
        "event.switch_2_2": ["press"],
        "event.switch_1_2": ["press"],
        "event.switch_2_1": ["press"],
    }
    assert module._source_suggestions(data, "button_2", "event.switch_2_2", choices) == []
    data["buttons"][0]["source_id"] = "event.switch_2_1"
    assert module._source_suggestions(data, "button_2", "event.switch_2_2", choices) == []


def test_suffixed_suggestions_preserve_assigned_buttons_and_existing_mappings(options_flow):
    module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
    data = create_circuit_config("Room", "device123", 4, "circuit").to_dict()
    data["buttons"][0]["source_id"] = "event.switch_1_2"
    data["buttons"][2]["source_id"] = "event.switch_3_2"
    data["execution_parameters"]["event_entity_mappings"] = {
        "event.switch_1_2": {"press": "single_press"},
        "event.switch_4_2": {"press": "hold"},
    }
    choices = {f"event.switch_{i}_2": ["press"] for i in range(1, 5)}
    before = deepcopy(data)
    assert module._source_suggestions(data, "button_1", "event.switch_1_2", choices) == [
        ("button_2", "event.switch_2_2")
    ]
    assert data == before


@pytest.mark.parametrize("wizard", [False, True])
def test_empty_suggestions_require_explicitly_saving_only_current_button(options_flow, monkeypatch, wizard):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        monkeypatch.setattr(module, "discover_event_entities", lambda hass, device: {
            "event.switch_1": ["press"],
        })
        if wizard:
            flow = module.UniversalSmartDimmerConfigFlow()
            flow.hass = options_flow.hass
            await start_setup(flow, {"name": "Room", "device_id": "device123", "button_count": 2})
            await flow.async_step_source({"event_source": "event_entity"})
        else:
            flow = options_flow
            flow.config_entry.data["switch_id"] = "device123"
            save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        before = flow._data()
        await flow.async_step_button({"button": "button_1"})
        await flow.async_step_button_source({"discovered_entity": "event.switch_1"})
        review = await flow.async_step_event_entity_mapping({
            "event_1": "single_press", "suggest_other_buttons": True,
        })
        assert review["description_placeholders"]["summary"] == "-"
        error = await flow.async_step_source_suggestions({"apply_suggestions": True})
        assert error["errors"]["base"] == "no_source_suggestions"
        assert flow._data() == before
        result = await flow.async_step_source_suggestions({"apply_suggestions": False})
        if not wizard:
            save(flow, result)
        assert flow._data()["buttons"][0]["source_id"] == "event.switch_1"
        assert flow._data()["buttons"][1]["source_id"] is None

    asyncio.run(run())


@pytest.mark.parametrize("wizard", [False, True])
@pytest.mark.parametrize("template_number", [1, 2])
def test_suggestions_support_button_number_before_instance_suffix(options_flow, monkeypatch, wizard, template_number):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        choices = {
            f"event.push_button_battery_powered_taste_{i}_2": ["press", "release"]
            for i in range(1, 5)
        }
        monkeypatch.setattr(module, "discover_event_entities", lambda hass, device: choices)
        if wizard:
            flow = module.UniversalSmartDimmerConfigFlow()
            flow.hass = options_flow.hass
            await start_setup(flow, {"name": "Room", "device_id": "device123", "button_count": 4})
            await flow.async_step_source({"event_source": "event_entity"})
        else:
            flow = options_flow
            flow.config_entry.data = create_circuit_config("Room", "device123", 4, "circuit").to_dict()
            flow.config_entry.data["active"] = False
            save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        await flow.async_step_button({"button": f"button_{template_number}"})
        await flow.async_step_button_source({
            "discovered_entity": f"event.push_button_battery_powered_taste_{template_number}_2"
        })
        review = await flow.async_step_event_entity_mapping({
            "event_1": "hold", "event_2": "after_hold", "suggest_other_buttons": True,
        })
        for i in range(1, 5):
            if i != template_number:
                assert f"taste\\_{i}\\_2" in review["description_placeholders"]["summary"]
        result = await flow.async_step_source_suggestions({"apply_suggestions": True})
        if wizard:
            assert result["step_id"] == "setup_buttons"
            saved = (await flow.async_step_setup_finish({"active": False}))["data"]
        else:
            save(flow, result)
            saved = flow.config_entry.options["circuit"]
        assert [button["source_id"] for button in saved["buttons"]] == [
            f"event.push_button_battery_powered_taste_{i}_2" for i in range(1, 5)
        ]
        assert all(
            saved["execution_parameters"]["event_entity_mappings"][f"event.push_button_battery_powered_taste_{i}_2"]
            == {"press": "hold", "release": "after_hold"}
            for i in range(1, 5)
        )

    asyncio.run(run())


@pytest.mark.parametrize("change", ["candidate", "template", "configuration"])
@pytest.mark.parametrize("wizard", [False, True])
def test_source_suggestions_recheck_changes_without_losing_draft(options_flow, monkeypatch, change, wizard):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        choices = {"event.switch_1": ["press"], "event.switch_2": ["press"]}
        monkeypatch.setattr(module, "discover_event_entities", lambda hass, device: choices)
        if wizard:
            flow = module.UniversalSmartDimmerConfigFlow()
            flow.hass = options_flow.hass
            await start_setup(flow, {"name": "Room", "device_id": "device123", "button_count": 2})
            await flow.async_step_source({"event_source": "event_entity"})
        else:
            flow = options_flow
            flow.config_entry.data["switch_id"] = "device123"
            save(flow, await flow.async_step_source({"event_source": "event_entity"}))
        await flow.async_step_button({"button": "button_1"})
        await flow.async_step_button_source({"source_id": "event.switch_1"})
        await flow.async_step_event_entity_mapping({
            "event_1": "single_press", "suggest_other_buttons": True,
        })
        if change == "candidate":
            choices.pop("event.switch_2")
        elif change == "template":
            choices.pop("event.switch_1")
        else:
            data = flow._draft if wizard else flow.config_entry.options["circuit"]
            data["name"] = "Updated elsewhere"
        before = flow._data()
        result = await flow.async_step_source_suggestions({"apply_suggestions": True})
        assert flow._data() == before
        if change == "candidate":
            assert result["errors"]["base"] == "source_suggestions_changed"
            assert result["description_placeholders"]["summary"] == "-"
            assert default_for(result["data_schema"], "apply_suggestions") is False
            result = await flow.async_step_source_suggestions({"apply_suggestions": True})
            assert result["errors"]["base"] == "no_source_suggestions"
            result = await flow.async_step_source_suggestions({"apply_suggestions": False})
            if wizard:
                assert result["step_id"] == "setup_buttons"
            else:
                save(flow, result)
            assert flow._data()["buttons"][1]["source_id"] is None
        else:
            assert result["errors"]["base"] == (
                "source_suggestions_template_changed" if change == "template"
                else "source_suggestions_conflict"
            )
            result = await flow.async_step_source_suggestions({})
            assert result["step_id"] == "button"
            assert flow._data() == before

    asyncio.run(run())


def test_active_edits_require_live_validation_but_can_be_saved_inactive(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data["active"] = True
        data = flow.config_entry.data
        data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
        data["buttons"][0]["source_id"] = "key_1"
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {})
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        form = await flow.async_step_action_list({"actions": [{"action": "missing.run"}]})
        assert form["step_id"] == "save_inactive"
        assert "missing\\.run" in form["description_placeholders"]["services"]
        assert flow.config_entry.options == {}
        saved = await flow.async_step_save_inactive({"save_inactive": True})
        save(flow, saved)
        assert flow.config_entry.options["circuit"]["active"] is False
        assert flow.config_entry.options["circuit"]["buttons"][0]["event_actions"]["single_press"][0]["service"] == "missing.run"
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"

    asyncio.run(run())


@pytest.mark.parametrize(("start", "end", "invalid"), [
    (2700, 6500, True), (2702, 6536, True), (2702, 6535, False),
])
def test_activation_checks_reported_dimming_kelvin_limits(options_flow, start, end, invalid):
    async def run():
        flow = options_flow
        flow.hass.states.get = lambda entity_id: SimpleNamespace(attributes={
            "min_color_temp_kelvin": 2702, "max_color_temp_kelvin": 6535,
        }) if entity_id == "light.room" else None
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "turn_on": SimpleNamespace(schema=None, supports_response=None)
        })
        data = flow.config_entry.data
        data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
        data["buttons"][0]["source_id"] = "key_1"
        data["buttons"][0]["dimming"] = {
            "entity_id": "light.room", "direction": "dim", "color_mode": "color_temp",
            "start_kelvin": start, "end_kelvin": end,
        }
        result = await flow.async_step_activation({"active": True})
        if invalid:
            assert result["errors"]["base"] == "activation_invalid"
            assert "2702\\-6535 K" in result["description_placeholders"]["lights"]
            assert not flow.config_entry.options
        else:
            assert result["type"] == "create_entry"

    asyncio.run(run())


def test_active_matrix_save_checks_references_without_losing_existing_data(options_flow):
    from custom_components.universal_smart_dimmer.matrix import MatrixError, save_assignment

    flow = options_flow
    entry = flow.config_entry
    entry.domain = "universal_smart_dimmer"
    entry.disabled_by = None
    entry.data["active"] = True
    entry.data["buttons"][0]["source_id"] = "key_1"
    entry.data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
    entry.options = {"untouched": True}
    flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {})
    flow.hass.config_entries = SimpleNamespace(async_get_entry=lambda entry_id: entry)
    with pytest.raises(MatrixError, match="invalid_references"):
        save_assignment(flow.hass, "test", "button_1", "single_press", [], [{"action": "missing.run"}])
    assert entry.options == {"untouched": True}
    assert entry.data["buttons"][0]["event_actions"] == {}
    flow.hass.services.async_services_for_domain = lambda domain: {
        "run": SimpleNamespace(schema=None, supports_response=None)
    }
    reloads = []
    def update(candidate, *, options):
        candidate.options = options
        return True
    flow.hass.config_entries.async_update_entry = update
    flow.hass.config_entries.async_schedule_reload = reloads.append
    save_assignment(flow.hass, "test", "button_1", "single_press", [], [{"action": "missing.run"}])
    assert entry.options["untouched"] is True
    assert entry.options["circuit"]["buttons"][0]["event_actions"]["single_press"] == [{"service": "missing.run"}]
    assert reloads == ["test"]


def test_activation_rejects_enabled_unsupported_legacy_fields(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data["buttons"][0]["source_id"] = "key_1"
        flow.config_entry.data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
        flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "light.turn_on", "unsupported": "preserve"}
        ]
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "light\\.turn\\_on" in result["description_placeholders"]["data"]
        assert flow.config_entry.data["buttons"][0]["event_actions"]["single_press"][0]["unsupported"] == "preserve"

    asyncio.run(run())


def test_activation_rechecks_discovered_entity_capabilities(options_flow, monkeypatch):
    async def run():
        flow = options_flow
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.left", disabled_by=None)
        ])
        state = SimpleNamespace(attributes={"event_types": ["single_press"]})
        flow.hass.states.get = lambda entity_id: state if entity_id == "event.left" else None
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "run": SimpleNamespace(schema=None, supports_response=None)
        })
        data = flow.config_entry.data
        data["switch_id"] = "device123"
        data["execution_parameters"].update(event_source="event_entity", event_types=["state_changed"])
        data["buttons"][0]["source_id"] = "event.left"
        data["buttons"][0]["event_actions"]["single_press"] = [{"service": "test.run"}]
        save(flow, await flow.async_step_activation({"active": True}))
        state.attributes["event_types"] = ["hold"]
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "event\\.left" in result["description_placeholders"]["sources"]
        assert flow.config_entry.options["circuit"]["active"] is True

    asyncio.run(run())


def test_explicit_vendor_mapping_runs_after_setup_and_rejects_stale_capabilities(options_flow, monkeypatch):
    async def run():
        flow = options_flow
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.left", disabled_by=None)
        ])
        state = SimpleNamespace(attributes={"event_types": ["multi_press_1", "long_press"]})
        flow.hass.states.get = lambda entity_id: state if entity_id == "event.left" else None
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "run": SimpleNamespace(schema=None, supports_response=None)
        })
        data = flow.config_entry.data
        data["switch_id"] = "device123"
        data["execution_parameters"].update(
            event_source="event_entity", event_types=["state_changed"],
            event_entity_mappings={"event.left": {"multi_press_1": "single_press"}},
        )
        data["buttons"][0]["source_id"] = "event.left"
        data["buttons"][0]["available_events"] = ["single_press"]
        data["buttons"][0]["event_actions"]["single_press"] = [{"service": "test.run"}]
        save(flow, await flow.async_step_activation({"active": True}))
        listeners = []
        calls = []

        async def service_call(domain, service, service_data, **kwargs):
            calls.append((domain, service))

        hass = SimpleNamespace(
            data={},
            bus=SimpleNamespace(async_listen=lambda event_type, callback: (
                listeners.append(callback) or (lambda: listeners.remove(callback))
            )),
            services=SimpleNamespace(async_call=service_call),
            async_create_task=asyncio.create_task,
        )
        await async_setup_entry(hass, flow.config_entry)
        old = SimpleNamespace(state="unknown", attributes={})
        new = SimpleNamespace(state="2026-01-01T00:00:00+00:00",
                              attributes={"event_type": "multi_press_1"})
        await listeners[0](SimpleNamespace(
            data={"entity_id": "event.left", "old_state": old, "new_state": new}, context=object()
        ))
        await asyncio.sleep(0)
        assert calls == [("test", "run")]
        new.attributes["event_type"] = "long_press"
        await listeners[0](SimpleNamespace(
            data={"entity_id": "event.left", "old_state": old, "new_state": new}, context=object()
        ))
        await asyncio.sleep(0)
        assert calls == [("test", "run")]
        await async_unload_entry(hass, flow.config_entry)
        state.attributes["event_types"] = ["long_press"]
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "event\\.left" in result["description_placeholders"]["sources"]

    asyncio.run(run())


@pytest.mark.parametrize("mapping", [
    {"multi_press_1": "unknown"}, {"multi_press_1": None}, ["multi_press_1"]
])
def test_activation_rejects_malformed_event_mapping_without_overwriting(options_flow, monkeypatch, mapping):
    async def run():
        flow = options_flow
        registry = sys.modules["homeassistant.helpers.entity_registry"]
        monkeypatch.setattr(registry, "async_entries_for_device", lambda registry, device_id: [
            SimpleNamespace(entity_id="event.left", disabled_by=None)
        ])
        flow.hass.states.get = lambda entity_id: SimpleNamespace(
            attributes={"event_types": ["multi_press_1"]}
        ) if entity_id == "event.left" else None
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "run": SimpleNamespace(schema=None, supports_response=None)
        })
        data = flow.config_entry.data
        data["switch_id"] = "device123"
        data["execution_parameters"].update(
            event_source="event_entity", event_types=["state_changed"],
            event_entity_mappings={"event.left": mapping},
        )
        data["buttons"][0]["source_id"] = "event.left"
        data["buttons"][0]["event_actions"]["single_press"] = [{"service": "test.run"}]
        before = deepcopy(data)
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "event\\.left" in result["description_placeholders"]["sources"]
        assert flow.config_entry.data == before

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
        assert (await flow.async_step_action_list({"actions": []}))["step_id"] == "action_save_confirm"
        save(flow, await flow.async_step_action_save_confirm({"confirm": True}))
        data = flow.config_entry.options["circuit"]
        assert data["buttons"][0]["event_actions"]["single_press"] == []
        assert data["buttons"][1]["event_actions"]["hold"][0]["service"] == "switch.toggle"

    asyncio.run(run())


@pytest.mark.parametrize("wizard", [False, True])
def test_remove_individual_actions_preserves_draft_and_other_assignments(options_flow, wizard):
    async def run():
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        if wizard:
            flow = module.UniversalSmartDimmerConfigFlow()
            flow.hass = options_flow.hass
            await start_setup(flow, {"name": "Room", "switch_id": "manual", "button_count": 2})
            await flow.async_step_source({"event_source": "generic", "event_types": ["remote_event"]})
            flow._setup_stage = "actions"
            data = flow._draft
        else:
            flow = options_flow
            data = flow.config_entry.data
        original = [
            {"service": "light.turn_on", "alias": "First"},
            {"service": "scene.turn_on", "alias": "Second"},
            {"service": "switch.toggle", "metadata": {"source": "keep"}},
        ]
        data["buttons"][0]["event_actions"]["single_press"] = deepcopy(original)
        data["buttons"][0]["event_actions"]["double_press"] = [{"service": "light.turn_off"}]
        data["buttons"][1]["event_actions"]["hold"] = [{"service": "switch.turn_off"}]
        before = flow._data()
        editor = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        draft = deepcopy(default_for(editor["data_schema"], "actions"))
        draft[0]["data"] = {"brightness": 100}
        draft.append({"action": "light.turn_off", "alias": "Unsaved"})
        selection = await flow.async_step_action_list({
            "actions": draft, "remove_one": True, "test_only": True
        })
        assert selection["step_id"] == "action_remove"
        assert len(selection["data_schema"]["action_index"].config["options"]) == 4
        assert (await flow.async_step_action_remove({}))["errors"]["base"] == "invalid_input"
        confirmation = await flow.async_step_action_remove({"action_index": "1"})
        assert "Second" in confirmation["description_placeholders"]["action"]
        assert default_for(confirmation["data_schema"], "confirm") is False
        editor = await flow.async_step_action_remove_confirm({"confirm": False})
        assert default_for(editor["data_schema"], "actions") == draft
        assert flow._data() == before
        await flow.async_step_action_list({"actions": draft, "remove_one": True})
        await flow.async_step_action_remove({"action_index": "1"})
        editor = await flow.async_step_action_remove_confirm({"confirm": True})
        expected = [draft[0], draft[2], draft[3]]
        assert default_for(editor["data_schema"], "actions") == expected
        assert flow._data() == before
        result = await flow.async_step_action_list({"actions": expected})
        if not wizard:
            save(flow, result)
        else:
            assert result["step_id"] == "setup_actions"
        after = flow._data()
        assert after["buttons"][0]["event_actions"]["single_press"] == [
            {"service": "light.turn_on", "alias": "First", "data": {"brightness": 100}},
            original[2],
            {"service": "light.turn_off", "alias": "Unsaved"},
        ]
        assert after["buttons"][0]["event_actions"]["double_press"] == before["buttons"][0]["event_actions"]["double_press"]
        assert after["buttons"][1] == before["buttons"][1]

    asyncio.run(run())


def test_action_removal_back_repeated_and_direct_editor_confirmation(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "light.turn_on"}, {"service": "light.turn_off"},
            {"service": "scene.turn_on"},
        ]
        editor = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        draft = default_for(editor["data_schema"], "actions")
        await flow.async_step_action_list({"actions": draft, "remove_one": True})
        editor = await flow.async_step_action_remove({"back_to_editor": True})
        assert default_for(editor["data_schema"], "actions") == draft
        for index in ("1", "0"):
            await flow.async_step_action_list({"actions": draft, "remove_one": True})
            await flow.async_step_action_remove({"action_index": index})
            editor = await flow.async_step_action_remove_confirm({"confirm": True})
            draft = default_for(editor["data_schema"], "actions")
        assert draft == [{"action": "scene.turn_on"}]
        assert len(flow.config_entry.data["buttons"][0]["event_actions"]["single_press"]) == 3
        save(flow, await flow.async_step_action_list({"actions": draft}))
        assert flow._data()["buttons"][0]["event_actions"]["single_press"] == [{"service": "scene.turn_on"}]

        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        assert (await flow.async_step_action_list({"actions": []}))["step_id"] == "action_save_confirm"
        assert (await flow.async_step_action_save_confirm({"confirm": False}))["step_id"] == "action_list"
        assert flow._data()["buttons"][0]["event_actions"]["single_press"] == [{"service": "scene.turn_on"}]
        assert (await flow.async_step_action_list({"actions": []}))["step_id"] == "action_save_confirm"
        save(flow, await flow.async_step_action_save_confirm({"confirm": True}))
        assert flow._data()["buttons"][0]["event_actions"]["single_press"] == []
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        assert (await flow.async_step_action_list({"actions": [], "remove_one": True}))["errors"]["base"] == "action_remove_empty"

    asyncio.run(run())


def test_individual_confirmation_does_not_authorize_another_direct_deletion(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "light.turn_on"}, {"service": "light.turn_off"},
            {"service": "scene.turn_on"},
        ]
        editor = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        draft = default_for(editor["data_schema"], "actions")
        draft.pop(0)
        await flow.async_step_action_list({"actions": draft, "remove_one": True})
        await flow.async_step_action_remove({"action_index": "0"})
        editor = await flow.async_step_action_remove_confirm({"confirm": True})
        remaining = default_for(editor["data_schema"], "actions")
        assert remaining == [{"action": "scene.turn_on"}]
        assert (await flow.async_step_action_list({"actions": remaining}))["step_id"] == "action_save_confirm"
        assert len(flow.config_entry.data["buttons"][0]["event_actions"]["single_press"]) == 3
        save(flow, await flow.async_step_action_save_confirm({"confirm": True}))
        assert flow._data()["buttons"][0]["event_actions"]["single_press"] == [{"service": "scene.turn_on"}]

    asyncio.run(run())


def test_action_removal_conflict_preserves_draft_and_requires_explicit_reload(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.options = {"circuit": deepcopy(flow.config_entry.data)}
        data = flow.config_entry.options["circuit"]
        data["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "light.turn_on"}, {"service": "scene.turn_on"}
        ]
        editor = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        draft = default_for(editor["data_schema"], "actions")
        await flow.async_step_action_list({"actions": draft, "remove_one": True})
        await flow.async_step_action_remove({"action_index": "0"})
        external = [{"service": "switch.toggle"}]
        data["buttons"][0]["event_actions"]["single_press"] = external
        result = await flow.async_step_action_remove_confirm({"confirm": True})
        assert result["errors"]["base"] == "action_edit_conflict"
        assert default_for(result["data_schema"], "actions") == draft
        assert default_for(result["data_schema"], "reload_existing") is False
        assert data["buttons"][0]["event_actions"]["single_press"] == external
        result = await flow.async_step_action_list({"actions": draft})
        assert result["errors"]["base"] == "action_edit_conflict"
        editor = await flow.async_step_action_list({"actions": draft, "reload_existing": True})
        assert default_for(editor["data_schema"], "actions") == [{"action": "switch.toggle"}]
        assert data["buttons"][0]["event_actions"]["single_press"] == external

    asyncio.run(run())


def test_action_removal_detects_stale_confirmation_and_keeps_other_event_changes(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.options = {"circuit": deepcopy(flow.config_entry.data)}
        data = flow.config_entry.options["circuit"]
        data["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "light.turn_on"}, {"service": "scene.turn_on"}
        ]
        editor = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        draft = default_for(editor["data_schema"], "actions")
        await flow.async_step_action_list({"actions": draft, "remove_one": True})
        await flow.async_step_action_remove({"action_index": "0"})
        flow._action_draft.append({"action": "switch.toggle"})
        result = await flow.async_step_action_remove_confirm({"confirm": True})
        assert result["errors"]["base"] == "action_remove_changed"
        assert len(flow._action_draft) == 3
        await flow.async_step_action_remove({"action_index": "0"})
        editor = await flow.async_step_action_remove_confirm({"confirm": True})
        data["buttons"][1]["event_actions"]["hold"] = [{"service": "light.turn_off"}]
        save(flow, await flow.async_step_action_list({
            "actions": default_for(editor["data_schema"], "actions")
        }))
        assert flow._data()["buttons"][1]["event_actions"]["hold"] == [{"service": "light.turn_off"}]

    asyncio.run(run())


def test_action_removal_rechecks_pending_inactive_save(options_flow):
    async def run():
        flow = options_flow
        data = flow.config_entry.data
        data["active"] = True
        data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
        data["buttons"][0]["source_id"] = "key_1"
        data["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "light.turn_on"}, {"service": "missing.run"}
        ]
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {})
        editor = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        draft = default_for(editor["data_schema"], "actions")
        await flow.async_step_action_list({"actions": draft, "remove_one": True})
        await flow.async_step_action_remove({"action_index": "0"})
        editor = await flow.async_step_action_remove_confirm({"confirm": True})
        draft = default_for(editor["data_schema"], "actions")
        assert (await flow.async_step_action_list({"actions": draft}))["step_id"] == "save_inactive"
        data["buttons"][1]["name"] = "Updated elsewhere"
        editor = await flow.async_step_save_inactive({"save_inactive": True})
        assert editor["errors"]["base"] == "action_data_changed"
        assert default_for(editor["data_schema"], "actions") == draft
        assert flow.config_entry.options == {}
        assert (await flow.async_step_action_list({"actions": draft}))["step_id"] == "save_inactive"
        save(flow, await flow.async_step_save_inactive({"save_inactive": True}))
        assert flow._data()["buttons"][1]["name"] == "Updated elsewhere"
        assert flow._data()["buttons"][0]["event_actions"]["single_press"] == [{"service": "missing.run"}]

    asyncio.run(run())


def test_direct_action_removal_confirmation_rejects_concurrent_changes(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.options = {"circuit": deepcopy(flow.config_entry.data)}
        data = flow.config_entry.options["circuit"]
        data["buttons"][0]["event_actions"]["single_press"] = [{"service": "light.turn_on"}]
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        assert (await flow.async_step_action_list({"actions": []}))["step_id"] == "action_save_confirm"
        data["buttons"][0]["event_actions"]["single_press"].append({"service": "switch.toggle"})
        result = await flow.async_step_action_save_confirm({"confirm": True})
        assert result["errors"]["base"] == "action_edit_conflict"
        assert default_for(result["data_schema"], "actions") == []
        assert len(data["buttons"][0]["event_actions"]["single_press"]) == 2

    asyncio.run(run())


def test_removing_unsupported_action_requires_explicit_replacement(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data["buttons"][0]["event_actions"]["single_press"] = [
            {"service": "light.turn_on", "extra": {"must": "remain"}},
            {"service": "scene.turn_on"},
        ]
        editor = await flow.async_step_action({"button": "button_1", "event": "single_press"})
        draft = default_for(editor["data_schema"], "actions")
        await flow.async_step_action_list({"actions": draft, "remove_one": True})
        await flow.async_step_action_remove({"action_index": "0"})
        editor = await flow.async_step_action_remove_confirm({"confirm": True})
        draft = default_for(editor["data_schema"], "actions")
        result = await flow.async_step_action_list({"actions": draft})
        assert result["errors"]["base"] == "unsupported_existing_actions"
        assert flow.config_entry.options == {}
        save(flow, await flow.async_step_action_list({"actions": draft, "replace_unsupported": True}))
        assert flow._data()["buttons"][0]["event_actions"]["single_press"] == [{"service": "scene.turn_on"}]

    asyncio.run(run())


def test_overview_lists_all_button_events_and_opens_selected_assignment(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data = create_circuit_config("Room", "switch.test", 4, "circuit").to_dict()
        flow.config_entry.data["buttons"][2]["name"] = "Room | <test>"
        flow.config_entry.data["buttons"][2]["event_actions"]["double_press"] = [
            {"service": "scene.turn_on", "alias": "Evening | movie"}
        ]
        form = await flow.async_step_overview()
        options = form["data_schema"]["assignment"].config["options"]
        assert len(options) == 24
        assert any("Evening" in option["label"] for option in options)
        rows = form["description_placeholders"]["summary"].splitlines()
        assert len(rows) == 4
        assert "Room \\| \\<test\\>" in rows[2]
        assert "Evening \\| movie" in rows[2]
        form = await flow.async_step_overview({"assignment": "2:double_press"})
        assert default_for(form["data_schema"], "actions")[0]["action"] == "scene.turn_on"
        assert flow._button_id == "button_3"

    asyncio.run(run())


def test_activation_changes_only_active_flag(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data["active"] = True
        original = deepcopy(flow.config_entry.data)
        save(flow, await flow.async_step_activation({"active": False}))
        data = flow.config_entry.options["circuit"]
        assert data == {**original, "active": False}
        save(flow, await flow.async_step_activation({"active": True}))
        assert flow.config_entry.options["circuit"] == original

    asyncio.run(run())


def test_activation_validates_live_references_and_preserves_configuration(options_flow):
    async def run():
        flow = options_flow
        data = flow.config_entry.data
        data["active"] = False
        data["buttons"][0]["dimming"] = {"entity_id": "light.missing", "direction": "brighten"}
        data["buttons"][1]["event_actions"] = {"single_press": [
            {"service": "missing.run"},
            {"service": "light.turn_on", "target": {
                "entity_id": ["light.room", "light.gone"], "missing_devices": ["gone_device"]
            }},
            {"service": "missing.disabled", "enabled": False},
        ]}
        calls = []
        flow.hass.services = SimpleNamespace(
            async_services_for_domain=lambda domain: {
                "turn_on": SimpleNamespace(schema=None, supports_response=None)
            } if domain == "light" else {},
            async_call=lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        before = deepcopy(data)
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "light\\.missing" in result["description_placeholders"]["lights"]
        assert "missing\\.run" in result["description_placeholders"]["services"]
        assert "disabled" not in result["description_placeholders"]["services"]
        assert "light\\.gone" in result["description_placeholders"]["targets"]
        assert "gone\\_device" in result["description_placeholders"]["targets"]
        assert data == before
        assert flow.config_entry.options == {}
        assert calls == []
        save(flow, await flow.async_step_activation({"active": False}))
        assert flow.config_entry.options["circuit"]["active"] is False

    asyncio.run(run())


@pytest.mark.parametrize("legacy", [False, True])
def test_activation_resolves_targets_with_supported_ha_target_api(options_flow, monkeypatch, legacy):
    async def run():
        flow = options_flow
        target = sys.modules["homeassistant.helpers.target"]
        if legacy:
            target.TargetSelectorData = target.TargetSelection
            monkeypatch.delattr(target, "TargetSelection")
        observed = []
        extract = target.async_extract_referenced_entity_ids

        def capture(hass, selection, expand_group):
            observed.append((selection.data, expand_group))
            return extract(hass, selection, expand_group)

        monkeypatch.setattr(target, "async_extract_referenced_entity_ids", capture)
        data = flow.config_entry.data
        data["buttons"][0]["source_id"] = "button_one"
        data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
        data["buttons"][0]["event_actions"] = {"single_press": [{
            "service": "light.turn_on", "target": {"entity_id": ["light.room", "light.gone"]}
        }]}
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "turn_on": SimpleNamespace(schema=None, supports_response=None)
        })
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "light\\.gone" in result["description_placeholders"]["targets"]
        assert observed == [({"entity_id": ["light.room", "light.gone"]}, False)]
        assert flow.config_entry.options == {}

    asyncio.run(run())


def test_activation_checks_service_schema_response_and_target_merge(options_flow):
    async def run():
        flow = options_flow
        module = sys.modules["custom_components.universal_smart_dimmer.config_flow"]
        data = flow.config_entry.data
        data["active"] = False
        data["buttons"][0]["source_id"] = "key_1"
        data["execution_parameters"].update(event_source="generic", event_types=["test_event"])
        data["buttons"][0]["event_actions"] = {"single_press": [
            {"service": "light.turn_on", "data": {"entity_id": "light.gone", "brightness": 500},
             "target": {"entity_id": "light.room"}},
            {"service": "test.response"},
        ]}
        def schema(values):
            assert values["entity_id"] == "light.room"
            if values["brightness"] > 255:
                raise module.vol.Invalid("brightness")
            return values
        handlers = {
            "light": {"turn_on": SimpleNamespace(schema=schema, supports_response=None)},
            "test": {"response": SimpleNamespace(schema=None, supports_response=module.SupportsResponse.ONLY)},
        }
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: handlers.get(domain, {}))
        before = deepcopy(data)
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "light\\.turn\\_on" in result["description_placeholders"]["data"]
        assert "test\\.response" in result["description_placeholders"]["data"]
        assert data == before
        data["buttons"][0]["event_actions"]["single_press"][0]["data"]["brightness"] = 100
        data["buttons"][0]["event_actions"]["single_press"][1]["enabled"] = False
        save(flow, await flow.async_step_activation({"active": True}))
        assert flow.config_entry.options["circuit"]["active"] is True
        assert data["buttons"][0]["event_actions"]["single_press"][0]["data"]["entity_id"] == "light.gone"

    asyncio.run(run())


@pytest.mark.parametrize("target,data", [
    ({"entity_id": [{"invalid": "target"}]}, {}),
    ({}, {"message": "{{ unsupported_template }}"}),
])
def test_activation_rejects_malformed_or_legacy_templated_actions(options_flow, target, data):
    async def run():
        flow = options_flow
        flow.config_entry.data["active"] = False
        flow.config_entry.data["buttons"][0]["event_actions"] = {
            "single_press": [{"service": "test.run", "target": target, "data": data}]
        }
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "run": SimpleNamespace(schema=None, supports_response=None)
        })
        result = await flow.async_step_activation({"active": True})
        assert result["errors"]["base"] == "activation_invalid"
        assert "test\\.run" in result["description_placeholders"]["data"]
        assert flow.config_entry.options == {}

    asyncio.run(run())


@pytest.mark.parametrize("fail", [False, True])
def test_action_test_runs_draft_without_saving_and_reports_result(options_flow, fail):
    async def run():
        flow = options_flow
        calls = []

        class Services:
            async def async_call(self, domain, service, data, **kwargs):
                calls.append((domain, service))
                if fail:
                    raise ValueError("service failed")

        flow.hass.services = Services()
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        actions = [{"action": "light.turn_on", "target": {"entity_id": "light.room"}}]
        result = await flow.async_step_action_list({"actions": actions, "test_only": True})
        assert calls == [("light", "turn_on")]
        assert flow.config_entry.options == {}
        if fail:
            assert result["errors"]["base"] == "action_test_failed"
            assert default_for(result["data_schema"], "actions") == actions
        else:
            assert result["step_id"] == "action_test_success"
            editor = await flow.async_step_action_test_success({})
            assert default_for(editor["data_schema"], "actions") == actions
            assert flow.config_entry.options == {}

    asyncio.run(run())


def test_action_test_does_not_run_empty_or_invalid_actions(options_flow):
    async def run():
        flow = options_flow
        await flow.async_step_action({"button": "button_1", "event": "single_press"})
        assert (await flow.async_step_action_list({
            "actions": [], "test_only": True,
        }))["errors"]["base"] == "action_test_empty"
        assert (await flow.async_step_action_list({
            "actions": [{"delay": 1}], "test_only": True,
        }))["errors"]["base"] == "invalid_actions"
        assert flow.config_entry.options == {}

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
        assert (await flow.async_step_action_list({"actions": []}))["step_id"] == "action_save_confirm"
        save(flow, await flow.async_step_action_save_confirm({"confirm": True}))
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


@pytest.mark.parametrize("color_mode,color_settings", [
    ("brightness", {}),
    ("color_temp", {"start_kelvin": 2700.0, "end_kelvin": 6500.0}),
    ("rgb", {"start_rgb": [0, 0, 255], "end_rgb": [255, 0, 0]}),
])
def test_guided_dimming_configures_direct_assignment(options_flow, color_mode, color_settings):
    async def run():
        flow = options_flow
        await flow.async_step_guided_dimming({"button": "button_1"})
        form = await flow.async_step_guided_dimming_mode({"direction": "dim", "color_mode": color_mode})
        assert form["data_schema"]["entity_id"].config == {"domain": "light"}
        values = {
            "entity_id": "light.room", "duration": 8.0, "min_brightness": 10.0,
            "max_brightness": 230.0, "update_interval": 0.2, "max_hold_seconds": 30.0,
            **color_settings,
        }
        save(flow, await flow.async_step_guided_dimming_settings(values))
        stored = flow.config_entry.options["circuit"]["buttons"][0]["dimming"]
        assert stored["direction"] == "dim"
        assert stored["color_mode"] == color_mode
        assert stored["min_brightness"] == 10 and type(stored["min_brightness"]) is int
        assert flow.config_entry.options["circuit"]["buttons"][1]["dimming"] is None
        assert validate_circuit_config(flow.config_entry.options["circuit"]).buttons[0].dimming is not None

    asyncio.run(run())


def test_guided_dimming_rejects_missing_light_invalid_limits_and_hold_conflict(options_flow):
    async def run():
        flow = options_flow
        await flow.async_step_guided_dimming({"button": "button_1"})
        await flow.async_step_guided_dimming_mode({"direction": "brighten", "color_mode": "brightness"})
        values = {
            "entity_id": "light.missing", "duration": 10, "min_brightness": 1,
            "max_brightness": 255, "update_interval": 0.2, "max_hold_seconds": 30,
        }
        assert (await flow.async_step_guided_dimming_settings(values))["errors"]["base"] == "unknown_light"
        assert (await flow.async_step_guided_dimming_settings({
            **values, "entity_id": "light.room", "min_brightness": 50.5,
        }))["errors"]["base"] == "invalid_dimming"
        await flow.async_step_action({"button": "button_1", "event": "hold"})
        save(flow, await flow.async_step_action_list({"actions": [{"action": "light.turn_on"}]}))
        before = deepcopy(flow.config_entry.options)
        assert (await flow.async_step_guided_dimming_settings({
            **values, "entity_id": "light.room",
        }))["errors"]["base"] == "invalid_dimming"
        assert flow.config_entry.options == before

    asyncio.run(run())


def test_guided_dimming_replaces_only_the_selected_profile_assignment(options_flow):
    async def run():
        flow = options_flow
        data = flow.config_entry.data
        data["dimming_profiles"] = {"room": {"entity_id": "light.room"}}
        data["buttons"][0]["dimming"] = {"profile_id": "room", "direction": "brighten"}
        data["buttons"][1]["dimming"] = {"profile_id": "room", "direction": "dim"}
        await flow.async_step_guided_dimming({"button": "button_1"})
        await flow.async_step_guided_dimming_mode({"direction": "brighten", "color_mode": "brightness"})
        save(flow, await flow.async_step_guided_dimming_settings({
            "entity_id": "light.room", "duration": 10, "min_brightness": 1,
            "max_brightness": 255, "update_interval": 0.2, "max_hold_seconds": 30,
        }))
        stored = flow.config_entry.options["circuit"]
        assert stored["buttons"][0]["dimming"]["entity_id"] == "light.room"
        assert stored["buttons"][1]["dimming"] == {"profile_id": "room", "direction": "dim"}
        assert stored["dimming_profiles"] == {"room": {"entity_id": "light.room"}}

    asyncio.run(run())


@pytest.mark.parametrize("color_mode,endpoints", [
    ("brightness", {}),
    ("color_temp", {"start_kelvin": 2700.0, "end_kelvin": 6500.0}),
    ("rgb", {"start_rgb": [0, 0, 255], "end_rgb": [255, 0, 0]}),
])
def test_visual_profile_create_assign_edit_and_guarded_delete(options_flow, color_mode, endpoints):
    async def run():
        flow = options_flow
        form = await flow.async_step_profile_create({"profile_id": "room"})
        assert form["step_id"] == "profile_mode"
        form = await flow.async_step_profile_mode({"color_mode": color_mode})
        assert form["data_schema"]["entity_id"].kind == "entity"
        values = {
            "entity_id": "light.room", "duration": 8, "min_brightness": 1.0,
            "max_brightness": 255.0, "update_interval": 0.2, "max_hold_seconds": 30, **endpoints,
        }
        save(flow, await flow.async_step_profile_settings(values))
        assert flow.config_entry.options["circuit"]["dimming_profiles"]["room"]["color_mode"] == color_mode
        for button, direction in (("button_1", "brighten"), ("button_2", "dim")):
            save(flow, await flow.async_step_profile_assign({
                "button": button, "profile": "profile:room", "direction": direction,
            }))
        result = await flow.async_step_profile_delete({"profile_id": "room"})
        assert result["errors"]["base"] == "profile_in_use"
        await flow.async_step_profile_edit({"profile_id": "room"})
        await flow.async_step_profile_mode({"color_mode": color_mode})
        save(flow, await flow.async_step_profile_settings({**values, "duration": 20}))
        circuit = validate_circuit_config(flow.config_entry.options["circuit"])
        assert circuit.resolve_dimming(circuit.buttons[0]).duration == 20
        assert circuit.resolve_dimming(circuit.buttons[1]).direction == "dim"
        for button in ("button_1", "button_2"):
            save(flow, await flow.async_step_profile_assign({"button": button, "profile": "remove"}))
        save(flow, await flow.async_step_profile_delete({"profile_id": "room"}))
        assert flow.config_entry.options["circuit"]["dimming_profiles"] == {}

    asyncio.run(run())


def test_visual_profile_rejects_invalid_input_without_overwriting_other_profiles(options_flow):
    async def run():
        flow = options_flow
        flow.config_entry.data["dimming_profiles"] = {"saved": {"entity_id": "light.room"}}
        assert (await flow.async_step_profile_create({"profile_id": "saved"}))["errors"]["base"] == "duplicate_profile"
        assert (await flow.async_step_profile_create({"profile_id": "not valid"}))["errors"]["base"] == "invalid_profile_id"
        await flow.async_step_profile_create({"profile_id": "new"})
        await flow.async_step_profile_mode({"color_mode": "brightness"})
        values = {
            "entity_id": "light.missing", "duration": 8, "min_brightness": 1,
            "max_brightness": 255, "update_interval": 0.2, "max_hold_seconds": 30,
        }
        assert (await flow.async_step_profile_settings(values))["errors"]["base"] == "unknown_light"
        assert (await flow.async_step_profile_settings({
            **values, "entity_id": "light.room", "min_brightness": 30.5,
        }))["errors"]["base"] == "invalid_profiles"
        assert flow.config_entry.options == {}
        assert flow.config_entry.data["dimming_profiles"] == {"saved": {"entity_id": "light.room"}}

    asyncio.run(run())


def test_visual_profile_guards_references_and_hold_conflicts(options_flow):
    async def run():
        flow = options_flow
        data = flow.config_entry.data
        data["dimming_profiles"] = {"room": {"entity_id": "light.room"}}
        data["dimmer_profile_refs"] = ["room"]
        data["buttons"][0]["event_actions"] = {"hold": [{"service": "light.turn_on"}]}
        before = deepcopy(data)
        assert (await flow.async_step_profile_delete({"profile_id": "room"}))["errors"]["base"] == "profile_in_use"
        assert (await flow.async_step_profile_assign({
            "button": "button_1", "profile": "profile:room", "direction": "dim"
        }))["errors"]["base"] == "invalid_dimming"
        assert data == before
        assert flow.config_entry.options == {}
        form = await flow.async_step_profile_assign()
        assert form["data_schema"]["profile"].config["translation_key"] == "profile_assignment"
        data["dimmer_profile_refs"] = []
        save(flow, await flow.async_step_profile_delete({"profile_id": "room"}))
        assert (await flow.async_step_profile_edit())["step_id"] == "profile_empty"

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
        flow.hass.states.get = lambda entity_id: object() if entity_id in ("light.room", "scene.relax") else None
        flow.hass.services = SimpleNamespace(async_services_for_domain=lambda domain: {
            "turn_on": SimpleNamespace(schema=None, supports_response=None)
        })
        save(flow, await flow.async_step_activation({"active": True}))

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
