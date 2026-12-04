"""The test window fixture and guards for live tests (they drive the real mouse and keyboard).

Safety: a test that sends input first calls require_front, so input goes nowhere but our own
test window.
"""

from __future__ import annotations

import time

import pytest

from cua.win import api
from cua.win.testwindow import TestWindowProcess


@pytest.fixture
def target():
    """python -m cua.win.testwindow in its own process; closed after the test."""
    window = TestWindowProcess.start()
    try:
        yield window
    finally:
        window.close()


def require_front(backend, target: TestWindowProcess, timeout: float = 2.0) -> None:
    """Skip the test, before it sends any input, unless the test window is the active window.

    Windows itself is asked, not the backend under test."""
    deadline = time.monotonic() + timeout
    while api.user32.GetForegroundWindow() != target.hwnd:
        if time.monotonic() >= deadline:
            pytest.skip("the test window is not the active window; no input sent")
        time.sleep(0.05)
