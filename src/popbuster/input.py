from __future__ import annotations

from enum import Enum, auto


class InputAction(Enum):
    """Appliance-level controls, independent of keyboards, remotes, or GPIO."""

    UP = auto()
    DOWN = auto()
    LEFT = auto()
    RIGHT = auto()
    PRIMARY = auto()
    PRIMARY_HOLD = auto()
    MENU = auto()


FIVE_BUTTON_ACTIONS = (
    InputAction.UP,
    InputAction.DOWN,
    InputAction.LEFT,
    InputAction.RIGHT,
    InputAction.PRIMARY,
)


# Physical front-panel wiring. Every switch connects its signal GPIO to the
# shared ground bus when pressed; the Pi's internal pull-ups keep it high idle.
GPIO_BUTTON_PINS = {
    InputAction.UP: 5,
    InputAction.DOWN: 6,
    InputAction.LEFT: 12,
    InputAction.RIGHT: 13,
    InputAction.PRIMARY: 16,
    # GPIO20 is reserved by the MAX98357A I2S audio overlay on Pi 5.
    # GPIO26 is the adjacent free header pin (physical pin 37).
    InputAction.MENU: 26,
}
