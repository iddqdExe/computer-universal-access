"""Live windows: the test window in the window list, under a point and in front, focus brought
back to it from a second test window on top, and a dialog it owns.

The only input sent is the unassigned key focus_window may press while the second test window
is the active window on top (require_front)."""

import ctypes
import time

import pytest

from cua.win import api
from cua.win.testwindow import TITLE, TestWindowProcess

from .helpers import require_front

pytestmark = pytest.mark.live

WM_CLOSE = 0x0010
WAIT_S = 3.0  # a window may be shown, or come to the front, a moment later
TITLE_BAR_MAX = 60  # pixels at 96 DPI


def centre(rect):
    return int(rect.x + rect.width // 2), int(rect.y + rect.height // 2)


def eventually(get, ok, timeout=WAIT_S):
    """get(), asked again until ok(its value) or the timeout; the last value."""
    deadline = time.monotonic() + timeout
    while True:
        value = get()
        if ok(value) or time.monotonic() >= deadline:
            return value
        time.sleep(0.05)


def listed(backend, window_id):
    return eventually(lambda: next((w for w in backend.list_windows() if w.id == window_id),
                                   None),
                      lambda w: w is not None)


def front_id(backend):
    front = backend.front_window()
    return front.window.id if front is not None and front.window is not None else None


def id_under(backend, point):
    w = backend.window_at(*point)
    return w.id if w is not None else None


def test_target_window_is_listed(backend, target):
    w = listed(backend, str(target.hwnd))
    assert w is not None, [(w.id, w.app, w.title) for w in backend.list_windows()]
    assert (w.pid, w.app, w.exe, w.title, w.layer, w.owner) == (
        target.pid, "Python", "python", TITLE, 0, None)
    # the frame DWM draws: at most a 1 px border beside and below the client area and the title
    # bar above it, not the invisible resize borders of GetWindowRect
    frame, client = w.bounds, target.rects["client"]
    assert (abs(frame.x - client.x) <= 1
            and abs((frame.x + frame.width) - (client.x + client.width)) <= 1
            and abs((frame.y + frame.height) - (client.y + client.height)) <= 1
            and client.y - TITLE_BAR_MAX <= frame.y < client.y), (frame, client)


def test_window_at_patch_is_target(backend, target):
    require_front(backend, target)
    w = backend.window_at(*centre(target.rects["patch"]))
    assert w is not None and (w.id, w.pid, w.layer) == (str(target.hwnd), target.pid, 0), w


def test_front_window_is_target(backend, target):
    require_front(backend, target)
    front = backend.front_window()
    assert front is not None and front.window is not None, front
    assert (front.pid, front.app, front.window.id, front.window.exe) == (
        target.pid, "Python", str(target.hwnd), "python")


def test_focus_window_brings_target_back(backend, target):
    client = target.rects["client"]
    second = TestWindowProcess.start(title="cua-second-window", x=int(client.x) + 80,
                                     y=int(client.y) + 60)
    try:
        require_front(backend, second)  # also where the key focus_window may press goes
        patch = centre(target.rects["patch"])  # under the second window now
        assert id_under(backend, patch) == str(second.hwnd)
        backend.focus_window(str(target.hwnd))
        wanted = str(target.hwnd)
        assert eventually(lambda: front_id(backend), lambda i: i == wanted) == wanted
        assert id_under(backend, patch) == wanted  # on top of the second window again
    finally:
        second.close()


def test_dialog_is_owned_by_target(backend, target):
    dialog = int(target.send("dialog"))
    try:
        w = listed(backend, str(dialog))
        assert w is not None, [(w.id, w.app, w.title) for w in backend.list_windows()]
        assert (w.owner, w.pid, w.exe, w.title, w.layer) == (
            str(target.hwnd), target.pid, "python", f"{TITLE} dialog", 0)
    finally:
        api.user32.PostMessageW(dialog, WM_CLOSE, 0, 0)


def test_probe_focus_path(backend, target, monkeypatch):  # temporary: which step focused
    client = target.rects["client"]
    second = TestWindowProcess.start(title="cua-second-window", x=int(client.x) + 80,
                                     y=int(client.y) + 60)
    calls = []
    lock = api.UINT()
    api.user32.SystemParametersInfoW(0x2000, 0, ctypes.byref(lock), 0)
    try:
        require_front(backend, second)
        for name in ("SetForegroundWindow", "SendInput", "AttachThreadInput",
                     "BringWindowToTop"):
            real = getattr(api.user32, name)

            def wrap(*args, _real=real, _name=name):
                result = _real(*args)
                calls.append((_name, result))
                return result

            monkeypatch.setattr(api.user32, name, wrap)
        backend.focus_window(str(target.hwnd))
        monkeypatch.undo()
        came = eventually(lambda: front_id(backend), lambda i: i == str(target.hwnd))
    finally:
        monkeypatch.undo()
        second.close()
    pytest.fail(f"probe: calls={calls} front={came} target={target.hwnd} "
                f"foreground_lock_timeout={lock.value}")
