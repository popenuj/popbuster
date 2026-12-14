"""Debounced active-low front-panel button reader for Raspberry Pi GPIO.

The adapter intentionally has no Qt dependency. Desktop development simply
skips it when the Pi-only ``gpiod`` module is unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any

from popbuster.input import GPIO_BUTTON_PINS, InputAction


class GPIOButtonsUnavailable(RuntimeError):
    """Raised when the Pi GPIO character-device interface cannot be opened."""


@dataclass(frozen=True)
class GPIOButtonEvent:
    action: InputAction
    pressed: bool


class GPIOButtonReader:
    """Poll six active-low switches with internal pull-ups and debounce."""

    def __init__(self, *, debounce_ms: int = 35) -> None:
        try:
            import gpiod  # type: ignore[import-not-found]
            from gpiod.line import Bias, Direction, Value
        except ImportError as error:
            raise GPIOButtonsUnavailable("gpiod is not installed") from error

        self._gpiod: Any = gpiod
        self._inactive_value: Any = Value.INACTIVE
        self._debounce_seconds = debounce_ms / 1_000
        self._request = None
        self._raw_pressed: dict[InputAction, bool] = {}
        self._stable_pressed: dict[InputAction, bool] = {}
        self._changed_at: dict[InputAction, float] = {}
        try:
            self._request = gpiod.request_lines(
                "/dev/gpiochip0",
                consumer="popbuster-buttons",
                config={
                    tuple(GPIO_BUTTON_PINS.values()): gpiod.LineSettings(
                        direction=Direction.INPUT,
                        bias=Bias.PULL_UP,
                    )
                },
            )
            for action in GPIO_BUTTON_PINS:
                pressed = self._read_pressed(action)
                self._raw_pressed[action] = pressed
                self._stable_pressed[action] = pressed
                self._changed_at[action] = time.monotonic()
        except Exception as error:
            self.close()
            raise GPIOButtonsUnavailable(
                f"could not request front-panel GPIO lines: {error}"
            ) from error

    def poll(self) -> tuple[GPIOButtonEvent, ...]:
        """Return debounced press/release edges since the last call."""
        now = time.monotonic()
        events: list[GPIOButtonEvent] = []
        for action in GPIO_BUTTON_PINS:
            pressed = self._read_pressed(action)
            if pressed != self._raw_pressed[action]:
                self._raw_pressed[action] = pressed
                self._changed_at[action] = now
                continue
            if (
                pressed != self._stable_pressed[action]
                and now - self._changed_at[action] >= self._debounce_seconds
            ):
                self._stable_pressed[action] = pressed
                events.append(GPIOButtonEvent(action, pressed))
        return tuple(events)

    def close(self) -> None:
        request = getattr(self, "_request", None)
        if request is None:
            return
        self._request = None
        try:
            request.release()
        except Exception:
            pass

    def _read_pressed(self, action: InputAction) -> bool:
        pin = GPIO_BUTTON_PINS[action]
        return self._request.get_value(pin) == self._inactive_value
