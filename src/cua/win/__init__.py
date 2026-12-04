"""Windows backend assembled from the per-area modules."""

from __future__ import annotations

from PIL import Image

from ..core.geometry import Display
from . import capture as _capture
from . import displays as _displays
from . import dpi
from .input import Input


class WinBackend:
    platform = "win32"
    click_activates = True

    def __init__(self) -> None:
        dpi.enable()  # before any other call, so that every coordinate is a physical pixel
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
