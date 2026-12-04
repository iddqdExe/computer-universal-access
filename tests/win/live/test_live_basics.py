"""Live basics: DPI awareness, structure layouts and the test window process."""

import ctypes
import time

import pytest

from cua.win import WinBackend, api, dpi

from .helpers import require_front

pytestmark = pytest.mark.live

GW_OWNER = 4


def test_dpi_is_per_monitor_v2():
    WinBackend()
    assert dpi.is_per_monitor_v2()


def test_sizeof_input_is_40():
    assert ctypes.sizeof(api.INPUT) == 40


def test_structures_have_their_x64_sizes():
    sizes = {
        api.POINT: 8, api.RECT: 16, api.MOUSEINPUT: 32, api.KEYBDINPUT: 24,
        api.HARDWAREINPUT: 8, api.MONITORINFOEXW: 104, api.BITMAPINFOHEADER: 40,
        api.CURSORINFO: 24, api.ICONINFO: 32, api.PROCESSENTRY32W: 568, api.MSG: 48,
        api.WNDCLASSEXW: 80, api.LUID: 8, api.DISPLAYCONFIG_PATH_INFO: 72,
        api.DISPLAYCONFIG_MODE_INFO: 64, api.DISPLAYCONFIG_DEVICE_INFO_HEADER: 20,
        api.DISPLAYCONFIG_SOURCE_DEVICE_NAME: 84, api.DISPLAYCONFIG_TARGET_DEVICE_NAME: 420,
        api.SID_AND_ATTRIBUTES: 16, api.TOKEN_MANDATORY_LABEL: 16, api.SIZE: 8, api.GUID: 16,
        api.BLENDFUNCTION: 4, api.NOTIFYICONDATAW: 976,
    }
    assert ({s.__name__: ctypes.sizeof(s) for s in sizes}
            == {s.__name__: size for s, size in sizes.items()})


def test_notifyicondata_has_its_x64_layout():
    offsets = {name: getattr(api.NOTIFYICONDATAW, name).offset for name in (
        "hWnd", "hIcon", "szTip", "dwState", "szInfo", "uVersion", "szInfoTitle", "guidItem",
        "hBalloonIcon")}
    assert offsets == {"hWnd": 8, "hIcon": 32, "szTip": 40, "dwState": 296, "szInfo": 304,
                       "uVersion": 816, "szInfoTitle": 820, "guidItem": 952,
                       "hBalloonIcon": 968}


def test_testwindow_reports_ready(target):
    assert target.hwnd
    assert api.user32.IsWindowVisible(target.hwnd)
    assert set(target.rects) == {"client", "button", "edit", "memo", "patch"}
    pid = api.DWORD()
    api.user32.GetWindowThreadProcessId(target.hwnd, ctypes.byref(pid))
    assert pid.value == target.pid
    client, patch = target.rects["client"], target.rects["patch"]
    assert (client.width, client.height, patch.width, patch.height) == (600, 400, 80, 40)


def test_testwindow_becomes_the_active_window(target):
    deadline = time.monotonic() + 2
    while api.user32.GetForegroundWindow() != target.hwnd:
        assert time.monotonic() < deadline, "the test window did not become the active window"
        time.sleep(0.05)


def test_the_patch_is_magenta_on_screen(backend, target):
    require_front(backend, target)
    p = target.rects["patch"]
    screen = api.user32.GetDC(None)
    try:
        color = api.gdi32.GetPixel(screen, int(p.x + p.width / 2), int(p.y + p.height / 2))
    finally:
        api.user32.ReleaseDC(None, screen)
    assert f"{color:06x}" == "ff00ff"  # COLORREF is 0x00BBGGRR


def test_testwindow_answers_commands_and_quits_with_a_dialog_open(target):
    assert target.send("text") == ""
    assert target.send("top") == "0"
    dialog = int(target.send("dialog"))
    assert api.user32.IsWindow(dialog)
    assert api.user32.GetWindow(dialog, GW_OWNER) == target.hwnd
    target.close()
    assert target.proc.returncode == 0
