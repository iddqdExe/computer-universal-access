"""Entry point: pick the backend, take the instance lock, serve MCP over stdio.

On macOS with the real backend the server takes the lock at start (or views only), the main
thread runs the AppKit loop (status item, overlay, hotkey) and MCP runs in a background thread.
On Windows MCP runs in the main thread and the server takes the lock at its first action
(ControlClaim), so a session that never acts keeps no other from acting; the tray icon, overlay
and hotkey then start on a thread of their own. When stdin closes the server releases all held
input and exits.
"""

from __future__ import annotations

import os
import signal
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio

from .cli import log as _log
from .cli import make_backend as _make_backend
from .config import Settings, load_settings
from .core.control import ControlClaim, InstanceLock
from .core.held import Watchdog
from .server import Runtime, build_server

LOCK_NAME = "computer-universal-access.lock"


def watch_sigterm(on_term: Callable[[], None]) -> None:
    """Call on_term on SIGTERM even while the main thread sits in a native loop (AppKit).

    Python runs signal handlers on the main thread only between bytecodes, so an idle
    AppKit loop would postpone them; the C-level handler, though, writes the signal
    number to the wakeup fd at once, and a thread of ours waits on it. Call from the main
    thread.
    """
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)
    signal.signal(signal.SIGTERM, lambda signum, frame: on_term())
    signal.set_wakeup_fd(write_fd)

    def watch() -> None:
        while data := os.read(read_fd, 64):
            if signal.SIGTERM in data:
                on_term()

    threading.Thread(target=watch, name="cua-sigterm", daemon=True).start()


def _stop_appkit() -> None:
    """End NSApp.run() so that runEventLoop returns and main() cleans up.

    AppHelper.stopEventLoop would call NSApp.terminate_, which exits the process at once.
    """
    from AppKit import NSApplication, NSEvent, NSEventTypeApplicationDefined

    app = NSApplication.sharedApplication()
    app.stop_(None)
    # stop: takes effect after the next event; post one so that run() returns now
    app.postEvent_atStart_(
        NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(  # noqa: E501
            NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0),
        True,
    )


def _run_with_appkit(server: Any, rt: Runtime, settings: Settings) -> None:
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    from .macos.ui import MacUI

    ui = MacUI(rt.control, settings, rt.backend)
    rt.control.on_change = ui.on_state
    ui.start()

    def serve() -> None:
        try:
            anyio.run(server.run_stdio_async)
        except Exception as exc:  # report, then shut down cleanly
            _log(f"server stopped: {exc!r}")
        finally:
            rt.held.release_all()  # at once: the main thread may take a moment to stop
            rt.awake.release()
            AppHelper.callAfter(_stop_appkit)

    threading.Thread(target=serve, name="cua-mcp", daemon=True).start()
    AppHelper.runEventLoop(installInterrupt=True)


def _start_win_ui(rt: Runtime, settings: Settings) -> Any:
    """The tray icon, the stop hotkey and the frame, on a thread of their own; returns the UI
    to stop."""
    from .win.ui import WinUI

    ui = WinUI(rt.control, settings, rt.backend)
    rt.control.on_change = ui.on_state
    ui.start()
    return ui


def main() -> None:
    settings = load_settings()
    backend = _make_backend()
    if backend.platform == "win32":  # a server that was killed may have left keys held
        try:
            released = backend.recover_held(Path(tempfile.gettempdir()))
        except Exception as exc:  # recovery must not keep the server from starting
            _log(f"could not release keys a previous server left held: {exc!r}")
        else:
            if released:
                _log(f"released {', '.join(released)} left held by a previous server")
        from .win import audio

        try:
            audio.prune_old(audio.default_audio_dir())  # else the last one would stay for good
        except OSError as exc:
            _log(f"could not delete old recordings: {exc!r}")
    lock = InstanceLock(Path(tempfile.gettempdir()) / LOCK_NAME)
    uis: list[Any] = []  # the Windows UI, once control is taken
    if backend.platform == "win32":
        # Control is taken at the first action: every session starts the server, and one that
        # never acts must not keep another from acting. The tray icon and the hotkey come
        # with control.
        def show_control() -> None:
            uis.append(_start_win_ui(rt, settings))

        claim = ControlClaim(lock, show_control)
        server, rt = build_server(backend, settings, take_control=claim.take)
        observer = True  # until the first action takes control
    else:
        observer = not lock.acquire()
        if observer:
            _log("another session controls this computer; running in view-only mode")
        server, rt = build_server(backend, settings, observer=observer)
    watchdog = Watchdog(rt.held.tick, rt.awake.tick)
    watchdog.start()

    def on_term() -> None:
        rt.held.release_all()
        # The sleep hold ends with the process; taking its lock here could deadlock.
        os._exit(0)

    if sys.platform != "win32":  # Windows sends no SIGTERM; the server ends when stdin closes
        watch_sigterm(on_term)
    try:
        if backend.platform == "darwin" and not observer:  # a viewer needs no icon or hotkey
            _run_with_appkit(server, rt, settings)
        else:
            server.run()
    finally:
        rt.held.release_all()  # at once: stopping the UI thread may take a moment
        for ui in uis:
            ui.stop()
        rt.awake.release()
        watchdog.stop()
        lock.release()
