"""TEMPORARY: reports facts about the CI runner as a failing assertion (read from annotations)."""

import ctypes
import sys

import pytest

from cua.win import WinBackend, api

pytestmark = pytest.mark.live


def _pixel(r):
    screen = api.user32.GetDC(None)
    try:
        return f"{api.gdi32.GetPixel(screen, int(r.x + r.width / 2), int(r.y + r.height / 2)):06x}"
    finally:
        api.user32.ReleaseDC(None, screen)


def test_runner_info(target):
    WinBackend()
    u = api.user32
    fg = u.GetForegroundWindow()
    title = ctypes.create_unicode_buffer(256)
    if fg:
        u.GetWindowTextW(fg, title, 256)
    info = {
        "screen": (u.GetSystemMetrics(0), u.GetSystemMetrics(1)),
        "virtual": tuple(u.GetSystemMetrics(i) for i in (76, 77, 78, 79)),
        "monitors": u.GetSystemMetrics(80),
        "dpi": u.GetDpiForSystem(),
        "windows": tuple(sys.getwindowsversion()[:4]),
        "admin": api.shell32.IsUserAnAdmin(),
        "foreground_is_target": fg == target.hwnd,
        "foreground_title": title.value,
        "python": sys.version.split()[0],
        "launcher_pid": target.proc.pid,
        "window_pid": target.pid,
        "patch_pixel": _pixel(target.rects["patch"]),
        "rects": {k: tuple(map(int, (r.x, r.y, r.width, r.height)))
                  for k, r in target.rects.items()},
    }
    raise AssertionError(f"RUNNER INFO {info}")
