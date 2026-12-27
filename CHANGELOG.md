# Changelog

## Unreleased

- Fixed action-target validation during setup and editing on Home Assistant
  versions that removed the deprecated service target helper.
- Added an optional per-event-entity filter for the first single press shortly
  after a hold and release. A genuine fast press can also be suppressed.
- Added activation checks for configured color-temperature endpoints when
  the light reports usable Kelvin limits, and an inactive-circuit matrix hint.
- Removed the experimental Matter bus source from new configuration choices.
  Existing Matter bus configurations retain their aliases and can still be
  edited; after switching to another source they cannot be newly selected.
  Matter devices exposing Home Assistant event entities remain supported.
- Fixed event-source suggestions for entity IDs with an instance suffix after
  the button number. Ambiguous numbering is not proposed, and attempting to
  apply an empty suggestion list now shows an explanation.
- Added an editable button-count suggestion after device selection when its
  event entities form a single unambiguous numbered group. Incomplete,
  unavailable or ambiguous discovery falls back to manual selection.

### Limited live observations

On one Home Assistant 2026.12.3 setup with one switch and one Matter light, a
trailing single-press event after release could run a separate action that
reset the dimming result. The optional filter suppressed that observed event.
The light reported a 2702 K minimum, so a 2700 K endpoint was invalid for that
light.

For combined brightness and color-temperature dimming, one button-2 comparison
at a 0.5-second update interval produced a visible brightness change within
about two seconds, according to the person watching the light. Service calls
were observed during the hold, while a light state update arrived after release. Earlier
tests at other intervals produced mixed observations, including delayed visible
dimming. These individual observations do not establish the cause of the delay
or a generally optimal interval; light-state feedback and physical response
need not coincide.

## 0.1.0

- Added guided configuration of switches, event sources, button assignments,
  service actions and dimming profiles.
- Added an administrator-only button/event matrix for editing service actions.
- Added discovery of Home Assistant event entities and explicit per-entity
  mapping of advertised event names, alongside manual bus-event configuration.
- Added activation and active-edit checks for configured actions and references.
- Added the Apache License 2.0.
- Added the integration brand icon for Home Assistant and HACS surfaces.

### Known limitations

- The setup flow was exercised through Home Assistant's API and one entry
  loaded on Core 2026.12.3, but the real frontend flow and minimum supported
  version remain unverified. Broad physical-device compatibility has not been
  verified. Matter aliases are experimental.
- Arbitrary device triggers and bus payloads are not automatically discovered.
  An event during recovery from `unavailable` can be suppressed when it cannot
  be distinguished from restored state; the integration logs a warning.
- The matrix fallback editor requires JSON for advanced target and service data.

These notes describe version 0.1.0. They do not imply universal hardware
compatibility or completion of the full backlog.

### Limited live observations

On one non-production Home Assistant 2026.12.3 setup, physical gestures on
two test buttons produced these advertised event names:

| Requested physical action | Observed raw event |
| --- | --- |
| Button 1, one short press | `multi_press_1` |
| Button 1, two short presses | `multi_press_2` |
| Button 1, three short presses | `multi_press_3` |
| Button 1, hold (while still held; two attempts) | `long_press` both times |
| Button 1, release after hold (two attempts) | `long_release`, followed by `multi_press_1` both times |
| Button 2, one short press | `multi_press_1` |
| Button 2, two short presses | `multi_press_2` |
| Button 2, three presses (slow attempt) | `multi_press_1` observed; inconclusive |
| Button 2, three rapid short presses | `multi_press_3` observed |
| Button 2, hold (while still held; two attempts) | `long_press` both times |
| Button 2, release after hold (two attempts) | `long_release`, followed by `multi_press_1` both times |

These observations do not establish universal meanings for the raw event
names. A rapid three-press attempt on button 2 emitted `multi_press_3` over
Home Assistant's event stream, and the entity's current `event_type` was also
`multi_press_3`. The earlier slower attempt emitted `multi_press_1` and remains
inconclusive. Both buttons emitted a trailing `multi_press_1` after hold
release.

Two one-attempt live integration checks used button 1 with `long_press` mapped
to `hold`, `long_release` mapped to `after_hold`, and `multi_press_1` ignored.
The first started with `light.lumino` on at brightness 128 and used dim
direction; a light state update reported brightness 54 during the hold. The
second started on at brightness 54 with a temporary brighten direction; a
light state update reported brightness 128 during the hold. In both checks,
`long_press` was observed while held, then `long_release` followed by the
trailing `multi_press_1` on release. No further light state changes were
observed after release, and final state reads remained at 54 and 128
respectively. The temporary brightening setting was then restored to dim and
the entry reported loaded. The light remains on at brightness 128 after the
second check. These are single-device observations, not repeated reliability
tests or evidence for other hardware.

One separately approved timeout check started with the light on at brightness
128 and a 3-second maximum hold. After `long_press`, one light state update to
brightness 54 was observed 3.9 seconds later. The button remained held for
35.5 seconds after `long_press`; no further light state changes were observed
before or after `long_release`, which was followed by the unmapped
`multi_press_1`. The final state read was on at brightness 54. This is
state-level evidence only and does not rule out repeated service calls that
produce no state change. The Home Assistant error-log endpoint returned HTTP
404, so startup/runtime log corroboration was unavailable.

The test entry was then disabled through Home Assistant's
`config_entries/disable` API. The response reported
`require_restart=false`; the entry remained registered with state `not_loaded`
and `disabled_by=user`.

After separate approval, the supported config-entry DELETE API removed that
entry with `require_restart=false`; a follow-up query found no remaining entry
and the light remained on at brightness 54.

One separate direct light-service call requested brightness 32 but the
reported brightness after one second was 128; the light reported off only
after a delay following an off request. The cause was not established.
