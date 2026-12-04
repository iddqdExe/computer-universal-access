"""Live integrity levels and the input desktop: this process and the test window it starts run
at the same level, so input to the test window is not refused; a system process's is.

No input is sent."""

import ctypes
import os

import pytest

from cua.core.backend import AppWindow
from cua.win import integrity

from .helpers import require_front, unmet

pytestmark = pytest.mark.live

SYSTEM_PID = 4  # the System process
REFUSED = "Windows does not let this app send input to it"


def elevated() -> bool:
    """Whether this process runs as administrator, asked of the shell (not of integrity)."""
    return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())


def test_own_and_target_levels_match_on_runner(backend, target):
    own = integrity.process_level(os.getpid())
    assert own == (integrity.HIGH if elevated() else integrity.MEDIUM), own
    assert integrity.process_level(target.pid) == own
    assert integrity.input_desktop_name() == "Default"
    require_front(backend, target)  # the receiver of keys is the test window
    front = backend.front_window()
    assert front is not None and front.pid == target.pid
    assert backend.input_blocked(front) is None
    assert backend.input_blocked(None) is None


def test_input_to_a_system_process_is_refused(backend):
    if integrity.process_level(os.getpid()) == integrity.SYSTEM:
        unmet("this process runs as SYSTEM, as the System process does")
    level = integrity.process_level(SYSTEM_PID)  # None: its token may not be read
    assert level is None or level >= integrity.SYSTEM, hex(level)
    reason = backend.input_blocked(AppWindow(SYSTEM_PID, "System", None))
    assert reason is not None and REFUSED in reason, reason
