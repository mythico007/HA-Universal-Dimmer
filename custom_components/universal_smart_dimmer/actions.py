"""Execute configured Home Assistant actions for a button event."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from .domain import ActionConfig, CircuitConfig, NormalizedButtonEvent

if TYPE_CHECKING:
    from homeassistant.core import Context, HomeAssistant

_LOGGER = logging.getLogger(__name__)


def contains_template(value: Any) -> bool:
    if isinstance(value, str):
        return any(marker in value for marker in ("{{", "{%", "{#"))
    if isinstance(value, dict):
        return any(contains_template(key) or contains_template(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(contains_template(item) for item in value)
    return False


def selector_actions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = deepcopy(actions)
    for action in result:
        if "action" not in action:
            action["action"] = action.pop("service")
    return result


def stored_actions(actions: Any) -> list[dict[str, Any]]:
    if not isinstance(actions, list):
        raise ValueError("Actions must be a list")
    result = []
    for item in actions:
        if not isinstance(item, dict) or set(item) - {
            "action", "service", "target", "data", "enabled", "continue_on_error",
            "alias", "metadata",
        }:
            raise ValueError("Unsupported action fields")
        if ("action" in item) == ("service" in item):
            raise ValueError("Exactly one action service is required")
        action = deepcopy(item)
        if "action" in action:
            action["service"] = action.pop("action")
        if contains_template(action.get("target", {})) or contains_template(action.get("data", {})):
            raise ValueError("Templates are not supported")
        ActionConfig.from_dict(action)
        result.append(action)
    return result


class HomeAssistantActionDispatcher:
    """Run each configured action in order, independently for each event."""

    def __init__(self, hass: HomeAssistant, circuit: CircuitConfig) -> None:
        self._hass = hass
        self._circuit = circuit
        self._buttons = {button.button_id: button for button in circuit.buttons}

    async def dispatch_event(
        self, event: NormalizedButtonEvent, context: Context | None = None
    ) -> None:
        if not self._circuit.active or event.switch_id != self._circuit.switch_id:
            return
        button = self._buttons.get(event.button_id)
        if button is None:
            return
        await self.execute_actions(button.event_actions.get(event.event_type, ()), event, context)

    async def execute_actions(
        self,
        actions: Sequence[ActionConfig],
        event: NormalizedButtonEvent,
        context: Context | None = None,
    ) -> bool:
        """Execute a sequence and report whether every enabled action succeeded."""
        succeeded = True
        for action in actions:
            if not action.enabled:
                continue
            try:
                await self._execute(action, context)
            except Exception:
                succeeded = False
                _LOGGER.exception(
                    "Action %s failed for circuit %s, button %s, event %s",
                    action.service,
                    self._circuit.circuit_id,
                    event.button_id,
                    event.event_type.value,
                )
                if not action.continue_on_error:
                    break
        return succeeded

    async def _execute(self, action: ActionConfig, context: Context | None) -> None:
        domain, service = action.service.split(".", 1)
        await self._hass.services.async_call(
            domain,
            service,
            dict(action.data),
            target=dict(action.target),
            blocking=True,
            context=context,
        )
