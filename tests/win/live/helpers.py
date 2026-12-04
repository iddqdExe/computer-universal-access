"""The test window fixture and guards for live tests (they drive the real mouse and keyboard).

Safety: a test that sends input first calls require_front, so input goes nowhere but our own
test window.
"""

from __future__ import annotations

import os
import time
from typing import NoReturn

import pytest

from cua.win import api
from cua.win.testwindow import TestWindowProcess

GA_ROOT = 2


@pytest.fixture
def target():
    """python -m cua.win.testwindow in its own process; closed after the test."""
    window = TestWindowProcess.start()
    try:
        yield window
    finally:
        window.close()


def require_front(backend, target: TestWindowProcess, timeout: float = 2.0) -> None:
    """Skip the test (on CI fail it, see unmet), before it sends any input, unless the test
    window is the active window and on top at the centre of its client area and of each
    control, where input goes.

    Windows itself is asked, not the backend under test."""
    deadline = time.monotonic() + timeout
    while not _front_and_on_top(target):
        if time.monotonic() >= deadline:
            unmet("the test window is not the active window on top; no input sent")
        time.sleep(0.05)


def unmet(reason: str) -> NoReturn:
    """Skip a test whose precondition does not hold; on CI fail it: the runner meets every
    precondition, so a skip there would hide a broken test behind a green job."""
    if os.environ.get("CI") == "true":
        pytest.fail(reason)
    pytest.skip(reason)


def _front_and_on_top(target: TestWindowProcess) -> bool:
    user32 = api.user32
    if user32.GetForegroundWindow() != target.hwnd:
        return False
    for r in target.rects.values():
        under = user32.WindowFromPoint(api.POINT(int(r.x + r.width // 2),
                                                 int(r.y + r.height // 2)))
        if not under or user32.GetAncestor(under, GA_ROOT) != target.hwnd:
            return False
    return True
