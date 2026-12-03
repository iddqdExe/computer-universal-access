"""Live tests: input the real server holds is released when the server goes away."""

import json
import os
import signal
import subprocess
import time

import pytest
import Quartz

from tests.test_main_smoke import SCRIPT, _initialize, read_responses, reader, send

pytestmark = pytest.mark.live

SHIFT_KEYCODE = 56


def _shift_down() -> bool:
    flags = Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)
    return bool(flags & Quartz.kCGEventFlagMaskShift)


def _wait_for(condition, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return condition()


def _release_shift() -> None:
    src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap,
                       Quartz.CGEventCreateKeyboardEvent(src, SHIFT_KEYCODE, False))


@pytest.mark.parametrize("ending", ["stdin closed", "SIGTERM", "SIGTERM after idle"])
def test_shift_held_by_the_server_is_released_when_it_exits(tmp_path, ending):
    assert not _shift_down(), "Shift is already down; release it and rerun"
    env = {**os.environ, "CUA_LOG_DIR": str(tmp_path), "CUA_SETTLE_MS": "0",
           "TMPDIR": str(tmp_path)}  # own instance lock, so this server controls
    p = subprocess.Popen([str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env)
    q = reader(p)
    try:
        _initialize(p, q)
        send(p, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "key_down", "arguments": {"combo": "shift"}}})
        res = json.loads(read_responses(q, count=1, timeout=15)[0])["result"]
        assert not res.get("isError"), res
        assert _wait_for(_shift_down, 1.0), "the server's key_down did not reach the system"
        if ending == "SIGTERM after idle":
            time.sleep(2.5)  # past the overlay's hide timer: nothing else wakes AppKit
        if ending.startswith("SIGTERM"):
            p.send_signal(signal.SIGTERM)
        else:
            p.stdin.close()
        p.wait(timeout=10)
        assert _wait_for(lambda: not _shift_down(), 1.0), f"Shift stayed down after {ending}"
    finally:
        if p.poll() is None:
            p.kill()
        if _shift_down():
            _release_shift()
