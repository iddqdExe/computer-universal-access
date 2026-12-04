"""Live apps: Notepad launched by its exe name in front of the test window and closed again, the
test window brought back by its pid from under a second test window, the app in front, the app
these tests run in, and the Start menu's list from PowerShell.

The only input sent is the unassigned key focus_window may press (launch_app brings the new
window forward with it). It goes to the active window: a test window that require_front found
on top, or the Notepad the test started. Notepad is closed with WM_CLOSE, and ended if it is
still there a few seconds later, whatever the test did."""

import contextlib
import os
import signal
import time

import pytest

from cua.win import api, apps, procs
from cua.win.testwindow import TestWindowProcess

from .helpers import require_front

pytestmark = pytest.mark.live

WM_CLOSE = 0x0010
WAIT_S = 3.0  # a window may come to the front a moment later
CLOSE_WAIT_S = 5.0


def notepads() -> set[int]:
    """The running Notepads, Notepad of the Store too (its exe is Notepad.exe as well)."""
    return {pid for pid in procs.parent_pids() if procs.process_names(pid)[1] == "notepad"}


def close_notepads(backend, before: set[int]) -> None:
    """Close the Notepads started since `before`, so none is left for later tests."""
    started = notepads() - before
    for w in backend.list_windows():
        if w.pid in started:
            api.user32.PostMessageW(int(w.id), WM_CLOSE, 0, 0)
    deadline = time.monotonic() + CLOSE_WAIT_S
    while notepads() - before and time.monotonic() < deadline:
        time.sleep(0.1)
    for pid in notepads() - before:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)  # TerminateProcess


def front_id(backend):
    front = backend.front_window()
    return front.window.id if front is not None and front.window is not None else None


def front_pid(backend):
    front = backend.front_window()
    return front.pid if front is not None else None


def test_launch_notepad_by_exe_name(backend, target):
    require_front(backend, target)  # where the key focus_window may press goes
    before = notepads()
    try:
        backend.launch_app("notepad")
        launched = {w.pid for w in backend.list_windows()
                    if w.exe == "notepad" and w.pid not in before}
        assert launched, [(w.app, w.exe, w.title) for w in backend.list_windows()]
        deadline = time.monotonic() + WAIT_S
        while front_pid(backend) not in launched and time.monotonic() < deadline:
            time.sleep(0.05)
        assert front_pid(backend) in launched, backend.front_window()  # in front of the target
    finally:
        close_notepads(backend, before)


def test_activate_app_brings_target_back(backend, target):
    client = target.rects["client"]
    second = TestWindowProcess.start(title="cua-second-window", x=int(client.x) + 80,
                                     y=int(client.y) + 60)
    try:
        require_front(backend, second)  # also where the key focus_window may press goes
        backend.activate_app(target.pid)
        wanted = str(target.hwnd)
        deadline = time.monotonic() + WAIT_S
        while front_id(backend) != wanted and time.monotonic() < deadline:
            time.sleep(0.05)
        assert front_id(backend) == wanted
    finally:
        second.close()


def test_front_app_pid_is_target(backend, target):
    require_front(backend, target)
    assert backend.front_app_pid() == target.pid


def test_host_app_pid_does_not_fail(backend):  # reads only: no input is sent
    host = backend.host_app_pid()
    assert host is None or host in procs.parent_pids(), host


def test_start_apps_lists_the_start_menu():  # reads only: PowerShell runs without a window
    listed = apps.start_apps()
    assert listed and all(name and app_id for name, app_id in listed), listed[:5]
