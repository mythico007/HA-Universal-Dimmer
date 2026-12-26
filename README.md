# HA-Universal-Dimmer

A Home Assistant integration for customizable multi-button switches, flexible actions, and smooth brightness and color dimming.

## HACS installation

1. Open HACS in Home Assistant.
2. Open **Integrations**.
3. Choose **Custom repositories** from HACS.
4. Add `https://github.com/mythico007/HA-Universal-Dimmer` as an **Integration**.
5. Install **Universal Smart Dimmer**.
6. Restart Home Assistant.
7. Open **Settings > Devices & services**, choose **Add integration**, and select **Universal Smart Dimmer**.

The repository root contains `hacs.json`, and the integration is located at `custom_components/universal_smart_dimmer/`.

## Sprint 1 - Architecture and data model

The repository now contains the foundation for an installable custom integration:

- `custom_components/universal_smart_dimmer/`: Home Assistant integration, setup/unload lifecycle and config flow.
- `domain.py`: Vendor-independent normalized event model, dynamic button model, state-transition model and configuration classes.
- `tests/`: Focused tests for the sprint increment.

The current configuration schema is version `1`. Each circuit has an ID, switch ID, activation state, execution parameters, dimmer profile references and a dynamic list of buttons. One, two and four buttons are accepted. Each button has independent event-to-action mappings.

The normalized event types are `single_press`, `double_press`, `triple_press`, `before_hold`, `hold` and `after_hold`. Unknown event names are ignored by the event adapter.

Legacy A/B configurations without `schema_version` can be migrated to dynamic `button_1`/`button_2` IDs. Unsupported legacy fields or malformed mappings are rejected rather than silently deleted.

## Current functionality and limitations

The event adapter can subscribe to configured Home Assistant bus event types,
filter by switch and button source IDs, and map known event names to normalized
button events. Matter aliases are preliminary and have not been verified
against real devices.

For an active circuit with event sources and actions already present in its
configuration, each event runs its enabled Home Assistant actions in order.
Action errors are logged and stop that event's list by default; setting
`continue_on_error` on an action allows the list to continue. Separate events
run independently so that a slow action cannot block release-event handling.
Running action tasks are cancelled when their configuration entry is unloaded.

**The setup flow does not yet configure event sources, physical button
assignments, or actions.** Consequently, a newly created circuit does not yet
react to a switch without additional configuration support. Automatic device
discovery, action editing, public dimmer actions, real light dimming and
hold-to-dim safety handling are not implemented. Do not rely on the current
controller or sequence filter for controlling real dimming operations.
