# HA-Universal-Dimmer

A Home Assistant integration for customizable multi-button switches, flexible actions, and smooth brightness and color dimming.

## Sprint 1 - Architecture and data model

The repository now contains the foundation for an installable custom integration:

- `custom_components/universal_smart_dimmer/`: Home Assistant integration, setup/unload lifecycle and config flow.
- `domain.py`: Vendor-independent normalized event model, dynamic button model, state-transition model and configuration classes.
- `tests/`: Focused tests for the sprint increment.

The current configuration schema is version `1`. Each circuit has an ID, switch ID, activation state, execution parameters, dimmer profile references and a dynamic list of buttons. One, two and four buttons are accepted. Each button has independent event-to-action mappings.

The normalized event types are `single_press`, `double_press`, `triple_press`, `before_hold`, `hold` and `after_hold`. Unknown event names are ignored by the event adapter.

Legacy A/B configurations without `schema_version` can be migrated to dynamic `button_1`/`button_2` IDs. Unsupported legacy fields or malformed mappings are rejected rather than silently deleted.

## Boundaries of the current increment

This increment provides architecture, data validation and integration setup. Physical device discovery, Matter/vendor adapters, graphical configuration, action execution, dimming transitions and UI remain future sprints. It also keeps all runtime controller state per Home Assistant config entry.

## Sprint 2 - Tasterereignisse

The event layer now provides:

- a sequence-aware hold/release filter that rejects repeated holds and stale releases;
- first-wins, last-wins and stop-all policies for simultaneous holds;
- a configured Home Assistant event subscription adapter that rejects foreign devices;
- an explicit source normalization registry for generic and Matter event names;
- physical-button discovery and corrected source-to-logical-button assignments.

The adapter does not discover devices automatically. It requires a configured switch ID, configured source event types and an explicit mapping from source button IDs to logical `button_1` IDs and later. Unsupported vendor gestures return no normalized event. It also keeps all runtime controller state per Home Assistant config entry.
