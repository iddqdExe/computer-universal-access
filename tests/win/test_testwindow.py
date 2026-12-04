"""TestWindowProcess's line protocol, against a stand-in child (runs on the Mac and on Windows)."""

import sys

import pytest

from cua.core.geometry import Rect
from cua.win import testwindow
from cua.win.testwindow import TestWindowProcess

STAND_IN = r"""
import os, sys
print(f"ready 42 {os.getpid()}", flush=True)
for k, name in enumerate(("client", "button", "edit", "memo", "patch")):
    print(f"rect {name} {k} {-k} 60{k} 40{k}", flush=True)
print("pressed", flush=True)
for line in sys.stdin:
    if line.strip() == "quit":
        break
    print(f"{line.strip()} reply to {line.strip()}", flush=True)
"""


def stand_in(monkeypatch, script):
    monkeypatch.setattr(testwindow, "_command", lambda *args: [sys.executable, "-c", script])


def test_start_reads_the_window_and_its_rects_and_send_gets_the_reply(monkeypatch):
    stand_in(monkeypatch, STAND_IN)
    w = TestWindowProcess.start()
    try:
        assert w.hwnd == 42 and w.pid > 0
        assert w.rects == {"client": Rect(0, 0, 600, 400), "button": Rect(1, -1, 601, 401),
                           "edit": Rect(2, -2, 602, 402), "memo": Rect(3, -3, 603, 403),
                           "patch": Rect(4, -4, 604, 404)}
        assert w.send("text") == "reply to text"
        assert w.wait_line("pressed") == ""  # printed before the reply, kept until asked for
        with pytest.raises(TimeoutError, match="'pressed'"):
            w.wait_line("pressed", timeout=0.2)
    finally:
        w.close()
    assert w.proc.returncode == 0


def test_drain_discards_the_unread_lines(monkeypatch):
    stand_in(monkeypatch, STAND_IN)
    w = TestWindowProcess.start()
    try:
        assert w.send("text") == "reply to text"  # so the earlier "pressed" has been read
        assert w.drain() == ["pressed"]
        with pytest.raises(TimeoutError, match="'pressed'"):
            w.wait_line("pressed", timeout=0.2)
        assert w.drain() == []
    finally:
        w.close()


def test_a_window_that_dies_before_ready_is_reported_with_its_stderr(monkeypatch):
    stand_in(monkeypatch, "import sys; sys.exit('no desktop here')")
    with pytest.raises(RuntimeError, match="no desktop here"):
        TestWindowProcess.start()
