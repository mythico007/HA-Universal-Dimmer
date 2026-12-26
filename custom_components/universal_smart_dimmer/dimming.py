"""Time-based hold dimming with per-light coordination."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING

from .domain import DimmingConfig, NormalizedButtonEvent

if TYPE_CHECKING:
    from homeassistant.core import Context, HomeAssistant

_LOGGER = logging.getLogger(__name__)
_DIMMABLE_MODES = frozenset(
    {"brightness", "color_temp", "hs", "xy", "rgb", "rgbw", "rgbww", "white"}
)
_RGB_MODES = frozenset({"hs", "xy", "rgb", "rgbw", "rgbww"})
Owner = tuple[str, str]
Color = int | tuple[int, int, int] | None


def brightness_at(config: DimmingConfig, initial: int, elapsed: float) -> int:
    """Return a clamped, time-based brightness independent of update interval."""
    initial = max(config.min_brightness, min(config.max_brightness, initial))
    sign = 1 if config.direction == "brighten" else -1
    distance = (config.max_brightness - config.min_brightness) * max(0.0, elapsed) / config.duration
    return round(max(config.min_brightness, min(config.max_brightness, initial + sign * distance)))


def color_at(
    config: DimmingConfig, initial_brightness: int, initial_color: Color, brightness: int
) -> dict[str, object]:
    """Interpolate from the observed color to the appropriate profile endpoint."""
    destination = config.max_brightness if config.direction == "brighten" else config.min_brightness
    denominator = destination - initial_brightness
    fraction = 0.0 if denominator == 0 else max(
        0.0, min(1.0, (brightness - initial_brightness) / denominator)
    )
    if config.color_mode == "color_temp":
        target = config.end_kelvin if config.direction == "brighten" else config.start_kelvin
        if not isinstance(initial_color, int) or target is None:
            raise ValueError("Missing color temperature")
        return {"color_temp_kelvin": round(initial_color + (target - initial_color) * fraction)}
    if config.color_mode == "rgb":
        target = config.end_rgb if config.direction == "brighten" else config.start_rgb
        if not isinstance(initial_color, tuple) or target is None:
            raise ValueError("Missing RGB color")
        return {"rgb_color": tuple(
            round(start + (end - start) * fraction)
            for start, end in zip(initial_color, target, strict=True)
        )}
    return {}


@dataclass
class _Hold:
    owner: Owner
    config: DimmingConfig
    sequence: int | None
    context: Context | None
    task: asyncio.Task[None] | None = None
    timeout: asyncio.TimerHandle | None = None


class DimmingCoordinator:
    """Coordinate holds across all entries sharing the same light."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._holds: dict[str, _Hold] = {}
        self._blocked: set[Owner] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._writes: set[asyncio.Task[bool]] = set()

    def start(
        self,
        entry_id: str,
        event: NormalizedButtonEvent,
        config: DimmingConfig,
        context: Context | None,
    ) -> bool:
        owner = (entry_id, event.button_id)
        if owner in self._blocked or any(hold.owner == owner for hold in self._holds.values()):
            return False
        if config.entity_id in self._holds:
            _LOGGER.warning("Light %s already has an active dimming hold", config.entity_id)
            self._blocked.add(owner)
            return False
        hold = _Hold(owner, config, event.sequence, context)
        self._holds[config.entity_id] = hold
        loop = asyncio.get_running_loop()
        hold.timeout = loop.call_later(config.max_hold_seconds, self._timeout, hold)
        hold.task = self._hass.async_create_task(self._run(hold))
        return True

    def release(self, entry_id: str, event: NormalizedButtonEvent) -> None:
        owner = (entry_id, event.button_id)
        for hold in tuple(self._holds.values()):
            if hold.owner != owner:
                continue
            if (
                hold.sequence is not None
                and event.sequence is not None
                and event.sequence < hold.sequence
            ):
                return
            self._end(hold)
        self._blocked.discard(owner)

    def stop_entry(self, entry_id: str) -> None:
        for hold in tuple(self._holds.values()):
            if hold.owner[0] == entry_id:
                self._end(hold)
        self._blocked = {owner for owner in self._blocked if owner[0] != entry_id}

    async def async_stop_entry(self, entry_id: str) -> None:
        tasks = tuple(
            hold.task for hold in self._holds.values()
            if hold.owner[0] == entry_id and hold.task is not None
        )
        self.stop_entry(entry_id)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _active(self, hold: _Hold) -> bool:
        return self._holds.get(hold.config.entity_id) is hold

    def _end(self, hold: _Hold, *, block: bool = False) -> None:
        if not self._active(hold):
            return
        del self._holds[hold.config.entity_id]
        if block:
            self._blocked.add(hold.owner)
        if hold.timeout is not None:
            hold.timeout.cancel()
        if hold.task is not None and hold.task is not asyncio.current_task():
            hold.task.cancel()

    def _timeout(self, hold: _Hold) -> None:
        if self._active(hold):
            _LOGGER.warning("Dimming hold timed out for %s", hold.config.entity_id)
            self._end(hold, block=True)

    def _snapshot(self, config: DimmingConfig) -> tuple[int, Color]:
        entity_id = config.entity_id
        state = self._hass.states.get(entity_id)
        if state is None or state.state != "on":
            raise ValueError(f"{entity_id} must be available and on")
        modes = state.attributes.get("supported_color_modes")
        if not isinstance(modes, (list, tuple, set, frozenset)) or not _DIMMABLE_MODES.intersection(modes):
            raise ValueError(f"{entity_id} does not advertise brightness support")
        brightness = state.attributes.get("brightness")
        if type(brightness) is not int or not 1 <= brightness <= 255:
            raise ValueError(f"{entity_id} has no valid brightness")
        if config.color_mode == "color_temp":
            minimum = state.attributes.get("min_color_temp_kelvin")
            maximum = state.attributes.get("max_color_temp_kelvin")
            current = state.attributes.get("color_temp_kelvin")
            if (
                "color_temp" not in modes
                or type(minimum) is not int
                or type(maximum) is not int
                or minimum > maximum
                or type(current) is not int
                or not minimum <= current <= maximum
            ):
                raise ValueError(f"{entity_id} has no usable color temperature or Kelvin limits")
            if (
                config.start_kelvin is None
                or config.end_kelvin is None
                or not minimum <= config.start_kelvin <= maximum
                or not minimum <= config.end_kelvin <= maximum
            ):
                raise ValueError(
                    f"{entity_id} color temperature endpoints must be within {minimum}-{maximum} K"
                )
            return brightness, current
        if config.color_mode == "rgb":
            current = state.attributes.get("rgb_color")
            if (
                not _RGB_MODES.intersection(modes)
                or not isinstance(current, (list, tuple))
                or len(current) != 3
                or any(type(channel) is not int or not 0 <= channel <= 255 for channel in current)
            ):
                raise ValueError(f"{entity_id} has no usable RGB color")
            return brightness, (current[0], current[1], current[2])
        return brightness, None

    async def _run(self, hold: _Hold) -> None:
        config = hold.config
        lock = self._locks.setdefault(config.entity_id, asyncio.Lock())
        try:
            async with lock:
                if not self._active(hold):
                    return
                initial, initial_color = self._snapshot(config)
                if (
                    config.color_mode != "brightness"
                    and not config.min_brightness <= initial <= config.max_brightness
                ):
                    raise ValueError(
                        f"{config.entity_id} brightness is outside the configured profile limits"
                    )
            initial = max(config.min_brightness, min(config.max_brightness, initial))
            started = asyncio.get_running_loop().time()
            last_sent = initial
            sign = 1 if config.direction == "brighten" else -1
            while self._active(hold):
                await asyncio.sleep(config.update_interval)
                if not self._active(hold):
                    return
                elapsed = asyncio.get_running_loop().time() - started
                value = brightness_at(config, initial, elapsed)
                if value != last_sent:
                    color = color_at(config, initial, initial_color, value)
                    write = self._hass.async_create_task(self._write(hold, lock, value, color))
                    self._writes.add(write)
                    write.add_done_callback(self._writes.discard)
                    if not await asyncio.shield(write):
                        if self._active(hold):
                            self._end(hold, block=True)
                        return
                    last_sent = value
                if value == (config.max_brightness if sign > 0 else config.min_brightness):
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("Dimming failed for %s", config.entity_id)
            self._end(hold, block=True)

    async def _write(
        self, hold: _Hold, lock: asyncio.Lock, value: int, color: dict[str, object]
    ) -> bool:
        try:
            async with lock:
                if not self._active(hold):
                    return False
                self._snapshot(hold.config)
                await self._hass.services.async_call(
                    "light",
                    "turn_on",
                    {"brightness": value, **color},
                    target={"entity_id": hold.config.entity_id},
                    blocking=True,
                    context=hold.context,
                )
            return True
        except Exception:
            _LOGGER.exception("Dimming command failed for %s", hold.config.entity_id)
            return False
