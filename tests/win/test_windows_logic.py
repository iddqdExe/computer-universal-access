"""cua.win.windows and cua.win.procs: the window filters and program names, and the window
list, the window under a point, the active window, focus and process names over fake DLLs (runs
on the Mac and on Windows)."""

import ctypes
import os
import re

import pytest

from cua.core.backend import AppWindow, BackendError, WindowInfo
from cua.core.geometry import Rect
from cua.win import WinBackend, api, procs, windows
from cua.win.procs import app_names, uwp_app_pid
from cua.win.windows import RawWindow, layer_of, to_info

OWN = os.getpid()
TOPMOST, TOOL, LAYERED, TRANSPARENT = 0x8, 0x80, 0x80000, 0x20
SW_RESTORE, KEYUP, UNASSIGNED_VK = 9, 0x2, 0xE8
HWND_TOP, SWP_NOSIZE, SWP_NOMOVE, SWP_ASYNCWINDOWPOS = 0, 0x1, 0x2, 0x4000
CORE_WINDOW = "Windows.UI.Core.CoreWindow"
NO_WINDOW = r"^No window with id {}; call list_windows for current ids\.$"


@pytest.fixture(autouse=True)
def no_windows_error(monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)  # not on a Mac
    monkeypatch.setattr(ctypes, "set_last_error", lambda code: 0, raising=False)


def raw(**fields) -> RawWindow:
    window = dict(hwnd=0x1A2B, pid=4321, cls="Notepad", title="a.txt - Notepad",
                  rect=(100, 50, 900, 650), visible=True, cloaked=False, ex_style=0, owner=None)
    return RawWindow(**(window | fields))


def test_hidden_cloaked_tool_and_own_windows_are_dropped():
    assert layer_of(raw(), OWN) == 0
    assert layer_of(raw(visible=False), OWN) is None
    assert layer_of(raw(cloaked=True), OWN) is None  # another desktop, a suspended app
    assert layer_of(raw(ex_style=TOOL), OWN) is None
    assert layer_of(raw(ex_style=TOOL, owner=0x99), OWN) == 0  # a palette of an app window
    assert layer_of(raw(pid=OWN), OWN) is None
    assert layer_of(raw(rect=(100, 50, 100, 650)), OWN) is None
    assert layer_of(raw(rect=(100, 50, 900, 50)), OWN) is None


def test_layers():
    assert layer_of(raw(cls="#32768"), OWN) == 1
    assert layer_of(raw(cls="Shell_TrayWnd"), OWN) == 1
    assert layer_of(raw(cls="Shell_SecondaryTrayWnd"), OWN) == 1
    assert layer_of(raw(cls="Progman"), OWN) == -1
    assert layer_of(raw(cls="WorkerW"), OWN) == -1
    assert layer_of(raw(), OWN) == 0
    assert layer_of(raw(ex_style=TOPMOST), OWN) == 1
    # menus and the taskbar are tool windows no window owns, yet they keep their layer
    assert layer_of(raw(cls="#32768", ex_style=TOOL | TOPMOST), OWN) == 1
    assert layer_of(raw(cls="Shell_TrayWnd", ex_style=TOOL | TOPMOST), OWN) == 1


def test_app_names_fall_back_to_exe_stem():
    assert app_names(None, r"C:\Windows\notepad.exe") == ("notepad", "notepad")
    assert app_names("Блокнот", r"C:\Windows\notepad.exe") == ("Блокнот", "notepad")
    assert app_names("  ", r"C:\Program Files\Foo\FooBar.EXE") == ("FooBar", "foobar")


def test_uwp_frame_resolves_to_core_window_pid():
    assert uwp_app_pid(100, [("Windows.UI.Core.CoreWindow", 222)]) == 222
    assert uwp_app_pid(100, [("ApplicationFrameInputSinkWindow", 100),
                             ("Windows.UI.Core.CoreWindow", 222)]) == 222
    assert uwp_app_pid(100, [("ApplicationFrameInputSinkWindow", 100)]) == 100
    assert uwp_app_pid(100, []) == 100  # a suspended app's CoreWindow leaves its frame


def test_to_info_carries_owner_and_exe():
    assert to_info(raw(owner=0x99), "Блокнот", "notepad", 0) == WindowInfo(
        id=str(0x1A2B), app="Блокнот", pid=4321, title="a.txt - Notepad",
        bounds=Rect(100, 50, 800, 600), layer=0, owner=str(0x99), exe="notepad")
    assert to_info(raw(), "Notepad", "notepad", 1).owner is None
    assert to_info(raw(), "Notepad", "notepad", 1).layer == 1
    assert to_info(raw(), "Notepad", "notepad", 1).shell is False
    assert to_info(raw(), "Windows Explorer", "explorer", 1, shell=True).shell is True


# --- windows over a fake user32 and dwmapi ---------------------------------------------------

NAMES = {10: ("Notepad", "notepad"), 20: ("Old App", "old"), 40: ("Calculator", "calc")}
THIS_THREAD = 7


class FakeDesk:
    """Windows as user32 and dwmapi report them: top-level ones front to back, their children,
    the foreground window and what a click at a point would hit. Calls that change something
    are recorded in order."""

    def __init__(self) -> None:
        self.windows: dict[int, dict] = {}  # hwnd -> facts; top-level ones in Z order
        self.parent: dict[int, int] = {}  # child -> its parent
        self.foreground: int | None = None
        self.shell: int | None = None  # what GetShellWindow finds: the desktop of the shell
        self.shell_asked = 0
        self.hit: int | None = None  # what WindowFromPoint finds
        self.points: list[tuple[int, int]] = []
        self.calls: list[tuple] = []
        self.refuse = 0  # SetForegroundWindow refuses this many times
        self.attached = False
        self.fail_attached = ""  # the name of a call that raises while input is attached
        self.accept_input = True
        self.hung: set[int] = set()  # windows whose thread does not answer (IsHungAppWindow)

    def add(self, hwnd, pid=10, cls="Notepad", title="", frame=(0, 0, 100, 100), *,
            visible=True, cloaked=False, ex_style=0, owner=None, window_rect=None,
            iconic=False, thread=50):
        self.windows[hwnd] = dict(pid=pid, cls=cls, title=title, frame=frame, visible=visible,
                                  cloaked=cloaked, ex_style=ex_style, owner=owner,
                                  window_rect=window_rect or frame, iconic=iconic,
                                  thread=thread)

    def add_child(self, parent, hwnd, cls, pid):
        self.add(hwnd, pid=pid, cls=cls)
        self.parent[hwnd] = parent

    def _call(self, *call):
        self.calls.append(call)
        if self.attached and call[0] == self.fail_attached:
            raise OSError(f"{call[0]} broke")

    # user32
    def EnumWindows(self, proc, data):
        for hwnd in [h for h in self.windows if h not in self.parent]:
            if not proc(hwnd, data):
                break
        return 1

    def EnumChildWindows(self, parent, proc, data):
        for child in [c for c, p in self.parent.items() if p == parent]:
            if not proc(child, data):
                break
        return 1

    def GetWindowThreadProcessId(self, hwnd, pid):
        if hwnd not in self.windows:
            return 0
        if pid is not None:
            pid._obj.value = self.windows[hwnd]["pid"]
        return self.windows[hwnd]["thread"]

    def GetClassNameW(self, hwnd, buffer, size):
        buffer.value = self.windows[hwnd]["cls"][:size - 1]
        return len(buffer.value)

    def GetWindowTextLengthW(self, hwnd):
        return len(self.windows[hwnd]["title"])

    def GetWindowTextW(self, hwnd, buffer, size):
        buffer.value = self.windows[hwnd]["title"][:size - 1]
        return len(buffer.value)

    def GetWindowRect(self, hwnd, rect):
        rect._obj.left, rect._obj.top, rect._obj.right, rect._obj.bottom = (
            self.windows[hwnd]["window_rect"])
        return 1

    def IsWindowVisible(self, hwnd):
        return int(self.windows[hwnd]["visible"])

    def GetWindowLongW(self, hwnd, index):
        assert index == -20  # GWL_EXSTYLE
        return self.windows[hwnd]["ex_style"]

    def GetWindow(self, hwnd, command):
        assert command == 4  # GW_OWNER
        return self.windows[hwnd]["owner"]

    def WindowFromPoint(self, point):
        self.points.append((point.x, point.y))
        return self.hit

    def GetAncestor(self, hwnd, flags):
        assert flags == 2  # GA_ROOT
        while hwnd in self.parent:
            hwnd = self.parent[hwnd]
        return hwnd

    def GetForegroundWindow(self):
        return self.foreground

    def GetShellWindow(self):
        self.shell_asked += 1
        return self.shell

    def IsWindow(self, hwnd):
        return int(hwnd in self.windows)

    def IsIconic(self, hwnd):
        return int(self.windows[hwnd]["iconic"])

    # No ShowWindow or BringWindowToTop: they wait for the window's thread, which a hung app
    # never lets go of; a call to either fails a test here.
    def ShowWindowAsync(self, hwnd, command):
        self._call("ShowWindowAsync", hwnd, command)
        if command == SW_RESTORE and hwnd not in self.hung:  # a hung app restores nothing
            self.windows[hwnd]["iconic"] = False
        return 1

    def IsHungAppWindow(self, hwnd):
        return int(hwnd in self.hung)

    def SetForegroundWindow(self, hwnd):
        self._call("SetForegroundWindow", hwnd)
        if self.refuse:
            self.refuse -= 1
            return 0
        self.foreground = hwnd
        return 1

    def SetWindowPos(self, hwnd, after, x, y, cx, cy, flags):
        self._call("SetWindowPos", hwnd, after, x, y, cx, cy, flags)
        return 1

    def AttachThreadInput(self, thread, to, attach):
        self._call("AttachThreadInput", thread, to, attach)
        self.attached = bool(attach)
        return 1

    def SendInput(self, count, events, size):
        assert size == ctypes.sizeof(api.INPUT)
        keys = [(e.ki.wVk, e.ki.dwFlags)
                for e in (api.INPUT.from_buffer_copy(events[k]) for k in range(count))]
        self._call("SendInput", keys)
        return count if self.accept_input else 0

    # dwmapi
    def DwmGetWindowAttribute(self, hwnd, attribute, value, size):
        w = self.windows[hwnd]
        if attribute == 9:  # DWMWA_EXTENDED_FRAME_BOUNDS
            assert size == ctypes.sizeof(api.RECT)
            if w["frame"] is None:
                return -2147467259  # E_FAIL
            r = value._obj
            r.left, r.top, r.right, r.bottom = w["frame"]
        else:
            assert (attribute, size) == (14, 4)  # DWMWA_CLOAKED, a DWORD
            value._obj.value = 2 if w["cloaked"] else 0  # DWM_CLOAKED_SHELL
        return 0

    # kernel32
    def GetCurrentThreadId(self):
        return THIS_THREAD


@pytest.fixture
def desk(fake_dll, monkeypatch):
    d = FakeDesk()
    fake_dll("user32", **{name: getattr(d, name) for name in (
        "EnumWindows", "EnumChildWindows", "GetWindowThreadProcessId", "GetClassNameW",
        "GetWindowTextLengthW", "GetWindowTextW", "GetWindowRect", "IsWindowVisible",
        "GetWindowLongW", "GetWindow", "WindowFromPoint", "GetAncestor", "GetForegroundWindow",
        "GetShellWindow", "IsWindow", "IsIconic", "ShowWindowAsync", "IsHungAppWindow",
        "SetForegroundWindow", "SetWindowPos", "AttachThreadInput", "SendInput")})
    fake_dll("dwmapi", DwmGetWindowAttribute=d.DwmGetWindowAttribute)
    fake_dll("kernel32", GetCurrentThreadId=d.GetCurrentThreadId)
    d.named = []  # pids process_names was asked about

    def names(pid):
        d.named.append(pid)
        return NAMES.get(pid, (f"App {pid}", f"app{pid}"))

    monkeypatch.setattr(procs, "process_names", names)
    return d


def test_list_windows_lists_ordinary_windows_of_other_processes_front_to_back(desk):
    desk.add(1, pid=20, cls="#32768", ex_style=TOOL | TOPMOST)  # an open menu
    desk.add(2, title="a.txt - Notepad", frame=(10, 20, 810, 620),
             window_rect=(3, 20, 817, 627))
    desk.add(3, pid=OWN, title="own")
    desk.add(4, pid=20, title="hidden", visible=False)
    desk.add(5, pid=20, title="on another desktop", cloaked=True)
    desk.add(6, pid=20, title="floating", ex_style=TOOL)
    desk.add(7, cls="#32770", title="Save As", frame=(200, 100, 600, 400), owner=2)
    desk.add(8, pid=30, cls="ApplicationFrameWindow", title="Calculator",
             frame=(-1500, 10, -1100, 610))
    desk.add_child(8, 81, "ApplicationFrameInputSinkWindow", 30)
    desk.add_child(8, 82, CORE_WINDOW, 40)
    desk.add(9, pid=20, title="old", frame=None, window_rect=(0, 0, 50, 60))  # no DWM frame
    desk.add(10, pid=20, cls="Shell_TrayWnd", ex_style=TOOL | TOPMOST)
    desk.add(11, pid=20, cls="Progman", title="Program Manager")
    desk.add(12, title="Notepad", frame=(5, 5, 400, 300))
    assert windows.list_windows() == [
        WindowInfo("2", "Notepad", 10, "a.txt - Notepad", Rect(10, 20, 800, 600), exe="notepad"),
        WindowInfo("7", "Notepad", 10, "Save As", Rect(200, 100, 400, 300), owner="2",
                   exe="notepad"),
        WindowInfo("8", "Calculator", 40, "Calculator", Rect(-1500, 10, 400, 600), exe="calc"),
        WindowInfo("9", "Old App", 20, "old", Rect(0, 0, 50, 60), exe="old"),
        WindowInfo("12", "Notepad", 10, "Notepad", Rect(5, 5, 395, 295), exe="notepad"),
    ]
    assert desk.named == [10, 40, 20]  # once a process, only for listed windows


def test_window_at_is_the_top_level_window_a_click_there_reaches(desk):
    desk.add(2, title="a.txt - Notepad", frame=(0, 0, 500, 500))
    desk.add_child(2, 21, "Edit", 10)
    desk.hit = 21
    assert windows.window_at(99.5, 40.2) == WindowInfo(
        "2", "Notepad", 10, "a.txt - Notepad", Rect(0, 0, 500, 500), exe="notepad")
    assert desk.points == [(100, 40)]  # the pixel a click there goes to


def test_window_at_reports_menus_the_taskbar_and_the_desktop_with_their_layers(desk):
    desk.add(1, pid=20, cls="#32768", ex_style=TOOL | TOPMOST)
    desk.add(2, pid=20, cls="Shell_TrayWnd", ex_style=TOOL | TOPMOST)
    desk.add(3, pid=20, cls="Progman")
    desk.add(4, pid=40, title="floating", ex_style=TOOL)  # a click reaches it all the same
    found = []
    for hwnd in (1, 2, 3, 4):
        desk.hit = hwnd
        w = windows.window_at(5, 5)
        found.append((w.id, w.app, w.layer))
    assert found == [("1", "Old App", 1), ("2", "Old App", 1), ("3", "Old App", -1),
                     ("4", "Calculator", 0)]


def test_window_at_skips_own_windows_for_the_next_window_under_the_point(desk):
    desk.add(1, pid=20, frame=(0, 0, 500, 500))  # above, but shaped: the click missed it
    desk.add(2, pid=OWN, frame=(0, 0, 500, 500))
    desk.add(3, pid=20, frame=(200, 200, 300, 300), ex_style=LAYERED | TRANSPARENT)
    desk.add(4, pid=20, frame=(0, 0, 300, 300), visible=False)
    desk.add(5, pid=20, frame=(0, 0, 300, 300), cloaked=True)
    desk.add(6, pid=20, frame=(0, 0, 250, 250))  # ends just before the point
    desk.add(7, pid=40, title="Calculator", frame=(200, 200, 400, 400))
    desk.add(8, pid=10, frame=(0, 0, 500, 500))
    desk.hit = 2
    assert windows.window_at(250, 250) == WindowInfo(
        "7", "Calculator", 40, "Calculator", Rect(200, 200, 200, 200), exe="calc")


def test_window_at_nothing_there_is_none(desk):
    assert windows.window_at(5, 5) is None
    desk.add(2, pid=OWN, frame=(0, 0, 100, 100))
    desk.hit = 2
    assert windows.window_at(5, 5) is None
    assert desk.named == []


def test_bars_and_hosts_of_the_shell_process_are_shell_windows(desk):
    desk.add(1, pid=20, cls="Progman", title="Program Manager")  # the shell window
    desk.add(2, pid=20, cls="Shell_TrayWnd", ex_style=TOOL | TOPMOST)
    desk.add(3, pid=20, cls="XamlExplorerHostIslandWindow", ex_style=TOPMOST)  # Alt+Tab
    desk.add(4, pid=20, cls="#32768", ex_style=TOOL | TOPMOST)  # a folder's context menu
    desk.add(5, pid=20, cls="CabinetWClass", title="Documents")  # a folder window
    desk.add(6, pid=40, title="always on top", ex_style=TOPMOST)
    desk.shell = 1
    found = []
    for hwnd in range(1, 7):
        desk.hit = hwnd
        w = windows.window_at(5, 5)
        found.append((w.id, w.layer, w.shell))
    assert found == [("1", -1, False), ("2", 1, True), ("3", 1, True), ("4", 1, False),
                     ("5", 0, False), ("6", 1, False)]
    assert desk.shell_asked == 4  # once a call, and only for a window above app windows
    desk.foreground = 2
    assert windows.front_window().window.shell is True
    desk.foreground = 5
    assert windows.front_window().window.shell is False
    desk.shell_asked = 0
    assert [w.id for w in windows.list_windows()] == ["5"]
    assert desk.shell_asked == 0  # it lists app windows only


def test_popups_are_an_app_s_open_menus_and_drop_downs_front_to_back(desk):
    desk.add(1, pid=10, cls="Chrome_WidgetWin_1", ex_style=TOOL | TOPMOST, owner=3)  # a menu
    desk.add(2, pid=40, cls="#32768", ex_style=TOOL | TOPMOST)  # another app's menu
    desk.add(3, pid=10, title="a.txt - Notepad")  # an ordinary window
    desk.add(4, pid=10, cls="#32768", ex_style=TOOL | TOPMOST)  # owned by no window
    desk.add(5, pid=10, cls="Net UI Tool Window", ex_style=TOOL | TOPMOST, visible=False)
    desk.add(6, pid=10, cls="Net UI Tool Window", ex_style=TOOL | TOPMOST, cloaked=True)
    desk.add(7, pid=OWN, cls="#32768", ex_style=TOOL | TOPMOST)  # this process's own
    assert windows.popups(10) == [1, 4]
    assert windows.popups(99) == []


def test_the_shell_s_menus_are_its_popups_but_its_bars_are_not(desk):
    desk.add(1, pid=20, cls="Progman", title="Program Manager")  # the shell window
    desk.add(2, pid=20, cls="Shell_TrayWnd", ex_style=TOOL | TOPMOST)
    desk.add(3, pid=20, cls="#32768", ex_style=TOOL | TOPMOST)  # a folder's context menu
    desk.add(4, pid=20, cls="CabinetWClass", title="Documents")
    desk.shell = 1
    assert windows.popups(20) == [3]


def test_web_views_are_the_chromium_content_windows_inside_a_window(desk):
    desk.add(1, pid=10, cls="Chrome_WidgetWin_1", title="Page - Google Chrome")
    desk.add_child(1, 11, "Chrome_RenderWidgetHostHWND", 10)
    desk.add_child(1, 12, "Intermediate D3D Window", 10)
    desk.add_child(1, 13, "Chrome_RenderWidgetHostHWND", 10)
    desk.add_child(1, 14, "Chrome_RenderWidgetHostHWND", 10)
    desk.windows[14]["visible"] = False  # a page in a hidden view: it shows nothing to wait for
    desk.add(2, pid=10, title="a.txt - Notepad")
    assert windows.web_views(1) == [11, 13]
    assert windows.web_views(2) == []


def test_without_a_shell_no_window_is_a_shell_window(desk):
    desk.add(2, pid=20, cls="Shell_TrayWnd", ex_style=TOOL | TOPMOST)
    desk.hit = desk.foreground = 2
    assert windows.window_at(5, 5).shell is False
    assert windows.front_window().window.shell is False


def test_front_window_is_the_foreground_window_and_its_app(desk):
    desk.add(2, title="a.txt - Notepad")
    desk.add(7, cls="#32770", title="Save As", frame=(200, 100, 600, 400), owner=2)
    desk.foreground = 7
    assert windows.front_window() == AppWindow(10, "Notepad", WindowInfo(
        "7", "Notepad", 10, "Save As", Rect(200, 100, 400, 300), owner="2", exe="notepad"))


def test_front_window_of_a_uwp_app_is_the_app(desk):
    desk.add(8, pid=30, cls="ApplicationFrameWindow", title="Calculator")
    desk.add_child(8, 82, CORE_WINDOW, 40)
    desk.foreground = 8
    front = windows.front_window()
    assert (front.pid, front.app, front.window.id, front.window.pid) == (40, "Calculator", "8",
                                                                        40)


def test_front_window_while_windows_switches_is_none(desk):
    assert windows.front_window() is None


def test_a_hidden_foreground_window_is_no_window_of_its_app(desk):
    desk.add(5, title="tray", visible=False)
    desk.foreground = 5
    assert windows.front_window() == AppWindow(10, "Notepad", None)


@pytest.mark.parametrize("window_id", ["123", "abc", "", "1²", "99999999999999999999999"])
def test_focus_window_of_no_window_fails(desk, window_id):
    with pytest.raises(BackendError, match=NO_WINDOW.format(re.escape(window_id))):
        windows.focus_window(window_id)
    assert desk.calls == []


def test_focus_window_restores_a_minimized_window_and_makes_it_the_foreground(desk):
    desk.add(2, iconic=True)
    windows.focus_window("2")
    assert desk.calls == [("ShowWindowAsync", 2, SW_RESTORE), ("SetForegroundWindow", 2)]
    assert not desk.windows[2]["iconic"]


def test_a_minimized_window_of_a_hung_app_keeps_focus_window_waiting_only_a_moment(
        desk, monkeypatch):
    monkeypatch.setattr(windows, "RESTORE_WAIT_S", 0.05)
    desk.add(2, iconic=True)
    desk.hung = {2}
    windows.focus_window("2")  # returns: ShowWindowAsync does not wait for the app
    assert desk.calls == [("ShowWindowAsync", 2, SW_RESTORE), ("SetForegroundWindow", 2)]


def test_focus_window_presses_an_unassigned_key_when_windows_refuses(desk):
    desk.add(2)
    desk.refuse = 1
    windows.focus_window("2")
    assert desk.calls == [
        ("SetForegroundWindow", 2),
        ("SendInput", [(UNASSIGNED_VK, 0), (UNASSIGNED_VK, KEYUP)]),
        ("SetForegroundWindow", 2),
    ]


def test_focus_window_borrows_the_foreground_threads_input_last(desk):
    desk.add(2)
    desk.add(3, pid=20, thread=55)
    desk.foreground, desk.refuse = 3, 2
    desk.accept_input = False  # the key does not go in: focus_window goes on all the same
    windows.focus_window("2")
    assert desk.calls == [
        ("SetForegroundWindow", 2),
        ("SendInput", [(UNASSIGNED_VK, 0), (UNASSIGNED_VK, KEYUP)]),
        ("SetForegroundWindow", 2),
        ("AttachThreadInput", THIS_THREAD, 55, True),
        ("SetForegroundWindow", 2),
        ("SetWindowPos", 2, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_ASYNCWINDOWPOS),
        ("AttachThreadInput", THIS_THREAD, 55, False),
    ]


@pytest.mark.parametrize("hung", [3, 2], ids=["the foreground window", "the window"])
def test_focus_window_never_borrows_the_input_of_a_hung_app(desk, hung):
    """Sharing a hung thread's input state could block this thread; wait_active reports the
    window that did not come."""
    desk.add(2)
    desk.add(3, pid=20, thread=55)
    desk.foreground, desk.refuse, desk.hung = 3, 2, {hung}
    windows.focus_window("2")
    assert [c[0] for c in desk.calls] == ["SetForegroundWindow", "SendInput",
                                          "SetForegroundWindow"]


@pytest.mark.parametrize("call", ["SetForegroundWindow", "SetWindowPos"])
def test_focus_window_always_detaches_the_input(desk, call):
    desk.add(2)
    desk.add(3, pid=20, thread=55)
    desk.foreground, desk.refuse, desk.fail_attached = 3, 2, call
    with pytest.raises(OSError, match=f"{call} broke"):
        windows.focus_window("2")
    assert desk.calls[-1] == ("AttachThreadInput", THIS_THREAD, 55, False)


def test_focus_window_attaches_to_no_thread_without_a_foreground_window(desk):
    desk.add(2)
    desk.refuse = 2
    windows.focus_window("2")
    assert [c[0] for c in desk.calls] == ["SetForegroundWindow", "SendInput",
                                          "SetForegroundWindow", "SetForegroundWindow",
                                          "SetWindowPos"]


def test_win_backend_lists_windows_and_focuses_them(fake_dll, monkeypatch):
    fake_dll("user32", SetProcessDpiAwarenessContext=lambda context: 1)
    focused = []
    monkeypatch.setattr(windows, "list_windows", lambda: ["listed"])
    monkeypatch.setattr(windows, "window_at", lambda gx, gy: ("under", gx, gy))
    monkeypatch.setattr(windows, "front_window", lambda: "front")
    monkeypatch.setattr(windows, "focus_window", focused.append)
    backend = WinBackend()
    assert backend.list_windows() == ["listed"]
    assert backend.window_at(1.5, 2) == ("under", 1.5, 2)
    assert backend.front_window() == "front"
    backend.focus_window("42")
    assert focused == ["42"]


# --- process names over a fake kernel32 and version.dll --------------------------------------

NOTEPAD = r"C:\Windows\System32\notepad.exe"
TRANSLATION = r"\VarFileInfo\Translation"
DESCRIPTION = re.compile(r"\\StringFileInfo\\([0-9a-f]{8})\\FileDescription", re.IGNORECASE)


class FakeProcesses:
    """Processes as kernel32 reports them and their exes' version resources as version.dll
    reads them. Every handle opened stays in `open` until it is closed."""

    def __init__(self) -> None:
        self.processes = {10: (1000, NOTEPAD)}  # pid -> (creation time, image path)
        # path -> (Translation's language and code page pairs, FileDescription by
        # "llllcccc"); None: the exe has no version resource
        self.files: dict[str, tuple | None] = {NOTEPAD: ((0x0419, 0x04B0),
                                                         {"041904b0": "Блокнот"})}
        self.open: dict[int, int] = {}  # handle -> pid
        self.read: list[str] = []  # the files whose version resource was read
        self.fail = ""
        self._handles = 500
        self._keep: list = []  # what a VerQueryValueW pointer points into

    def OpenProcess(self, access, inherit, pid):
        assert (access, inherit) == (0x1000, False)  # PROCESS_QUERY_LIMITED_INFORMATION
        if pid not in self.processes:
            return None
        self._handles += 1
        self.open[self._handles] = pid
        return self._handles

    def CloseHandle(self, handle):
        self.open.pop(handle)
        return 1

    def GetProcessTimes(self, handle, created, exited, kernel, user):
        if self.fail == "GetProcessTimes":
            return 0
        created._obj.value = self.processes[self.open[handle]][0]
        return 1

    def QueryFullProcessImageNameW(self, handle, flags, buffer, size):
        assert flags == 0
        path = self.processes[self.open[handle]][1]
        if self.fail == "QueryFullProcessImageNameW" or size._obj.value <= len(path):
            return 0
        buffer.value, size._obj.value = path, len(path)
        return 1

    def GetFileVersionInfoSizeW(self, path, handle):
        return 1024 if self.files.get(path) else 0

    def GetFileVersionInfoW(self, path, handle, size, data):
        assert size == 1024 and len(data) == size
        self.read.append(path)
        return 1

    def VerQueryValueW(self, block, sub_block, pointer, length):
        translations, descriptions = self.files[self.read[-1]]
        if sub_block == TRANSLATION:
            if not translations:
                return 0
            value = (api.WORD * len(translations))(*translations)
            size = ctypes.sizeof(value)
        else:
            found = DESCRIPTION.fullmatch(sub_block)
            text = descriptions.get(found.group(1).lower()) if found else None
            if text is None:
                return 0
            value, size = ctypes.create_unicode_buffer(text), len(text) + 1  # in characters
        self._keep.append(value)
        pointer._obj.value, length._obj.value = ctypes.addressof(value), size
        return 1


@pytest.fixture
def processes(fake_dll, monkeypatch):
    p = FakeProcesses()
    fake_dll("kernel32", **{name: getattr(p, name) for name in (
        "OpenProcess", "CloseHandle", "GetProcessTimes", "QueryFullProcessImageNameW")})
    fake_dll("version", **{name: getattr(p, name) for name in (
        "GetFileVersionInfoSizeW", "GetFileVersionInfoW", "VerQueryValueW")})
    monkeypatch.setattr(procs, "_cache", {})
    return p


def test_process_names_read_the_file_description(processes):
    assert procs.process_names(10) == ("Блокнот", "notepad")
    assert processes.open == {}


def test_process_names_are_cached_until_the_pid_is_reused(processes):
    assert procs.process_names(10) == procs.process_names(10) == ("Блокнот", "notepad")
    assert processes.read == [NOTEPAD]
    processes.processes[10] = (2000, r"C:\Tools\Calc.exe")  # a new process with that pid
    assert procs.process_names(10) == ("Calc", "calc")  # its exe has no version resource
    assert processes.open == {}


def test_the_description_comes_from_the_first_translation(processes):
    processes.files[NOTEPAD] = ((0x0409, 0x04E4, 0x0419, 0x04B0),
                                {"040904e4": "Notepad", "041904b0": "Блокнот"})
    assert procs.process_names(10) == ("Notepad", "notepad")


@pytest.mark.parametrize("resource", [((), {"041904b0": "Блокнот"}), ((0x0419, 0x04B0), {})])
def test_without_a_description_the_app_is_the_exe_stem(processes, resource):
    processes.files[NOTEPAD] = resource
    assert procs.process_names(10) == ("notepad", "notepad")


def test_a_process_that_cannot_be_opened_still_has_a_name(processes):
    assert procs.process_names(99) == ("The app with pid 99", "")


def test_a_process_without_its_image_path_still_has_a_name(processes):
    processes.fail = "QueryFullProcessImageNameW"
    assert procs.process_names(10) == ("The app with pid 10", "")
    assert processes.open == {}
    processes.fail = ""
    assert procs.process_names(10) == ("Блокнот", "notepad")  # the failure was not cached


def test_without_its_start_time_a_process_is_named_but_not_cached(processes):
    processes.fail = "GetProcessTimes"
    assert procs.process_names(10) == procs.process_names(10) == ("Блокнот", "notepad")
    assert processes.read == [NOTEPAD, NOTEPAD]
    assert processes.open == {}


def test_the_cache_keeps_the_latest_processes(processes, monkeypatch):
    monkeypatch.setattr(procs, "MAX_CACHED", 2)
    for pid in (11, 12, 13):
        processes.processes[pid] = (pid, rf"C:\Tools\tool{pid}.exe")
        procs.process_names(pid)
    assert list(procs._cache) == [(12, 12), (13, 13)]
