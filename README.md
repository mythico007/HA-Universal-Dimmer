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

### Configure events and actions

During setup, select a Home Assistant device if its device ID appears in the
switch's events, or enter the matching switch ID manually (not both). Then open
the integration's **Configure** button under
**Settings > Devices & services**:

1. Select **Event source** and add one or more Home Assistant event bus types,
   for example `my_switch_event`. Select `generic` for the six
   normalized event names listed above. The `matter` aliases are experimental.
2. Select **Button source**, choose a logical button, and enter its source ID.
   Repeat for each button. The ID must match the event payload's `button_id`,
   `subtype`, or `endpoint_id`; the payload's `device_id` (or `switch_id` when
   no `device_id` is present) must match the switch ID entered during setup.
   Use Home Assistant's developer event tools to inspect the actual payload.
3. Select **Button event actions**, choose a button and event, then use the
   action editor to add and reorder service actions, for example `light.turn_on`
   and `scene.turn_on`, with their targets and data. Actions may be disabled or
   configured to continue on error. Remove all actions to clear the assignment.
   Existing service actions and other button assignments are retained.
   The integration reloads after changes.
4. For continuous dimming, select **Hold dimming**, choose a button, and enter
   an assignment such as:

   ```json
   {
     "entity_id": "light.living_room",
     "direction": "brighten",
     "duration": 10,
     "min_brightness": 1,
     "max_brightness": 255,
     "update_interval": 0.2,
     "max_hold_seconds": 30
   }
   ```

   Use `dim` for decreasing brightness and `null` to remove the assignment.
   Times are seconds; `duration` describes the full range from minimum to
   maximum brightness, so a partial range takes proportionally less time.
   Defaults are shown above. A button cannot combine dimming with enabled
   `hold` actions. Release (`after_hold`) stops the associated dimming
   automatically.

The action editor accepts service calls only, not device actions, automation
building blocks, response variables, or templates. Unsupported fields are
rejected rather than discarded, even though Home Assistant's action editor
offers those action types. Existing assignments with unsupported fields or
templates require explicit replacement confirmation; review the editor contents
before confirming. Dimming and profile settings still use JSON.
The form checks the action service format and duplicate source IDs. Home
Assistant validates service-specific parameters when an action runs; service
availability and target existence are not checked when saving.

The light must already be on, report a valid brightness, and advertise a
dimmable color mode. Only one hold at a time may control a light across
integration entries; other lights remain independent. A timeout ends a hold
even if release is missing. After a timeout or a conflicting hold, a release
is required before the same button can start another hold. Stops prevent new
dimming commands, but cannot undo a command already handed to Home Assistant
or guarantee when a physical lamp stops responding. Events without sequence
identifiers cannot distinguish every delayed release from a new hold.

### Reusable color profiles

Select **Dimming profiles** to define profiles shared by buttons in the same
circuit. Each profile currently targets one light. For example:

```json
{
  "living_room": {
    "entity_id": "light.living_room",
    "duration": 10,
    "color_mode": "color_temp",
    "start_kelvin": 2700,
    "end_kelvin": 6500
  }
}
```

In **Hold dimming**, assign it to one button with
`{"profile_id":"living_room","direction":"brighten"}` and to another with
`{"profile_id":"living_room","direction":"dim"}`. Changing the profile applies
to both after reload; a profile assigned to a button cannot be deleted.

For RGB, use `"color_mode":"rgb"`, `"start_rgb":[0,0,255]`, and
`"end_rgb":[255,0,0]`. Endpoints correspond to minimum and maximum brightness;
Kelvin endpoints may be in either order. The current light color is used as the
starting point, then interpolated toward the endpoint for the hold direction.
This avoids an intentional color jump when reversing direction, even if the
current color is not on the configured profile.

The light must report a supported color mode and its current color. Color
temperature mode additionally requires reported Kelvin limits and endpoints
inside those limits. For a color profile, the current brightness must be
within the configured brightness range. Unsupported or incomplete light state
is logged and no dimming command is sent. Device capabilities are checked when
the hold starts, not when the profile is saved.

Automatic event discovery, full Home Assistant script actions, public dimmer actions,
multi-light profiles, and hardware compatibility validation are not implemented.
