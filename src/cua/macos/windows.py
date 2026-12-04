"""Windows (CoreGraphics list + Accessibility focus), app launch and the clipboard."""

from __future__ import annotations

import os
import subprocess
import time

import Quartz
from AppKit import (
    NSBundle,
    NSPasteboard,
    NSPasteboardTypeString,
    NSRunningApplication,
    NSWorkspace,
)
from ApplicationServices import (
    AXUIElementCopyAttributeValue,
    AXUIElementCreateApplication,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    AXValueGetValue,
    kAXErrorSuccess,
    kAXMainAttribute,
    kAXPositionAttribute,
    kAXRaiseAction,
    kAXTitleAttribute,
    kAXValueCGPointType,
    kAXWindowsAttribute,
)

from ..core.backend import AppWindow, BackendError, WindowInfo, is_helper
from ..core.geometry import Rect
from . import apps

LAUNCH_TIMEOUT_S = 10.0
WINDOW_WAIT_S = 3.0  # apps without windows (menu bar utilities) must not stall a launch
_POSITION_TOLERANCE = 2.0


def _window_info(info) -> WindowInfo:
    b = info["kCGWindowBounds"]
    return WindowInfo(
        id=str(info["kCGWindowNumber"]),
        app=str(info.get("kCGWindowOwnerName") or ""),
        pid=int(info["kCGWindowOwnerPID"]),
        title=str(info.get("kCGWindowName") or ""),
        bounds=Rect(float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"])),
        layer=int(info.get("kCGWindowLayer", 0)),
    )


def list_windows(exclude_own: bool = True) -> list[WindowInfo]:
    """On-screen app windows (layer 0), front to back; our own process hidden by default."""
    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )
    own = os.getpid()
    return [
        _window_info(i)
        for i in infos or []
        if int(i.get("kCGWindowLayer", 0)) == 0
        and not (exclude_own and int(i["kCGWindowOwnerPID"]) == own)
    ]


def _skipped(info, own_pid: int) -> bool:
    """Our own windows, the Window Server's and fully transparent ones."""
    return (int(info["kCGWindowOwnerPID"]) == own_pid
            or info.get("kCGWindowOwnerName") == "Window Server"
            or float(info.get("kCGWindowAlpha", 1)) == 0)


def _pick_under(infos, gx: float, gy: float, own_pid: int) -> WindowInfo | None:
    """The topmost window under the point; own, Window Server and invisible ones skipped."""
    for i in infos or []:
        b = i["kCGWindowBounds"]
        if not (b["X"] <= gx < b["X"] + b["Width"] and b["Y"] <= gy < b["Y"] + b["Height"]):
            continue
        if _skipped(i, own_pid):
            continue
        return _window_info(i)
    return None


def _visible(infos, own_pid: int) -> list[WindowInfo]:
    return [_window_info(i) for i in infos or [] if not _skipped(i, own_pid)]


def list_all_windows() -> list[WindowInfo]:
    """On-screen windows of every layer (menus and pop-ups too), front to back; own, Window
    Server and fully transparent windows left out."""
    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )
    return _visible(infos, os.getpid())


def window_at(gx: float, gy: float) -> WindowInfo | None:
    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID
    )
    return _pick_under(infos, gx, gy, os.getpid())


def _active_window(pid: int, windows: list[WindowInfo]) -> WindowInfo | None:
    """The topmost ordinary window, if the front app owns it (a sheet over it counts too).
    Tiny helper windows on top (an autocorrect bubble) are passed over."""
    top = next((w for w in windows if not is_helper(w)), None)
    return top if top is not None and top.pid == pid else None


def front_window() -> AppWindow | None:
    pid = apps.front_app_pid()
    if pid is None:
        return None
    top = _active_window(pid, list_windows())
    return AppWindow(pid, top.app if top else apps.app_name(pid), top)


def _ax_attr(element, name):
    err, value = AXUIElementCopyAttributeValue(element, name, None)
    return value if err == kAXErrorSuccess else None


def _ax_position(element) -> tuple[float, float] | None:
    value = _ax_attr(element, kAXPositionAttribute)
    if value is None:
        return None
    ok, point = AXValueGetValue(value, kAXValueCGPointType, None)
    return (float(point.x), float(point.y)) if ok else None


def _find_ax_window(pid: int, title: str, x: float, y: float):
    """The app's AX window at (x, y), preferring one whose title matches too."""
    candidates = []
    for w in _ax_attr(AXUIElementCreateApplication(pid), kAXWindowsAttribute) or []:
        pos = _ax_position(w)
        tol = _POSITION_TOLERANCE
        if pos and abs(pos[0] - x) <= tol and abs(pos[1] - y) <= tol:
            if str(_ax_attr(w, kAXTitleAttribute) or "") == title:
                return w
            candidates.append(w)
    return candidates[0] if candidates else None


def focus_window(window_id: str) -> None:
    """Only this window comes forward: main in its app first, then the app without the rest.
    If Accessibility cannot find the window (games, Java apps, sheets), the app still comes
    forward with its front window; callers check which window is active."""
    infos = None
    if window_id.isdigit():
        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionIncludingWindow, int(window_id)
        )
    if not infos:
        raise BackendError(f"No window with id {window_id}; call list_windows for current ids.")
    w = _window_info(infos[0])
    if NSRunningApplication.runningApplicationWithProcessIdentifier_(w.pid) is None:
        raise BackendError(f"The app that owns window {window_id} is no longer running.")
    ax_window = _find_ax_window(w.pid, w.title, w.bounds.x, w.bounds.y)
    if ax_window is not None:
        AXUIElementSetAttributeValue(ax_window, kAXMainAttribute, True)
        AXUIElementPerformAction(ax_window, kAXRaiseAction)
    apps.activate_app(w.pid)


def _app_path(name: str) -> str | None:
    """A path is used as it is; a name (also a bare bundle name like "Safari.app") is looked up."""
    if "/" in name:
        return name if os.path.isdir(name) else None
    stem = name[:-4] if name.endswith(".app") else name
    return NSWorkspace.sharedWorkspace().fullPathForApplication_(stem)


def launch_app(name: str) -> None:
    """Launch (or activate) an app by name or .app path; wait until it is running."""
    path = _app_path(name)
    bundle = NSBundle.bundleWithPath_(path) if path else None
    bundle_id = bundle.bundleIdentifier() if bundle else None
    if not bundle_id:
        raise BackendError(f"No application named '{name}'.")
    result = subprocess.run(["open", "-a", path], capture_output=True, text=True)
    if result.returncode != 0:
        raise BackendError(result.stderr.strip() or f"Could not open {name}.")
    deadline = time.monotonic() + LAUNCH_TIMEOUT_S
    app = None
    while app is None:
        # This class method asks the system each time (NSWorkspace's list lags without
        # a running AppKit event loop).
        running = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id)
        if running and running[0].isFinishedLaunching():
            app = running[0]
        elif time.monotonic() >= deadline:
            raise BackendError(f"{name} did not start within {LAUNCH_TIMEOUT_S:.0f} s.")
        else:
            time.sleep(0.1)
    pid = app.processIdentifier()
    window_deadline = min(deadline, time.monotonic() + WINDOW_WAIT_S)
    while time.monotonic() < window_deadline:
        if any(w.pid == pid for w in list_windows(exclude_own=False)):
            return
        time.sleep(0.1)


def clipboard_get() -> str:
    text = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
    return "" if text is None else str(text)


def clipboard_set(text: str) -> None:
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    if not pb.setString_forType_(text, NSPasteboardTypeString):
        raise BackendError("Could not write to the clipboard.")
