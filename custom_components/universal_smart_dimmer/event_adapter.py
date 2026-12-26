"""Home Assistant event adapter for Universal Smart Dimmer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Callable

from .domain import (
    ButtonEventAdapter,
    EventSourceNormalizer,
    EventType,
    NormalizedButtonEvent,
)

if TYPE_CHECKING:
    from homeassistant.core import Context, Event, HomeAssistant


class HomeAssistantButtonEventAdapter:
    """Listen only to configured event types and device/source identities."""

    def __init__(
        self,
        source_normalizer: EventSourceNormalizer,
        source_name: str,
    ) -> None:
        self.source_normalizer = source_normalizer
        self.source_name = source_name
        self._base_adapter = ButtonEventAdapter()
        self._subscriptions: list[Callable[[], None]] = []

    def normalize_event(
        self,
        configured_switch_id: str,
        button_source_ids: Mapping[str, str],
        payload: Mapping[str, object],
    ) -> NormalizedButtonEvent | None:
        payload_device_id = payload.get("device_id")
        payload_switch_id = payload.get("switch_id")
        switch_id = (
            str(payload_device_id)
            if payload_device_id is not None
            else str(payload_switch_id)
            if payload_switch_id is not None
            else ""
        )
        if switch_id != configured_switch_id:
            return None

        raw_button_id = payload.get("button_id")
        if raw_button_id is None:
            raw_button_id = payload.get("subtype")
        if raw_button_id is None:
            raw_button_id = payload.get("endpoint_id")
        if raw_button_id is None:
            return None

        source_button_id = str(raw_button_id)
        button_id = button_source_ids.get(source_button_id)
        if button_id is None:
            return None

        raw_event_name = payload.get("event")
        if raw_event_name is None:
            raw_event_name = payload.get("type")
        if raw_event_name is None:
            raw_event_name = payload.get("action")
        if raw_event_name is None:
            return None

        event_type = self.source_normalizer.normalize(
            self.source_name,
            str(raw_event_name),
        )
        if event_type is None:
            event_type = self._base_adapter._aliases.get(
                str(raw_event_name).lower()
            )
        if event_type is None:
            return None

        raw_sequence = payload.get("sequence")
        sequence = raw_sequence if isinstance(raw_sequence, int) else None
        return NormalizedButtonEvent(
            switch_id=switch_id,
            button_id=button_id,
            event_type=event_type,
            sequence=sequence,
        )

    def async_subscribe(
        self,
        hass: "HomeAssistant",
        event_types: tuple[str, ...],
        callback: Callable[[NormalizedButtonEvent, Context], None],
        configured_switch_id: str,
        button_source_ids: Mapping[str, str],
    ) -> Callable[[], None]:
        active = True

        async def handle_event(event: "Event") -> None:
            if not active:
                return
            normalized = self.normalize_event(
                configured_switch_id,
                button_source_ids,
                event.data,
            )
            if normalized is not None:
                callback(normalized, event.context)

        for event_type in event_types:
            unsubscribe = hass.bus.async_listen(event_type, handle_event)
            self._subscriptions.append(unsubscribe)

        def unsubscribe_all() -> None:
            nonlocal active
            active = False
            for unsubscribe in tuple(self._subscriptions):
                unsubscribe()
            self._subscriptions.clear()

        return unsubscribe_all
