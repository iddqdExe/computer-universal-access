"""Which app is in front, bringing an app to the front, and the app Claude Code runs in."""

from __future__ import annotations

import os
import subprocess

from AppKit import (
    NSApplicationActivateAllWindows,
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


def activate_app(pid: int) -> None:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None:
        raise BackendError(f"No running app with pid {pid}.")
    app.activateWithOptions_(NSApplicationActivateAllWindows)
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
