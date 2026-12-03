"""Live tests for the accessibility tree of the frontmost app."""

import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cua.core.backend import BackendError
from cua.macos.ax import INTERACTIVE_ROLES

from . import target_app
from .conftest import call
from .helpers import TestWindow, display, frontmost_bundle_id, pump

pytestmark = pytest.mark.live


@pytest.fixture
def win():
    w = TestWindow(display(1), title="cua-ax")
    w.activate()
    yield w
    w.close()


def _button(elements):
    return next(
        e for e in elements if e.role == "AXButton" and e.name == TestWindow.BUTTON_TITLE
    )


def test_ui_tree_finds_button_with_correct_frame(runtime, win):
    btn = _button(runtime.backend.ui_tree("window", True, 300))
    center = (btn.bounds.x + btn.bounds.width / 2, btn.bounds.y + btn.bounds.height / 2)
    assert center == pytest.approx(win.button_center(), abs=2)
    assert btn.enabled
    assert btn.id.startswith("e")


def test_interactive_only_keeps_controls_and_drops_containers(runtime, win):
    everything = {e.role for e in runtime.backend.ui_tree("window", False, 300)}
    controls = {e.role for e in runtime.backend.ui_tree("window", True, 300)}
    assert "AXScrollArea" in everything
    assert {"AXButton", "AXTextArea"} <= controls <= INTERACTIVE_ROLES


def test_max_elements_caps_the_list(runtime, win):
    assert len(runtime.backend.ui_tree("window", False, 3)) == 3


def test_ui_press_presses_the_button(runtime, win):
    btn = _button(runtime.backend.ui_tree("window", True, 300))
    runtime.backend.ui_press(btn.id)
    pump(0.3)
    assert win.button_presses == 1


def test_ui_focus_gives_the_text_view_focus(runtime, win):
    win.window.makeFirstResponder_(None)  # windows start with the text view focused
    pump(0.1)
    text = next(e for e in runtime.backend.ui_tree("window", True, 300) if e.role == "AXTextArea")
    assert not text.focused
    runtime.backend.ui_focus(text.id)
    pump(0.3)
    assert win.window.firstResponder() == win.text_view


def test_unknown_element_id_is_an_error(runtime, win):
    runtime.backend.ui_tree("window", True, 300)
    with pytest.raises(BackendError, match="call ui_tree again"):
        runtime.backend.ui_press("e9999")


class TargetApp:
    """tests/macos/target_app.py in its own process; reads its stdout lines."""

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, str(Path(target_app.__file__))],
            stdout=subprocess.PIPE, text=True,
        )
        self.lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        assert self.next_line(10) == "ready"

    def _read(self) -> None:
        for line in self.proc.stdout:
            self.lines.put(line.strip())

    def next_line(self, timeout: float) -> str | None:
        try:
            return self.lines.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.proc.terminate()
        self.proc.wait(5)


@pytest.fixture
def target(runtime):
    app = TargetApp()
    try:
        window = next(w for w in _wait_for_windows(runtime) if w.title == target_app.TITLE)
        runtime.backend.focus_window(window.id)
        deadline = time.monotonic() + 3
        while frontmost_bundle_id() is not None and _front_pid() != app.proc.pid:
            assert time.monotonic() < deadline, "target app did not come to the front"
            pump(0.05)
        yield app
    finally:
        app.close()


def _front_pid():
    from AppKit import NSWorkspace

    front = NSWorkspace.sharedWorkspace().frontmostApplication()
    return None if front is None else front.processIdentifier()


def _wait_for_windows(runtime, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while True:
        found = runtime.backend.list_windows()
        if any(w.title == target_app.TITLE for w in found) or time.monotonic() > deadline:
            return found
        pump(0.1)


def test_click_element_tool_presses_a_button_in_another_app(runtime, target):
    r = call(runtime, "ui_tree", {})
    assert not r.is_error, r.content[0].text
    line = next(ln for ln in r.content[0].text.splitlines()
                if f'AXButton "{target_app.BUTTON_TITLE}"' in ln)
    r = call(runtime, "click_element", {"element_id": line.split()[0], "screenshot": False})
    assert not r.is_error, r.content[0].text
    assert target.next_line(3) == "pressed"
    assert target.next_line(0.5) is None  # pressed once: no fallback click on top
