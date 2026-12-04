"""TEMPORARY: the window must be on screen as soon as start() returns, every time."""

import pytest

from cua.win import WinBackend, api
from cua.win.testwindow import TestWindowProcess

pytestmark = pytest.mark.live


def test_patch_is_on_screen_right_after_start_every_time():
    WinBackend()
    seen = []
    for _ in range(10):
        w = TestWindowProcess.start()
        try:
            p = w.rects["patch"]
            screen = api.user32.GetDC(None)
            try:
                color = api.gdi32.GetPixel(screen, int(p.x + p.width / 2),
                                           int(p.y + p.height / 2))
            finally:
                api.user32.ReleaseDC(None, screen)
            seen.append((f"{color:06x}", api.user32.GetForegroundWindow() == w.hwnd))
        finally:
            w.close()
    assert all(c == "ff00ff" and front for c, front in seen), seen
