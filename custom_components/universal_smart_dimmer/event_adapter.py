"""Home Assistant event adapter for Universal Smart Dimmer."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import logging
import time
from typing import TYPE_CHECKING, Callable

from .domain import (
    ButtonEventAdapter,
    EventSourceNormalizer,
    EventType,
    NormalizedButtonEvent,
)

if TYPE_CHECKING:
    from homeassistant.core import Context, Event, HomeAssistant

_LOGGER = logging.getLogger(__name__)


class HomeAssistantButtonEventAdapter:
    """Listen only to configured event types and device/source identities."""

    def __init__(
        self,
        source_normalizer: EventSourceNormalizer,
        source_name: str,
        event_entity_mappings: Mapping[str, Mapping[str, str] | None] | None = None,
        suppress_after_hold: set[str] | None = None,
    ) -> None:
        self.source_normalizer = source_normalizer
        self.source_name = source_name
        self._event_entity_mappings = event_entity_mappings or {}
        self._suppress_after_hold = suppress_after_hold or set()
        self._held_entities: set[str] = set()
        self._released_at: dict[str, float] = {}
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
            if self.source_name == "event_entity":
                normalized = self._normalize_entity_event(event.data, configured_switch_id, button_source_ids)
            else:
                normalized = self.normalize_event(configured_switch_id, button_source_ids, event.data)
            if normalized is not None:
                callback(normalized, event.context)

        try:
            for event_type in event_types:
                unsubscribe = hass.bus.async_listen(event_type, handle_event)
                self._subscriptions.append(unsubscribe)
        except Exception:
            for unsubscribe in tuple(self._subscriptions):
                unsubscribe()
            self._subscriptions.clear()
            raise

        def unsubscribe_all() -> None:
            nonlocal active
            active = False
            self._held_entities.clear()
            self._released_at.clear()
            for unsubscribe in tuple(self._subscriptions):
                unsubscribe()
            self._subscriptions.clear()

        return unsubscribe_all

    def _normalize_entity_event(
        self, payload: Mapping[str, object], switch_id: str,
        button_source_ids: Mapping[str, str],
    ) -> NormalizedButtonEvent | None:
        entity_id = payload.get("entity_id")
        button_id = button_source_ids.get(entity_id) if isinstance(entity_id, str) else None
        if not button_id:
            return None
        old = payload.get("old_state")
        new = payload.get("new_state")
        if entity_id in self._suppress_after_hold and (
            old is None or new is None
            or new.state in ("unknown", "unavailable") or old.state == "unavailable"
        ):
            self._held_entities.discard(entity_id)
            self._released_at.pop(entity_id, None)
        if old is None or new is None:
            return None
        if new.state in ("unknown", "unavailable") or old.state == new.state:
            return None
        try:
            datetime.fromisoformat(new.state)
            raw_event = new.attributes.get("event_type")
            if not isinstance(raw_event, str):
                return None
            mapping = self._event_entity_mappings.get(entity_id)
            normalized = raw_event if mapping is None else mapping.get(raw_event)
            event_type = EventType(normalized)
        except (ValueError, TypeError):
            return None
        if old.state == "unavailable":
            _LOGGER.warning(
                "Ignored ambiguous event entity recovery for %s: the event could be "
                "a restored event or a new press during recovery",
                entity_id,
            )
            return None
        if entity_id in self._suppress_after_hold:
            if event_type == EventType.HOLD:
                self._held_entities.add(entity_id)
                self._released_at.pop(entity_id, None)
            elif event_type == EventType.AFTER_HOLD:
                if entity_id in self._held_entities:
                    self._released_at[entity_id] = time.monotonic()
                else:
                    self._released_at.pop(entity_id, None)
                self._held_entities.discard(entity_id)
            elif event_type == EventType.SINGLE_PRESS:
                released_at = self._released_at.pop(entity_id, None)
                if released_at is not None and time.monotonic() - released_at <= 1.0:
                    return None
        return NormalizedButtonEvent(switch_id=switch_id, button_id=button_id, event_type=event_type)
