"""Mouse, keyboard and scroll events posted through CoreGraphics (HID event tap)."""

from __future__ import annotations

import threading
import time

import Quartz

from ..core.backend import MouseButton, ScrollPhase, ScrollUnit, Unsupported
from .keymap import KEY_FLAGS, KEYCODES, MODIFIER_FLAGS

_BUTTONS = {
    "left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp,
             Quartz.kCGEventLeftMouseDragged, Quartz.kCGMouseButtonLeft),
    "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp,
              Quartz.kCGEventRightMouseDragged, Quartz.kCGMouseButtonRight),
    "middle": (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp,
               Quartz.kCGEventOtherMouseDragged, Quartz.kCGMouseButtonCenter),
}

_SCROLL_PHASE = {"began": 1, "changed": 2, "ended": 4}
_MOMENTUM_PHASE = {"momentum_begin": 1, "momentum": 2, "momentum_end": 3}
_UNICODE_CHUNK = 20
_POSITION_SETTLE_S = 0.25  # the OS reports a posted mouse position a few ms later


class Input:
    def __init__(self) -> None:
        self._source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        self._mods: set[str] = set()
        self._lock = threading.Lock()
        self._posted: tuple[float, float] | None = None
        self._posted_at = 0.0

    def _flags(self) -> int:
        flags = 0
        for m in self._mods:
            flags |= MODIFIER_FLAGS[m]
        return flags

    def _post(self, event: object) -> None:
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def _post_at(self, event: object, gx: float, gy: float) -> None:
        self._posted, self._posted_at = (gx, gy), time.monotonic()
        self._post(event)

    def cursor(self) -> tuple[float, float]:
        if self._posted is not None and time.monotonic() - self._posted_at < _POSITION_SETTLE_S:
            return self._posted
        loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return float(loc.x), float(loc.y)

    # --- mouse ------------------------------------------------------------------

    def mouse_move(self, gx: float, gy: float, drag_button: MouseButton | None = None) -> None:
        if drag_button is None:
            etype, button = Quartz.kCGEventMouseMoved, Quartz.kCGMouseButtonLeft
        else:
            _, _, etype, button = _BUTTONS[drag_button]
        ev = Quartz.CGEventCreateMouseEvent(self._source, etype, (gx, gy), button)
        Quartz.CGEventSetFlags(ev, self._flags())
        self._post_at(ev, gx, gy)

    def mouse_button(
        self, button: MouseButton, down: bool, gx: float, gy: float, click_count: int = 1
    ) -> None:
        down_type, up_type, _, cg_button = _BUTTONS[button]
        ev = Quartz.CGEventCreateMouseEvent(
            self._source, down_type if down else up_type, (gx, gy), cg_button
        )
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, click_count)
        Quartz.CGEventSetFlags(ev, self._flags())
        self._post_at(ev, gx, gy)

    def mouse_move_relative(self, dx: int, dy: int) -> None:
        x, y = self.cursor()
        ev = Quartz.CGEventCreateMouseEvent(
            self._source, Quartz.kCGEventMouseMoved, (x + dx, y + dy), Quartz.kCGMouseButtonLeft
        )
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaX, dx)
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaY, dy)
        self._post_at(ev, x + dx, y + dy)

    # --- keyboard -----------------------------------------------------------------

    def key(self, name: str, down: bool) -> None:
        code = KEYCODES.get(name)
        if code is None:
            raise Unsupported(f"Key '{name}' does not exist on a Mac keyboard.")
        with self._lock:
            if name in MODIFIER_FLAGS:
                (self._mods.add if down else self._mods.discard)(name)
            ev = Quartz.CGEventCreateKeyboardEvent(self._source, code, down)
            Quartz.CGEventSetFlags(ev, self._flags() | KEY_FLAGS.get(name, 0))
            self._post(ev)

    def type_unicode(self, text: str) -> None:
        for chunk in _utf16_chunks(text, _UNICODE_CHUNK):
            units = len(chunk.encode("utf-16-le")) // 2
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(self._source, 0, down)
                Quartz.CGEventSetFlags(ev, 0)
                Quartz.CGEventKeyboardSetUnicodeString(ev, units, chunk)
                self._post(ev)
            time.sleep(0.005)

    # --- scroll -------------------------------------------------------------------

    def scroll(
        self, gx: float, gy: float, dx: float, dy: float, unit: ScrollUnit, phase: ScrollPhase
    ) -> None:
        if self.cursor() != (gx, gy):
            self.mouse_move(gx, gy)
        cg_unit = (
            Quartz.kCGScrollEventUnitLine if unit == "lines" else Quartz.kCGScrollEventUnitPixel
        )
        ev = Quartz.CGEventCreateScrollWheelEvent2(
            self._source, cg_unit, 2, round(dy), round(dx), 0
        )
        Quartz.CGEventSetLocation(ev, (gx, gy))
        if unit == "pixels":
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGScrollWheelEventIsContinuous, 1)
            if phase in _SCROLL_PHASE:
                Quartz.CGEventSetIntegerValueField(
                    ev, Quartz.kCGScrollWheelEventScrollPhase, _SCROLL_PHASE[phase]
                )
            if phase in _MOMENTUM_PHASE:
                Quartz.CGEventSetIntegerValueField(
                    ev, Quartz.kCGScrollWheelEventMomentumPhase, _MOMENTUM_PHASE[phase]
                )
        self._post(ev)


def _utf16_chunks(text: str, limit: int) -> list[str]:
    chunks, current, size = [], "", 0
    for ch in text:
        units = len(ch.encode("utf-16-le")) // 2
        if size + units > limit:
            chunks.append(current)
            current, size = "", 0
        current += ch
        size += units
    if current:
        chunks.append(current)
    return chunks
