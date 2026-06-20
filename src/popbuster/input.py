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


FIVE_BUTTON_ACTIONS = (
    InputAction.UP,
    InputAction.DOWN,
    InputAction.LEFT,
    InputAction.RIGHT,
    InputAction.PRIMARY,
)
