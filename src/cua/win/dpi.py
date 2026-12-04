"""Per-Monitor V2 DPI awareness.

Global coordinates on Windows are physical pixels of the virtual desktop (core.geometry).
Windows reports physical pixels from window, cursor, monitor and capture calls only to a
Per-Monitor V2 aware process; to any other it scales them, so the backend turns it on first.
"""

from __future__ import annotations

from . import api

PER_MONITOR_AWARE_V2 = -4  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2


def enable() -> bool:
    """Make this process Per-Monitor V2 aware; True if it is, now or from before.

    Windows lets a process set its awareness once (or its manifest sets it), so a second call
    fails and the answer comes from the awareness in effect."""
    if api.user32.SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2):
        return True
    return is_per_monitor_v2()


def is_per_monitor_v2() -> bool:
    """Whether the calling thread is Per-Monitor V2 aware (threads follow the process)."""
    context = api.user32.GetThreadDpiAwarenessContext()
    return bool(api.user32.AreDpiAwarenessContextsEqual(context, PER_MONITOR_AWARE_V2))
