"""Admin-only matrix API and panel registration."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .actions import stored_actions
from .const import DOMAIN
from .domain import EventType, validate_circuit_config
from .validation import activation_issues

PANEL_PATH = "universal-smart-dimmer"
PANEL_URL = "/universal_smart_dimmer/matrix.js"


class MatrixError(ValueError):
    """A safe, user-correctable matrix operation failure."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _entry_data(entry: Any) -> dict[str, Any]:
    try:
        data = deepcopy(dict(entry.options.get("circuit", entry.data)))
        if "schema_version" not in data:
            raise MatrixError("legacy_config")
        validate_circuit_config(data)
    except MatrixError:
        raise
    except (ValueError, TypeError):
        raise MatrixError("invalid_config") from None
    return data


def matrix_snapshot(hass: Any) -> list[dict[str, Any]]:
    """Return current persisted assignments without silently hiding bad entries."""
    entries = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        item: dict[str, Any] = {"entry_id": entry.entry_id, "title": entry.title}
        try:
            data = _entry_data(entry)
        except MatrixError as err:
            item["error"] = err.code
        else:
            for button in data["buttons"]:
                unsupported = []
                for event, actions in button.get("event_actions", {}).items():
                    try:
                        stored_actions(actions)
                    except (ValueError, TypeError):
                        unsupported.append(event)
                button["_unsupported_events"] = unsupported
            item["buttons"] = data["buttons"]
            item["disabled"] = bool(entry.disabled_by)
            item["active"] = data.get("active", True)
        entries.append(item)
    return entries


def save_assignment(
    hass: Any, entry_id: str, button_id: str, event: str,
    expected_actions: list[Any], actions: list[Any],
) -> None:
    """Compare and replace exactly one assignment, preserving other options."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise MatrixError("not_found")
    if entry.disabled_by:
        raise MatrixError("disabled")
    data = _entry_data(entry)
    try:
        event_type = EventType.from_value(event)
    except ValueError:
        raise MatrixError("invalid_event") from None
    button = next((item for item in data["buttons"] if item["button_id"] == button_id), None)
    if button is None:
        raise MatrixError("not_found")
    mappings = button.setdefault("event_actions", {})
    current = mappings.get(event, [])
    if current != expected_actions:
        raise MatrixError("conflict")
    try:
        stored_actions(current)
    except (ValueError, TypeError):
        raise MatrixError("unsupported_existing") from None
    try:
        updated_actions = stored_actions(actions)
        if button.get("available_events") and event_type.value not in button["available_events"] and any(
            action.get("enabled", True) for action in updated_actions
        ):
            raise MatrixError("unsupported_event")
        mappings[event] = updated_actions
        validate_circuit_config(data)
    except MatrixError:
        raise
    except (ValueError, TypeError):
        raise MatrixError("invalid_actions") from None
    if data.get("active", True) and any(activation_issues(hass, data).values()):
        raise MatrixError("invalid_references")
    options = dict(entry.options)
    options["circuit"] = data
    if hass.config_entries.async_update_entry(entry, options=options):
        hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_setup_matrix(hass: Any) -> None:
    """Register one static file and admin-only WebSocket commands."""
    import voluptuous as vol
    from homeassistant.components import websocket_api
    from homeassistant.components.http import StaticPathConfig

    @websocket_api.require_admin
    @websocket_api.websocket_command({"type": f"{DOMAIN}/matrix/list"})
    def list_matrix(hass: Any, connection: Any, msg: dict[str, Any]) -> None:
        connection.send_result(msg["id"], matrix_snapshot(hass))

    @websocket_api.require_admin
    @websocket_api.websocket_command({
        "type": f"{DOMAIN}/matrix/save",
        vol.Required("entry_id"): str,
        vol.Required("button_id"): str,
        vol.Required("event"): str,
        vol.Required("expected_actions"): list,
        vol.Required("actions"): list,
    })
    def save_matrix(hass: Any, connection: Any, msg: dict[str, Any]) -> None:
        try:
            save_assignment(
                hass, msg["entry_id"], msg["button_id"], msg["event"],
                msg["expected_actions"], msg["actions"],
            )
        except MatrixError as err:
            connection.send_error(msg["id"], err.code, err.code)
        else:
            connection.send_result(msg["id"])

    await hass.http.async_register_static_paths([
        StaticPathConfig(PANEL_URL, str(Path(__file__).parent / "matrix.js"), False)
    ])
    websocket_api.async_register_command(hass, list_matrix)
    websocket_api.async_register_command(hass, save_matrix)
    hass.data[DOMAIN]["_matrix"] = {"visible": False}


async def async_show_matrix(hass: Any) -> None:
    """Expose the panel without disrupting entry reloads."""
    from homeassistant.components import panel_custom

    state = hass.data[DOMAIN]["_matrix"]
    if state["visible"]:
        return
    await panel_custom.async_register_panel(
        hass, frontend_url_path=PANEL_PATH, webcomponent_name="universal-smart-dimmer-matrix",
        sidebar_title="Universal Smart Dimmer", sidebar_icon="mdi:gesture-tap-button",
        js_url=PANEL_URL, require_admin=True,
    )
    state["visible"] = True


def hide_matrix(hass: Any) -> None:
    """Remove the panel when its last entry is deleted."""
    from homeassistant.components import frontend

    state = hass.data[DOMAIN]["_matrix"]
    if state["visible"]:
        frontend.async_remove_panel(hass, PANEL_PATH)
        state["visible"] = False
