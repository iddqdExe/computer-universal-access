"""cua.win.uia without UI Automation: the walk over plain nodes, roles, the pattern a press uses,
the windows a walk starts at, COM errors and each thread's COM apartment (runs on the Mac and
on Windows)."""

import threading

import pytest

from cua.core.backend import AppWindow, BackendError, UIElement, WindowInfo
from cua.core.geometry import Rect
from cua.win import WinBackend, uia
from cua.win.uia import Node

WINDOW = Rect(0, 0, 800, 600)
NOT_SUPPORTED = object()  # stands in for UI Automation's "not supported" value
RPC_E_CHANGED_MODE = 0x80010106 - (1 << 32)  # an HRESULT as ctypes returns it: signed


def node(role, bounds=None, children=(), *, name="", value="", enabled=True, focused=False,
         offscreen=False):
    return Node(role=role, name=name, value=value, enabled=enabled, focused=focused,
                bounds=bounds, offscreen=offscreen, children=list(children))


def walk(tree, roots, interactive_only=True, max_elements=300):
    return uia.walk(roots, tree.__getitem__, interactive_only, max_elements)


class Clock:
    """time as walk sees it: monotonic() only moves when a test moves it."""

    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now


# --- the walk -------------------------------------------------------------------------------


def test_walk_numbers_interactive_elements_in_order():
    tree = {
        "win": node("Window", WINDOW, ["pane", "ok"], name="Doc"),
        "pane": node("Pane", Rect(0, 0, 800, 500), ["group", "label"]),
        "group": node("Group", None, ["edit"]),  # no place on screen: left out, its children not
        "edit": node("Edit", Rect(10, 10, 200, 20), value="hello", focused=True),
        "label": node("Text", Rect(10, 40, 200, 20), name="Name:"),
        "ok": node("Button", Rect(700, 550, 80, 30), name="OK", enabled=False),
    }
    out, elements = walk(tree, ["win"])
    assert out == [
        UIElement(id="e1", role="Edit", name="", value="hello", enabled=True, focused=True,
                  bounds=Rect(10, 10, 200, 20), hidden=False),
        UIElement(id="e2", role="Button", name="OK", value="", enabled=False, focused=False,
                  bounds=Rect(700, 550, 80, 30), hidden=False),
    ]
    assert elements == {"e1": "edit", "e2": "ok"}

    out, elements = walk(tree, ["win"], interactive_only=False)
    assert [(e.id, e.role) for e in out] == [
        ("e1", "Window"), ("e2", "Pane"), ("e3", "Edit"), ("e4", "Text"), ("e5", "Button")]
    assert elements == {"e1": "win", "e2": "pane", "e3": "edit", "e4": "label", "e5": "ok"}

    out, elements = walk(tree, ["ok", "pane"])  # roots in their order, each depth first
    assert elements == {"e1": "ok", "e2": "edit"}


def test_offscreen_and_clipped_elements_are_hidden():
    tree = {
        "win": node("Window", WINDOW, ["list", "past", "off", "doc", "group", "tall"]),
        "list": node("List", Rect(0, 0, 400, 300), ["in", "below"]),
        "in": node("ListItem", Rect(0, 0, 400, 20)),
        "below": node("ListItem", Rect(0, 400, 400, 20)),  # scrolled out of its list
        "past": node("Button", Rect(780, 10, 100, 20)),  # its centre is right of the window
        "off": node("Button", Rect(10, 10, 50, 20), offscreen=True),
        "doc": node("Document", Rect(500, 0, 300, 300), ["link"]),
        "link": node("Hyperlink", Rect(500, 310, 100, 20)),  # below its document
        "group": node("Group", Rect(0, 500, 100, 50), ["wide"]),
        "wide": node("Button", Rect(200, 500, 100, 50)),  # a group does not clip
        "tall": node("Pane", Rect(0, 0, 400, 900), ["low"]),
        "low": node("Button", Rect(0, 700, 100, 20)),  # in its pane, below the window
    }
    for name, n in tree.items():
        n.name = name
    out, _ = walk(tree, ["win"], interactive_only=False)
    assert {e.name: e.hidden for e in out} == {
        "win": False, "list": False, "in": False, "below": True, "past": True, "off": True,
        "doc": False, "link": True, "group": False, "wide": False, "tall": False, "low": True}


def test_walk_stops_at_max_elements_and_max_visited():
    buttons = {f"b{k}": node("Button", Rect(k, 0, 1, 1)) for k in range(10)}
    tree = {"win": node("Window", WINDOW, list(buttons)), **buttons}
    out, elements = walk(tree, ["win"], max_elements=3)
    assert [e.id for e in out] == ["e1", "e2", "e3"]
    assert elements == {"e1": "b0", "e2": "b1", "e3": "b2"}

    read = []

    def huge(element):  # a root with more children than a walk visits, none with a place
        read.append(element)
        return node("Group", None, range(uia.MAX_VISITED + 100) if element == "root" else ())

    out, elements = uia.walk(["root"], huge, False, 300)
    assert (out, elements, len(read)) == ([], {}, uia.MAX_VISITED)


def test_walk_goes_no_deeper_than_max_depth():
    def chain(depth):  # each element has one child, a level deeper
        return node("Button", Rect(0, 0, 10, 10), [depth + 1])

    out, _ = uia.walk([0], chain, True, 300)
    assert len(out) == uia.MAX_DEPTH + 1


def test_walk_raises_not_answering_after_stall(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(uia, "time", clock)
    asked = []

    def unanswered(element):  # each request ends a hair before its timeout
        asked.append(element)
        clock.now += uia.UIA_TIMEOUT_MS / 1000 - 0.01
        return None

    with pytest.raises(BackendError) as raised:
        uia.walk(["a", "b", "c", "d"], unanswered, False, 300, app="Stuck")
    assert str(raised.value) == (
        "Stuck is not answering Accessibility requests (it may be busy or hung); wait a moment "
        "and try again, or take a screenshot.")
    assert asked == ["a", "b"]


def test_one_unanswered_request_does_not_end_a_walk(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(uia, "time", clock)

    def read(element):
        if element == "slow":
            clock.now += uia.UIA_TIMEOUT_MS / 1000
            return None
        return node("Button", Rect(0, 0, 10, 10), name=element)

    out, _ = uia.walk(["slow", "ok"], read, True, 300, app="Slow")
    assert [e.name for e in out] == ["ok"]


def test_long_and_multiline_text_is_shortened():
    tree = {"memo": node("Edit", Rect(0, 0, 10, 10), name="Notes\r\nfor today",
                         value="line 1\r\nline 2\nline 3" + "x" * 100)}
    (e,), _ = walk(tree, ["memo"])
    assert e.name == "Notes for today"
    assert len(e.value) == uia.VALUE_LIMIT
    assert e.value.startswith("line 1 line 2 line 3xxx") and e.value.endswith("x…")


def test_unknown_control_type_is_control():
    assert uia.role_name(50000) == "Button"
    assert uia.role_name(50004) == "Edit"
    assert uia.role_name(50040) == "AppBar"
    assert uia.role_name(50099) == "Control"
    assert len(uia.ROLE_NAMES) == len(set(uia.ROLE_NAMES.values())) == 41
    assert uia.INTERACTIVE <= set(uia.ROLE_NAMES.values())
    assert uia.CLIPPING <= set(uia.ROLE_NAMES.values())


def test_an_empty_rectangle_is_no_place_on_screen():
    assert uia.rect_bounds(10, 20, 110, 70) == Rect(10, 20, 100, 50)
    assert uia.rect_bounds(0, 0, 0, 0) is None
    assert uia.rect_bounds(10, 20, 10, 70) is None
    assert uia.rect_bounds(10, 20, 110, 20) is None


# --- presses, roots, errors -------------------------------------------------------------------


def test_a_press_uses_the_first_pattern_the_element_has():
    def has(*patterns, default_action=NOT_SUPPORTED):
        values = {available: pattern in patterns for pattern, available, _, _ in uia.PRESSES}
        values[uia.DEFAULT_ACTION] = default_action
        return values.__getitem__

    def method(cached):
        choice = uia.press_with(cached)
        return None if choice is None else choice[2]

    assert uia.press_with(has(uia.INVOKE, uia.TOGGLE)) == (
        uia.INVOKE, "IUIAutomationInvokePattern", "Invoke")
    assert method(has(uia.TOGGLE, uia.SELECTION_ITEM, uia.EXPAND_COLLAPSE)) == "Toggle"
    assert method(has(uia.SELECTION_ITEM, uia.EXPAND_COLLAPSE)) == "Select"
    assert method(has(uia.EXPAND_COLLAPSE, uia.LEGACY, default_action="Open")) == "Expand"
    assert method(has(uia.LEGACY, default_action="Jump")) == "DoDefaultAction"
    assert method(has(uia.LEGACY, default_action="")) is None  # no default action
    assert method(has(uia.LEGACY)) is None
    assert method(has()) is None


def test_app_scope_reads_every_window_of_the_front_app():
    def window(wid, pid):
        return WindowInfo(id=wid, app="App", pid=pid, title="", bounds=WINDOW)

    listed = [window("10", 7), window("20", 8), window("30", 7)]
    front = AppWindow(7, "App", window("30", 7))
    assert uia.root_windows("window", front, listed) == [30]
    assert uia.root_windows("app", front, listed) == [10, 30]
    topmost = AppWindow(7, "App", window("40", 7))  # not an ordinary window: not listed
    assert uia.root_windows("app", topmost, listed) == [40, 10, 30]
    hidden = AppWindow(7, "App", None)
    assert uia.root_windows("app", hidden, listed) == [10, 30]
    with pytest.raises(BackendError, match=r"^App has no active window"):
        uia.root_windows("window", hidden, listed)


def test_com_errors_say_what_to_do():
    gone, timeout, other = 0x80040201 - (1 << 32), 0x80131505 - (1 << 32), -2147467259
    assert str(uia.failure(gone, "e3", "App", "press")) == (
        "e3 is no longer there; call ui_tree again.")
    assert str(uia.failure(gone, "e3", "App", "focus")) == (
        "e3 is no longer there; call ui_tree again.")
    assert str(uia.failure(timeout, "e3", "App", "focus")) == (
        "App is not answering Accessibility requests (it may be busy or hung); wait a moment "
        "and try again, or take a screenshot.")
    assert "may still have worked" in str(uia.failure(timeout, "e3", "App", "press"))
    assert str(uia.failure(other, "e3", "App", "press")) == (
        "Pressing e3 reported UI Automation error 0x80004005; it may still have worked. "
        "Take a screenshot to check.")
    assert str(uia.failure(other, "e3", "App", "focus")) == (
        "Could not focus e3 (UI Automation error 0x80004005).")


def test_an_unknown_id_is_an_error_before_any_com_call():
    tree = uia.UIATree()
    with pytest.raises(BackendError, match=r"^Unknown element id; call ui_tree again\.$"):
        tree.press("e1")
    with pytest.raises(BackendError, match=r"^Unknown element id; call ui_tree again\.$"):
        tree.focus("e1")


def test_each_thread_enters_com_s_multithreaded_apartment_once(fake_dll, monkeypatch):
    calls = []

    def initialize(reserved, flags):
        calls.append((threading.get_ident(), reserved, flags))
        return 0

    fake_dll("ole32", CoInitializeEx=initialize)
    monkeypatch.setattr(uia, "_thread", threading.local())
    uia.enter_mta()
    uia.enter_mta()
    worker = threading.Thread(target=lambda: (uia.enter_mta(), uia.enter_mta()))
    worker.start()
    worker.join()
    assert [(reserved, flags) for _, reserved, flags in calls] == [(None, 0), (None, 0)]
    assert calls[0][0] != calls[1][0]


def test_a_thread_in_a_single_threaded_apartment_cannot_use_uia(fake_dll, monkeypatch):
    fake_dll("ole32", CoInitializeEx=lambda reserved, flags: RPC_E_CHANGED_MODE)
    monkeypatch.setattr(uia, "_thread", threading.local())
    for _ in range(2):  # not taken for done
        with pytest.raises(BackendError, match=r"COM error 0x80010106"):
            uia.enter_mta()


def test_win_backend_hands_ui_calls_to_uia(fake_dll, monkeypatch):
    fake_dll("user32", SetProcessDpiAwarenessContext=lambda context: 1)
    calls = []
    monkeypatch.setattr(uia.UIATree, "tree", lambda self, *args: calls.append(args) or ["el"])
    monkeypatch.setattr(uia.UIATree, "press", lambda self, eid: calls.append(("press", eid)))
    monkeypatch.setattr(uia.UIATree, "focus", lambda self, eid: calls.append(("focus", eid)))
    backend = WinBackend()
    assert backend.ui_tree("app", False, 12) == ["el"]
    backend.ui_press("e1")
    backend.ui_focus("e2")
    assert calls == [("app", False, 12), ("press", "e1"), ("focus", "e2")]
