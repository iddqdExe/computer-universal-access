"""Live tests for the accessibility tree of the frontmost app."""

import pytest
from AppKit import NSButton, NSMakeRect

from cua.core.backend import BackendError
from cua.macos.ax import INTERACTIVE_ROLES

from .conftest import call
from .helpers import TestWindow, display, pump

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


def test_click_element_tool_presses_a_button_in_another_app(runtime, target):
    r = call(runtime, "ui_tree", {})
    assert not r.is_error, r.content[0].text
    line = next(ln for ln in r.content[0].text.splitlines()
                if f'AXButton "{target.button_title}"' in ln)
    r = call(runtime, "click_element", {"element_id": line.split()[0], "screenshot": False})
    assert not r.is_error, r.content[0].text
    assert target.next_line(3) == "pressed"
    assert target.next_line(0.5) is None  # pressed once: no fallback click on top


def _add_button(view, title, x, y):
    button = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, 120, 30))
    button.setTitle_(title)
    view.addSubview_(button)


def test_ui_tree_marks_elements_outside_their_scroll_area_or_window(runtime, win):
    doc = win.scroll_view.documentView()  # 5000 pt tall, scrolled to the top
    _add_button(doc, "In View", 10, 10)
    _add_button(doc, "Scrolled Away", 10, 3000)
    _add_button(win.window.contentView(), "Past The Edge", 660, 450)  # window is 700 wide
    pump(0.3)
    by_name = {e.name: e for e in runtime.backend.ui_tree("window", True, 300)}
    assert not by_name["In View"].hidden
    assert not by_name[TestWindow.BUTTON_TITLE].hidden
    assert by_name["Scrolled Away"].hidden
    assert by_name["Past The Edge"].hidden


class _StaleWorkspace:
    """NSWorkspace as a process without an AppKit loop sees it: stuck at its first look."""

    def __init__(self, app) -> None:
        self._app = app

    def sharedWorkspace(self):
        return self

    def frontmostApplication(self):
        return self._app


def test_ui_tree_reads_the_app_in_front_now_not_a_stale_snapshot(runtime, target, monkeypatch):
    from AppKit import NSRunningApplication

    import cua.macos.ax as ax

    monkeypatch.setattr(ax, "NSWorkspace", _StaleWorkspace(
        NSRunningApplication.currentApplication()))
    names = {e.name for e in runtime.backend.ui_tree("window", True, 300)}
    assert target.button_title in names
