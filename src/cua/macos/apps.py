"""Which app is in front, bringing an app to the front, and the app Claude Code runs in."""

from __future__ import annotations

import os
import subprocess

import ApplicationServices
from AppKit import (
    NSApplicationActivationPolicyRegular,
    NSRunningApplication,
    NSWorkspace,
)
from ApplicationServices import (
    AXUIElementCreateApplication,
    AXUIElementSetAttributeValue,
    kAXFrontmostAttribute,
)

from ..core.backend import BackendError
from .ax import focused_app_pid


def front_app_pid() -> int | None:
    pid = focused_app_pid()
    if pid is not None:
        return pid
    front = NSWorkspace.sharedWorkspace().frontmostApplication()
    return None if front is None else int(front.processIdentifier())


def app_name(pid: int) -> str:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    name = app.localizedName() if app is not None else None
    return str(name) if name else f"The app with pid {pid}"


def _front_window_only(pid: int) -> bool:
    """The old Carbon call that brings an app forward with its front window only. It is
    deprecated, so it is looked up when needed: False if it is gone or fails."""
    get_psn = getattr(ApplicationServices, "GetProcessForPID", None)
    set_front = getattr(ApplicationServices, "SetFrontProcessWithOptions", None)
    option = getattr(ApplicationServices, "kSetFrontProcessFrontWindowOnly", None)
    if get_psn is None or set_front is None or option is None:
        return False
    err, psn = get_psn(pid, None)
    return err == 0 and set_front(psn, option) == 0


def activate_app(pid: int) -> None:
    """The app comes to the front with its front window only; its other windows stay put."""
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None:
        raise BackendError(f"No running app with pid {pid}.")
    if _front_window_only(pid):
        return
    app.activateWithOptions_(0)  # main and key windows only
    AXUIElementSetAttributeValue(AXUIElementCreateApplication(pid), kAXFrontmostAttribute, True)


def _parent(pid: int) -> int | None:
    # stdout of this process may carry MCP: the child's output is captured
    out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True,
                         text=True, check=False).stdout.strip()
    return int(out) if out.isdigit() else None


def _is_regular(pid: int) -> bool:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return app is not None and app.activationPolicy() == NSApplicationActivationPolicyRegular


def host_app_pid(start_pid: int | None = None) -> int | None:
    """The outermost regular GUI app among the ancestors (Claude, Terminal, VS Code...)."""
    host = None
    pid = _parent(os.getpid() if start_pid is None else start_pid)
    while pid is not None and pid > 1:
        if _is_regular(pid):
            host = pid
        pid = _parent(pid)
    return host
