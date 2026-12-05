"""Top-level windows: the list, the window under a point, the active window and focus.

EnumWindows lists top-level windows front to back. A window's bounds are the frame DWM draws
(DWMWA_EXTENDED_FRAME_BOUNDS), without the invisible resize borders GetWindowRect counts; its
id is its HWND in decimal. A UWP app's window is an ApplicationFrameWindow of
ApplicationFrameHost: the app is the process of the frame's CoreWindow child. The taskbar runs
in the shell's process (explorer.exe), as File Explorer's windows do, so it is marked a shell
window: no target takes it.
"""

from __future__ import annotations

import contextlib
import math
import os
import time
from collections.abc import Callable
from ctypes import byref, create_unicode_buffer, sizeof
from dataclasses import dataclass

from ..core.backend import AppWindow, BackendError, WindowInfo
from ..core.geometry import Rect
from . import api, procs
from .input import tap_virtual_key

WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x00000008, 0x00000020, 0x00000080
WS_EX_LAYERED = 0x00080000
MENU_CLASS = "#32768"
# menus and the taskbars of the main and the other monitors
ABOVE_CLASSES = frozenset({MENU_CLASS, "Shell_TrayWnd", "Shell_SecondaryTrayWnd"})
DESKTOP_CLASSES = frozenset({"Progman", "WorkerW"})
UWP_FRAME_CLASS = "ApplicationFrameWindow"
WEB_VIEW_CLASS = "Chrome_RenderWidgetHostHWND"  # where a Chromium-based program shows a page
UNASSIGNED_VK = 0xE8  # a key no keyboard layout and no program uses
_GW_OWNER, _GA_ROOT, _GWL_EXSTYLE, _SW_RESTORE = 4, 2, -20, 9
_HWND_TOP, _SWP_NOSIZE, _SWP_NOMOVE, _SWP_ASYNCWINDOWPOS = 0, 0x0001, 0x0002, 0x4000
RESTORE_WAIT_S = 0.5  # an app that answers restores its window within milliseconds
_POLL_S = 0.01
_DWMWA_EXTENDED_FRAME_BOUNDS, _DWMWA_CLOAKED = 9, 14
_S_OK = 0
_CLASS_CHARS = 257  # the longest class name and its terminating null


@dataclass(frozen=True)
class RawWindow:
    """A top-level window as Windows reports it. pid is the app's (for a UWP frame, its
    CoreWindow's); rect is (left, top, right, bottom) of the frame; owner is GW_OWNER."""

    hwnd: int
    pid: int
    cls: str
    title: str
    rect: tuple[int, int, int, int]
    visible: bool
    cloaked: bool
    ex_style: int
    owner: int | None


def stack_layer(raw: RawWindow) -> int:
    """1 above ordinary windows (menus, topmost windows, the taskbar), -1 the desktop, else 0."""
    if raw.cls in DESKTOP_CLASSES:
        return -1
    return 1 if raw.cls in ABOVE_CLASSES or raw.ex_style & WS_EX_TOPMOST else 0


def layer_of(raw: RawWindow, own_pid: int) -> int | None:
    """The window's layer, or None to leave it out: hidden, cloaked (on another virtual desktop,
    a suspended UWP app), this process's own, of no size, or a tool window no window owns
    (floating bits that are not app windows). Menus and the taskbar are such tool windows."""
    left, top, right, bottom = raw.rect
    if not raw.visible or raw.cloaked or raw.pid == own_pid or right <= left or bottom <= top:
        return None
    if (raw.ex_style & WS_EX_TOOLWINDOW and raw.owner is None
            and raw.cls not in ABOVE_CLASSES | DESKTOP_CLASSES):
        return None
    return stack_layer(raw)


def is_shell(raw: RawWindow, layer: int, shell_pid: int | None) -> bool:
    """A window of the shell's process above app windows (the taskbar, the tray overflow, the
    Alt+Tab host), but not a menu: that is a folder window's context menu."""
    return layer > 0 and shell_pid is not None and raw.pid == shell_pid and raw.cls != MENU_CLASS


def to_info(raw: RawWindow, app: str, exe: str, layer: int, shell: bool = False) -> WindowInfo:
    left, top, right, bottom = raw.rect
    return WindowInfo(id=str(raw.hwnd), app=app, pid=raw.pid, title=raw.title,
                      bounds=Rect(left, top, right - left, bottom - top), layer=layer,
                      owner=str(raw.owner) if raw.owner else None, exe=exe, shell=shell)


def list_windows() -> list[WindowInfo]:
    """Ordinary windows (layer 0) of other processes, front to back; minimized ones too, which
    focus_window restores. None of them is a shell window (those lie above)."""
    own = os.getpid()
    names: dict[int, tuple[str, str]] = {}
    found = []
    for raw in _shown():
        if layer_of(raw, own) == 0:
            if raw.pid not in names:
                names[raw.pid] = procs.process_names(raw.pid)
            found.append(to_info(raw, *names[raw.pid], 0))
    return found


def popups(pid: int) -> list[int]:
    """Handles of the app's windows above ordinary windows, front to back: its open menus and
    drop-downs (a context menu takes no focus, so it is not the active window), and any topmost
    window of it. Never a shell window: the taskbar shares a process with File Explorer."""
    own = os.getpid()
    above = [raw for raw in _shown() if raw.pid == pid and layer_of(raw, own) == 1]
    shell = shell_pid() if above else None  # asked only when there is something to tell
    return [raw.hwnd for raw in above if not is_shell(raw, 1, shell)]


def web_views(hwnd: int) -> list[int]:
    """The shown child windows of a window that show web content in a Chromium-based program
    (Chrome, Edge, Electron apps)."""
    return [child for child in _enumerate(api.user32.EnumChildWindows, hwnd)
            if _class_name(child) == WEB_VIEW_CLASS and api.user32.IsWindowVisible(child)]


def window_at(gx: float, gy: float) -> WindowInfo | None:
    """The top-level window a click at the point reaches, of any layer: tool windows too, as
    a click reaches them. This process's own windows are passed over for the next window
    under the point; None: no window is there."""
    x, y = math.floor(gx + 0.5), math.floor(gy + 0.5)  # the pixel a click there goes to
    own = os.getpid()
    hit = api.user32.WindowFromPoint(api.POINT(x, y))
    root = api.user32.GetAncestor(hit, _GA_ROOT) if hit else None
    if not root:
        return None
    raw = _raw(root)
    if raw is None or not _takes_clicks(raw, own):
        below = _shown()
        start = next((k + 1 for k, r in enumerate(below) if r.hwnd == root), 0)
        raw = next((r for r in below[start:] if _takes_clicks(r, own) and _under(r, x, y)),
                   None)
        if raw is None:
            return None
    return _info(raw, *procs.process_names(raw.pid))


def front_window() -> AppWindow | None:
    """The foreground window and its app; None while Windows switches the foreground window.
    A hidden foreground window (a tray app's) is no window of its app."""
    hwnd = api.user32.GetForegroundWindow()
    raw = _raw(hwnd) if hwnd else None
    if raw is None:
        return None
    app, exe = procs.process_names(raw.pid)
    shown = raw.visible and not raw.cloaked
    return AppWindow(raw.pid, app, _info(raw, app, exe) if shown else None)


def focus_window(window_id: str) -> None:
    """Restore the window if it is minimized and make it the foreground window.

    Windows lets only the process that got the last input change the foreground window. If it
    refuses, an unassigned key is pressed (that input is this process's) and it is asked again;
    then this thread shares the input state of the foreground window's thread for a moment.
    Whether the window came forward, the caller checks (wait_active).

    No call waits on the window's app, so a hung app cannot hold the server up (this runs under
    the action lock, and the hand-back may run it at the start of any tool call): the restore
    and the raise are posted to the app's thread (ShowWindowAsync, SWP_ASYNCWINDOWPOS), the
    restore is waited for RESTORE_WAIT_S at most, and the input state of a hung app's thread
    (IsHungAppWindow) is never shared."""
    user32 = api.user32
    hwnd = int(window_id) if window_id.isdecimal() else 0
    if not 0 < hwnd < 1 << 64 or not user32.IsWindow(hwnd):
        raise BackendError(f"No window with id {window_id}; call list_windows for current ids.")
    if user32.IsIconic(hwnd):
        user32.ShowWindowAsync(hwnd, _SW_RESTORE)
        _wait_restored(hwnd)
    if user32.SetForegroundWindow(hwnd):
        return
    with contextlib.suppress(BackendError):  # a key that does not go in leaves it as it was
        tap_virtual_key(UNASSIGNED_VK)
    if user32.SetForegroundWindow(hwnd):
        return
    front = user32.GetForegroundWindow()
    if user32.IsHungAppWindow(hwnd) or (front and user32.IsHungAppWindow(front)):
        return
    theirs = user32.GetWindowThreadProcessId(front, None) if front else 0
    mine = api.kernel32.GetCurrentThreadId()
    attached = bool(theirs and theirs != mine and user32.AttachThreadInput(mine, theirs, True))
    try:
        user32.SetForegroundWindow(hwnd)
        user32.SetWindowPos(hwnd, _HWND_TOP, 0, 0, 0, 0,
                            _SWP_NOMOVE | _SWP_NOSIZE | _SWP_ASYNCWINDOWPOS)
    finally:
        if attached:
            user32.AttachThreadInput(mine, theirs, False)


def _wait_restored(hwnd: int) -> None:
    """Until the window is no longer minimized, RESTORE_WAIT_S at most; IsIconic reads a style
    bit and asks the app nothing."""
    deadline = time.monotonic() + RESTORE_WAIT_S
    while api.user32.IsIconic(hwnd) and time.monotonic() < deadline:
        time.sleep(_POLL_S)


def _info(raw: RawWindow, app: str, exe: str) -> WindowInfo:
    """WindowInfo of a window of any layer; the shell is asked about only for one above app
    windows."""
    layer = stack_layer(raw)
    return to_info(raw, app, exe, layer, layer > 0 and is_shell(raw, layer, shell_pid()))


def shell_pid() -> int | None:
    """The shell's process: that of its desktop window; None if no shell runs."""
    desktop = api.user32.GetShellWindow()
    return (_pid(desktop) or None) if desktop else None


def _takes_clicks(raw: RawWindow, own_pid: int) -> bool:
    """Not this process's, shown, and not a window clicks pass through."""
    click_through = WS_EX_LAYERED | WS_EX_TRANSPARENT
    return (raw.pid != own_pid and raw.visible and not raw.cloaked
            and raw.ex_style & click_through != click_through)


def _under(raw: RawWindow, x: int, y: int) -> bool:
    left, top, right, bottom = raw.rect
    return left <= x < right and top <= y < bottom


def _shown() -> list[RawWindow]:
    """Visible top-level windows, front to back (most top-level windows are hidden)."""
    user32 = api.user32
    found = (_raw(hwnd) for hwnd in _enumerate(user32.EnumWindows) if user32.IsWindowVisible(hwnd))
    return [raw for raw in found if raw is not None]


def _raw(hwnd: int) -> RawWindow | None:
    """The window's facts; None if it is gone."""
    user32 = api.user32
    pid = api.DWORD()
    if not user32.GetWindowThreadProcessId(hwnd, byref(pid)):
        return None
    cls = _class_name(hwnd)
    process = pid.value
    if cls == UWP_FRAME_CLASS:
        children = _enumerate(user32.EnumChildWindows, hwnd)
        process = procs.uwp_app_pid(process, [(_class_name(c), _pid(c)) for c in children])
    return RawWindow(hwnd=hwnd, pid=process, cls=cls, title=_title(hwnd), rect=_frame(hwnd),
                     visible=bool(user32.IsWindowVisible(hwnd)), cloaked=_cloaked(hwnd),
                     ex_style=user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & 0xFFFFFFFF,
                     owner=user32.GetWindow(hwnd, _GW_OWNER) or None)


def _enumerate(enum: Callable[..., int], *args: int) -> list[int]:
    """The windows EnumWindows or EnumChildWindows(parent) reports. The callback only collects:
    ctypes would swallow an exception raised in it."""
    found: list[int] = []

    def collect(hwnd: int, data: int) -> int:
        found.append(hwnd)
        return 1

    enum(*args, api.WNDENUMPROC(collect), 0)
    return found


def _pid(hwnd: int) -> int:
    pid = api.DWORD()
    api.user32.GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def _class_name(hwnd: int) -> str:
    cls = create_unicode_buffer(_CLASS_CHARS)
    api.user32.GetClassNameW(hwnd, cls, _CLASS_CHARS)
    return cls.value


def _title(hwnd: int) -> str:
    """The title; for another process's window Windows keeps it, so no message is sent."""
    length = api.user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    title = create_unicode_buffer(length + 1)
    api.user32.GetWindowTextW(hwnd, title, length + 1)
    return title.value


def _frame(hwnd: int) -> tuple[int, int, int, int]:
    """The frame DWM draws, else the window rectangle; all zero if the window is gone."""
    r = api.RECT()
    if api.dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, byref(r),
                                        sizeof(r)) != _S_OK:
        api.user32.GetWindowRect(hwnd, byref(r))
    return r.left, r.top, r.right, r.bottom


def _cloaked(hwnd: int) -> bool:
    cloaked = api.DWORD()
    return (api.dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, byref(cloaked),
                                             sizeof(cloaked)) == _S_OK and bool(cloaked.value))
