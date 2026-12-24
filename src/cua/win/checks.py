"""check_setup on Windows: what has to work for the server to do its job, and what to tell the
agent when it does not."""

from __future__ import annotations

import logging
from collections.abc import Callable

HINTS: dict[str, str] = {
    "per_monitor_dpi": (
        "DPI awareness is not Per-Monitor V2, so coordinates may be scaled on screens above "
        "100%. Restart the app this session runs in; if it persists, do not run it under a "
        "compatibility mode."),
    "input_desktop": (
        "Input goes to another desktop (the screen is locked or a Windows security prompt is "
        "open). Ask the user to unlock the screen or answer the prompt."),
    "screen_capture": (
        "The screen cannot be captured (it is locked, off, or the session is disconnected). "
        "Ask the user to unlock the screen; in a remote session keep it connected."),
    "ui_automation": (
        "UI Automation is not available, so ui_tree and element actions will fail. Use "
        "screenshots and coordinates instead, and ask the user to restart the session."),
    "stop_hotkey": (
        "The emergency stop hotkey could not be registered; another program may use it. "
        "Ask the user to close that program or to change the hotkey in the settings."),
}

_log = logging.getLogger(__name__)


def permissions(probes: dict[str, Callable[[], bool]]) -> dict[str, bool]:
    """Run each probe; one that raises counts as failed."""
    result: dict[str, bool] = {}
    for name, probe in probes.items():
        try:
            result[name] = bool(probe())
        except Exception:
            _log.debug("setup probe %s failed", name, exc_info=True)
            result[name] = False
    return result


def setup_hints(failed: set[str]) -> list[str]:
    return [HINTS.get(name, f"{name} does not work.") for name in sorted(failed)]
