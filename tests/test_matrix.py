"""Tests for safe matrix reads and writes."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from custom_components.universal_smart_dimmer.const import DOMAIN
from custom_components.universal_smart_dimmer import async_remove_entry, async_unload_entry
from custom_components.universal_smart_dimmer.domain import create_circuit_config
from custom_components.universal_smart_dimmer.matrix import (
    MatrixError,
    async_setup_matrix,
    async_show_matrix,
    hide_matrix,
    matrix_snapshot,
    save_assignment,
)


@pytest.fixture
def matrix_hass():
    entry = SimpleNamespace(
        entry_id="entry", title="Room", domain=DOMAIN, disabled_by=None,
        data=create_circuit_config("Room", "switch.room", 2, "circuit").to_dict(),
        options={"other": "preserved"},
    )
    entry.data["active"] = False
    entries = {entry.entry_id: entry}
    reloads = []

    def update(candidate, *, options):
        if candidate.options == options:
            return False
        candidate.options = options
        return True

    manager = SimpleNamespace(
        async_entries=lambda domain: [item for item in entries.values() if item.domain == domain],
        async_get_entry=lambda entry_id: entries.get(entry_id),
        async_update_entry=update,
        async_schedule_reload=reloads.append,
    )
    hass = SimpleNamespace(config_entries=manager, data={DOMAIN: {"_matrix": {"visible": False}}})
    return hass, entry, entries, reloads


def test_matrix_snapshot_preserves_data_and_reports_bad_entries(matrix_hass):
    hass, entry, entries, _ = matrix_hass
    entry.data["buttons"][0]["event_actions"]["single_press"] = [{
        "service": "light.turn_on", "unsupported": "preserve"
    }]
    entries["bad"] = SimpleNamespace(
        entry_id="bad", title="Old", domain=DOMAIN, disabled_by=None,
        data={"switch_id": "old"}, options={},
    )
    before = deepcopy(entry.data)
    snapshot = matrix_snapshot(hass)
    assert snapshot[0]["buttons"][0]["_unsupported_events"] == ["single_press"]
    assert snapshot[0]["active"] is False
    assert snapshot[1]["error"] == "legacy_config"
    assert entry.data == before


def test_matrix_snapshot_uses_current_options_for_circuit_activation(matrix_hass):
    hass, entry, _, _ = matrix_hass
    active_data = deepcopy(entry.data)
    active_data["active"] = True
    entry.options["circuit"] = active_data
    assert matrix_snapshot(hass)[0]["active"] is True
    assert entry.data["active"] is False


def test_matrix_saves_one_assignment_and_preserves_concurrent_unrelated_changes(matrix_hass):
    hass, entry, _, reloads = matrix_hass
    entry.data["buttons"][1]["event_actions"]["hold"] = [{"service": "light.turn_off"}]
    actions = [{"action": "light.turn_on", "target": {"entity_id": "light.room"},
                "data": {"brightness": 100}, "metadata": {"source": "test"}}]
    save_assignment(hass, "entry", "button_1", "single_press", [], actions)
    saved = entry.options["circuit"]
    assert saved["buttons"][0]["event_actions"]["single_press"][0] == {
        "service": "light.turn_on", "target": {"entity_id": "light.room"},
        "data": {"brightness": 100}, "metadata": {"source": "test"},
    }
    assert saved["buttons"][1]["event_actions"]["hold"] == [{"service": "light.turn_off"}]
    assert entry.options["other"] == "preserved"
    assert reloads == ["entry"]
    with pytest.raises(MatrixError, match="conflict"):
        save_assignment(hass, "entry", "button_1", "single_press", [], [])
    assert reloads == ["entry"]
    assert entry.options["circuit"] == saved


@pytest.mark.parametrize(("old", "new", "button_changes", "event", "expected"), [
    ([{"service": "light.turn_on", "unsupported": "field"}], [], {}, "single_press", "unsupported_existing"),
    ([], [{"action": "light.turn_on", "data": {"x": "{{ value }}"}}], {}, "single_press", "invalid_actions"),
    ([], [{"action": "light.turn_on"}], {"dimming": {"entity_id": "light.room", "direction": "dim"}},
     "hold", "invalid_actions"),
    ([], [{"action": "light.turn_on"}], {"available_events": ["single_press"]}, "hold", "unsupported_event"),
    ([], [], {}, "bad_event", "invalid_event"),
])
def test_matrix_rejects_invalid_edits_without_mutation(matrix_hass, old, new, button_changes, event, expected):
    hass, entry, _, reloads = matrix_hass
    entry.data["buttons"][0].update(button_changes)
    if event != "bad_event":
        entry.data["buttons"][0]["event_actions"][event] = old
    before = deepcopy(entry.data)
    with pytest.raises(MatrixError, match=expected):
        save_assignment(hass, "entry", "button_1", event, old, new)
    assert entry.data == before
    assert entry.options == {"other": "preserved"}
    assert reloads == []


def test_matrix_refuses_unknown_and_disabled_entries(matrix_hass):
    hass, entry, _, _ = matrix_hass
    with pytest.raises(MatrixError, match="not_found"):
        save_assignment(hass, "missing", "button_1", "hold", [], [])
    entry.disabled_by = "user"
    with pytest.raises(MatrixError, match="disabled"):
        save_assignment(hass, "entry", "button_1", "hold", [], [])


def test_panel_registration_and_removal_are_idempotent(matrix_hass, monkeypatch):
    async def run():
        hass, _, _, _ = matrix_hass
        calls = []

        async def register(hass, **kwargs):
            calls.append(("register", kwargs))

        from types import ModuleType
        import sys
        component = ModuleType("homeassistant.components")
        component.panel_custom = SimpleNamespace(async_register_panel=register)
        component.frontend = SimpleNamespace(async_remove_panel=lambda hass, path: calls.append(("remove", path)))
        monkeypatch.setitem(sys.modules, "homeassistant", ModuleType("homeassistant"))
        monkeypatch.setitem(sys.modules, "homeassistant.components", component)
        await async_show_matrix(hass)
        await async_show_matrix(hass)
        hide_matrix(hass)
        hide_matrix(hass)
        assert len(calls) == 2
        assert calls[0][1]["require_admin"] is True
        assert calls[1] == ("remove", "universal-smart-dimmer")

    asyncio.run(run())


def test_panel_stays_open_during_reload_and_closes_after_last_deletion(matrix_hass, monkeypatch):
    async def run():
        from types import ModuleType
        import sys

        hass, entry, entries, _ = matrix_hass
        calls = []
        component = ModuleType("homeassistant.components")
        component.frontend = SimpleNamespace(async_remove_panel=lambda hass, path: calls.append(path))
        monkeypatch.setitem(sys.modules, "homeassistant", ModuleType("homeassistant"))
        monkeypatch.setitem(sys.modules, "homeassistant.components", component)

        async def stop(_entry_id):
            return None

        hass.data[DOMAIN]["_matrix"]["visible"] = True
        hass.data[DOMAIN]["_dimming_coordinator"] = SimpleNamespace(async_stop_entry=stop)
        hass.data[DOMAIN][entry.entry_id] = {"subscriptions": [], "tasks": set()}
        await async_unload_entry(hass, entry)
        assert calls == []
        other = SimpleNamespace(entry_id="other", title="Other", domain=DOMAIN)
        entries["other"] = other
        await async_remove_entry(hass, entry)
        assert calls == []
        del entries["other"]
        await async_remove_entry(hass, entry)
        assert calls == ["universal-smart-dimmer"]

    asyncio.run(run())


def test_websocket_commands_require_admin_and_return_validation_errors(matrix_hass, monkeypatch):
    async def run():
        from functools import wraps
        from types import ModuleType
        import sys

        hass, _, _, _ = matrix_hass
        registered = []
        static_paths = []
        hass.http = SimpleNamespace(async_register_static_paths=lambda paths: record_paths(paths))

        async def record_paths(paths):
            static_paths.extend(paths)

        def admin(handler):
            @wraps(handler)
            def wrapper(hass, connection, msg):
                if not connection.admin:
                    connection.send_error(msg["id"], "unauthorized", "unauthorized")
                    return
                handler(hass, connection, msg)
            return wrapper

        websocket = SimpleNamespace(
            require_admin=admin, websocket_command=lambda schema: lambda handler: handler,
            async_register_command=lambda hass, handler: registered.append(handler),
        )
        vol = ModuleType("voluptuous")
        vol.Required = lambda key: key
        homeassistant = ModuleType("homeassistant")
        components = ModuleType("homeassistant.components")
        components.websocket_api = websocket
        http = ModuleType("homeassistant.components.http")
        http.StaticPathConfig = lambda url, path, cache: (url, path, cache)
        for name, value in {
            "voluptuous": vol, "homeassistant": homeassistant,
            "homeassistant.components": components, "homeassistant.components.http": http,
        }.items():
            monkeypatch.setitem(sys.modules, name, value)
        await async_setup_matrix(hass)
        assert len(registered) == 2
        assert static_paths[0][0] == "/universal_smart_dimmer/matrix.js"
        assert static_paths[0][2] is False
        replies = []
        conn = SimpleNamespace(
            admin=False, send_error=lambda *args: replies.append(("error", args)),
            send_result=lambda *args: replies.append(("result", args)),
        )
        registered[0](hass, conn, {"id": 1})
        registered[1](hass, conn, {"id": 2})
        assert [reply[1][1] for reply in replies] == ["unauthorized", "unauthorized"]
        conn.admin = True
        registered[0](hass, conn, {"id": 3})
        assert replies[-1][0] == "result"
        registered[1](hass, conn, {
            "id": 4, "entry_id": "missing", "button_id": "button_1", "event": "hold",
            "expected_actions": [], "actions": [],
        })
        assert replies[-1][1][1] == "not_found"

    asyncio.run(run())
