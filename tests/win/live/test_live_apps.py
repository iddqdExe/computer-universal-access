"""Live apps: Notepad launched by its exe name and closed again, the test window brought back by
its pid from under a second test window, the app in front, and the app these tests run in.

The only input sent is the unassigned key focus_window may press while the second test window
is the active window on top (require_front). Notepad gets no input: it is closed with WM_CLOSE,
and ended if it is still there a few seconds later, whatever the test did."""

import contextlib
import os
import signal
import time

import pytest

from cua.win import api, procs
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


def test_launch_notepad_by_exe_name(backend):
    before = notepads()
    try:
        backend.launch_app("notepad")
        launched = [w for w in backend.list_windows()
                    if w.exe == "notepad" and w.pid not in before]
        assert launched, [(w.app, w.exe, w.title) for w in backend.list_windows()]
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


def test_probe_apps_on_the_runner(backend):  # temporary: what the runner has; reads only
    from cua.win import apps, windows

    parents = procs.parent_pids()
    with_window = {w.pid for w in backend.list_windows()}
    raw = procs.parent_chain(os.getpid(), parents)
    info = {
        "host": backend.host_app_pid(),
        "shell": windows.shell_pid(),
        "chain": [(pid, procs.process_names(pid)[1], procs.started_at(pid), pid in with_window)
                  for pid in raw],
        "walked": procs.parent_chain(os.getpid(), parents, procs.started_at),
        "exe": apps.find_exe("notepad"),
        "shortcut": str(apps.find_shortcut("Notepad", apps.start_menu_dirs())),
        "dirs": [str(d) for d in apps.start_menu_dirs()],
    }
    start = time.monotonic()
    try:
        listed = apps.start_apps()
        info["start_apps"] = (len(listed), listed[:6],
                              apps.match_name("notepad", [n for n, _ in listed]))
    except OSError as exc:
        info["start_apps"] = repr(exc)
    info["start_apps_s"] = round(time.monotonic() - start, 2)
    pytest.fail(f"probe: {info}")
