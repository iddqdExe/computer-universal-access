"""Live trackpad gesture tests: synthetic gestures must reach an AppKit view."""

import pytest

from .helpers import TestWindow, display, pump

pytestmark = pytest.mark.live


@pytest.fixture
def win():
    w = TestWindow(display(1))
    pump(0.2)
    yield w
    w.close()


def _center(w):
    cx, cy = w.gesture_center()
    w.assert_on_top(cx, cy)
    return cx, cy


def test_pinch_and_rotate_reach_view(runtime, win):
    cx, cy = _center(win)
    runtime.actions.gesture("pinch", cx, cy, amount=0.5)
    pump(0.3)
    assert win.gestures.magnification == pytest.approx(0.5, rel=0.1)
    runtime.actions.gesture("rotate", cx, cy, amount=30)
    pump(0.3)
    assert win.gestures.rotation == pytest.approx(30, rel=0.1)


def test_swipe_direction_and_smart_zoom(runtime, win):
    cx, cy = _center(win)
    runtime.actions.gesture("swipe", cx, cy, amount=1, direction="left", fingers=3)
    pump(0.3)
    assert win.gestures.swipe_dx > 0  # AppKit: positive deltaX is a swipe to the left
    runtime.actions.gesture("swipe", cx, cy, amount=1, direction="right", fingers=3)
    pump(0.3)
    assert win.gestures.swipe_dx == 0
    runtime.actions.gesture("smart_zoom", cx, cy, amount=1)
    pump(0.3)
    assert win.gestures.smart_magnify_calls == 1
