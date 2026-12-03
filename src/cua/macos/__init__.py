"""macOS backend assembled from the per-area modules."""

from __future__ import annotations

from typing import Any

import Quartz
from PIL import Image

from ..core.backend import Unsupported
from ..core.geometry import Display
from . import capture as _capture
from . import displays as _displays
from . import permissions as _permissions


class MacBackend:
    platform = "darwin"

    def displays(self) -> list[Display]:
        return _displays.list_displays()

    def capture(self, display: Display) -> Image.Image:
        return _capture.capture(display)

    def cursor(self) -> tuple[float, float]:
        loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return float(loc.x), float(loc.y)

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
