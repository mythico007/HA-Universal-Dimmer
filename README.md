# Universal Smart Dimmer

Universal Smart Dimmer is a custom Home Assistant integration for assigning
actions and hold-to-dim behavior to multi-button switches. It uses configured
event sources and explicit mappings rather than assuming that every
manufacturer's buttons send the same events.

![Universal Smart Dimmer](custom_components/universal_smart_dimmer/brand/icon.png)

## Features and limits

- Configure one, two or four buttons and assign ordered service actions to
  their events.
- Discover eligible Home Assistant event entities for a selected device, map
  their advertised event names explicitly, or configure bus events manually.
- Hold a button to dim or brighten one light, with an optional reusable
  brightness and color profile. Release or a safety timeout stops the hold.
- Review assignments in the options flow or edit them in an administrator-only
  sidebar matrix.

Automatic interpretation of arbitrary vendor events and device triggers,
full Home Assistant script actions, and multi-light dimming profiles are not
supported. The experimental Matter bus adapter is retained only for existing
configurations; Matter devices with Home Assistant event entities can still use
the event-entity source. The real Home Assistant frontend, minimum supported
version, and broad physical-device compatibility have not yet been verified;
see [Release readiness](#release-readiness).

## Requirements

- Home Assistant 2025.8.0 or later. This minimum is based on the upstream
  options-flow API and has not been runtime-tested. Source inspection confirms
  selected APIs, including `OptionsFlowWithReload` and `StaticPathConfig`, are
  present in [Home Assistant 2025.8.0](https://github.com/home-assistant/core/tree/2025.8.0).
- A switch that exposes usable event entities or bus events, and the ability
  to identify what its events mean before assigning actions.
- For hold-to-dim, a light that is already on and reports brightness and a
  supported dimmable color mode.
- HACS only if using the HACS installation method.

## Installation

### HACS custom repository

1. Open HACS in Home Assistant and choose **Integrations**.
2. Open **Custom repositories**, add
   `https://github.com/mythico007/HA-Universal-Dimmer`, and choose the
   **Integration** category.
3. Find **Universal Smart Dimmer** in HACS and install it. If HACS offers a
   version choice, select the intended available version.
4. Restart Home Assistant.
5. Open **Settings > Devices & services**, choose **Add integration**, and
   select **Universal Smart Dimmer**. Continue with
   [Guided setup](#guided-setup).

These steps use HACS's custom-repository route; inclusion in the HACS default
catalog is a separate process. No release has been published yet, and
installation through HACS has not been verified end to end.

### Manual installation

1. Download the intended repository revision and extract it. Back up any
   existing installation before replacing it.
2. Copy the complete `custom_components/universal_smart_dimmer` directory from
   the extracted repository into `<config>/custom_components/`.
   The resulting path must be
   `<config>/custom_components/universal_smart_dimmer/manifest.json`, not an
   extra nested `universal_smart_dimmer` directory.
3. Restart Home Assistant.
4. Open **Settings > Devices & services**, choose **Add integration**, and
   select **Universal Smart Dimmer**. Continue with
   [Guided setup](#guided-setup).

## Guided setup

The event adapter can subscribe to configured Home Assistant bus event types,
filter by switch and button source IDs, and map known event names to normalized
button events. Existing Matter bus configurations retain their preliminary
aliases, which have not been verified against real devices.

For an active circuit with event sources and actions already present in its
configuration, each event runs its enabled Home Assistant actions in order.
Action errors are logged and stop that event's list by default; setting
`continue_on_error` on an action allows the list to continue. Separate events
run independently so that a slow action cannot block release-event handling.
Running action tasks are cancelled when their configuration entry is unloaded.

### Configure events, actions and dimming

The first-setup assistant collects a draft without creating an entry. The
normalized events available for assignment are `single_press`, `double_press`,
`triple_press`, `before_hold`, `hold` and `after_hold`:

Before configuring actions, use Home Assistant's developer tools to observe
the chosen event entity's `event_type` attribute or listen to the device's bus
event type. Observe each gesture separately, including what happens after
release. Do this on a non-critical test device, and account for any existing
automations that may also react. Do not infer the meaning of raw names from
the example below; devices can behave differently.

1. Enter a name and select a Home Assistant device for event-entity discovery,
   or when its ID appears in the switch's bus events. Otherwise enter the
   matching switch ID manually (not both). On the next screen choose one,
   two or four buttons. When available event entities have one consistent,
   contiguous numbered `button` or `taste` group with matching recognized
   press events, the integration suggests its count. Additional instance
   suffixes are supported. This is a hint, not proof of the physical button
   count: verify it and change the selection if needed. Unknown, unavailable,
   disabled, ambiguous, unsupported or combined event entities may produce no
   suggestion; `-` means no suggestion and the default is two. A manual switch
   ID is not inspected. You can return to device selection from this screen.
   The chosen count cannot be changed later in this setup; existing saved
   circuits are not changed.
2. Select the event format. For **Home Assistant event entity**, the assistant
   uses `state_changed` and finds enabled, live event entities registered to
   the selected device, including a Matter device that exposes suitable event
   entities. Alternatively, select `generic` and enter the observed event bus
   types, for example `my_switch_event`.
3. Choose **Assign a button source** and select a logical button. For event
   entities choose a discovered entity, or enter its ID manually; it must still
   be an event entity registered to the selected device, for example
   `event.example_button`. For each advertised event, the following form lists
   an `event_N` field and its raw name. Explicitly choose the corresponding
   normalized event or **Ignore**. Exact normalized names are preselected for
   compatibility; other names default to **Ignore** and must not be assigned
   until their meaning has been verified on that device. If the device stops
   advertising a previously mapped event, it is marked `(!)` and retained
   until explicitly removed. Otherwise, choose a logical button and enter its bus
   source ID.
   The button selection and source forms show the current assignments. For
   event entities, after mapping one button you can opt to suggest sources for
   the other buttons using that mapping. Review the proposed sources **and**
   copied event meanings, then explicitly confirm them; leaving confirmation
   off saves only the current button. Suggestions require entity IDs with a
   uniquely identifiable numbered segment corresponding to the logical button
   number, the same surrounding text (including any instance suffix), unique
   candidates, identical advertised event sets, and a template mapping with
   no retained unadvertised events. If no unambiguous suggestions are found,
   leave the apply option off to save the current button, then assign other
   sources individually. Already assigned buttons and sources with saved
   mappings are never overwritten. Numbering and
   matching event names do not prove physical button order or event meaning:
   verify each on the device before confirming. Bus-event sources have no
   automatic suggestions and must be assigned individually.
   Entities already assigned to another button are omitted from the source
   list. To move one, select **Return to button selection without saving this
   edit**, choose the currently assigned button and use **Clear this button's
   assignment** first. Then select the desired button and assign the source.
   Returning discards the current source edit, not the previously saved setup
   draft or existing options. When editing an active circuit, clearing a
   source needed by an action or dimming may require explicitly saving the
   circuit inactive before it can be reassigned.
   Repeat for each button. For bus events the ID must match the payload's `button_id`,
   `subtype`, or `endpoint_id`; the payload's `device_id` (or `switch_id` when
   no `device_id` is present) must match the switch ID entered during setup.
   For bus events, use Home Assistant's developer event tools to inspect the
   actual payload. Event-entity updates require a changed timestamp and a known
   event type; entity restoration and recovery from `unavailable` are ignored
   to avoid replaying a previous press. Home Assistant replaces the timestamp
   with `unavailable` and omits the last event attributes while unavailable,
   so the recovery state alone cannot reliably distinguish a restored event
   from a new press. Such ambiguous recognized events are logged as warnings;
   a first press that coincides with recovery can consequently be missed.
   On the tested device, `multi_press_1` was also emitted after `long_release`.
   These are separate raw events: if both are mapped, the latter is treated as
   `single_press` too and may run an action that changes the dimming result.
   For event entities verified to emit this trailing event, the mapping form
   offers an opt-in filter per source. After an observed `hold` and
   `after_hold` from that source, it ignores the first normalized
   `single_press` within one second. A genuine rapid press in that window can
   also be ignored; subsequent presses are not filtered by that release.
   The filter is off by default and is not copied to suggested sources, so
   enable it separately for each affected source. Alternatively, leave
   `multi_press_1` as **Ignore** when configuring hold-to-dim, but that also
   prevents its normal single-press action. This filter is for event entities,
   not generic or Matter bus events.
   Choose **Continue to actions** when the required button sources are assigned.
4. Choose **Assign actions**, select a button and normalized event, and use the
   action editor to add and reorder service actions, for example `light.turn_on`
   targeting `light.example_lamp`, or `scene.turn_on` with its target. Actions
   may be disabled or configured to continue on error. To remove one action,
   select **Select an action to remove**, choose it, and confirm the removal.
   This changes only the draft; submit the action editor afterward to save.
   Returning without confirmation retains the action. Removing saved actions
   directly in the editor also requires confirmation when the list is shorter.
   Repeat for other events, or choose **Continue to dimming** without adding
   actions.
5. Optionally configure direct dimming or create and assign reusable profiles.
   Choose **Assign direct dimming**, select a button, direction and color mode,
   then select an existing light such as `light.example_lamp` and its parameters.
   The assistant creates an independent assignment and replaces any profile
   assigned to that button. **Advanced dimming (JSON)** remains available for
   profile references, removal with `null`, and direct settings such as:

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
   Defaults are shown above, not recommendations for every device. The
   `update_interval` is the delay between dimming updates, including before
   the first update; actual service and device response can take longer. The
   interval controls update frequency, not the configured full-range
   `duration`. A button cannot combine dimming with enabled
   `hold` actions. Release (`after_hold`) stops the associated dimming
   automatically. For a device verified to emit `long_press` and
   `long_release` for a hold, map those raw events to `hold` and `after_hold`
   respectively. If it also emits `multi_press_1` after release, leave that
   event ignored, or enable the optional post-hold filter described above.
6. Choose **Review configuration**, return to edit the switch, sources,
   actions or dimming as needed, then choose **Validate and save**. Changing
   the button count requires restarting setup. Select whether the entry should
   be active after saving. Assigned actions and dimming require a matching
   button source; live services,
   registered service schemas and referenced targets are checked without
   executing actions. Until the final confirmation no entry is created; a
   cancelled flow loses its draft.

### Manage assignments

After setup, open the integration's **Configure** button under
**Settings > Devices & services** to use the same editors. Changes to a saved
entry retain other assignments and reload the integration.

Existing configurations with the experimental `matter` bus source continue
to use their saved event types, button sources and Matter aliases; they are not
silently converted. Their event-source editor labels this choice **Matter bus
(legacy only)** and allows it to be retained or edited. It is not available for
new configurations or after switching that circuit to another source and
saving. Changing sources does not translate event meanings or button IDs:
verify and update them before activation. In particular, a generic bus source
does not apply the Matter-specific aliases. Back up the configuration before
switching if you may need to restore the previous source.

The action editor accepts service calls only, not device actions, automation
building blocks, response variables, or templates. Unsupported fields are
rejected rather than discarded, even though Home Assistant's action editor
offers those action types. Existing assignments with unsupported fields or
templates require explicit replacement confirmation; review the editor contents
before confirming. The advanced dimming and profile editors still use JSON.
The form checks the action service format and duplicate source IDs when saving.

Use **Button assignments** to see a button/event table and select an assignment
for editing in the options flow. Individual actions can be removed using the
confirmed draft workflow above. If another editor changes the same assignment,
your draft is retained but cannot overwrite it; copy any needed edits before
explicitly reloading the current assignment. Administrators can also open **Universal
Smart Dimmer** in the sidebar for a clickable button/event matrix and edit an
assignment directly. An inactive circuit is marked in the matrix; its button
presses do not execute actions or dimming until it is activated in the options.
The matrix uses Home Assistant's action selector when it
is already loaded; otherwise its built-in service editor supports ordering,
entities, and JSON for advanced target fields and service data. Only supported
service actions can be saved. Existing unsupported actions must be reviewed
and explicitly replaced in the options flow. If another editor changes the
same assignment, the matrix rejects the save and offers to discard the draft
and reload. Matrix saves validate the configuration but do not run the live
reference checks described below when the circuit is inactive. For an active
circuit, the matrix rejects saves that fail those checks and retains the edit;
deactivate in the options flow to save a draft with unresolved references.

In the options action editor, **Run a test without
saving** actually executes enabled service calls; it does not save the draft.
Check the Home Assistant logs if a test fails. To enable a saved circuit,
choose **Configure > Activate or deactivate**, select **Active**, and submit.
An inactive circuit retains its configuration but does not execute button
actions or dimming. Deactivation stops active holds when the entry reloads. Before
activation, the integration checks assigned lights, configured color-temperature
endpoints against available lamp limits, enabled service
availability, registered service schemas and referenced entities, devices,
areas, floors and labels without executing actions. They also check assigned
button sources and discovered event-entity capabilities. Disabled actions are
not checked. Deactivation is always allowed. An invalid edit to an active
configuration can be saved as an inactive draft or discarded. These checks do not verify manually
entered switch identifiers, live event delivery, physical devices, service
permissions, runtime state or device-specific service behavior. Subsequent
Home Assistant changes can still make an action fail; Home Assistant
also validates service data when it runs. The integration does not continuously
revalidate or automatically deactivate an already-active circuit.

To edit an action in the sidebar matrix:

1. As an administrator, open **Universal Smart Dimmer** in the sidebar and
   select the circuit if more than one is available.
2. Select the cell for the button and event to change. Add, remove or reorder
   supported service actions and review their targets and data.
3. Select **Save** to apply the assignment, or **Cancel** to discard it. If a
   conflicting edit is reported, reload and review the assignment before
   entering your changes again.

The matrix edits action assignments, not the event-source mapping or dimming
settings; use **Configure** for those.

### Hold-to-dim behavior

The light must already be on, report a valid brightness, and advertise a
dimmable color mode. Only one hold at a time may control a light across
integration entries; other lights remain independent. A timeout ends a hold
even if release is missing. After a timeout or a conflicting hold, a release
is required before the same button can start another hold. Stops prevent new
dimming commands, but cannot undo a command already handed to Home Assistant
or guarantee when a physical lamp stops responding. Events without sequence
identifiers cannot distinguish every delayed release from a new hold.

For an initial check, use a non-critical light and a known safe brightness,
keep the matching release mapped, and briefly hold and release the button
while observing the light. Stop if the result is unexpected; deactivate the
circuit if necessary. A safety timeout is a fallback, not proof that a
physical light has stopped. **Run a test without saving** executes service
actions, so use it only after checking their targets and intended effects.

### Reusable color profiles

Select **Manage dimming profiles** to create, edit, assign, remove or delete
profiles using native selectors. One profile can be assigned to several
buttons with independent directions; edits apply to all of them after reload.
Referenced profiles cannot be deleted. Each profile currently targets one
light. **Dimming profiles** remains available as an advanced JSON editor:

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

In **Advanced dimming (JSON)**, assign it to one button with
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
temperature mode additionally requires reported Kelvin limits and both
endpoints inside those limits. Inspect the light entity's
`min_color_temp_kelvin` and `max_color_temp_kelvin` attributes in Home
Assistant's **Developer tools > States**; use the actual values for that
light, not the example's `2700` and `6500`. For example, a light reporting a
minimum of 2702 K cannot use 2700 K as an endpoint. Activation and active
configuration edits check endpoints when valid limits are available; missing
or incomplete capability information can still prevent dimming at runtime.
For a color profile, the current brightness must be within the configured
brightness range. The current light color and remaining capabilities are
checked when the hold starts; unsupported or incomplete state is logged and
no dimming command is sent.

Discovery of arbitrary device triggers and bus payloads, automatic
interpretation of vendor event names, full Home Assistant script actions,
public dimmer actions, multi-light profiles, and broad hardware compatibility
validation are not implemented.

## Implementation and backlog status

The configuration schema is version `1`: each circuit has a switch, activation
state, execution parameters and a dynamic set of button assignments. Legacy
A/B configurations without `schema_version` can be migrated to `button_1` and
`button_2`; unsupported or malformed legacy data is rejected.

This summarizes the listed stories only; it is not a claim that the full
backlog or these entire sprints are complete.

- **US-034, US-058, US-085:** Guided source/action configuration and checks
  for duplicate button IDs, incompatible hold actions and live references are
  implemented for supported service actions. Event-entity discovery offers
  advertised names for explicit per-entity mapping; arbitrary device-trigger
  discovery and complete runtime/device capability validation remain open.
- **US-066–073:** The native setup flow has switch selection, compatible event
  entity discovery and manual event and button sources, ordered actions, dimming profiles, conflict checks and a
  review/validation step. Home Assistant's device registry supplies the device
  selector, but it does not supply the event-bus payloads this integration
  consumes. Device automation trigger discovery returns integration-specific
  trigger configurations, not a generic bus event and button mapping; these
  triggers are not attached by the current adapter. Bus event names and source
  IDs therefore remain manual. The setup and mapping flow was exercised
  through Home Assistant's API on Core 2026.12.3 and one entry loaded; the real
  frontend flow remains untested. Event-entity recovery can suppress a new
  press when it is indistinguishable from a restored event. Discovery is not
  complete.
- **US-035, US-074–077, US-080–081:** Native options editors, an admin-only
  clickable button/event matrix with direct action editing, explicit action
  tests and activation are implemented. The matrix's native-selector and
  fallback paths have browser tests with Home Assistant doubles; the panel and
  its accessibility remain unverified in a running Home Assistant frontend.
  Advanced fields in the fallback editor and some profile operations use JSON.
- **US-044–047, US-083, US-086–089:** Migration and listener cleanup have
  automated tests using doubles. On Core 2026.12.3, one test entry was created,
  loaded, exercised, disabled/unloaded, and removed through supported APIs.
  This does not verify migration of an existing entry or listener cleanup
  under concurrent events.
- **US-048–051, US-090:** Apache-2.0 has been selected and its license text is
  included. Minimum-supported-version compatibility, broad physical-device
  compatibility, and hardware timing remain unverified. HACS/Hassfest must
  pass on the intended release revision; a default-catalog listing is separate.

## Troubleshooting

- If nothing happens, check that the integration is loaded and the circuit is
  active under **Configure > Activate or deactivate**. An inactive circuit
  keeps its assignments but does not react. Resolve any issues listed when
  activating it; validation does not prove that physical events are delivered.
- If no events arrive, check the bus event type and payload using Home
  Assistant's developer event tools. The device/switch ID and button source ID
  must match the configured values. Explicitly map the advertised event entity
  names to verified meanings; arbitrary bus events are not automatically discovered.
- If an event entity is missing from discovery, check that it is enabled,
  registered to the selected device, has a live state and advertises event
  types. A manual entity ID must satisfy the same conditions.
- If an action fails, check the Home Assistant log for the service and target.
  Active edits are checked, but external changes can invalidate a saved circuit.
- If dimming does not start, verify that the light is on and reports brightness
  and the selected color mode. Observe the actual button events and verify
  that the held gesture maps to `hold` and its release maps to `after_hold`.
  Check both Kelvin endpoints against the light's reported limits as described
  above, and check the log for dimming errors. After a timeout or conflicting
  hold, release the button before trying again.
- If the light changes during a hold but resets after release, check for a
  separate trailing single-press event and its action. Verify the event on the
  device before ignoring it or enabling the per-source post-hold filter; a
  genuine quick press can also be suppressed.
- If visible dimming starts late or continues briefly after release, compare
  the physical gesture, observed hold/release events, `light.turn_on` service
  calls, and light state updates. State updates can lag the actual light, and
  a service call alone does not prove when the physical light changed. Check
  other automations and Home Assistant logs too. In the dimming assistant or
  assigned profile, try an appropriate `update_interval` on a non-critical
  light: shorter intervals allow more frequent updates, while longer intervals
  delay the first update and generally send fewer commands. Device and network
  behavior can dominate either choice; observe the light and do not assume one
  interval is best for every device. Profile changes affect every assigned button.
  Commands already handed to Home Assistant can complete after release.
- If the sidebar matrix cannot be opened, check that the integration is loaded
  and the user is an administrator. Its behavior in the real Home Assistant
  frontend remains unverified.

## Developer notes

`event_adapter.py` filters bus events and maps source names to normalized button
events. `domain.py` validates versioned circuits and models button state;
`actions.py` dispatches service calls in order. `dimming.py` coordinates holds,
per-light writes and timeout cancellation. Setup registers listeners, while
unload removes listeners and awaits cancellation of hold tasks. A service call
already handed to Home Assistant can still finish after a hold stops.

Legacy A/B configurations are validated and converted to schema version 1 before
setup; unsupported or conflicting legacy data aborts migration without updating
the entry. The migrated data and options are persisted together. Runtime hold
state is not persisted.

Run the local tests with `python -m pytest -q`. The tests use Home Assistant API
doubles and, when Edge or Chrome/Chromium is available, a headless browser for
the matrix. The browser test is skipped if no supported browser is found. They
do not establish compatibility with a running Home Assistant instance or its
frontend. On one test setup, physical gestures produced `multi_press_1`,
`multi_press_2`, `multi_press_3`, `long_press`, and `long_release`; the raw
observations and their limits are recorded in `CHANGELOG.md`. In particular,
`multi_press_1` was observed after hold release and its meaning is not inferred.
An automated integration test with Home Assistant doubles verifies explicit
`long_press`/`long_release` mapping and ignores an unmapped trailing event. One
live test entry used that mapping on a single device: a hold dimmed a test
light from brightness 128 to 54, and a separate temporary brightening
test moved it from 54 to 128. Both releases were followed by `multi_press_1`,
which was left unmapped; no further light state changes were observed after
release. This is limited evidence for one device and one light, not a guarantee
for other hardware or Home Assistant installations.
One timeout check kept the button held 35.5 seconds after `long_press` with a
3-second maximum: one light update to brightness 54 was observed 3.9 seconds
after `long_press`, with no further light state changes through release. This
state observation does not rule out repeated service calls that leave brightness
unchanged.

## Release readiness

The manifest contains the integration version, and HACS metadata and an
HACS/Hassfest workflow are present. Require both remote validation jobs to pass
on the exact release revision; local tests do not substitute. Before
publication, validate the UI and lifecycle in a supported Home Assistant
runtime and measure behavior on representative devices. [Version 0.1.0
notes](CHANGELOG.md) describe the current work. Automated tests do not establish
broad hardware compatibility; see the limited, single-device observations in
`CHANGELOG.md`. No release is implied by the tests or live checks.

The project license names mythico007 with a `Copyright 2026` notice. Follow
the exact [HACS and release checklist](docs/RELEASE_CHECKLIST.md) before
publishing.

## License

This project is licensed under the [Apache License 2.0](LICENSE). A copy is
also included in the integration directory for HACS installations.
