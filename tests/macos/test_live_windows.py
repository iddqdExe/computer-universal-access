"""Live tests for windows, app launch and the clipboard."""

import dataclasses
import time

import pytest
from AppKit import NSPasteboard, NSPasteboardItem

from cua.macos import windows

from .conftest import call
from .helpers import TestWindow, display, frontmost_bundle_id, is_running, pump, terminate

pytestmark = pytest.mark.live

CALCULATOR = "com.apple.calculator"


@pytest.fixture(scope="module")
def calculator():
    """Launched once for the module; quit afterwards only if the user was not using it."""
    was_running = is_running(CALCULATOR)
    windows.launch_app("Calculator")
    yield
    if not was_running:
        terminate(CALCULATOR)


def test_own_windows_are_hidden_from_the_agent(runtime):
    win = TestWindow(display(1), title="cua-test-window", floating=False)
    try:
        assert all(w.title != "cua-test-window" for w in runtime.backend.list_windows())
        mine = next(w for w in windows.list_windows(exclude_own=False)
                    if w.title == "cua-test-window")
        assert dataclasses.astuple(mine.bounds) == pytest.approx(
            dataclasses.astuple(win.frame_global()), abs=2)
        assert mine.app == "Python"
    finally:
        win.close()


def test_launch_app_returns_once_its_window_is_up(runtime, calculator):
    assert is_running(CALCULATOR)
    assert any(w.app == "Calculator" for w in runtime.backend.list_windows())


def test_launch_app_tool_screenshots_the_display_with_the_app(runtime, calculator):
    r = call(runtime, "launch_app", {"name": "Calculator"})
    assert not r.is_error, r.content[0].text
    calc = next(w for w in runtime.backend.list_windows() if w.app == "Calculator")
    cx, cy = calc.bounds.x + calc.bounds.width / 2, calc.bounds.y + calc.bounds.height / 2
    on = next(d.index for d in runtime.backend.displays() if d.bounds.contains(cx, cy))
    assert r.content[1].text.startswith(f"display {on} ")
    assert r.content[2].mime_type == "image/jpeg"


def test_focus_window_brings_another_app_forward(runtime, calculator):
    win = TestWindow(display(1))
    try:
        win.activate()
        assert frontmost_bundle_id() != CALCULATOR
        calc = next(w for w in runtime.backend.list_windows() if w.app == "Calculator")
        runtime.backend.focus_window(calc.id)
        deadline = time.monotonic() + 2
        while frontmost_bundle_id() != CALCULATOR and time.monotonic() < deadline:
            pump(0.05)
        assert frontmost_bundle_id() == CALCULATOR
    finally:
        win.close()


def test_focus_window_unknown_id_is_an_error(runtime):
    from cua.core.backend import BackendError

    with pytest.raises(BackendError, match="list_windows"):
        runtime.backend.focus_window("999999999")


@pytest.fixture
def saved_clipboard():
    """Keep everything on the user's clipboard (images, files) and put it back."""
    pb = NSPasteboard.generalPasteboard()
    saved = [{t: item.dataForType_(t) for t in item.types()}
             for item in (pb.pasteboardItems() or [])]
    yield
    pb.clearContents()
    items = []
    for entry in saved:
        item = NSPasteboardItem.alloc().init()
        for t, data in entry.items():
            if data is not None:
                item.setData_forType_(data, t)
        items.append(item)
    if items:
        pb.writeObjects_(items)


def test_clipboard_roundtrip(runtime, saved_clipboard):
    runtime.backend.clipboard_set("тест 123")
    assert runtime.backend.clipboard_get() == "тест 123"
    NSPasteboard.generalPasteboard().clearContents()
    assert runtime.backend.clipboard_get() == ""
