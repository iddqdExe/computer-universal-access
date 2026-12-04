"""Windows backend assembled from the per-area modules."""

from __future__ import annotations

from functools import cached_property
from typing import Literal

from PIL import Image

from ..core.backend import AppWindow, UIElement, WindowInfo
from ..core.geometry import Display
from . import apps as _apps
from . import capture as _capture
from . import clipboard, dpi, integrity
from . import displays as _displays
from . import windows as _windows
from .input import Input
from .power import SleepBlocker
from .uia import UIATree


class WinBackend:
    platform = "win32"
    click_activates = True

    def __init__(self) -> None:
        dpi.enable()  # before any other call, so that every coordinate is a physical pixel
        self._input = Input()
        self._ui = UIATree()
        self.mouse_move = self._input.mouse_move
        self.mouse_button = self._input.mouse_button
        self.mouse_move_relative = self._input.mouse_move_relative
        self.key = self._input.key
        self.type_unicode = self._input.type_unicode
        self.scroll = self._input.scroll
        self.keep_awake = SleepBlocker().set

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

    def ui_tree(
        self, scope: Literal["window", "app"], interactive_only: bool, max_elements: int
    ) -> list[UIElement]:
        return self._ui.tree(scope, interactive_only, max_elements)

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
