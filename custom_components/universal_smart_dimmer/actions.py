"""Execute configured Home Assistant actions for a button event."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .domain import ActionConfig, CircuitConfig, NormalizedButtonEvent

if TYPE_CHECKING:
    from homeassistant.core import Context, HomeAssistant

_LOGGER = logging.getLogger(__name__)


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
        for action in button.event_actions.get(event.event_type, ()):
            if not action.enabled:
                continue
            try:
                await self._execute(action, context)
            except Exception:
                _LOGGER.exception(
                    "Action %s failed for circuit %s, button %s, event %s",
                    action.service,
                    self._circuit.circuit_id,
                    event.button_id,
                    event.event_type.value,
                )
                if not action.continue_on_error:
                    return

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
