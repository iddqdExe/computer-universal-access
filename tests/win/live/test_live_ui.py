"""Live tray icon, frame and stop hotkey: WinUI on its own thread, as the server runs it.

The stop hotkey is sent only on CI (CI=true): ctrl+alt+esc on a person's machine could reach the
app in front of them. There the test window is in front first, so Ctrl and Alt go to it."""

import ctypes
import os
import threading
import time
from ctypes import byref, sizeof

import pytest
from PIL import Image, ImageDraw

from cua.config import load_settings
from cua.core.control import Control
from cua.core.held import HeldRegistry
from cua.core.indicator import overlay_label
from cua.core.keys import parse_combo
from cua.win import api
from cua.win import ui as win_ui

from .helpers import require_front, unmet

pytestmark = pytest.mark.live

ORANGE = (0xFF, 0x8A, 0x00)
TOLERANCE = 8
GWL_EXSTYLE, GA_ROOT = -20, 2
WDA_NONE = 0
# layered, transparent to clicks, topmost, tool window, never activated
FRAME_EX_STYLE = 0x00080000 | 0x00000020 | 0x00000008 | 0x00000080 | 0x08000000


class NOTIFYICONIDENTIFIER(ctypes.Structure):
    _fields_ = [("cbSize", api.DWORD), ("hWnd", api.HWND), ("uID", api.UINT),
                ("guidItem", api.GUID)]


@pytest.fixture
def make_ui(backend):
    started = []

    def start():
        control = Control(HeldRegistry())
        indicator = win_ui.WinUI(control, load_settings({}), backend)
        control.on_change = indicator.on_state
        indicator.start()
        started.append(indicator)
        return indicator

    yield start
    for indicator in started:
        indicator.stop()


@pytest.fixture
def indicator(make_ui):
    return make_ui()


def wait_for(condition, timeout=1.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def near(colour, expected):
    return all(abs(a - b) <= TOLERANCE for a, b in zip(colour, expected, strict=True))


def orange_share(image, box):
    crop = image.crop(box)
    return sum(n for n, colour in crop.getcolors(crop.width * crop.height)
               if near(colour, ORANGE)) / (crop.width * crop.height)


def left_edge(display):
    return 0, 0, win_ui.BORDER_WIDTH, display.pixel_size[1]


def tray_icon_shown(hwnd):
    """Whether Explorer has our tray icon, asked of Explorer itself."""
    shell32 = ctypes.WinDLL("shell32")
    shell32.Shell_NotifyIconGetRect.argtypes = [ctypes.POINTER(NOTIFYICONIDENTIFIER),
                                                ctypes.POINTER(api.RECT)]
    shell32.Shell_NotifyIconGetRect.restype = api.HRESULT
    identifier = NOTIFYICONIDENTIFIER(cbSize=sizeof(NOTIFYICONIDENTIFIER), hWnd=hwnd,
                                      uID=win_ui.TRAY_ID)
    return shell32.Shell_NotifyIconGetRect(byref(identifier), byref(api.RECT())) == 0


def test_overlay_shows_and_is_not_captured(indicator, backend):
    indicator.on_state("active", 1)
    assert wait_for(lambda: indicator.overlay_visible(1))
    hwnd = indicator.overlay_window(1)
    affinity = api.DWORD()
    assert api.user32.GetWindowDisplayAffinity(hwnd, byref(affinity))
    assert affinity.value == win_ui.WDA_EXCLUDEFROMCAPTURE
    d = backend.displays()[0]
    assert orange_share(backend.capture(d), left_edge(d)) < 0.5


def test_the_frame_covers_the_display_and_takes_no_focus_or_clicks(indicator, backend, target):
    require_front(backend, target)
    indicator.on_state("active", 1)
    assert wait_for(lambda: indicator.overlay_visible(1))
    hwnd = indicator.overlay_window(1)
    d = backend.displays()[0]
    rect = api.RECT()
    assert api.user32.GetWindowRect(hwnd, byref(rect))
    assert (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top) == (
        d.bounds.x, d.bounds.y, *d.pixel_size)
    style = api.user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
    assert style & FRAME_EX_STYLE == FRAME_EX_STYLE, hex(style)
    require_front(backend, target)  # still the active window, still on top under the pointer
    under = api.user32.WindowFromPoint(api.POINT(int(d.bounds.x) + 1, int(d.bounds.y) + 300))
    assert api.user32.GetAncestor(under, GA_ROOT) != hwnd  # a click on the frame goes through


def test_the_frame_is_drawn(indicator, backend):
    """Let into screenshots for a moment, the frame shows orange: it is on screen, so the test
    above shows that it is left out, not that it is missing."""
    indicator.on_state("active", 1)
    assert wait_for(lambda: indicator.overlay_visible(1))
    hwnd = indicator.overlay_window(1)
    d = backend.displays()[0]
    assert api.user32.SetWindowDisplayAffinity(hwnd, WDA_NONE), ctypes.get_last_error()
    try:
        time.sleep(0.1)
        image = backend.capture(d)
    finally:
        api.user32.SetWindowDisplayAffinity(hwnd, win_ui.WDA_EXCLUDEFROMCAPTURE)
    assert orange_share(image, left_edge(d)) > 0.9


def test_overlay_hides_shortly_after_idle_and_at_once_when_stopped(indicator, backend):
    control = indicator.control
    with control.acting(1):
        assert wait_for(lambda: indicator.overlay_visible(1))
    time.sleep(0.5)
    assert indicator.overlay_visible(1)  # no flicker between quick actions
    assert wait_for(lambda: not indicator.overlay_visible(1), timeout=2.0)
    with control.acting(None):  # every display
        assert wait_for(lambda: all(indicator.overlay_visible(d.index)
                                    for d in backend.displays()))
        control.stop("test")
    assert wait_for(lambda: not indicator.overlay_visible(1), timeout=0.5)


def test_hotkey_stops_control(indicator, backend, target):
    if os.environ.get("CI") != "true":
        pytest.skip("sends ctrl+alt+esc, which only the CI runner may get")
    assert indicator.hotkey_ok and backend.hotkey_ok
    require_front(backend, target)
    pressed = []
    try:
        for key in ("ctrl", "alt", "esc"):
            backend.key(key, True)
            pressed.append(key)
    finally:
        for key in reversed(pressed):
            backend.key(key, False)
    assert wait_for(lambda: indicator.control.state == "stopped")


def test_tray_icon_added(indicator):
    assert indicator.tray_ok
    hwnd = indicator._hwnd
    assert tray_icon_shown(hwnd)
    indicator.on_state("active", None)
    indicator.on_state("stopped", None)
    time.sleep(0.2)
    assert indicator.tray_ok and tray_icon_shown(hwnd)


def test_stop_removes_the_icon_the_hotkey_and_the_frames(make_ui):
    indicator = make_ui()
    if not indicator.hotkey_ok:
        unmet("the stop hotkey is taken by another app")
    hwnd = indicator._hwnd
    indicator.on_state("active", 1)
    assert wait_for(lambda: indicator.overlay_visible(1))
    frame = indicator.overlay_window(1)
    indicator.stop()
    assert not any(t.name == "cua-ui" for t in threading.enumerate())
    assert not api.user32.IsWindow(frame) and not api.user32.IsWindow(hwnd)
    assert (indicator.tray_ok, indicator.hotkey_ok) == (False, False)
    assert not tray_icon_shown(hwnd)
    modifiers, vk = win_ui.hotkey_spec(parse_combo("ctrl+alt+esc"))
    assert api.user32.RegisterHotKey(None, 1, modifiers, vk)  # free again
    api.user32.UnregisterHotKey(None, 1)


def test_the_label_font_has_every_character_of_the_label():
    font = win_ui._font(26)
    assert font.path.lower().endswith("segoeuib.ttf")

    def glyph(ch):
        image = Image.new("L", (64, 64))
        ImageDraw.Draw(image).text((8, 8), ch, font=font, fill=255)
        return image.tobytes()

    missing = glyph("\U000F0000")  # a private use character no font has
    label = overlay_label("Ctrl+Alt+Esc")
    assert [ch for ch in sorted(set(label)) if not ch.isspace() and glyph(ch) == missing] == []


def test_zz_temporary_probe(request, backend):
    """Temporary: reports the outcomes of this file's tests on the runner, then fails."""
    stats = request.config.pluginmanager.get_plugin("terminalreporter").stats
    outcomes = sorted(
        (report.nodeid.split("::")[-1], report.when, outcome, round(report.duration, 2))
        for outcome, reports in stats.items() for report in reports
        if getattr(report, "nodeid", "").startswith("tests/win/live/test_live_ui.py")
        and (report.when == "call" or outcome != "passed"))
    pytest.fail(f"PROBE font={win_ui._font(13).path} outcomes={outcomes}")
