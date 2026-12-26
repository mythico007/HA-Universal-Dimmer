from custom_components.universal_smart_dimmer.domain import (
    ActionConfig,
    ButtonEventAdapter,
    ConcurrentPressPolicy,
    ConfigValidationError,
    DimmerController,
    DimmerState,
    EventType,
    EventSequencer,
    EventSourceNormalizer,
    PhysicalButton,
    PhysicalButtonDiscovery,
    create_circuit_config,
    migrate_legacy_config,
    validate_circuit_config,
)


def test_create_circuit_supports_four_independent_buttons():
    circuit = create_circuit_config("Wohnzimmer", "switch.test", 4)

    assert len(circuit.buttons) == 4
    assert len({button.button_id for button in circuit.buttons}) == 4
    assert circuit.schema_version == 1


def test_normalized_event_adapter_accepts_only_known_events():
    adapter = ButtonEventAdapter()

    event = adapter.normalize("switch.test", "button_1", "single_press")
    unknown = adapter.normalize("switch.test", "button_1", "gesture_unknown")

    assert event is not None
    assert event.event_type == EventType.SINGLE_PRESS
    assert unknown is None


def test_each_four_button_event_is_distinguishable():
    adapter = ButtonEventAdapter()
    events = [
        adapter.normalize("switch.test", f"button_{button}", event.value)
        for button in range(1, 5)
        for event in EventType
    ]

    assert all(event is not None for event in events)
    assert len(
        {
            (event.switch_id, event.button_id, event.event_type)
            for event in events
            if event is not None
        }
    ) == 24


def test_configuration_supports_multiple_actions_per_event():
    circuit = create_circuit_config("Test", "switch.test", 2)
    data = circuit.to_dict()
    data["buttons"][0]["event_actions"] = {
        "single_press": [
            {
                "service": "light.turn_on",
                "target": {"entity_id": "light.one"},
            },
            {
                "service": "scene.turn_on",
                "target": {"entity_id": "scene.evening"},
            },
        ]
    }

    validated = validate_circuit_config(data)
    actions = validated.buttons[0].event_actions[EventType.SINGLE_PRESS]

    assert len(actions) == 2
    assert actions[0].service == "light.turn_on"
    assert actions[1].service == "scene.turn_on"


def test_validation_rejects_duplicate_button_ids():
    circuit = create_circuit_config("Test", "switch.test", 2)
    data = circuit.to_dict()
    data["buttons"][1]["button_id"] = data["buttons"][0]["button_id"]

    try:
        validate_circuit_config(data)
    except ConfigValidationError as err:
        assert "unique" in str(err)
    else:
        raise AssertionError("Duplicate button IDs must be rejected")


def test_validation_rejects_unknown_schema_version():
    circuit = create_circuit_config("Test", "switch.test", 2)
    data = circuit.to_dict()
    data["schema_version"] = 999

    try:
        validate_circuit_config(data)
    except ConfigValidationError as err:
        assert "Unsupported configuration version" in str(err)
    else:
        raise AssertionError("Unknown configuration versions must be rejected")


def test_legacy_a_b_config_migrates_without_dropping_actions():
    legacy = {
        "id": "legacy-circuit",
        "name": "Legacy",
        "switch_id": "switch.test",
        "buttons": {"A": {"name": "Heller"}, "B": {"name": "Dunkler"}},
        "event_mappings": {
            "A": {"single_press": [{"service": "light.turn_on"}]},
            "B": {"hold": [{"service": "light.turn_off"}]},
        },
        "dimmer_profile_refs": ["profile.default"],
    }

    migrated = migrate_legacy_config(legacy)

    assert migrated.schema_version == 1
    assert [button.name for button in migrated.buttons] == ["Heller", "Dunkler"]
    assert (
        migrated.buttons[0].event_actions[EventType.SINGLE_PRESS][0].service
        == "light.turn_on"
    )


def test_legacy_migration_rejects_unknown_fields():
    try:
        migrate_legacy_config(
            {
                "name": "Legacy",
                "switch_id": "switch.test",
                "buttons": {"A": {}, "B": {}},
                "unknown_data": {"must_not": "be_deleted"},
            }
        )
    except ConfigValidationError as err:
        assert "unsupported fields" in str(err)
    else:
        raise AssertionError("Unknown legacy fields must not be silently dropped")


def test_controller_reuses_hold_button_and_stops_only_matching_after_hold():
    controller = DimmerController("circuit.test")
    adapter = ButtonEventAdapter()
    hold = adapter.normalize("switch.test", "button_1", "hold")
    repeated_hold = adapter.normalize("switch.test", "button_1", "hold", 2)
    wrong_release = adapter.normalize("switch.test", "button_2", "after_hold")
    release = adapter.normalize("switch.test", "button_1", "after_hold", 3)

    assert hold is not None
    assert controller.start(hold)
    assert repeated_hold is not None
    assert not controller.start(repeated_hold)
    assert wrong_release is not None
    assert not controller.stop(wrong_release)
    assert release is not None
    assert controller.stop(release)
    assert controller.state == DimmerState.IDLE

def test_event_sequencer_rejects_repeated_hold_and_stale_release():
    adapter = ButtonEventAdapter()
    sequencer = EventSequencer()
    hold = adapter.normalize("switch.test", "button_1", "hold", 5)
    repeated = adapter.normalize("switch.test", "button_1", "hold", 5)
    stale_release = adapter.normalize("switch.test", "button_1", "after_hold", 4)

    assert hold is not None
    assert repeated is not None
    assert stale_release is not None
    assert sequencer.accept(hold)
    assert not sequencer.accept(repeated)
    assert not sequencer.accept(stale_release)


def test_controller_supports_concurrent_press_policies():
    adapter = ButtonEventAdapter()
    first = adapter.normalize("switch.test", "button_1", "hold")
    second = adapter.normalize("switch.test", "button_2", "hold")

    first_wins = DimmerController(
        "circuit.test",
        concurrent_policy=ConcurrentPressPolicy.FIRST_WINS,
    )
    assert first is not None and second is not None
    assert first_wins.start(first)
    assert not first_wins.start(second)
    assert first_wins.active_button_id == "button_1"

    last_wins = DimmerController(
        "circuit.test",
        concurrent_policy=ConcurrentPressPolicy.LAST_WINS,
    )
    assert last_wins.start(first)
    assert last_wins.start(second)
    assert last_wins.active_button_id == "button_2"


def test_physical_button_discovery_allows_correction_and_is_unique():
    discovered = (
        PhysicalButton("source_1", "Oben links"),
        PhysicalButton("source_2", "Unten links"),
    )
    discovery = PhysicalButtonDiscovery()

    result = discovery.discover(discovered, 4)

    assert [button.assigned_button_id for button in result] == [
        "button_1",
        "button_2",
    ]

    try:
        discovery.discover(
            (
                PhysicalButton("source_1", "Taste 1", assigned_button_id="button_1"),
                PhysicalButton("source_2", "Taste 2", assigned_button_id="button_1"),
            ),
            4,
        )
    except ConfigValidationError as err:
        assert "unique" in str(err)
    else:
        raise AssertionError("Duplicate physical assignments must be rejected")


def test_vendor_source_normalizer_maps_explicit_matter_events():
    normalizer = EventSourceNormalizer()
    normalizer.register_source(
        "matter",
        {
            "initial_press": EventType.SINGLE_PRESS,
            "double_press": EventType.DOUBLE_PRESS,
            "long_press": EventType.HOLD,
            "long_release": EventType.AFTER_HOLD,
        },
    )

    assert normalizer.normalize("matter", "initial_press") == EventType.SINGLE_PRESS
    assert normalizer.normalize("matter", "double_press") == EventType.DOUBLE_PRESS
    assert normalizer.normalize("matter", "unknown_gesture") is None
