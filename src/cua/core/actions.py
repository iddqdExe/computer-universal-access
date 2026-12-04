"""High-level input actions built from backend primitives (same on every OS).

Everything pressed is registered in HeldRegistry until released, and the stop
control is checked between steps, so a stop or failure never leaves input stuck.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

from .backend import Backend, GestureKind, MouseButton, ScrollUnit
from .control import Control
from .held import HeldRegistry
from .keys import Combo, char_to_key

MOVE_HZ = 120
EVENT_INTERVAL_S = 0.016
PIXEL_STEP = 40
MOMENTUM_STEPS = 8
MOMENTUM_DECAY = 0.85
CLICK_HOLD_S = 0.06  # a release at the same instant as the press is missed by menus


def _ease(t: float) -> float:
    return 3 * t * t - 2 * t * t * t


UNICODE_CHUNK = 50  # characters typed between checks for the stop hotkey
_NEWLINE = re.compile(r"\r\n|\r|\n")


class Actions:
    def __init__(
        self,
        backend: Backend,
        held: HeldRegistry,
        control: Control,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.backend = backend
        self.held = held
        self.control = control
        self.sleep = sleep or control.sleep  # wakes at once on stop or cancel
        self._buttons_down: set[MouseButton] = set()

    # --- mouse -----------------------------------------------------------------

    def _drag_button(self) -> MouseButton | None:
        for b in ("left", "right", "middle"):
            if b in self._buttons_down:
                return b  # type: ignore[return-value]
        return None

    def move(self, gx: float, gy: float, duration_ms: int = 0) -> None:
        drag = self._drag_button()
        steps = max(1, round(duration_ms / 1000 * MOVE_HZ))
        if steps == 1:
            self.backend.mouse_move(gx, gy, drag)
            return
        x0, y0 = self.backend.cursor()
        for i in range(1, steps + 1):
            self.control.check()
            t = _ease(i / steps)
            last = i == steps
            x = gx if last else x0 + (gx - x0) * t
            y = gy if last else y0 + (gy - y0) * t
            self.backend.mouse_move(x, y, drag)
            if not last:
                self.sleep(1 / MOVE_HZ)

    def mouse_down(self, button: MouseButton = "left") -> None:
        gx, gy = self.backend.cursor()
        self.backend.mouse_button(button, True, gx, gy)
        self._buttons_down.add(button)

        def release() -> None:
            self._buttons_down.discard(button)
            self.backend.mouse_button(button, False, *self.backend.cursor())

        self.held.press("mouse", button, release)

    def mouse_up(self, button: MouseButton = "left") -> None:
        if not self.held.release("mouse", button):
            self._buttons_down.discard(button)
            self.backend.mouse_button(button, False, *self.backend.cursor())

    def click(
        self,
        gx: float,
        gy: float,
        button: MouseButton = "left",
        count: int = 1,
        modifiers: tuple[str, ...] = (),
    ) -> None:
        self._press_modifiers(modifiers)
        try:
            self.backend.mouse_move(gx, gy, None)
            for n in range(1, count + 1):
                self.control.check()
                self.backend.mouse_button(button, True, gx, gy, n)
                try:  # a stop or cancel ends the hold: the button still goes up
                    self.sleep(CLICK_HOLD_S)
                finally:
                    self.backend.mouse_button(button, False, gx, gy, n)
        finally:
            self._release_modifiers(modifiers)

    def drag(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        button: MouseButton = "left",
        duration_ms: int = 300,
    ) -> None:
        self.backend.mouse_move(*start, None)
        self.mouse_down(button)
        try:
            self.move(*end, duration_ms=duration_ms)
        finally:
            self.mouse_up(button)

    # --- keyboard --------------------------------------------------------------

    def _key_down(self, name: str) -> None:
        self.backend.key(name, True)
        self.held.press("key", name, lambda: self.backend.key(name, False))

    def _key_up(self, name: str) -> None:
        self.held.release("key", name)

    def _press_modifiers(self, modifiers: tuple[str, ...]) -> None:
        for m in modifiers:
            self._key_down(m)

    def _release_modifiers(self, modifiers: tuple[str, ...]) -> None:
        for m in reversed(modifiers):
            self._key_up(m)

    def press_combo(self, combo: Combo, repeat: int = 1, hold_ms: int = 0) -> None:
        if hold_ms < 0 or repeat < 1:
            raise ValueError("hold_ms must be 0 or more and repeat 1 or more.")
        for _ in range(repeat):
            self.control.check()
            self.key_down(combo)
            try:
                if hold_ms:
                    self.sleep(hold_ms / 1000)
            finally:
                self.key_up(combo)

    def key_down(self, combo: Combo) -> None:
        """Press the modifiers, then the key; if any press fails, release what went down."""
        names = [*combo.modifiers, *([combo.key] if combo.key is not None else [])]
        pressed: list[str] = []
        try:
            for name in names:
                self._key_down(name)
                pressed.append(name)
        except BaseException:
            for name in reversed(pressed):
                self._key_up(name)
            raise

    def key_up(self, combo: Combo) -> None:
        if combo.key is not None:
            self._key_up(combo.key)
        self._release_modifiers(combo.modifiers)

    def type_text(
        self, text: str, mode: Literal["unicode", "keys"] = "unicode", interval_ms: int = 0
    ) -> None:
        if mode == "unicode":
            for i, line in enumerate(_NEWLINE.split(text)):
                if i:  # a typed "\n" reaches no app: press Return like a person
                    self.control.check()
                    self._key_down("enter")
                    self._key_up("enter")
                    if interval_ms:
                        self.sleep(interval_ms / 1000)
                if interval_ms:
                    for ch in line:
                        self.control.check()
                        self.backend.type_unicode(ch)
                        self.sleep(interval_ms / 1000)
                    continue
                for start in range(0, len(line), UNICODE_CHUNK):  # the stop hotkey works
                    self.control.check()                         # between chunks
                    self.backend.type_unicode(line[start:start + UNICODE_CHUNK])
            return
        keys = [char_to_key(ch) for ch in text]  # validate everything before typing
        for name, shift in keys:
            self.control.check()
            if shift:
                self._key_down("shift")
            try:
                self._key_down(name)
                self._key_up(name)
            finally:
                if shift:
                    self._key_up("shift")
            if interval_ms:
                self.sleep(interval_ms / 1000)

    # --- scroll and gestures ---------------------------------------------------

    def scroll(
        self,
        gx: float,
        gy: float,
        direction: Literal["up", "down", "left", "right"],
        amount: float,
        unit: ScrollUnit = "lines",
        momentum: bool = False,
    ) -> None:
        sign = 1 if direction in ("up", "left") else -1
        vertical = direction in ("up", "down")

        def emit(value: float, phase: str) -> None:
            dx, dy = (0, value) if vertical else (value, 0)
            self.backend.scroll(gx, gy, dx, dy, unit, phase)  # type: ignore[arg-type]

        if unit == "lines":
            emit(sign * amount, "none")
            return
        remaining = abs(amount)
        chunks: list[float] = []
        while remaining > 0:
            step = min(PIXEL_STEP, remaining)
            chunks.append(step)
            remaining -= step
        last = PIXEL_STEP
        for i, chunk in enumerate(chunks):
            self.control.check()
            emit(sign * chunk, "began" if i == 0 else "changed")
            last = chunk
            self.sleep(EVENT_INTERVAL_S)
        emit(0, "ended")
        if not momentum:
            return
        value = last * MOMENTUM_DECAY
        emit(sign * round(value), "momentum_begin")
        for _ in range(MOMENTUM_STEPS):
            self.control.check()
            self.sleep(EVENT_INTERVAL_S)
            value *= MOMENTUM_DECAY
            emit(sign * round(value), "momentum")
        emit(0, "momentum_end")

    def gesture(
        self,
        kind: GestureKind,
        gx: float,
        gy: float,
        amount: float,
        duration_ms: int = 400,
        fingers: int = 2,
        direction: str | None = None,
    ) -> None:
        steps = max(1, duration_ms // 16)
        self.backend.gesture(kind, gx, gy, "begin", 0.0, fingers, direction)
        try:
            for _ in range(steps):
                self.control.check()
                self.backend.gesture(kind, gx, gy, "change", amount / steps, fingers, direction)
                self.sleep(EVENT_INTERVAL_S)
        finally:
            self.backend.gesture(kind, gx, gy, "end", 0.0, fingers, direction)
