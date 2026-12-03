"""Display enumeration via CoreGraphics (global coordinates are points)."""

from __future__ import annotations

import Quartz
from AppKit import NSScreen

from ..core.geometry import Display, Rect, assign_indexes

_names: dict[int, str] = {}


def _name(display_id: int) -> str:
    if display_id not in _names:
        for screen in NSScreen.screens():
            sid = int(screen.deviceDescription()["NSScreenNumber"])
            _names[sid] = str(screen.localizedName())
    return _names.get(display_id, f"Display {display_id}")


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
        result.append(
            Display(
                0,
                str(did),
                _name(int(did)),
                Rect(b.origin.x, b.origin.y, b.size.width, b.size.height),
                scale,
                did == main,
            )
        )
    return assign_indexes(result)
