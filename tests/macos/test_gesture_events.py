"""Gesture event construction, checked through AppKit's own decoding (nothing is posted)."""

import pytest
import Quartz
from AppKit import NSEvent

from cua.macos import MacBackend
from cua.macos.gestures import gesture_event

NS_MAGNIFY, NS_ROTATE, NS_SWIPE, NS_SMART_MAGNIFY = 30, 18, 31, 32
NS_PHASE_BEGAN, NS_PHASE_CHANGED, NS_PHASE_ENDED = 1, 4, 8


def ns(event):
    return NSEvent.eventWithCGEvent_(event)


def test_pinch_change_is_a_magnify_event_with_the_delta():
    e = ns(gesture_event("pinch", 10, 20, "change", 0.25, None))
    assert e.type() == NS_MAGNIFY
    assert e.magnification() == pytest.approx(0.25)
    assert e.phase() == NS_PHASE_CHANGED


def test_pinch_begin_and_end_map_to_appkit_phases():
    assert ns(gesture_event("pinch", 0, 0, "begin", 0.0, None)).phase() == NS_PHASE_BEGAN
    assert ns(gesture_event("pinch", 0, 0, "end", 0.0, None)).phase() == NS_PHASE_ENDED


def test_rotate_change_carries_degrees():
    e = ns(gesture_event("rotate", 0, 0, "change", 15.0, None))
    assert e.type() == NS_ROTATE
    assert e.rotation() == pytest.approx(15.0)


@pytest.mark.parametrize(
    ("direction", "dx", "dy"),
    [("left", 1.0, 0.0), ("right", -1.0, 0.0), ("up", 0.0, 1.0), ("down", 0.0, -1.0)],
)
def test_swipe_direction_follows_appkit_convention(direction, dx, dy):
    e = ns(gesture_event("swipe", 0, 0, "end", 1.0, direction))
    assert e.type() == NS_SWIPE
    assert (e.deltaX(), e.deltaY()) == (dx, dy)


def test_swipe_needs_a_known_direction():
    with pytest.raises(ValueError, match="direction"):
        gesture_event("swipe", 0, 0, "end", 1.0, "sideways")


def test_discrete_gestures_are_posted_once_on_end():
    assert gesture_event("swipe", 0, 0, "begin", 0.0, "left") is None
    assert gesture_event("swipe", 0, 0, "change", 0.1, "left") is None
    assert gesture_event("smart_zoom", 0, 0, "begin", 0.0, None) is None
    assert ns(gesture_event("smart_zoom", 0, 0, "end", 0.0, None)).type() == NS_SMART_MAGNIFY


def test_event_location_is_the_gesture_point():
    loc = Quartz.CGEventGetLocation(gesture_event("pinch", 100, 200, "change", 0.1, None))
    assert (loc.x, loc.y) == (100, 200)


def test_system_gestures_map_to_hotkeys():
    b = MacBackend()
    assert b.system_gesture_combo("mission_control") == "ctrl+up"
    assert b.system_gesture_combo("app_expose") == "ctrl+down"
    assert b.system_gesture_combo("next_space") == "ctrl+right"
    assert b.system_gesture_combo("previous_space") == "ctrl+left"
    assert b.system_gesture_combo("show_desktop") == "fn+f11"
    assert b.system_gesture_combo("launchpad") is None
