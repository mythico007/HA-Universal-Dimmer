import asyncio
from types import SimpleNamespace

import pytest

from custom_components.universal_smart_dimmer import async_setup_entry, async_unload_entry
from custom_components.universal_smart_dimmer.dimming import DimmingCoordinator, color_at
from custom_components.universal_smart_dimmer.domain import (
    ConfigValidationError,
    DimmingConfig,
    EventType,
    NormalizedButtonEvent,
    create_circuit_config,
    validate_circuit_config,
)


def settings(**overrides):
    return DimmingConfig.from_dict({
        "entity_id": "light.room",
        "direction": "brighten",
        "min_brightness": 1,
        "max_brightness": 201,
        "duration": 0.5,
        "update_interval": 0.1,
        "max_hold_seconds": 1,
        **overrides,
    })


def test_color_temperature_interpolates_from_current_state_in_both_directions():
    warm_to_cool = settings(color_mode="color_temp", start_kelvin=2700, end_kelvin=6500)
    assert color_at(warm_to_cool, 101, 4600, 101) == {"color_temp_kelvin": 4600}
    assert color_at(warm_to_cool, 101, 4600, 151) == {"color_temp_kelvin": 5550}
    assert color_at(warm_to_cool, 101, 4600, 201) == {"color_temp_kelvin": 6500}
    reverse = settings(
        direction="dim", color_mode="color_temp", start_kelvin=2700, end_kelvin=6500
    )
    assert color_at(reverse, 151, 5550, 151) == {"color_temp_kelvin": 5550}
    assert color_at(reverse, 151, 5550, 1) == {"color_temp_kelvin": 2700}


def test_reversed_kelvin_endpoints_and_rgb_are_supported():
    temp = settings(color_mode="color_temp", start_kelvin=6500, end_kelvin=2700)
    assert color_at(temp, 1, 6500, 101) == {"color_temp_kelvin": 4600}
    assert color_at(temp, 1, 6500, 201) == {"color_temp_kelvin": 2700}
    rgb = settings(color_mode="rgb", start_rgb=[0, 0, 255], end_rgb=[255, 0, 0])
    assert color_at(rgb, 1, (0, 0, 255), 101) == {"rgb_color": (128, 0, 128)}
    reverse = settings(
        direction="dim", color_mode="rgb", start_rgb=[0, 0, 255], end_rgb=[255, 0, 0]
    )
    assert color_at(reverse, 101, (128, 0, 128), 101) == {"rgb_color": (128, 0, 128)}
    assert color_at(reverse, 101, (128, 0, 128), 1) == {"rgb_color": (0, 0, 255)}


@pytest.mark.parametrize("color_fields", [
    {"color_mode": "color_temp", "start_kelvin": 0, "end_kelvin": 6500},
    {"color_mode": "color_temp", "start_kelvin": True, "end_kelvin": 6500},
    {"color_mode": "color_temp", "start_kelvin": 2700},
    {"color_mode": "color_temp", "start_kelvin": 2700, "end_kelvin": 6500, "start_rgb": [0, 0, 0]},
    {"color_mode": "rgb", "start_rgb": [256, 0, 0], "end_rgb": [0, 0, 0]},
    {"color_mode": "rgb", "start_rgb": [0, 0], "end_rgb": [0, 0, 0]},
    {"color_mode": "brightness", "start_kelvin": 2700},
    {"color_mode": "unknown"},
])
def test_invalid_color_configuration_is_rejected(color_fields):
    with pytest.raises(ConfigValidationError):
        settings(**color_fields)


def test_profile_references_share_updates_and_prevent_deletion():
    data = create_circuit_config("Room", "switch.test", 2, "circuit").to_dict()
    data["dimming_profiles"] = {
        "room": {"entity_id": "light.room", "color_mode": "color_temp", "start_kelvin": 2700, "end_kelvin": 6500}
    }
    data["buttons"][0]["dimming"] = {"profile_id": "room", "direction": "brighten"}
    data["buttons"][1]["dimming"] = {"profile_id": "room", "direction": "dim"}
    circuit = validate_circuit_config(data)
    assert circuit.resolve_dimming(circuit.buttons[0]).direction == "brighten"
    assert circuit.resolve_dimming(circuit.buttons[1]).direction == "dim"
    assert validate_circuit_config(circuit.to_dict()).resolve_dimming(circuit.buttons[0]).end_kelvin == 6500
    data["dimming_profiles"]["room"]["end_kelvin"] = 6000
    updated = validate_circuit_config(data)
    assert updated.resolve_dimming(updated.buttons[0]).end_kelvin == 6000
    assert updated.resolve_dimming(updated.buttons[1]).end_kelvin == 6000
    del data["dimming_profiles"]["room"]
    with pytest.raises(ConfigValidationError, match="Unknown dimming profile"):
        validate_circuit_config(data)


class FakeStates:
    def __init__(self, attrs):
        self.state = SimpleNamespace(state="on", attributes=attrs)

    def get(self, entity_id):
        return self.state if entity_id == "light.room" else None


class FakeServices:
    def __init__(self):
        self.calls = []
        self.called = asyncio.Event()

    async def async_call(self, domain, service, data, *, target, blocking, context):
        self.calls.append((domain, service, data, target))
        self.called.set()


class FakeBus:
    def __init__(self):
        self.listeners = []

    def async_listen(self, event_type, callback):
        self.listeners.append(callback)
        return lambda: self.listeners.remove(callback)


def fake_hass(attrs):
    return SimpleNamespace(
        data={},
        states=FakeStates(attrs),
        services=FakeServices(),
        bus=FakeBus(),
        async_create_task=asyncio.create_task,
    )


@pytest.mark.parametrize("fields,attrs,color_key", [
    (
        {"color_mode": "color_temp", "start_kelvin": 2700, "end_kelvin": 6500},
        {"supported_color_modes": ["color_temp"], "brightness": 101, "color_temp_kelvin": 4600,
         "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500},
        "color_temp_kelvin",
    ),
    (
        {"color_mode": "rgb", "start_rgb": [0, 0, 255], "end_rgb": [255, 0, 0]},
        {"supported_color_modes": ["hs"], "brightness": 101, "rgb_color": [128, 0, 128]},
        "rgb_color",
    ),
])
def test_color_and_brightness_are_sent_together_via_configured_event(fields, attrs, color_key):
    async def run():
        hass = fake_hass(attrs)
        data = create_circuit_config("Room", "switch.test", 1, "id").to_dict()
        data["execution_parameters"] = {"event_source": "generic", "event_types": ["switch_event"]}
        data["buttons"][0]["source_id"] = "key_1"
        data["dimming_profiles"] = {
            "room": {"entity_id": "light.room", "duration": 0.5, "update_interval": 0.1, **fields}
        }
        data["buttons"][0]["dimming"] = {"profile_id": "room", "direction": "brighten"}
        entry = SimpleNamespace(entry_id="entry", data=data, options={})
        await async_setup_entry(hass, entry)
        payload = {"device_id": "switch.test", "button_id": "key_1"}
        await hass.bus.listeners[0](SimpleNamespace(data={**payload, "event": "hold"}, context=None))
        await asyncio.wait_for(hass.services.called.wait(), 1)
        _, _, service_data, target = hass.services.calls[0]
        assert service_data["brightness"] > 101
        assert color_key in service_data
        assert target == {"entity_id": "light.room"}
        await hass.bus.listeners[0](SimpleNamespace(data={**payload, "event": "after_hold"}, context=None))
        count = len(hass.services.calls)
        await asyncio.sleep(0.15)
        assert len(hass.services.calls) == count
        await async_unload_entry(hass, entry)

    asyncio.run(run())


@pytest.mark.parametrize("fields,attrs", [
    (
        {"color_mode": "color_temp", "start_kelvin": 1800, "end_kelvin": 6500},
        {"supported_color_modes": ["color_temp"], "brightness": 101, "color_temp_kelvin": 4600,
         "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500},
    ),
    (
        {"color_mode": "color_temp", "start_kelvin": 2700, "end_kelvin": 6500},
        {"supported_color_modes": ["brightness"], "brightness": 101},
    ),
    (
        {"color_mode": "rgb", "start_rgb": [0, 0, 255], "end_rgb": [255, 0, 0]},
        {"supported_color_modes": ["brightness"], "brightness": 101},
    ),
    (
        {"color_mode": "rgb", "start_rgb": [0, 0, 255], "end_rgb": [255, 0, 0]},
        {"supported_color_modes": ["rgb"], "brightness": 230, "rgb_color": [100, 100, 100]},
    ),
])
def test_unsupported_color_configuration_sends_no_light_command(fields, attrs, caplog):
    async def run():
        hass = fake_hass(attrs)
        manager = DimmingCoordinator(hass)
        event = NormalizedButtonEvent("switch.test", "button_1", EventType.HOLD)
        assert manager.start("entry", event, settings(**fields), None)
        await asyncio.sleep(0.05)
        assert not hass.services.calls
        manager.stop_entry("entry")

    asyncio.run(run())
    assert "Dimming failed" in caplog.text
