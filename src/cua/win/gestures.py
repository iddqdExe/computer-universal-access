"""Gestures on Windows: a pinch is Ctrl and the wheel, which zoom most apps (browsers, Office,
editors, viewers). Windows has no rotate, smart zoom or swipe to send."""

from __future__ import annotations

import math
from collections.abc import Callable

from ..core.backend import GestureKind, GesturePhase, Unsupported
from .input import WHEEL_DELTA

SYSTEM_GESTURES: dict[str, str] = {
    "mission_control": "cmd+tab",  # Task View
    "show_desktop": "cmd+d",
    "next_space": "ctrl+cmd+right",  # virtual desktops
    "previous_space": "ctrl+cmd+left",
}
SCALE_PER_NOTCH = 0.1  # a change of scale that is one notch of the wheel


def unsupported(kind: GestureKind) -> Unsupported:
    return Unsupported(f"{kind} is not available on Windows.")


class Pinch:
    """One pinch: begin presses Ctrl, each change turns the wheel by whole notches (what is
    less than a notch is kept for the next), end turns what is left and lets Ctrl go.

    A positive value is a notch up, as the wheel's delta; Ctrl that was down before the
    pinch (ctrl_held) is not the pinch's to release."""

    def __init__(
        self,
        key: Callable[[str, bool], None],
        wheel: Callable[[int], None],
        ctrl_held: Callable[[], bool] = lambda: False,
    ) -> None:
        self._key = key
        self._wheel = wheel
        self._ctrl_held = ctrl_held
        self._pending = 0.0  # wheel delta not sent yet
        self._owns_ctrl = False

    def step(self, phase: GesturePhase, value: float) -> None:
        if phase == "begin":
            self._begin()
        elif phase == "change":
            self._change(value)
        else:
            self._end()

    def _begin(self) -> None:
        self._pending = 0.0
        self._owns_ctrl = not self._ctrl_held()
        if not self._owns_ctrl:
            return
        try:
            self._key("ctrl", True)
        except BaseException:
            self._release()  # a key that went down half way must not stay down
            raise

    def _change(self, value: float) -> None:
        self._pending += value / SCALE_PER_NOTCH * WHEEL_DELTA
        notches = math.trunc(self._pending / WHEEL_DELTA + 1e-9)  # 1e-9: 0.1 five times is 0.5
        if notches:
            self._pending -= notches * WHEEL_DELTA
            self._wheel(notches * WHEEL_DELTA)

    def _end(self) -> None:
        rest, self._pending = round(self._pending), 0.0
        try:
            if rest:
                self._wheel(rest)
        finally:
            self._release()

    def _release(self) -> None:
        if self._owns_ctrl:
            self._owns_ctrl = False
            self._key("ctrl", False)
