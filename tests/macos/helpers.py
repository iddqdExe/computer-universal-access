"""AppKit test window and helpers for live tests (they drive the real mouse/keyboard).

Safety: clicks are only sent when our own window is the topmost window at that point,
and typing only when our text view has keyboard focus, so nothing reaches other apps.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import objc
import pytest
import Quartz
from AppKit import (
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyRegular,
    NSBackingStoreBuffered,
    NSButton,
    NSDefaultRunLoopMode,
    NSEventMaskAny,
    NSFloatingWindowLevel,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSObject,
    NSRunningApplication,
    NSScrollView,
    NSTextView,
    NSView,
    NSWindow,
    NSWindowStyleMaskTitled,
    NSWorkspace,
)
from Foundation import NSDate

from cua.core.geometry import Display, Rect
from cua.core.keys import parse_combo
from cua.macos.displays import list_displays

_app = None


def app():
    global _app
    if _app is None:
        _app = NSApplication.sharedApplication()
        _app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
        _app.setMainMenu_(_main_menu())
        _app.finishLaunching()
    return _app


def _main_menu():
    """Edit menu so text views get key equivalents like cmd+a, as in a real app."""
    bar = NSMenu.alloc().init()
    for title, items in (("cua-tests", []), ("Edit", [
        ("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
        ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a"),
    ])):
        holder = NSMenuItem.alloc().init()
        menu = NSMenu.alloc().initWithTitle_(title)
        for name, action, key in items:
            menu.addItemWithTitle_action_keyEquivalent_(name, action, key)
        holder.setSubmenu_(menu)
        bar.addItem_(holder)
    return bar


def pump(seconds: float) -> None:
    a = app()
    until = NSDate.dateWithTimeIntervalSinceNow_(seconds)
    while True:
        ev = a.nextEventMatchingMask_untilDate_inMode_dequeue_(
            NSEventMaskAny, until, NSDefaultRunLoopMode, True
        )
        if ev is None:
            break
        a.sendEvent_(ev)
    a.updateWindows()


def display(index: int) -> Display:
    return next(d for d in list_displays() if d.index == index)


def all_display_indexes() -> list[int]:
    return [d.index for d in list_displays()]


def _main_height() -> float:
    return display(1).bounds.height


class _Counter(NSObject):
    def init(self):
        self = objc.super(_Counter, self).init()
        self.count = 0
        return self

    def pressed_(self, sender):
        self.count += 1


class _Gestures:
    magnification = 0.0
    rotation = 0.0
    swipe_dx = 0.0
    swipe_dy = 0.0
    smart_magnify_calls = 0


class GestureView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(GestureView, self).initWithFrame_(frame)
        self.record = _Gestures()
        return self

    def acceptsFirstResponder(self):
        return True

    def magnifyWithEvent_(self, event):
        self.record.magnification += event.magnification()

    def rotateWithEvent_(self, event):
        self.record.rotation += event.rotation()

    def swipeWithEvent_(self, event):
        self.record.swipe_dx += event.deltaX()
        self.record.swipe_dy += event.deltaY()

    def smartMagnifyWithEvent_(self, event):
        self.record.smart_magnify_calls += 1


class FlippedView(NSView):
    def isFlipped(self):
        return True


class TestWindow:
    __test__ = False
    BUTTON_TITLE = "CUA Target"
    WIDTH, HEIGHT = 700, 500

    def __init__(self, display: Display, title: str = "cua-test", floating: bool = True) -> None:
        app()
        b = display.bounds
        x = b.x + (b.width - self.WIDTH) / 2
        y_cg = b.y + (b.height - self.HEIGHT) / 2
        y = _main_height() - (y_cg + self.HEIGHT)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, self.WIDTH, self.HEIGHT), NSWindowStyleMaskTitled,
            NSBackingStoreBuffered, False,
        )
        # AppKit may pull a window created on another display onto the main one: place it after
        self.window.setFrameOrigin_((x, y))
        self.window.setTitle_(title)
        if floating:  # above other apps, so test clicks cannot land elsewhere
            self.window.setLevel_(NSFloatingWindowLevel)
        self.window.setReleasedWhenClosed_(False)
        content = self.window.contentView()

        self._counter = _Counter.alloc().init()
        self.button = NSButton.alloc().initWithFrame_(NSMakeRect(20, 440, 200, 40))
        self.button.setTitle_(self.BUTTON_TITLE)
        self.button.setTarget_(self._counter)
        self.button.setAction_("pressed:")
        content.addSubview_(self.button)

        text_scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(20, 260, 320, 160))
        self.text_view = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, 320, 160))
        self.text_view.setRichText_(False)
        self.text_view.setAutomaticQuoteSubstitutionEnabled_(False)
        self.text_view.setAutomaticTextReplacementEnabled_(False)
        self.text_view.setAutomaticSpellingCorrectionEnabled_(False)
        text_scroll.setDocumentView_(self.text_view)
        content.addSubview_(text_scroll)
        self._text_scroll = text_scroll

        self.scroll_view = NSScrollView.alloc().initWithFrame_(NSMakeRect(360, 20, 320, 400))
        self.scroll_view.setHasVerticalScroller_(True)
        doc = FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, 300, 5000))
        self.scroll_view.setDocumentView_(doc)
        content.addSubview_(self.scroll_view)

        self.gesture_view = GestureView.alloc().initWithFrame_(NSMakeRect(20, 20, 320, 220))
        content.addSubview_(self.gesture_view)

        self.window.makeKeyAndOrderFront_(None)
        NSApp.activateIgnoringOtherApps_(True)
        pump(0.3)

    # --- geometry (global CG points, y down) ---------------------------------

    def _global_rect(self, view) -> Rect:
        r = self.window.convertRectToScreen_(view.convertRect_toView_(view.bounds(), None))
        return Rect(r.origin.x, _main_height() - (r.origin.y + r.size.height),
                    r.size.width, r.size.height)

    def _center(self, view) -> tuple[float, float]:
        r = self._global_rect(view)
        return r.x + r.width / 2, r.y + r.height / 2

    def button_center(self):
        return self._center(self.button)

    def text_center(self):
        return self._center(self._text_scroll)

    def scroll_center(self):
        return self._center(self.scroll_view)

    def gesture_center(self):
        return self._center(self.gesture_view)

    def frame_global(self) -> Rect:
        f = self.window.frame()
        return Rect(f.origin.x, _main_height() - (f.origin.y + f.size.height),
                    f.size.width, f.size.height)

    # --- state ----------------------------------------------------------------

    @property
    def button_presses(self) -> int:
        return self._counter.count

    @property
    def gestures(self) -> _Gestures:
        return self.gesture_view.record

    def text(self) -> str:
        return str(self.text_view.string())

    def scroll_offset(self) -> float:
        return float(self.scroll_view.contentView().bounds().origin.y)

    def activate(self) -> None:
        self.window.makeKeyAndOrderFront_(None)
        NSApp.activateIgnoringOtherApps_(True)
        pump(0.3)

    def is_key(self) -> bool:
        return bool(self.window.isKeyWindow())

    def close(self) -> None:
        self.window.orderOut_(None)
        pump(0.1)

    # --- safety guards ----------------------------------------------------------

    def assert_on_top(self, gx: float, gy: float) -> None:
        """Refuse to click unless our window is the topmost window at (gx, gy)."""
        assert_topmost(os.getpid(), gx, gy)

    def focus_text(self, actions) -> None:
        """Click into the text view, then insist it has focus before anyone types."""
        cx, cy = self.text_center()
        self.assert_on_top(cx, cy)
        actions.click(cx, cy)
        pump(0.4)
        self.assert_focused_text()

    def assert_focused_text(self) -> None:
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None or front.processIdentifier() != os.getpid():
            pytest.fail("test app is not frontmost; not typing")
        if self.window.firstResponder() != self.text_view:
            pytest.fail("text view does not have focus; not typing")


def assert_topmost(pid: int, gx: float, gy: float) -> None:
    """Refuse to click unless a window of this process is the topmost window at (gx, gy)."""
    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID
    )
    under = [i for i in infos if _contains(i["kCGWindowBounds"], gx, gy)]
    for info in under:
        if float(info.get("kCGWindowAlpha", 1)) == 0 or _is_cursor(info):
            continue
        if int(info["kCGWindowOwnerPID"]) != pid:
            stack = [(i.get("kCGWindowOwnerName"), i.get("kCGWindowName")) for i in under]
            pytest.fail(f"another window ({info.get('kCGWindowOwnerName')}) covers "
                        f"the test window at ({gx}, {gy}); not clicking. Stack: {stack}")
        return
    pytest.fail("test window is not on screen; not clicking")


def _contains(b, gx: float, gy: float) -> bool:
    return b["X"] <= gx < b["X"] + b["Width"] and b["Y"] <= gy < b["Y"] + b["Height"]


def _is_cursor(info) -> bool:
    """The mouse pointer is a Window Server window; it never covers anything."""
    return (info.get("kCGWindowOwnerName") == "Window Server"
            and info.get("kCGWindowName") == "Cursor")


def post_combo(backend, text: str) -> None:
    combo = parse_combo(text)
    for m in combo.modifiers:
        backend.key(m, True)
    if combo.key:
        backend.key(combo.key, True)
        backend.key(combo.key, False)
    for m in reversed(combo.modifiers):
        backend.key(m, False)


def near(rgb, target, tol: int = 40) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(rgb[:3], target, strict=True))


def frontmost_bundle_id() -> str | None:
    front = NSWorkspace.sharedWorkspace().frontmostApplication()
    return None if front is None else front.bundleIdentifier()


def is_running(bundle_id: str) -> bool:
    return bool(NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id))


def terminate(bundle_id: str, timeout_s: float = 5.0) -> None:
    """Quit the app and wait until it is gone."""
    for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id):
        a.terminate()
    deadline = time.monotonic() + timeout_s
    while is_running(bundle_id) and time.monotonic() < deadline:
        time.sleep(0.1)


def front_pid() -> int | None:
    front = NSWorkspace.sharedWorkspace().frontmostApplication()
    return None if front is None else front.processIdentifier()


def focused_app_pid() -> int | None:
    """The focused app asked from the system right now (no AppKit event loop needed)."""
    from ApplicationServices import (
        AXUIElementCopyAttributeValue,
        AXUIElementCreateSystemWide,
        AXUIElementGetPid,
        kAXFocusedApplicationAttribute,
    )

    err, app = AXUIElementCopyAttributeValue(
        AXUIElementCreateSystemWide(), kAXFocusedApplicationAttribute, None
    )
    if err != 0 or app is None:
        return None
    err, pid = AXUIElementGetPid(app, None)
    return pid if err == 0 else None


class TargetApp:
    """tests/macos/target_app.py in its own process; its stdout lines are queued."""

    def __init__(self, title: str | None = None, windows: int = 1, dx: float = 0,
                 popup: bool = False) -> None:
        from . import target_app

        self.title = title or target_app.TITLE
        self.titles = ([self.title] if windows == 1
                       else [f"{self.title} {k}" for k in range(1, windows + 1)])
        self.button_title = target_app.BUTTON_TITLE
        # stderr must not inherit the caller's pipe: an orphaned app would keep it open
        self.proc = subprocess.Popen(
            [sys.executable, str(Path(target_app.__file__)), "--title", self.title,
             "--windows", str(windows), "--dx", str(dx), *(["--popup"] if popup else [])],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
        self.lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        assert self.next_line(10) == "ready"

    def _read(self) -> None:
        for line in self.proc.stdout:
            self.lines.put(line.strip())

    def next_line(self, timeout: float) -> str | None:
        try:
            return self.lines.get(timeout=timeout)
        except queue.Empty:
            return None

    def window(self, backend, k: int = 1, timeout: float = 5.0):
        """Its k-th window as list_windows reports it, once it is on screen."""
        title = self.titles[k - 1]
        deadline = time.monotonic() + timeout
        while not any(w.title == title for w in backend.list_windows()):
            assert time.monotonic() < deadline, f"target app window {title!r} did not appear"
            pump(0.1)
        return next(w for w in backend.list_windows() if w.title == title)

    def bring_to_front(self, backend, timeout: float = 5.0) -> None:
        """Until its first window is the active one: the front app switches some 40 ms before
        the window is on top of the others."""
        deadline = time.monotonic() + timeout
        w = self.window(backend, 1, timeout)
        backend.focus_window(w.id)
        while not _is_active(backend, self.proc.pid, w.id):
            assert time.monotonic() < deadline, "target app did not come to the front"
            pump(0.05)

    def close(self) -> None:
        self.proc.terminate()
        self.proc.wait(5)


def pad_center(w) -> tuple[float, float]:
    """The plain click area of a target_app window (no first mouse), in global points."""
    from .target_app import PAD

    x, y, width, height = PAD
    return w.bounds.x + x + width / 2, w.bounds.y + w.bounds.height - (y + height / 2)


def _is_active(backend, pid: int, window_id: str) -> bool:
    if front_pid() != pid:
        return False
    front = backend.front_window()
    return front is not None and front.window is not None and front.window.id == window_id


def wait_front(pid: int, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while front_pid() != pid:
        assert time.monotonic() < deadline, f"app {pid} did not come to the front"
        pump(0.05)


def menu_title_center(pid: int, title: str) -> tuple[float, float]:
    """Center of a menu bar title of the app with this pid (global points)."""
    from ApplicationServices import (
        AXUIElementCopyAttributeValue,
        AXUIElementCreateApplication,
        AXValueGetValue,
        kAXChildrenAttribute,
        kAXMenuBarAttribute,
        kAXPositionAttribute,
        kAXSizeAttribute,
        kAXTitleAttribute,
        kAXValueCGPointType,
        kAXValueCGSizeType,
    )

    def attr(element, name):
        err, value = AXUIElementCopyAttributeValue(element, name, None)
        assert err == 0, f"AX error {err} reading {name}"
        return value

    bar = attr(AXUIElementCreateApplication(pid), kAXMenuBarAttribute)
    for item in attr(bar, kAXChildrenAttribute):
        if str(attr(item, kAXTitleAttribute)) == title:
            _, p = AXValueGetValue(attr(item, kAXPositionAttribute), kAXValueCGPointType, None)
            _, s = AXValueGetValue(attr(item, kAXSizeAttribute), kAXValueCGSizeType, None)
            return p.x + s.width / 2, p.y + s.height / 2
    raise AssertionError(f"no menu bar title {title!r}")


def open_menu_count(pid: int) -> int:
    """Open menus (pop-up menu windows) of the app with this pid."""
    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID
    )
    return sum(1 for i in infos or []
               if int(i["kCGWindowOwnerPID"]) == pid
               and int(i.get("kCGWindowLayer", 0)) == Quartz.kCGPopUpMenuWindowLevel)
