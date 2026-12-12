"""Windows backend assembled from the per-area modules."""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import byref
from functools import cached_property, partial
from pathlib import Path
from typing import Literal

from PIL import Image

from ..core.backend import (
    AppWindow,
    AudioClip,
    AudioSource,
    GestureKind,
    GesturePhase,
    UIElement,
    WindowInfo,
)
from ..core.control import Control
from ..core.geometry import Display
from . import api, audio, checks, clipboard, dpi, heldstate, integrity
from . import apps as _apps
from . import capture as _capture
from . import displays as _displays
from . import gestures as _gestures
from . import windows as _windows
from .input import Input
from .keymap import KEYS, MODIFIER_NAMES
from .power import SleepBlocker
from .uia import UIATree

_VK_BUTTONS = {"left": 0x01, "right": 0x02, "middle": 0x04}
_SM_SWAPBUTTON = 23
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


def _pid_alive(pid: int) -> bool:
    """Whether a process with this pid runs; one that cannot be asked about counts as alive."""
    handle = api.kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such pid
    try:
        code = api.DWORD()
        return not api.kernel32.GetExitCodeProcess(handle, byref(code)) or (
            code.value == _STILL_ACTIVE)
    finally:
        api.kernel32.CloseHandle(handle)


def _is_down(name: str) -> bool:
    """Whether the key or button is physically down now; a modifier's name or a mouse button's
    (the two sets of names do not meet). Swapped buttons: Windows reports the physical ones."""
    if name in MODIFIER_NAMES:
        vk = KEYS[name][0]
    else:
        swapped = bool(api.user32.GetSystemMetrics(_SM_SWAPBUTTON))
        vk = _VK_BUTTONS[name] if name == "middle" or not swapped else (
            _VK_BUTTONS["right" if name == "left" else "left"])
    return bool(api.user32.GetAsyncKeyState(vk) & 0x8000)


class WinBackend:
    platform = "win32"
    click_activates = True
    may_block_input = True  # elevated apps, the secure desktop
    # Whether the stop hotkey is registered: None until something says; check_setup lists it
    # only once it is known.
    hotkey_ok: bool | None = None

    def __init__(self) -> None:
        dpi.enable()  # before any other call, so that every coordinate is a physical pixel
        self._input = Input()
        self._ui = UIATree()
        self._pinch: _gestures.Pinch | None = None
        self._failed: set[str] = set()
        self._control: Control | None = None
        self.mouse_move = self._input.mouse_move
        self.mouse_button = self._input.mouse_button
        self.mouse_move_relative = self._input.mouse_move_relative
        self.key = self._input.key
        self.type_unicode = self._input.type_unicode
        self.scroll = self._input.scroll
        self.keep_awake = SleepBlocker().set

    @staticmethod
    def recover_held(tempdir: Path) -> list[str]:
        """Release the keys and buttons a server that died left held; call once at start."""
        helper = Input()

        def release_button(name: str) -> None:
            x, y = helper.cursor()
            helper.mouse_button(name, False, x, y)

        return heldstate.recover(
            tempdir / heldstate.STATE_NAME, _pid_alive, _is_down,
            lambda name: helper.key(name, False), release_button)

    def displays(self) -> list[Display]:
        return _displays.list_displays()

    def capture(self, display: Display) -> Image.Image:
        return _capture.capture(display)

    def cursor(self) -> tuple[float, float]:
        return self._input.cursor()

    def list_windows(self) -> list[WindowInfo]:
        return _windows.list_windows()

    def window_at(self, gx: float, gy: float) -> WindowInfo | None:
        return _windows.window_at(gx, gy)

    def front_window(self) -> AppWindow | None:
        return _windows.front_window()

    def focus_window(self, window_id: str) -> None:
        _windows.focus_window(window_id)

    def launch_app(self, name: str) -> None:
        _apps.launch_app(name)

    def front_app_pid(self) -> int | None:
        return _apps.front_app_pid()

    def activate_app(self, pid: int) -> None:
        _apps.activate_app(pid)

    def host_app_pid(self) -> int | None:
        return _apps.host_app_pid()

    def clipboard_get(self) -> str:
        return clipboard.get()

    def clipboard_set(self, text: str) -> None:
        clipboard.set(text)

    def record_audio(
        self,
        duration_s: float = 5.0,
        source: AudioSource = "system",
        device: str | None = None,
        *,
        check: Callable[[], None] | None = None,
    ) -> AudioClip:
        return audio.record_audio(duration_s, source, device, check=check)

    def bind_control(self, control: Control) -> None:
        """The server's control: a ui_tree walk ends when the user stops or the call is
        cancelled (a walk of a slow app may take seconds)."""
        self._control = control

    def ui_tree(
        self, scope: Literal["window", "app"], interactive_only: bool, max_elements: int
    ) -> list[UIElement]:
        check = self._control.watch() if self._control is not None else None
        return self._ui.tree(scope, interactive_only, max_elements, check)

    def ui_press(self, element_id: str) -> None:
        self._ui.press(element_id)

    def ui_focus(self, element_id: str) -> None:
        self._ui.focus(element_id)

    def input_blocked(self, r: AppWindow | None) -> str | None:
        """Input goes nowhere while the secure desktop has it (whatever the receiver), and
        Windows drops input to a process at a higher integrity level than this one's."""
        if integrity.desktop_locked(integrity.input_desktop_name()):
            return integrity.LOCKED_REASON
        if r is None:
            return None
        return integrity.blocked_reason(self._own_level, integrity.process_level(r.pid), r.app)

    @cached_property
    def _own_level(self) -> int:
        return integrity.own_level()

    def gesture(
        self,
        kind: GestureKind,
        gx: float,
        gy: float,
        phase: GesturePhase,
        value: float,
        fingers: int = 2,
        direction: str | None = None,
    ) -> None:
        """A pinch is Ctrl and the wheel at the point (value: change of scale, + zooms in);
        Windows has no other gesture to send."""
        if kind != "pinch":
            raise _gestures.unsupported(kind)
        if phase == "begin":
            self._pinch = _gestures.Pinch(
                self._input.key, partial(self._input.wheel, gx, gy),
                lambda: "ctrl" in self._input.held_modifiers())
        pinch = self._pinch
        if pinch is None:
            return  # a pinch that did not begin has nothing to continue or end
        if phase == "end":
            self._pinch = None
        pinch.step(phase, value)

    def system_gesture_combo(self, name: str) -> str | None:
        return _gestures.SYSTEM_GESTURES.get(name)

    def _probes(self) -> dict[str, Callable[[], bool]]:
        return {
            "per_monitor_dpi": dpi.is_per_monitor_v2,
            "input_desktop": lambda: not integrity.desktop_locked(integrity.input_desktop_name()),
            "screen_capture": self._can_capture,
            "ui_automation": self._ui.available,
        }

    def _can_capture(self) -> bool:
        primary = next(d for d in _displays.list_displays() if d.is_primary)
        return _capture.capture(primary).getbbox() is not None  # None: every pixel is black

    def permissions(self) -> dict[str, bool]:
        probes = self._probes()
        if self.hotkey_ok is not None:
            probes["stop_hotkey"] = lambda: bool(self.hotkey_ok)
        result = checks.permissions(probes)
        self._failed = {name for name, ok in result.items() if not ok}
        return result

    def open_permission_settings(self, name: str) -> bool:
        """Windows has no permission to grant, so there is no page to open."""
        return False

    def setup_hints(self) -> list[str]:
        return checks.setup_hints(self._failed)
