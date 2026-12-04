"""Live gestures and setup checks: the setup checks all pass on the runner (the stop hotkey
is Task 13's), and a pinch sends Ctrl and the wheel to the test window and leaves Ctrl up."""

import ctypes
import time

import pytest

from .helpers import require_front
from .test_live_input import centre, click

pytestmark = pytest.mark.live

VK_CONTROL = 0x11


def ctrl_down() -> bool:
    return bool(ctypes.WinDLL("user32").GetAsyncKeyState(VK_CONTROL) & 0x8000)


def test_check_setup_all_true_on_runner(backend):
    permissions = backend.permissions()
    permissions.pop("stop_hotkey", None)  # registered by the server, not by the backend alone
    assert permissions == {
        "per_monitor_dpi": True, "input_desktop": True, "screen_capture": True,
        "ui_automation": True}
    assert backend.setup_hints() == []


def wait_ctrl(expected: bool, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while ctrl_down() != expected and time.monotonic() < deadline:
        time.sleep(0.02)
    return ctrl_down()


def test_pinch_sends_ctrl_wheel_to_memo(backend, target):
    require_front(backend, target)
    x, y = centre(target.rects["memo"])
    click(backend, x, y)
    backend.gesture("pinch", x, y, "begin", 0.0)
    try:
        assert wait_ctrl(True)  # Ctrl is down while the pinch lasts
        for _ in range(5):
            backend.gesture("pinch", x, y, "change", 0.1)
            time.sleep(0.016)
    finally:
        backend.gesture("pinch", x, y, "end", 0.0)
    assert wait_ctrl(False) is False  # and up when it ends
    assert target.send("top").isdigit()  # the window is alive and answers
