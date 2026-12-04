"""cua.win.displays and cua.win.capture: their pure parts, and monitors and screenshots over fake
DLLs (runs on the Mac and on Windows)."""

import ctypes

import pytest

from cua.core.backend import BackendError
from cua.core.geometry import Display, Rect
from cua.win import WinBackend, api, capture, displays, integrity
from cua.win.capture import bgra_to_image
from cua.win.displays import display_from, monitor_name

PRIMARY = 1  # MONITORINFOF_PRIMARY
QDC_ONLY_ACTIVE_PATHS, GET_SOURCE_NAME, GET_TARGET_NAME = 0x2, 1, 2
ERROR_INSUFFICIENT_BUFFER, ERROR_ACCESS_DENIED = 122, 5
ADAPTER = 0x5A  # LowPart of the LUID of the one display adapter
SRCCOPY, CAPTUREBLT, DI_NORMAL, CURSOR_SHOWING = 0x00CC0020, 0x40000000, 0x0003, 0x1
MONITOR_DEFAULTTONULL = 0
LOCKED = "Screen capture failed; the screen may be locked. Ask the user to unlock it."
INTERNAL, DISPLAYPORT_EMBEDDED, UDI_EMBEDDED = 0x80000000, 11, 13  # output technologies
HDMI, DISPLAYPORT_EXTERNAL, OTHER = 5, 10, 0xFFFFFFFF


@pytest.fixture(autouse=True)
def no_windows_error(monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)  # not on a Mac
    monkeypatch.setattr(ctypes, "set_last_error", lambda code: 0, raising=False)


def test_display_from_monitor_info_negative_rect():
    d = display_from(r"\\.\DISPLAY2", (-1920, -200, 0, 880), False, "DELL U2720Q", 150)
    assert d.bounds == Rect(-1920, -200, 1920, 1080)
    assert d.scale == 1.0
    assert (d.index, d.id, d.is_primary, d.notch) == (0, r"\\.\DISPLAY2", False, None)
    assert d.pixel_size == (1920, 1080)


def test_display_name_shows_windows_scale():
    assert display_from("\\\\.\\DISPLAY1", (0, 0, 3840, 2160), True, "DELL U2720Q",
                        150).name == "DELL U2720Q (150%)"


def test_a_display_without_a_name_has_no_number_to_mistake_for_its_index():
    # an agent reads "Display 2 (100%)" as display=2, whatever index it has
    assert display_from("\\\\.\\DISPLAY2", (0, 0, 1920, 1080), False, None,
                        100).name == "Display (100%)"
    assert display_from("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), True, "Built-in display",
                        125).name == "Built-in display (125%)"


@pytest.mark.parametrize("technology", [INTERNAL, DISPLAYPORT_EMBEDDED, UDI_EMBEDDED])
def test_an_unnamed_internal_panel_is_the_built_in_display(technology):
    assert monitor_name("", technology) == "Built-in display"
    assert monitor_name("Color LCD", technology) == "Color LCD"


@pytest.mark.parametrize("technology", [HDMI, DISPLAYPORT_EXTERNAL, OTHER])
def test_an_unnamed_external_monitor_has_no_name(technology):
    assert monitor_name("", technology) is None
    assert monitor_name("DELL U2720Q", technology) == "DELL U2720Q"


def test_bgra_to_image():
    image = bgra_to_image(bytes([0, 0, 255, 0, 255, 0, 0, 0]), 2, 1)
    assert (image.mode, image.size) == ("RGB", (2, 1))
    assert [image.getpixel((x, 0)) for x in range(2)] == [(255, 0, 0), (0, 0, 255)]


class FakeMonitors:
    """Monitors as EnumDisplayMonitors, GetMonitorInfoW and GetDpiForMonitor report them, and the
    display paths QueryDisplayConfig reports, named by DisplayConfigGetDeviceInfo."""

    def __init__(self) -> None:
        # handle: (device, (left, top, right, bottom), flags, dpi); None: gone when asked about
        self.monitors = {
            11: (r"\\.\DISPLAY2", (-1920, -200, 0, 880), 0, 144),
            12: (r"\\.\DISPLAY1", (0, 0, 2560, 1440), PRIMARY, 96),
            13: None,
        }
        # (source id, its GDI device name, target id, the monitor's friendly name, its output
        # technology)
        self.paths = [(0, r"\\.\DISPLAY1", 7, "", HDMI),
                      (1, r"\\.\DISPLAY2", 8, "DELL U2720Q", DISPLAYPORT_EXTERNAL)]
        self.query_status = [ERROR_INSUFFICIENT_BUFFER, 0]  # the layout changed meanwhile

    def EnumDisplayMonitors(self, dc, clip, proc, data):
        assert (dc, clip) == (None, None)
        for monitor in self.monitors:
            if not proc(monitor, None, None, data):
                break
        return 1

    def GetMonitorInfoW(self, monitor, info):
        if self.monitors[monitor] is None:
            return 0
        device, (left, top, right, bottom), flags, _ = self.monitors[monitor]
        i = info._obj
        assert i.cbSize == ctypes.sizeof(api.MONITORINFOEXW)
        i.rcMonitor, i.dwFlags, i.szDevice = api.RECT(left, top, right, bottom), flags, device
        return 1

    def GetDpiForMonitor(self, monitor, kind, x, y):
        if self.monitors[monitor] is None:
            return -2147024809  # E_INVALIDARG
        assert kind == 0  # MDT_EFFECTIVE_DPI
        x._obj.value = y._obj.value = self.monitors[monitor][3]
        return 0

    def GetDisplayConfigBufferSizes(self, flags, paths, modes):
        assert flags == QDC_ONLY_ACTIVE_PATHS
        paths._obj.value, modes._obj.value = len(self.paths), 2 * len(self.paths)
        return 0

    def QueryDisplayConfig(self, flags, count, paths, mode_count, modes, topology):
        assert (flags, topology) == (QDC_ONLY_ACTIVE_PATHS, None)
        assert (len(paths), len(modes)) == (count._obj.value, mode_count._obj.value)
        status = self.query_status.pop(0)
        if status:
            return status
        for path, (source, _, target, _, _) in zip(paths, self.paths, strict=False):
            path.sourceInfo.adapterId.LowPart, path.sourceInfo.id = ADAPTER, source
            path.targetInfo.adapterId.LowPart, path.targetInfo.id = ADAPTER, target
        count._obj.value = len(self.paths)
        return 0

    def DisplayConfigGetDeviceInfo(self, request):
        packet = request._obj
        header = packet.header
        assert header.size == ctypes.sizeof(packet) and header.adapterId.LowPart == ADAPTER
        if header.type == GET_SOURCE_NAME:
            packet.viewGdiDeviceName = next(g for s, g, _, _, _ in self.paths if s == header.id)
        else:
            assert header.type == GET_TARGET_NAME
            name, technology = next((f, o) for _, _, t, f, o in self.paths if t == header.id)
            packet.monitorFriendlyDeviceName, packet.outputTechnology = name, technology
        return 0


@pytest.fixture
def monitors(fake_dll, monkeypatch):
    m = FakeMonitors()
    monkeypatch.setattr(integrity, "input_desktop_name", lambda: "Default")
    names = ("EnumDisplayMonitors", "GetMonitorInfoW", "GetDisplayConfigBufferSizes",
             "QueryDisplayConfig", "DisplayConfigGetDeviceInfo")
    fake_dll("user32", **{name: getattr(m, name) for name in names})
    fake_dll("shcore", GetDpiForMonitor=m.GetDpiForMonitor)
    return m


def test_list_displays_names_each_monitor_and_numbers_the_primary_first(monitors):
    assert displays.list_displays() == [
        Display(1, r"\\.\DISPLAY1", "Display (100%)", Rect(0, 0, 2560, 1440), 1.0, True),
        Display(2, r"\\.\DISPLAY2", "DELL U2720Q (150%)", Rect(-1920, -200, 1920, 1080), 1.0,
                False),
    ]
    assert monitors.query_status == []  # asked again after the layout changed


def test_list_displays_names_a_laptop_panel_the_built_in_display(monitors):
    monitors.paths[0] = (0, r"\\.\DISPLAY1", 7, "", INTERNAL)
    assert [d.name for d in displays.list_displays()] == ["Built-in display (100%)",
                                                          "DELL U2720Q (150%)"]


def test_list_displays_falls_back_to_unnumbered_names_without_display_config(monitors):
    monitors.query_status = [ERROR_ACCESS_DENIED]
    assert [d.name for d in displays.list_displays()] == ["Display (100%)", "Display (150%)"]


SMALL = Display(2, r"\\.\DISPLAY2", "Display (100%)", Rect(-64, -32, 64, 32), 1.0, False)
SCREEN_BGRX = bytes([48, 32, 16, 0])  # every pixel of the fake screen: RGB (16, 32, 48)
STOCK_BITMAP = 1  # the 1x1 bitmap a new memory DC holds
CURSOR = 77


class FakeGdi:
    """GDI and the cursor over a screen of one colour. A handle it gives out stays in `live`
    until it is released; drawing reaches a DIB only at GdiFlush, as GDI batches it."""

    def __init__(self) -> None:
        self.live: dict[int, str] = {}
        self.made: dict[int, str] = {}
        self.selected: dict[int, int] = {}  # memory DC -> the bitmap selected into it
        self.dibs: dict[int, ctypes.Array] = {}
        self.pending: list = []
        self.calls: list[tuple] = []
        self.fail: str | None = None  # the name of a call that fails
        self.cursor = (CURSOR_SHOWING, -30, -15)  # flags, x, y
        self.monitor: int | None = 5  # the monitor MonitorFromRect finds; None: none is there

    def _new(self, kind: str) -> int:
        handle = 100 + len(self.made)
        self.live[handle] = self.made[handle] = kind
        return handle

    def _release(self, handle: int, kind: str) -> int:
        assert self.live.pop(handle) == kind
        return 1

    def MonitorFromRect(self, rect, flags):
        r = rect._obj
        self.calls.append(("MonitorFromRect", r.left, r.top, r.right, r.bottom, flags))
        return self.monitor

    def GetDC(self, hwnd):
        assert hwnd is None
        return None if self.fail == "GetDC" else self._new("screen dc")

    def ReleaseDC(self, hwnd, dc):
        assert hwnd is None
        return self._release(dc, "screen dc")

    def CreateCompatibleDC(self, dc):
        assert self.live[dc] == "screen dc"
        if self.fail == "CreateCompatibleDC":
            return None
        memory = self._new("memory dc")
        self.selected[memory] = STOCK_BITMAP
        return memory

    def DeleteDC(self, dc):
        assert self.selected.pop(dc) == STOCK_BITMAP  # the DC got its own bitmap back
        return self._release(dc, "memory dc")

    def CreateDIBSection(self, dc, header, usage, bits, section, offset):
        h = header._obj
        self.calls.append(("CreateDIBSection", h.biSize, h.biWidth, h.biHeight, h.biPlanes,
                           h.biBitCount, h.biCompression, usage, section, offset))
        if self.fail == "CreateDIBSection":
            return None
        bitmap = self._new("bitmap")
        self.dibs[bitmap] = ctypes.create_string_buffer(h.biWidth * abs(h.biHeight) * 4)
        bits._obj.value = ctypes.addressof(self.dibs[bitmap])
        return bitmap

    def SelectObject(self, dc, obj):
        if self.fail == "SelectObject":
            return None
        previous, self.selected[dc] = self.selected[dc], obj
        return previous

    def DeleteObject(self, obj):
        assert obj not in self.selected.values()  # GDI does not delete a selected bitmap
        return self._release(obj, "bitmap")

    def BitBlt(self, dc, x, y, width, height, source, sx, sy, rop):
        self.calls.append(("BitBlt", self.made[dc], x, y, width, height, self.made[source], sx,
                           sy, rop))
        if self.fail == "BitBlt":
            return 0
        dib = self.dibs[self.selected[dc]]
        self.pending.append(lambda: ctypes.memmove(dib, SCREEN_BGRX * (width * height),
                                                   width * height * 4))
        return 1

    def GdiFlush(self):
        for draw in self.pending:
            draw()
        self.pending.clear()
        return 1

    def GetCursorInfo(self, info):
        i = info._obj
        assert i.cbSize == ctypes.sizeof(api.CURSORINFO)
        i.flags, i.ptScreenPos.x, i.ptScreenPos.y = self.cursor
        i.hCursor = CURSOR
        return 1

    def GetIconInfo(self, icon, info):
        assert icon == CURSOR
        i = info._obj
        i.xHotspot, i.yHotspot = 4, 2
        i.hbmMask, i.hbmColor = self._new("bitmap"), self._new("bitmap")
        return 1

    def DrawIconEx(self, dc, x, y, icon, width, height, step, brush, flags):
        self.calls.append(("DrawIconEx", self.made[dc], x, y, icon, width, height, step, brush,
                           flags))
        self.pending.append(lambda: None)
        return 1


@pytest.fixture
def gdi(fake_dll):
    g = FakeGdi()
    fake_dll("user32", **{name: getattr(g, name) for name in (
        "MonitorFromRect", "GetDC", "ReleaseDC", "GetCursorInfo", "GetIconInfo", "DrawIconEx")})
    fake_dll("gdi32", **{name: getattr(g, name) for name in (
        "CreateCompatibleDC", "DeleteDC", "CreateDIBSection", "SelectObject", "DeleteObject",
        "BitBlt", "GdiFlush")})
    return g


def test_capture_blits_the_display_into_a_top_down_dib_with_the_cursor(gdi):
    image = capture.capture(SMALL)
    assert (image.mode, image.size) == ("RGB", (64, 32))
    assert image.getextrema() == ((16, 16), (32, 32), (48, 48))  # read after GdiFlush
    assert gdi.calls == [
        ("MonitorFromRect", -64, -32, 0, 0, MONITOR_DEFAULTTONULL),
        ("CreateDIBSection", ctypes.sizeof(api.BITMAPINFOHEADER), 64, -32, 1, 32, 0, 0, None, 0),
        ("BitBlt", "memory dc", 0, 0, 64, 32, "screen dc", -64, -32, SRCCOPY | CAPTUREBLT),
        # the cursor at (-30, -15) with its hotspot at (4, 2), in the display's pixels
        ("DrawIconEx", "memory dc", 30, 15, CURSOR, 0, 0, 0, None, DI_NORMAL),
    ]
    assert gdi.pending == []  # flushed after the cursor too
    assert gdi.live == {}  # DCs, the DIB and the cursor's bitmaps


def test_a_hidden_cursor_is_not_drawn(gdi):
    gdi.cursor = (0, 0, 0)
    capture.capture(SMALL)
    assert [c[0] for c in gdi.calls] == ["MonitorFromRect", "CreateDIBSection", "BitBlt"]
    assert gdi.live == {}


@pytest.mark.parametrize(("call", "message"), [
    ("GetDC", r"^GetDC failed$"),
    ("CreateCompatibleDC", r"^CreateCompatibleDC failed$"),
    ("CreateDIBSection", r"^CreateDIBSection failed$"),
    ("SelectObject", r"^SelectObject failed$"),
    ("BitBlt", "^" + LOCKED.replace(".", r"\.") + "$"),
])
def test_a_failed_capture_releases_every_handle(gdi, call, message):
    gdi.fail = call
    with pytest.raises(BackendError, match=message):
        capture.capture(SMALL)
    assert gdi.live == {}


def test_capture_of_a_display_no_longer_connected_fails_before_any_gdi_work(gdi):
    gdi.monitor = None
    with pytest.raises(BackendError, match=r"^Display 2 is no longer connected; take a new "
                                           r"screenshot\.$"):
        capture.capture(SMALL)
    assert [c[0] for c in gdi.calls] == ["MonitorFromRect"]
    assert gdi.made == {}


def test_win_backend_lists_displays_and_captures_them(fake_dll, monkeypatch):
    fake_dll("user32", SetProcessDpiAwarenessContext=lambda context: 1)
    monkeypatch.setattr(displays, "list_displays", lambda: [SMALL])
    monkeypatch.setattr(capture, "capture", lambda display: ("image of", display))
    backend = WinBackend()
    assert backend.displays() == [SMALL]
    assert backend.capture(SMALL) == ("image of", SMALL)
