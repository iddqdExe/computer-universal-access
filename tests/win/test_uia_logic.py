"""cua.win.uia without UI Automation: the walk over plain nodes, roles, the pattern a press uses,
the windows a walk starts at, COM errors and each thread's COM apartment (runs on the Mac and
on Windows)."""

import threading
from types import SimpleNamespace

import pytest

from cua.core.backend import AppWindow, BackendError, UIElement, WindowInfo
from cua.core.control import CallScope, Control, Interrupted, Stopped
from cua.core.geometry import Rect
from cua.core.held import HeldRegistry
from cua.win import WinBackend, uia
from cua.win.uia import Node

WINDOW = Rect(0, 0, 800, 600)
NOT_SUPPORTED = object()  # stands in for UI Automation's "not supported" value
RPC_E_CHANGED_MODE = 0x80010106 - (1 << 32)  # an HRESULT as ctypes returns it: signed


def node(role, bounds=None, children=(), *, name="", value="", enabled=True, focused=False,
         offscreen=False, virtualized=False):
    return Node(role=role, name=name, value=value, enabled=enabled, focused=focused,
                bounds=bounds, offscreen=offscreen, children=list(children),
                virtualized=virtualized)


def walk(tree, roots, interactive_only=True, max_elements=300):
    return uia.walk(roots, tree.__getitem__, interactive_only, max_elements)


class Clock:
    """time as walk sees it: monotonic() only moves when a test moves it, or sleep()."""

    def __init__(self):
        self.now = 100.0
        self.slept = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.slept += seconds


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


def test_a_slow_app_ends_the_walk_at_its_time_limit_with_what_was_found(monkeypatch):
    """Each answer comes in time, so the stall limit never counts it; the time limit does."""
    clock = Clock()
    monkeypatch.setattr(uia, "time", clock)
    buttons = {f"b{k}": node("Button", Rect(k, 0, 1, 1), name=f"b{k}") for k in range(100)}
    tree = {"win": node("Window", WINDOW, list(buttons)), **buttons}
    read = []

    def slow(element):
        read.append(element)
        clock.now += 1.0
        return tree[element]

    out, elements = uia.walk(["win"], slow, True, 300, app="Slow")
    assert len(read) == uia.WALK_LIMIT_S == 10
    assert [e.name for e in out] == [f"b{k}" for k in range(9)]
    assert elements == {f"e{k + 1}": f"b{k}" for k in range(9)}
    assert out.note == (
        'Only part of the elements: Slow answers slowly, and ui_tree stopped after 10 s. The ids '
        'listed work; scope="window" or a smaller max_elements reads less.')
    out, _ = uia.walk(["b0"], tree.__getitem__, True, 300)
    assert out.note == ""  # a whole list has no note


def test_a_walk_that_found_nothing_by_its_time_limit_is_not_answering(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(uia, "time", clock)

    def slow(element):  # groups without a place on screen: nothing to list
        clock.now += 1.0
        return node("Group", None, [element + 1])

    with pytest.raises(BackendError, match=r"^Slow is not answering Accessibility requests"):
        uia.walk([0], slow, False, 300, app="Slow")


def test_a_stop_or_a_cancel_ends_a_walk_but_a_stop_before_it_does_not():
    control = Control(HeldRegistry())
    tree = {"win": node("Window", WINDOW, ["a", "b", "c"]),
            **{k: node("Button", Rect(0, 0, 1, 1), name=k) for k in "abc"}}
    control.stop("hotkey")  # stopped already: reading still works
    out, _ = uia.walk(["win"], tree.__getitem__, True, 300, check=control.watch())
    assert [e.name for e in out] == ["a", "b", "c"]
    control.resume()

    def stopping(element):
        if element == "a":
            control.stop("hotkey")
        return tree[element]

    read = []
    with pytest.raises(Stopped):
        uia.walk(["win"], lambda e: read.append(e) or stopping(e), True, 300,
                 check=control.watch())
    assert read == ["win", "a"]
    control.resume()

    scope = CallScope()
    with control.call_scope(scope):
        check = control.watch()

        def cancelling(element):
            control.cancel(scope)
            return tree[element]

        with pytest.raises(Interrupted):
            uia.walk(["win"], cancelling, True, 300, check=check)


class FakeArray:
    """An IUIAutomationElementArray."""

    def __init__(self, items):
        self.items = items
        self.Length = len(items)

    def GetElement(self, k):
        return self.items[k]


def com_error(hresult):
    exc = uia.COMError(hresult, "failed", None)
    exc.hresult = hresult
    return exc


class FakeElement:
    """An IUIAutomationElement as _Client.node reads it: its cached properties, and the request
    that brings its children (each request is a call to the app). A property of a pattern the
    element does not have reads as UI Automation's default for it, as GetCachedPropertyValue
    gives it: ToggleState Indeterminate (2), not "not supported"."""

    CachedBoundingRectangle = SimpleNamespace(left=10, top=20, right=60, bottom=40)
    CachedControlType = 50000
    CachedName = "OK"
    CachedIsEnabled = 1
    CachedHasKeyboardFocus = 0
    CachedIsOffscreen = 0

    def __init__(self, children=None, error=None, control_type=50000, properties=None):
        self.children = children  # None: GetCachedChildren gives NULL
        self.error = error
        self.requests = []
        self.CachedControlType = control_type
        self.properties = properties or {}  # id -> value; any other is its default

    def GetCachedPropertyValue(self, prop):
        return self.properties.get(prop, UIA_DEFAULTS.get(prop, NOT_SUPPORTED))

    def BuildUpdatedCache(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        found = None if self.children is None else FakeArray(self.children)
        return SimpleNamespace(GetCachedChildren=lambda: found)


# what UI Automation reads for an element without the pattern (or the value)
UIA_DEFAULTS = {
    uia.VALUE: "", uia.HAS_TOGGLE: False, uia.TOGGLE_STATE: 2, uia.HAS_SELECTION_ITEM: False,
    uia.IS_SELECTED: False, uia.IS_ITEM_CONTAINER: False, uia.HORIZONTALLY_SCROLLABLE: False,
    uia.VERTICALLY_SCROLLABLE: False,
}


@pytest.fixture
def client():
    made = object.__new__(uia._Client)  # without UI Automation
    made._family = "family request"
    return made


def test_a_node_and_all_its_children_take_one_request(client):
    children = [object() for _ in range(uia.MAX_VISITED + 10)]
    element = FakeElement(children)
    n = client.node(element)
    assert element.requests == ["family request"]
    assert n.children == children[:uia.MAX_VISITED]
    assert (n.role, n.name, n.value, n.enabled, n.focused, n.bounds, n.offscreen) == (
        "Button", "OK", "", True, False, Rect(10, 20, 50, 20), False)
    assert client.node(FakeElement(None)).children == []  # no children: NULL


CHECK_BOX, RADIO_BUTTON, LIST_ITEM = 50002, 50013, 50007
ON, OFF, MIXED = 1, 0, 2  # ToggleState_On, _Off and _Indeterminate


def test_a_check_box_or_toggle_without_a_value_shows_its_state_as_on_a_mac(client):
    def value(control_type=50000, **props):
        properties = {uia.HAS_TOGGLE: True, uia.TOGGLE_STATE: props["toggle"]}
        if "value" in props:
            properties[uia.VALUE] = props["value"]
        return client.node(FakeElement(None, control_type=control_type,
                                       properties=properties)).value

    assert value(CHECK_BOX, toggle=ON) == "1"
    assert value(CHECK_BOX, toggle=OFF) == "0"
    assert value(CHECK_BOX, toggle=MIXED) == "2"
    assert value(toggle=ON) == "1"  # a toggle button; a switch in Settings
    assert value(toggle=ON, value="Bold") == "Bold"  # its own value comes first
    # without the Toggle pattern, ToggleState reads as its default (2): no state to show
    assert client.node(FakeElement(None)).value == ""
    assert client.node(FakeElement(None, control_type=CHECK_BOX)).value == ""


def test_a_radio_button_shows_whether_it_is_selected(client):
    def value(control_type, selected, has_pattern=True):
        properties = {uia.HAS_SELECTION_ITEM: has_pattern, uia.IS_SELECTED: selected}
        return client.node(FakeElement(None, control_type=control_type,
                                       properties=properties)).value

    assert value(RADIO_BUTTON, True) == "1"
    assert value(RADIO_BUTTON, False) == "0"
    assert value(RADIO_BUTTON, False, has_pattern=False) == ""  # IsSelected's default
    assert value(LIST_ITEM, True) == ""  # a selected list item or tab is left as it is


def test_a_list_that_scrolls_and_makes_its_items_on_demand_is_virtualized(client):
    def virtualized(container, vertical=False, horizontal=False):
        properties = {uia.IS_ITEM_CONTAINER: container, uia.VERTICALLY_SCROLLABLE: vertical,
                      uia.HORIZONTALLY_SCROLLABLE: horizontal}
        return client.node(FakeElement(None, control_type=50008,
                                       properties=properties)).virtualized

    assert virtualized(True, vertical=True) is True  # File Explorer: 500 files, 23 shown
    assert virtualized(True, horizontal=True) is True
    assert virtualized(True) is False  # it does not scroll: every item is in view
    assert virtualized(False, vertical=True) is False  # every item is in the tree
    assert client.node(FakeElement(None)).virtualized is False


def test_a_walk_notes_the_lists_that_list_only_items_near_view():
    tree = {
        "win": node("Window", WINDOW, ["files", "nav", "far"]),
        "files": node("List", Rect(200, 0, 600, 600), ["f1"], name="Items View",
                      virtualized=True),
        "f1": node("ListItem", Rect(200, 0, 600, 20), name="file_001.txt"),
        "nav": node("Tree", Rect(0, 0, 200, 600), name="Navigation Pane"),
        "far": node("List", Rect(0, 0, 10, 10), name="Hidden list", virtualized=True,
                    offscreen=True),
    }
    out, _ = walk(tree, ["win"])
    assert [e.name for e in out] == ["file_001.txt"]
    assert out.note == (
        'List "Items View" lists only the items near its view; scroll it to list others.')
    tree["nav"] = node("Tree", Rect(0, 0, 200, 600), name="", virtualized=True)
    out, _ = walk(tree, ["win"])
    assert out.note == ('List "Items View" and Tree list only the items near their view; '
                        'scroll them to list others.')


def test_a_node_whose_app_does_not_answer_is_none_and_one_gone_has_no_children(client):
    timeout, gone = uia.UIA_E_TIMEOUT - (1 << 32), uia.UIA_E_ELEMENTNOTAVAILABLE - (1 << 32)
    assert client.node(FakeElement([object()], error=com_error(timeout))) is None
    n = client.node(FakeElement([object()], error=com_error(gone)))
    assert n is not None and n.children == [] and n.name == "OK"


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


def test_a_walk_starts_at_the_app_s_open_menus_then_its_windows():
    def window(wid, pid):
        return WindowInfo(id=wid, app="App", pid=pid, title="", bounds=WINDOW)

    listed = [window("10", 7), window("20", 8), window("30", 7)]
    front = AppWindow(7, "App", window("30", 7))
    assert uia.root_windows("window", front, listed, popups=[50, 60]) == [50, 60, 30]
    assert uia.root_windows("app", front, listed, popups=[50]) == [50, 10, 30]
    dropdown = AppWindow(7, "App", window("50", 7))  # a drop-down that took the focus
    assert uia.root_windows("window", dropdown, listed, popups=[50]) == [50]
    assert uia.root_windows("app", dropdown, listed, popups=[50]) == [50, 10, 30]


def test_an_element_found_again_from_another_root_is_listed_once():
    menu_item = node("MenuItem", Rect(10, 30, 80, 12), name="Rotate right")
    tree = {
        "menu": node("Menu", Rect(10, 30, 80, 60), ["item"]),
        "item": menu_item,
        "win": node("Window", WINDOW, ["ribbon", "same item"]),
        "ribbon": node("Button", Rect(10, 10, 40, 20), name="Rotate"),
        "same item": menu_item,  # the ribbon's view of its own open drop-down
    }
    out, ids = walk(tree, ["menu", "win"])
    assert [(e.id, e.role, e.name) for e in out] == [
        ("e1", "MenuItem", "Rotate right"), ("e2", "Button", "Rotate")]
    assert ids == {"e1": "item", "e2": "ribbon"}


class FakeClient:
    """_Client for UIATree.tree: the windows' elements are their handles, read from tree;
    content[v] is how many times a web view answers that it has no page yet (-1: always)."""

    def __init__(self, tree, content=None):
        self.tree = tree
        self.content = dict(content or {})
        self.asked_roots = []
        self.asked_content = []

    def roots(self, hwnds, app):
        self.asked_roots.append(hwnds)
        return hwnds

    def node(self, element):
        return self.tree[element]

    def has_content(self, hwnd):
        self.asked_content.append(hwnd)
        left = self.content.get(hwnd, 0)
        if left == 0:
            return True
        self.content[hwnd] = left - 1 if left > 0 else left
        return False


@pytest.fixture
def desktop(monkeypatch):
    """The active window 30 of App (pid 7); its open menus and web views as a test sets them."""
    front = AppWindow(7, "App", WindowInfo(id="30", app="App", pid=7, title="", bounds=WINDOW))
    state = SimpleNamespace(popups=[], views={})
    monkeypatch.setattr(uia.windows, "front_window", lambda: front)
    monkeypatch.setattr(uia.windows, "list_windows", lambda: [front.window])
    monkeypatch.setattr(uia.windows, "popups", lambda pid: state.popups if pid == 7 else [])
    monkeypatch.setattr(uia.windows, "web_views", lambda hwnd: state.views.get(hwnd, []))
    clock = Clock()
    monkeypatch.setattr(uia, "time", clock)
    state.clock = clock
    return state


def tree_with(client):
    t = uia.UIATree()
    t._client = lambda: client
    return t


PAGE_TREE = {
    30: node("Window", WINDOW, ["reload", 31]),
    "reload": node("Button", Rect(10, 10, 20, 20), name="Reload"),
    31: node("Document", Rect(0, 40, 800, 560), name="Page"),
    50: node("Menu", Rect(100, 100, 120, 80), ["copy"]),
    "copy": node("MenuItem", Rect(100, 100, 120, 20), name="Copy"),
}


def test_ui_tree_reads_the_app_s_open_menu_before_its_window(desktop):
    desktop.popups = [50]
    client = FakeClient(PAGE_TREE)
    out = tree_with(client).tree("window", True, 300)
    assert client.asked_roots == [[50, 30]]
    assert [e.name for e in out] == ["Copy", "Reload", "Page"]


def test_ui_tree_waits_for_a_new_web_page_once(desktop):
    desktop.views = {30: [31]}
    client = FakeClient(PAGE_TREE, content={31: 2})  # the page shows on the third ask
    t = tree_with(client)
    out = t.tree("window", True, 300)
    assert client.asked_content == [31, 31, 31]
    assert desktop.clock.slept == pytest.approx(2 * uia.PAGE_POLL_S)
    assert [e.name for e in out] == ["Reload", "Page"] and out.note == ""
    t.tree("window", True, 300)
    assert client.asked_content == [31, 31, 31]  # a web view is waited for once


def test_a_web_page_that_stays_empty_is_waited_for_once_and_noted(desktop):
    desktop.views = {30: [31]}
    client = FakeClient(PAGE_TREE, content={31: -1})
    t = tree_with(client)
    out = t.tree("window", True, 300)
    assert (uia.PAGE_WAIT_S - 1e-6 <= desktop.clock.slept
            <= uia.PAGE_WAIT_S + uia.PAGE_POLL_S + 1e-6)  # up to one poll more
    assert out.note == uia.PAGE_NOT_READY
    slept = desktop.clock.slept
    again = t.tree("window", True, 300)
    assert again.note == "" and desktop.clock.slept == slept


def test_a_stop_ends_the_wait_for_a_web_page(desktop):
    desktop.views = {30: [31]}
    control = Control(HeldRegistry())
    client = FakeClient(PAGE_TREE, content={31: -1})
    t = tree_with(client)
    check = control.watch()
    control.stop("hotkey")
    with pytest.raises(Stopped):
        t.tree("window", True, 300, check)
    assert client.asked_roots == []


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
    assert calls == [("app", False, 12, None), ("press", "e1"), ("focus", "e2")]


def test_a_win_backend_bound_to_the_control_lets_a_stop_end_a_walk(fake_dll, monkeypatch):
    fake_dll("user32", SetProcessDpiAwarenessContext=lambda context: 1)
    checks = []
    monkeypatch.setattr(uia.UIATree, "tree",
                        lambda self, scope, only, limit, check: checks.append(check) or [])
    control = Control(HeldRegistry())
    backend = WinBackend()
    backend.bind_control(control)
    backend.ui_tree("window", True, 300)
    checks[0]()  # nothing yet
    control.stop("hotkey")
    with pytest.raises(Stopped):
        checks[0]()
