"""macOS backend assembled from the per-area modules."""

from __future__ import annotations

from typing import Any

from PIL import Image

from ..core.backend import GestureKind, GesturePhase, Unsupported, WindowInfo
from ..core.geometry import Display
from . import capture as _capture
from . import displays as _displays
from . import gestures as _gestures
from . import permissions as _permissions
from . import windows as _windows
from .input import Input


class MacBackend:
    platform = "darwin"

    def __init__(self) -> None:
        self._input = Input()
        self.mouse_move = self._input.mouse_move
        self.mouse_button = self._input.mouse_button
        self.mouse_move_relative = self._input.mouse_move_relative
        self.key = self._input.key
        self.type_unicode = self._input.type_unicode
        self.scroll = self._input.scroll

    def displays(self) -> list[Display]:
        return _displays.list_displays()

    def capture(self, display: Display) -> Image.Image:
        return _capture.capture(display)

    def cursor(self) -> tuple[float, float]:
        return self._input.cursor()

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
        event = _gestures.gesture_event(kind, gx, gy, phase, value, direction)
        if event is None:
            return
        if self._input.cursor() != (gx, gy):
            self._input.mouse_move(gx, gy)  # gestures go to the view under the pointer
        self._input.post(event)

    def system_gesture_combo(self, name: str) -> str | None:
        return _gestures.SYSTEM_GESTURES.get(name)

    def list_windows(self) -> list[WindowInfo]:
        return _windows.list_windows()

    def focus_window(self, window_id: str) -> None:
        _windows.focus_window(window_id)

    def launch_app(self, name: str) -> None:
        _windows.launch_app(name)

    def clipboard_get(self) -> str:
        return _windows.clipboard_get()

    def clipboard_set(self, text: str) -> None:
        _windows.clipboard_set(text)

    def permissions(self) -> dict[str, bool]:
        return _permissions.permissions()

    def open_permission_settings(self, name: str) -> None:
        _permissions.open_permission_settings(name)

    def setup_hints(self) -> list[str]:
        return _permissions.setup_hints()

    def __getattr__(self, name: str) -> Any:
        def not_yet(*args: Any, **kwargs: Any) -> Any:
            raise Unsupported(f"{name} is not implemented on macOS yet.")

        return not_yet
