"""TCC permission checks and guidance."""

from __future__ import annotations

import os
import subprocess

import Quartz
from ApplicationServices import AXIsProcessTrusted

SETTINGS_URLS = {
    "accessibility": (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    ),
    "screen_recording": (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
    ),
}


def permissions() -> dict[str, bool]:
    return {
        "accessibility": bool(AXIsProcessTrusted()),
        "screen_recording": bool(Quartz.CGPreflightScreenCaptureAccess()),
    }


def open_permission_settings(name: str) -> bool:
    """Open the settings page for the permission; False when there is none to open."""
    url = SETTINGS_URLS.get(name)
    if not url:
        return False
    # stdout of this process carries MCP: the child must not write to it
    subprocess.run(["open", url], check=False, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    return True


def _process_chain() -> list[str]:
    chain = []
    pid = os.getpid()
    while pid > 1:
        out = subprocess.run(
            ["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True
        ).stdout.strip()
        if not out:
            break
        ppid, comm = out.split(None, 1)
        chain.append(comm)
        pid = int(ppid)
    return chain


def responsible_app() -> str:
    """The app bundle macOS attributes this process to (Python's own bundle skipped)."""
    for comm in _process_chain():
        if ".app/" in comm and "/Python.app/" not in comm:
            return comm[: comm.index(".app/") + len(".app")]
    return "the terminal or app that runs Claude Code"


def setup_hints() -> list[str]:
    return [
        f"macOS grants these permissions to the app that started this server: {responsible_app()}",
        "Grant Accessibility and Screen Recording to it in System Settings > Privacy & Security,"
        " then restart the Claude Code session.",
    ]
