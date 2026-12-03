"""Display enumeration via CoreGraphics (global coordinates are points)."""

from __future__ import annotations

import Quartz
from AppKit import NSScreen

from ..core.geometry import Display, Rect, assign_indexes

_names: dict[int, str] = {}


def _screen(display_id: int):
    for screen in NSScreen.screens():
        if int(screen.deviceDescription()["NSScreenNumber"]) == display_id:
            return screen
    return None


def _name(display_id: int) -> str:
    if display_id not in _names:
        screen = _screen(display_id)
        if screen is not None:
            _names[display_id] = str(screen.localizedName())
    return _names.get(display_id, f"Display {display_id}")


def _notch(display_id: int, bounds: Rect) -> Rect | None:
    """The camera housing between the menu bar's usable top-left and top-right areas."""
    screen = _screen(display_id)
    if screen is None or not hasattr(screen, "auxiliaryTopLeftArea"):
        return None
    left, right = screen.auxiliaryTopLeftArea(), screen.auxiliaryTopRightArea()
    if left.size.width <= 0 or right.size.width <= 0:
        return None
    # The areas share the screen frame's x axis; offset them onto CG's global x.
    dx = bounds.x - screen.frame().origin.x
    x0 = left.origin.x + left.size.width + dx
    x1 = right.origin.x + dx
    return Rect(x0, bounds.y, x1 - x0, left.size.height)


def list_displays() -> list[Display]:
    err, ids, count = Quartz.CGGetActiveDisplayList(32, None, None)
    if err:
        return []
    main = Quartz.CGMainDisplayID()
    result = []
    for did in ids[:count]:
        b = Quartz.CGDisplayBounds(did)
        mode = Quartz.CGDisplayCopyDisplayMode(did)
        pixel_width = Quartz.CGDisplayModeGetPixelWidth(mode)
        scale = pixel_width / b.size.width if b.size.width else 1.0
        bounds = Rect(b.origin.x, b.origin.y, b.size.width, b.size.height)
        result.append(
            Display(0, str(did), _name(int(did)), bounds, scale, did == main,
                    _notch(int(did), bounds))
        )
    return assign_indexes(result)
