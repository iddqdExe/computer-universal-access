"""macOS backend assembled from the per-area modules."""

from __future__ import annotations

from typing import Any

from PIL import Image

from ..core.backend import Unsupported
from ..core.geometry import Display
from . import capture as _capture
from . import displays as _displays
from . import permissions as _permissions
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
