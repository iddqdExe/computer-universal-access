"""Sleep prevention on this Mac (power assertions only, no input)."""

import os
import re
import subprocess
import sys
import time

import pytest

from cua.core.backend import BackendError
from cua.macos import power
from cua.macos.power import ASSERTION_NAME, SleepBlocker

KINDS = ["PreventUserIdleDisplaySleep", "PreventUserIdleSystemSleep", "UserIsActive"]


def _ours(pid: int) -> list[str]:
    out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True,
                         check=True).stdout
    found = re.findall(rf'pid {pid}\(.*?\): \[\S+\] \S+ (\w+) named: "{ASSERTION_NAME}"', out)
    return sorted(found)


def test_blocker_holds_system_and_display_sleep_until_released():
    b = SleepBlocker()
    try:
        b.set(True)
        b.set(True)
        assert _ours(os.getpid()) == KINDS
    finally:
        b.set(False)
    assert _ours(os.getpid()) == []


def test_the_assertions_end_with_the_process():
    code = ("import os, sys; from cua.macos.power import SleepBlocker; SleepBlocker().set(True); "
            "print(os.getpid(), flush=True); sys.stdin.readline(); os._exit(0)")
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    pid = int(p.stdout.readline())
    assert _ours(pid) == KINDS
    p.communicate("\n", timeout=10)
    deadline = time.monotonic() + 3
    while _ours(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _ours(pid) == []


def test_a_failed_start_holds_nothing(monkeypatch):
    real = power._iokit.IOPMAssertionCreateWithName
    calls = []

    def second_fails(kind, level, name, out):
        calls.append(kind)
        return real(kind, level, name, out) if len(calls) == 1 else -536870199

    monkeypatch.setattr(power._iokit, "IOPMAssertionCreateWithName", second_fails)
    b = SleepBlocker()
    with pytest.raises(BackendError, match="0xe00002c9"):
        b.set(True)
    assert len(calls) == 2 and _ours(os.getpid()) == []
