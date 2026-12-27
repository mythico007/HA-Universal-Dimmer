import json
import struct
from pathlib import Path

import pytest

from custom_components.universal_smart_dimmer.const import (
    CONFIG_VERSION,
    SUPPORTED_BUTTON_COUNTS,
)
from custom_components.universal_smart_dimmer import CONFIG_SCHEMA
from custom_components.universal_smart_dimmer.domain import EventSourceNormalizer
from custom_components.universal_smart_dimmer.event_adapter import (
    HomeAssistantButtonEventAdapter,
)


ROOT = Path(__file__).resolve().parents[1]


def test_integration_is_config_entry_only():
    assert CONFIG_SCHEMA == ("entry_only", "universal_smart_dimmer")


def test_hacs_package_includes_the_repository_license():
    assert (ROOT / "LICENSE").read_bytes() == (
        ROOT / "custom_components" / "universal_smart_dimmer" / "LICENSE"
    ).read_bytes()


def test_brand_icon_has_hassfest_dimensions():
    icon = ROOT / "custom_components" / "universal_smart_dimmer" / "brand" / "icon.png"
    data = icon.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (256, 256)


def test_manifest_is_loadable():
    manifest = json.loads(
        (ROOT / "custom_components" / "universal_smart_dimmer" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )

    assert manifest["domain"] == "universal_smart_dimmer"
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "device"


def test_sprint_constants_define_supported_button_counts():
    assert CONFIG_VERSION == 1
    assert SUPPORTED_BUTTON_COUNTS == (1, 2, 4)


@pytest.mark.parametrize(
    "relative_path",
    ["strings.json", "translations/en.json", "translations/de.json"],
)
def test_options_translations_are_at_the_home_assistant_root(relative_path):
    root = ROOT / "custom_components" / "universal_smart_dimmer"
    translations = json.loads((root / relative_path).read_text(encoding="utf-8"))
    assert "options" not in translations["config"]["step"]["user"]
    options = translations["options"]
    assert set(options["step"]["init"]["menu_options"]) == {
        "source", "button", "overview", "action", "guided_dimming", "dimming", "profile_manager", "profiles", "activation"
    }
    assert {"button_source", "action_list", "dimming_settings"} <= set(options["step"])
    assert {"invalid_input", "invalid_actions", "invalid_dimming", "invalid_profiles"} <= set(options["error"])
    assert "unsupported_existing_actions" in options["error"]
    assert "replace_unsupported" in options["step"]["action_list"]["data"]
    config = translations["config"]
    shared = {
        "source", "button", "button_source", "event_entity_mapping", "action", "action_list", "action_test_success",
        "guided_dimming", "guided_dimming_mode", "guided_dimming_settings", "profile_create",
        "profile_edit", "profile_empty", "profile_mode", "profile_settings", "profile_assign", "profile_delete",
    }
    assert all(config["step"][step] == options["step"][step] for step in shared)
    assert set(config["step"]["setup_review"]["menu_options"]) == {
        "setup_finish", "setup_switch", "setup_source", "setup_buttons", "setup_actions", "setup_dimming"
    }
    assert set(options["error"]) <= set(config["error"])
    assert set(translations["selector"]["event_source"]["options"]) == {"generic", "matter", "event_entity"}
    assert set(translations["selector"]["event_type"]["options"]) == {
        "single_press", "double_press", "triple_press", "before_hold", "hold", "after_hold"
    }


def test_ha_event_adapter_rejects_foreign_devices_and_maps_configured_buttons():
    normalizer = EventSourceNormalizer()
    normalizer.register_source(
        "matter",
        {
            "initial_press": "single_press",
            "long_press": "hold",
            "long_release": "after_hold",
        },
    )
    adapter = HomeAssistantButtonEventAdapter(normalizer, "matter")
    button_sources = {"1": "button_1", "2": "button_2"}

    event = adapter.normalize_event(
        "switch.test",
        button_sources,
        {
            "device_id": "switch.test",
            "subtype": "1",
            "event": "initial_press",
        },
    )
    foreign = adapter.normalize_event(
        "switch.test",
        button_sources,
        {
            "device_id": "switch.other",
            "subtype": "1",
            "event": "initial_press",
        },
    )

    assert event is not None
    assert event.button_id == "button_1"
    assert event.event_type.value == "single_press"
    assert foreign is None


def test_partial_subscription_failure_removes_previous_listeners():
    class Bus:
        def __init__(self):
            self.listeners = []

        def async_listen(self, event_type, callback):
            if event_type == "bad":
                raise RuntimeError("listen failed")
            self.listeners.append(callback)
            return lambda: self.listeners.remove(callback)

    from types import SimpleNamespace

    bus = Bus()
    adapter = HomeAssistantButtonEventAdapter(EventSourceNormalizer(), "generic")
    with pytest.raises(RuntimeError, match="listen failed"):
        adapter.async_subscribe(SimpleNamespace(bus=bus), ("good", "bad"), lambda *_: None, "switch", {})
    assert bus.listeners == []


def test_event_entity_subscription_filters_restores_and_unknown_events():
    import asyncio
    from types import SimpleNamespace

    async def run():
        listeners = []
        results = []
        bus = SimpleNamespace(async_listen=lambda event_type, callback: (
            listeners.append(callback) or (lambda: listeners.remove(callback))
        ))
        adapter = HomeAssistantButtonEventAdapter(EventSourceNormalizer(), "event_entity")
        unsubscribe = adapter.async_subscribe(
            SimpleNamespace(bus=bus), ("state_changed",),
            lambda event, context: results.append((event, context)), "device123",
            {"event.left": "button_1"},
        )
        context = object()
        def state(value, event):
            return SimpleNamespace(state=value, attributes={"event_type": event})
        async def send(old, new, entity="event.left"):
            await listeners[0](SimpleNamespace(data={
                "entity_id": entity, "old_state": old, "new_state": new
            }, context=context))
        await send(None, state("2025-08-01T10:00:00+00:00", "single_press"))
        await send(state("unavailable", None), state("2025-08-01T10:00:00+00:00", "single_press"))
        await send(state("unknown", None), state("2025-08-01T10:00:00+00:00", "single_press"))
        await send(state("unknown", None), state("2025-08-01T10:00:00+00:00", "vendor_event"))
        await send(state("unknown", None), state("2025-08-01T10:00:00+00:00", "single_press"), "event.other")
        await send(state("unknown", None), state("invalid", "single_press"))
        await send(state("2025-08-01T10:00:00+00:00", "single_press"),
                   state("2025-08-01T10:00:00+00:00", "hold"))
        assert len(results) == 1
        assert results[0][0].button_id == "button_1"
        assert results[0][0].event_type.value == "single_press"
        assert results[0][1] is context
        unsubscribe()
        assert not listeners

    asyncio.run(run())


def test_ambiguous_event_entity_recovery_warns_without_replaying(caplog):
    from types import SimpleNamespace

    adapter = HomeAssistantButtonEventAdapter(EventSourceNormalizer(), "event_entity")
    previous = SimpleNamespace(state="unavailable", attributes={"event_types": ["single_press"]})
    recovered = SimpleNamespace(
        state="2025-08-01T10:00:00.123+00:00",
        attributes={"event_type": "single_press", "event_types": ["single_press"]},
    )
    payload = {"entity_id": "event.left", "old_state": previous, "new_state": recovered}
    # A restored event and a fresh press can produce these same visible states.
    for _ in range(2):
        assert adapter._normalize_entity_event(payload, "device123", {"event.left": "button_1"}) is None
    assert len(caplog.records) == 2
    assert all("Ignored ambiguous event entity recovery for event.left" in record.message
               for record in caplog.records)
    caplog.clear()
    later = SimpleNamespace(
        state="2025-08-01T10:00:01.123+00:00",
        attributes={"event_type": "single_press"},
    )
    event = adapter._normalize_entity_event(
        {"entity_id": "event.left", "old_state": recovered, "new_state": later},
        "device123", {"event.left": "button_1"},
    )
    assert event is not None
    assert event.event_type.value == "single_press"
    assert not caplog.records
    recovered.attributes["event_type"] = "unrecognized"
    assert adapter._normalize_entity_event(payload, "device123", {"event.left": "button_1"}) is None
    assert not caplog.records


def test_event_entity_dispatch_requires_configured_vendor_mapping():
    from types import SimpleNamespace

    adapter = HomeAssistantButtonEventAdapter(
        EventSourceNormalizer(), "event_entity",
        {"event.left": {"multi_press_1": "single_press"}, "event.right": {}},
    )
    before = SimpleNamespace(state="unknown", attributes={})
    def convert(entity_id, raw):
        state = SimpleNamespace(state="2026-01-01T00:00:00+00:00", attributes={"event_type": raw})
        return adapter._normalize_entity_event(
            {"entity_id": entity_id, "old_state": before, "new_state": state},
            "device", {"event.left": "button_1", "event.right": "button_2", "event.old": "button_3"},
        )
    event = convert("event.left", "multi_press_1")
    assert event is not None
    assert event.button_id == "button_1"
    assert event.event_type.value == "single_press"
    assert convert("event.left", "multi_press_2") is None
    assert convert("event.left", "single_press") is None
    assert convert("event.right", "single_press") is None
    assert convert("event.old", "single_press").button_id == "button_3"


def test_post_hold_single_filter_is_opt_in_per_entity_and_expires(monkeypatch):
    from types import SimpleNamespace

    now = [100.0]
    monkeypatch.setattr("custom_components.universal_smart_dimmer.event_adapter.time.monotonic", lambda: now[0])
    mapping = {"press": "single_press", "hold": "hold", "release": "after_hold"}
    adapter = HomeAssistantButtonEventAdapter(
        EventSourceNormalizer(), "event_entity",
        {"event.left": mapping, "event.right": mapping}, {"event.left"},
    )
    sources = {"event.left": "button_1", "event.right": "button_2"}
    counter = 0

    def send(entity, raw, old_state="unknown"):
        nonlocal counter
        counter += 1
        return adapter._normalize_entity_event({
            "entity_id": entity,
            "old_state": SimpleNamespace(state=old_state),
            "new_state": SimpleNamespace(
                state=f"2026-01-01T00:00:{counter:02}+00:00",
                attributes={"event_type": raw},
            ),
        }, "device", sources)

    assert send("event.left", "press").event_type.value == "single_press"
    assert send("event.left", "release").event_type.value == "after_hold"
    assert send("event.left", "press").event_type.value == "single_press"
    assert send("event.left", "hold").event_type.value == "hold"
    assert send("event.right", "hold").event_type.value == "hold"
    assert send("event.left", "release").event_type.value == "after_hold"
    assert send("event.right", "release").event_type.value == "after_hold"
    now[0] += 0.25
    assert send("event.right", "press").event_type.value == "single_press"
    assert send("event.left", "press") is None
    assert send("event.left", "press").event_type.value == "single_press"
    send("event.left", "hold")
    send("event.left", "release")
    now[0] += 1.01
    assert send("event.left", "press").event_type.value == "single_press"
    send("event.left", "hold")
    send("event.left", "release")
    assert send("event.left", "press", old_state="unavailable") is None
    assert send("event.left", "press").event_type.value == "single_press"
