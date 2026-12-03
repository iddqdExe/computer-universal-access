"""Synthetic trackpad gestures as private CoreGraphics gesture events.

Field numbers follow Calf Trail's TouchEvents (as used by Hammerspoon's
hs.eventtap.event.newGesture): an event of type 29 (NSEventTypeGesture) whose
field 110 holds the IOHID gesture subtype; AppKit turns it into a magnify,
rotate, swipe or smart magnify NSEvent for the view under the pointer.
"""

from __future__ import annotations

import Quartz

from ..core.backend import GestureKind, GesturePhase

EVENT_TYPE_GESTURE = 29
FIELD_SUBTYPE = 110
FIELD_MAGNIFICATION = 113
FIELD_ROTATION = 114
FIELD_SWIPE_DIRECTION = 115
FIELD_PHASE = 132

_SUBTYPES: dict[str, int] = {"rotate": 0x05, "pinch": 0x08, "swipe": 0x10, "smart_zoom": 0x16}
_PHASES: dict[str, int] = {"begin": 1, "change": 2, "end": 4}  # IOHIDEventPhaseBits
_SWIPE_DIRECTIONS: dict[str, int] = {"up": 1, "down": 2, "left": 4, "right": 8}
_DISCRETE = ("swipe", "smart_zoom")

SYSTEM_GESTURES: dict[str, str] = {
    "mission_control": "ctrl+up",
    "app_expose": "ctrl+down",
    "next_space": "ctrl+right",
    "previous_space": "ctrl+left",
    "show_desktop": "fn+f11",
}


def gesture_event(
    kind: GestureKind,
    gx: float,
    gy: float,
    phase: GesturePhase,
    value: float,
    direction: str | None,
) -> object | None:
    """The CGEvent for one gesture step, or None when this step posts nothing.

    pinch and rotate are continuous: every step carries its delta and phase.
    swipe and smart_zoom are discrete: a single event, posted on "end".
    """
    if kind in _DISCRETE and phase != "end":
        return None
    ev = Quartz.CGEventCreate(None)
    Quartz.CGEventSetType(ev, EVENT_TYPE_GESTURE)
    Quartz.CGEventSetLocation(ev, (gx, gy))
    Quartz.CGEventSetIntegerValueField(ev, FIELD_SUBTYPE, _SUBTYPES[kind])
    if kind == "pinch":
        Quartz.CGEventSetIntegerValueField(ev, FIELD_PHASE, _PHASES[phase])
        Quartz.CGEventSetDoubleValueField(ev, FIELD_MAGNIFICATION, value)
    elif kind == "rotate":
        Quartz.CGEventSetIntegerValueField(ev, FIELD_PHASE, _PHASES[phase])
        Quartz.CGEventSetDoubleValueField(ev, FIELD_ROTATION, value)
    elif kind == "swipe":
        if direction not in _SWIPE_DIRECTIONS:
            raise ValueError("swipe direction must be up, down, left or right.")
        Quartz.CGEventSetIntegerValueField(
            ev, FIELD_SWIPE_DIRECTION, _SWIPE_DIRECTIONS[direction]
        )
    return ev
