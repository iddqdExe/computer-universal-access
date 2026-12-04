"""Windows backend assembled from the per-area modules."""

from __future__ import annotations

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

    def cursor(self) -> tuple[float, float]:
        return self._input.cursor()
