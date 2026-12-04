"""Mouse, keyboard, text and wheel input sent with SendInput.

Coordinates are physical pixels of the virtual desktop (the process is Per-Monitor V2 aware).
The pointer moves absolutely over the whole virtual desktop, keys go by scan code (keymap.py; the
numpad digits by virtual key), text by UTF-16 unit (KEYEVENTF_UNICODE). Windows itself knows
which keys and buttons are down; Input also records the ones it holds, so a gesture can tell
them from its own.
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from ctypes import byref, sizeof
from pathlib import Path

from ..core.backend import MouseButton, ScrollPhase, ScrollUnit, Unsupported
from ..core.geometry import Rect
from . import api, heldstate
from .keymap import BY_VIRTUAL_KEY, KEYS, MODIFIER_NAMES

WHEEL_DELTA = 120  # one notch of the wheel
PIXELS_PER_NOTCH = 100  # what a notch scrolls in Chrome and Edge
DEFAULT_LINES_PER_NOTCH = 3
WHEEL_PAGESCROLL = 0xFFFFFFFF  # the setting "a screen at a time"
MAX_EVENT_DELTA = 32760  # whole notches that fit the 16-bit delta of WM_MOUSEWHEEL

_INPUT_MOUSE, _INPUT_KEYBOARD = 0, 1
_MOVE, _ABSOLUTE, _VIRTUALDESK, _WHEEL, _HWHEEL = 0x0001, 0x8000, 0x4000, 0x0800, 0x1000
_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
_EXTENDEDKEY, _KEYUP, _UNICODE, _SCANCODE = 0x0001, 0x0002, 0x0004, 0x0008
_SM_SWAPBUTTON = 23
_SM_VIRTUALSCREEN = (76, 77, 78, 79)  # SM_XVIRTUALSCREEN, SM_Y..., SM_CX..., SM_CY...
_SPI_GETWHEELSCROLLLINES, _SPI_GETWHEELSCROLLCHARS = 0x0068, 0x006C
_UNICODE_BATCH = 20  # UTF-16 units a SendInput call types
_SETTLE_S = 0.05  # how long a move may take to show in GetCursorPos

_log = logging.getLogger(__name__)


def normalize_absolute(gx: float, gy: float, virtual: Rect) -> tuple[int, int]:
    """A point in MOUSEEVENTF_ABSOLUTE | VIRTUALDESK units: 0..65535 from the first pixel of
    the virtual desktop to its last; a point off the desktop goes to its edge."""

    def axis(value: float, start: float, size: float) -> int:
        if size <= 1:
            return 0
        return min(65535, max(0, round((value - start) * 65535 / (size - 1))))

    return axis(gx, virtual.x, virtual.width), axis(gy, virtual.y, virtual.height)


def utf16_units(text: str) -> list[int]:
    """The UTF-16 code units of text; a character beyond U+FFFF is a surrogate pair."""
    data = text.encode("utf-16-le", "surrogatepass")
    return [int.from_bytes(data[k:k + 2], "little") for k in range(0, len(data), 2)]


def wheel_delta(amount: float, unit: ScrollUnit, lines_per_notch: int) -> int:
    """Wheel delta (120 a notch) that scrolls amount lines or pixels, keeping its sign.

    A notch scrolls lines_per_notch lines (the user's setting; when it is 0 or a page, 3) or
    PIXELS_PER_NOTCH pixels. Any amount but 0 is at least 1: a small scroll is not lost."""
    if unit == "pixels":
        per_notch = PIXELS_PER_NOTCH
    elif 0 < lines_per_notch < WHEEL_PAGESCROLL:
        per_notch = lines_per_notch
    else:
        per_notch = DEFAULT_LINES_PER_NOTCH
    delta = round(amount * WHEEL_DELTA / per_notch)
    if delta == 0 and amount:
        return 1 if amount > 0 else -1
    return delta


class Input:
    def __init__(self, state_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._mods: set[str] = set()
        self._buttons: set[str] = set()
        self._state_path = state_path  # None: the temp folder's, asked at each write
        self._recorded: tuple[frozenset[str], frozenset[str]] = (frozenset(), frozenset())
        # moves SendInput landed off their pixel, which SetCursorPos put right (the selftest
        # reports it: a wrong normalization shows only here)
        self.corrected = 0

    def held_modifiers(self) -> set[str]:
        with self._lock:
            return set(self._mods)

    def held_buttons(self) -> set[str]:
        with self._lock:
            return set(self._buttons)

    def cursor(self) -> tuple[float, float]:
        x, y = _cursor_pos()
        return float(x), float(y)

    # --- mouse ------------------------------------------------------------------

    def mouse_move(self, gx: float, gy: float, drag_button: MouseButton | None = None) -> None:
        """Move to the pixel at the point. A drag is a move like any other: Windows knows
        which buttons are down. If the move lands off the pixel, SetCursorPos puts it there."""
        target = (_pixel(gx), _pixel(gy))
        start = _cursor_pos()
        nx, ny = normalize_absolute(*target, _virtual_desk())
        _send([_mouse(_MOVE | _ABSOLUTE | _VIRTUALDESK, nx, ny)])
        if _settled(start, target) != target:
            self.corrected += 1
            api.check(api.user32.SetCursorPos(*target), "SetCursorPos")

    def mouse_button(
        self, button: MouseButton, down: bool, gx: float, gy: float, click_count: int = 1
    ) -> None:
        """Press or release at the point, moving there first if the cursor is elsewhere.
        click_count is not needed: Windows tells a double click by its time and place."""
        flag = _button_flags(button)[0 if down else 1]
        if down:
            self._move_to(gx, gy)
            with self._lock:
                _send([_mouse(flag)])
                self._buttons.add(button)
                self._record_held()
            return
        try:
            self._move_to(gx, gy)
        finally:  # the release goes out even if the move failed: no button is left down
            with self._lock:
                _send([_mouse(flag)])
                self._buttons.discard(button)
                self._record_held()

    def mouse_move_relative(self, dx: int, dy: int) -> None:
        """A move by device units, as a mouse sends it: games read it as raw input; the
        cursor moves by it with the pointer speed and acceleration settings applied."""
        _send([_mouse(_MOVE, dx, dy)])

    def _move_to(self, gx: float, gy: float) -> None:
        if _cursor_pos() != (_pixel(gx), _pixel(gy)):
            self.mouse_move(gx, gy)

    def _record_held(self) -> None:
        """Write what is held to the state file when it differs from what was last written,
        for a later server to release if this one dies holding it (call with the lock held).
        Typing goes on if the file cannot be written."""
        held = (frozenset(self._mods), frozenset(self._buttons))
        if held == self._recorded:
            return
        path = self._state_path or heldstate.default_path()
        try:
            heldstate.write(path, os.getpid(), set(held[0]), set(held[1]))
        except Exception:
            _log.warning("cannot record the held keys in %s", path, exc_info=True)
        else:
            self._recorded = held

    # --- keyboard -----------------------------------------------------------------

    def key(self, name: str, down: bool) -> None:
        if name == "fn":
            raise Unsupported(
                "Key 'fn' does not exist for Windows: the keyboard handles it itself.")
        if name not in KEYS:
            raise Unsupported(f"Key '{name}' does not exist on a Windows keyboard.")
        vk, scan, extended = KEYS[name]
        by_scan = 0 if name in BY_VIRTUAL_KEY else _SCANCODE  # NumLock cannot change these
        flags = by_scan | (_EXTENDEDKEY if extended else 0) | (0 if down else _KEYUP)
        with self._lock:
            _send([_key(vk, scan, flags)])
            if name in MODIFIER_NAMES:
                (self._mods.add if down else self._mods.discard)(name)
                self._record_held()

    def type_unicode(self, text: str) -> None:
        for batch in _batches(utf16_units(text), _UNICODE_BATCH):
            _send([_key(0, unit, _UNICODE | up) for unit in batch for up in (0, _KEYUP)],
                  pairs=True)

    # --- wheel --------------------------------------------------------------------

    def scroll(
        self, gx: float, gy: float, dx: float, dy: float, unit: ScrollUnit, phase: ScrollPhase
    ) -> None:
        """Wheel events at the point. Phases and momentum do not exist on Windows; a line
        across is a character, as the horizontal wheel setting counts it."""
        for amount, horizontal, setting in ((dy, False, _SPI_GETWHEELSCROLLLINES),
                                            (dx, True, _SPI_GETWHEELSCROLLCHARS)):
            if not amount:
                continue
            per_notch = _system_uint(setting) if unit == "lines" else 0
            delta = wheel_delta(amount, unit, per_notch)
            while delta:
                part = max(-MAX_EVENT_DELTA, min(MAX_EVENT_DELTA, delta))
                self.wheel(gx, gy, part, horizontal)
                delta -= part

    def wheel(self, gx: float, gy: float, delta: int, horizontal: bool = False) -> None:
        """One wheel event of delta (120 a notch) at the point, the cursor moved there first.
        The sign is the Backend's: > 0 scrolls up, or across, left (HWHEEL turns it)."""
        self._move_to(gx, gy)
        _send([_mouse(_HWHEEL, data=-delta) if horizontal else _mouse(_WHEEL, data=delta)])


def tap_virtual_key(vk: int) -> None:
    """Press and release a key by its virtual-key code alone, without a scan code."""
    _send([_key(vk, 0, 0), _key(vk, 0, _KEYUP)], pairs=True)


def _send(events: list[api.INPUT], pairs: bool = False) -> None:
    """SendInput; BackendError with the Windows error unless every event went in.

    pairs: the events are down and up pairs; if a down went in without its up, the up is
    sent after all, so no key is left down."""
    count = len(events)
    sent = api.user32.SendInput(count, (api.INPUT * count)(*events), sizeof(api.INPUT))
    if sent == count:
        return
    error = api.error("SendInput")  # before another call sets a new error
    if pairs and sent % 2:
        api.user32.SendInput(1, (api.INPUT * 1)(events[sent]), sizeof(api.INPUT))
    raise error


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> api.INPUT:
    return api.INPUT(type=_INPUT_MOUSE, mi=api.MOUSEINPUT(
        dx=dx, dy=dy, mouseData=data & 0xFFFFFFFF, dwFlags=flags))


def _key(vk: int, scan: int, flags: int) -> api.INPUT:
    return api.INPUT(type=_INPUT_KEYBOARD, ki=api.KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags))


def _button_flags(button: MouseButton) -> tuple[int, int]:
    """Down and up flags. Left is the primary button: with a left-handed mouse (buttons
    swapped) that is the right one, and SendInput's buttons are the physical ones."""
    if button != "middle" and api.user32.GetSystemMetrics(_SM_SWAPBUTTON):
        button = "right" if button == "left" else "left"
    return _BUTTONS[button]


def _batches(units: list[int], limit: int) -> list[list[int]]:
    """Units in runs of at most limit; a surrogate pair is never split."""
    runs, start = [], 0
    while start < len(units):
        end = min(start + limit, len(units))
        if end < len(units) and end - 1 > start and 0xD800 <= units[end - 1] <= 0xDBFF:
            end -= 1
        runs.append(units[start:end])
        start = end
    return runs


def _pixel(value: float) -> int:
    return math.floor(value + 0.5)


def _cursor_pos() -> tuple[int, int]:
    point = api.POINT()
    api.check(api.user32.GetCursorPos(byref(point)), "GetCursorPos")
    return point.x, point.y


def _settled(start: tuple[int, int], target: tuple[int, int]) -> tuple[int, int]:
    """Where the cursor is once a move to target has gone through: Windows may show it in
    GetCursorPos a moment after SendInput returns."""
    deadline = time.monotonic() + _SETTLE_S
    while True:
        now = _cursor_pos()
        if now == target or now != start or time.monotonic() >= deadline:
            return now
        time.sleep(0.001)


def _virtual_desk() -> Rect:
    return Rect(*(api.user32.GetSystemMetrics(index) for index in _SM_VIRTUALSCREEN))


def _system_uint(action: int) -> int:
    value = api.UINT()
    api.check(api.user32.SystemParametersInfoW(action, 0, byref(value), 0),
              "SystemParametersInfoW")
    return value.value
