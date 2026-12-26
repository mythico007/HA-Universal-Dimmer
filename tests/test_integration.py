import json
from pathlib import Path

from custom_components.universal_smart_dimmer.const import (
    CONFIG_VERSION,
    SUPPORTED_BUTTON_COUNTS,
)
from custom_components.universal_smart_dimmer.domain import EventSourceNormalizer
from custom_components.universal_smart_dimmer.event_adapter import (
    HomeAssistantButtonEventAdapter,
)


ROOT = Path(__file__).resolve().parents[1]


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
