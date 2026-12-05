"""UI Automation tree of the active window or app, with short-lived element ids.

walk is the walk of cua.macos.ax over plain Nodes: depth first, ids e1, e2, ... in that order
until the next walk, the same limits, an element hidden when it is off screen or its centre lies
outside its window or a scrolling container, and the same error once the app has kept a walk
waiting. Besides, a walk ends after WALK_LIMIT_S with what it found and a note saying so, and
when the user stops or the call is cancelled. It needs no UI Automation, so it is tested on any
OS. UIATree reads the Nodes through UI Automation with comtypes, which only Windows has; it is
imported on first use. Reading a Node is one request to the app: the element's children come
with their properties in it (a cache request for the element and its children in the control
view), so a walk asks the app once for each element it visits, however many children it has.

COM: the server calls the backend from worker threads, and every thread that uses UI Automation
enters COM's multithreaded apartment (MTA) first, once. Objects made on one MTA thread work on
every other, so a tree read on one thread is pressed from another, and the MTA is kept for the
life of the process, also while no thread is in it. Elements are held only in the map of the
latest tree and released when the next tree replaces it.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from ctypes import byref
from dataclasses import dataclass
from typing import Any, Literal

from ..core.backend import (
    AppWindow,
    BackendError,
    ElementList,
    UIElement,
    Unsupported,
    WindowInfo,
)
from ..core.geometry import Rect
from . import api, windows

if sys.platform == "win32":
    from _ctypes import COMError
else:

    class COMError(Exception):
        """Stands in for _ctypes.COMError, which only Windows has; nothing raises it here."""

        hresult = 0


# comtypes initialises COM on the thread that first imports it, in the apartment this names:
# the MTA (COINIT_MULTITHREADED), which that thread is already in. Set before that import.
sys.coinit_flags = 0  # type: ignore[attr-defined]

ROLE_NAMES: dict[int, str] = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit",
    50005: "Hyperlink", 50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu",
    50010: "MenuBar", 50011: "MenuItem", 50012: "ProgressBar", 50013: "RadioButton",
    50014: "ScrollBar", 50015: "Slider", 50016: "Spinner", 50017: "StatusBar", 50018: "Tab",
    50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip", 50023: "Tree",
    50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
    50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane",
    50034: "Header", 50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator",
    50039: "SemanticZoom", 50040: "AppBar",
}  # ControlType id -> its name without the UIA_ prefix and ControlTypeId suffix
UNKNOWN_ROLE = "Control"
INTERACTIVE = frozenset({
    "Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "ListItem", "MenuItem", "RadioButton",
    "Slider", "Spinner", "SplitButton", "TabItem", "TreeItem", "Document",
})
# content outside them is not shown
CLIPPING = frozenset({"Window", "Pane", "List", "Tree", "DataGrid", "Document"})
MAX_DEPTH = 30
MAX_VISITED = 5000  # web views can hold huge trees; stop walking after this many nodes
VALUE_LIMIT = 80
UNKNOWN_ID = "Unknown element id; call ui_tree again."
GONE = "{id} is no longer there; call ui_tree again."
NO_FRONT = "No window is active now; wait a moment and try again, or call focus_window."
# How long one request waits for an app to answer: UI Automation's connection and transaction
# timeouts, as long as macOS's Accessibility timeout.
UIA_TIMEOUT_MS = 1500
# A walk gives up at its second unanswered request (about 3 s), even when each one ends a
# little before the timeout.
STALL_LIMIT_S = UIA_TIMEOUT_MS / 1000 * 1.5
NOT_ANSWERING = ("{app} is not answering Accessibility requests (it may be busy or hung); "
                 "wait a moment and try again, or take a screenshot.")
# An app that answers each request in time but slowly ends a walk here, with what it found.
WALK_LIMIT_S = 10.0
PARTIAL = ("Only part of the elements: {app} answers slowly, and ui_tree stopped after "
           "{seconds:g} s. The ids listed work; scope=\"window\" or a smaller max_elements "
           "reads less.")
# A Chromium-based program (Chrome, Edge, Electron apps) builds a page's tree only once a UI
# Automation client asks for it, a moment later (about 0.1 s): until then the page has no
# elements. A walk waits that long for a web view it has not seen yet, once per web view.
PAGE_WAIT_S = 1.5
PAGE_POLL_S = 0.05
PAGE_NOT_READY = ("A web page in it had no elements to read yet; call ui_tree again in a moment "
                  "to list them.")

COINIT_MULTITHREADED = 0
UIA_E_ELEMENTNOTAVAILABLE = 0x80040201
UIA_E_TIMEOUT = 0x80131505
TREE_SCOPE_ELEMENT, TREE_SCOPE_CHILDREN = 1, 2
VALUE = 30045  # UIA_ValueValuePropertyId
TOGGLE_STATE = 30086  # UIA_ToggleToggleStatePropertyId: 0 off, 1 on, 2 indeterminate
IS_SELECTED = 30079  # UIA_SelectionItemIsSelectedPropertyId
IS_ITEM_CONTAINER = 30108  # UIA_IsItemContainerPatternAvailablePropertyId
HAS_TOGGLE, HAS_SELECTION_ITEM = 30041, 30036  # UIA_Is{Toggle,SelectionItem}PatternAvailable...
HORIZONTALLY_SCROLLABLE, VERTICALLY_SCROLLABLE = 30057, 30058  # UIA_Scroll...ScrollablePropertyId
# Name, ControlType, ValueValue, IsEnabled, HasKeyboardFocus, BoundingRectangle, IsOffscreen,
# the state of a check box, toggle or radio button, and what tells a virtualized list. A
# property of a pattern the element lacks reads as its default (ToggleState: indeterminate,
# a view size: 0 or -1), so the pattern's own Is...Available property is read with it.
NODE_PROPERTIES = (30005, 30003, VALUE, 30010, 30008, 30001, 30022, HAS_TOGGLE, TOGGLE_STATE,
                   HAS_SELECTION_ITEM, IS_SELECTED, IS_ITEM_CONTAINER, HORIZONTALLY_SCROLLABLE,
                   VERTICALLY_SCROLLABLE)
DEFAULT_ACTION = 30100  # UIA_LegacyIAccessibleDefaultActionPropertyId
INVOKE, TOGGLE, SELECTION_ITEM, EXPAND_COLLAPSE, LEGACY = 10000, 10015, 10010, 10005, 10018
# (pattern, the property that says the element has it, its interface, the method that presses)
# in the order a press tries them
PRESSES = (
    (INVOKE, 30031, "IUIAutomationInvokePattern", "Invoke"),
    (TOGGLE, 30041, "IUIAutomationTogglePattern", "Toggle"),
    (SELECTION_ITEM, 30036, "IUIAutomationSelectionItemPattern", "Select"),
    (EXPAND_COLLAPSE, 30028, "IUIAutomationExpandCollapsePattern", "Expand"),
    (LEGACY, 30090, "IUIAutomationLegacyIAccessiblePattern", "DoDefaultAction"),
)


@dataclass
class Node:
    """An element as walk sees it; bounds None: it has no place on screen."""

    role: str
    name: str
    value: str
    enabled: bool
    focused: bool
    bounds: Rect | None
    offscreen: bool
    children: list[object]
    # a list that makes its items only near its view (File Explorer's files): the others are
    # not in the tree until it scrolls to them
    virtualized: bool = False


def role_name(control_type: int) -> str:
    return ROLE_NAMES.get(control_type, UNKNOWN_ROLE)


def rect_bounds(left: int, top: int, right: int, bottom: int) -> Rect | None:
    """The rectangle in screen pixels; None for an empty one, which UI Automation gives an
    element that has no place on screen."""
    if right <= left or bottom <= top:
        return None
    return Rect(float(left), float(top), float(right - left), float(bottom - top))


def _text(value: str) -> str:
    """On one line and at most VALUE_LIMIT characters long."""
    text = " ".join(value.splitlines())
    return text if len(text) <= VALUE_LIMIT else text[: VALUE_LIMIT - 1] + "…"


def shown_value(value: object, role: str, toggle: object, selected: object) -> str:
    """What an element shows as its value: its own text value; else, as on a Mac, the state of
    a check box or toggle ("0" off, "1" on, "2" mixed) or of a radio button ("1" selected, "0"
    not). toggle and selected are None for an element without the pattern."""
    if isinstance(value, str) and value:
        return value
    if isinstance(toggle, int) and not isinstance(toggle, bool):
        return str(toggle)
    if role == "RadioButton" and isinstance(selected, bool):
        return "1" if selected else "0"
    return ""


def virtualized(item_container: object, horizontally: object, vertically: object) -> bool:
    """Whether a list makes its items on demand and has more than it shows: it has the
    ItemContainer pattern (it can find items that are not in the tree) and scrolls."""
    return item_container is True and (horizontally is True or vertically is True)


def _list_note(lists: list[str]) -> str:
    if not lists:
        return ""
    if len(lists) == 1:
        return f"{lists[0]} lists only the items near its view; scroll it to list others."
    named = f"{', '.join(lists[:-1])} and {lists[-1]}"
    return f"{named} list only the items near their view; scroll them to list others."


def _go_on() -> None:
    """A check that never stops a walk."""


def walk(
    roots: list[object],
    read: Callable[[object], Node | None],
    interactive_only: bool,
    max_elements: int,
    app: str = "The app",
    check: Callable[[], None] = _go_on,
) -> tuple[ElementList, dict[str, object]]:
    """Depth first from each root in turn: the elements listed, with ids e1, e2, ... in that
    order, and the element each id stands for. read gives an element's Node, None when its app
    did not answer in time; once such requests have taken STALL_LIMIT_S, BackendError
    NOT_ANSWERING names app. After WALK_LIMIT_S the walk ends: with the elements found so far
    and the PARTIAL note, or NOT_ANSWERING if there are none. A note also names the virtualized
    lists in view, which hold more items than the walk can find. check runs before each read
    and raises to end the walk (the user stopped, the call was cancelled)."""
    out = ElementList()
    elements: dict[str, object] = {}
    # Each entry carries the area its element can be seen in (None: unknown, so visible) and
    # the root it was found from.
    stack: list[tuple[object, int, Rect | None, int]] = [
        (root, 0, None, k) for k, root in reversed(list(enumerate(roots)))]
    seen: dict[tuple[str, str, Rect], int] = {}  # (role, name, place) listed -> its root
    lists: list[str] = []  # the virtualized lists in view
    visited = 0
    stalled = 0.0  # seconds spent on requests the app did not answer
    deadline = time.monotonic() + WALK_LIMIT_S
    while stack and len(out) < max_elements and visited < MAX_VISITED:
        check()
        if time.monotonic() >= deadline:
            if not out:
                raise BackendError(NOT_ANSWERING.format(app=app))
            out.note = PARTIAL.format(app=app, seconds=WALK_LIMIT_S)
            break
        element, depth, clip, root = stack.pop()
        visited += 1
        asked = time.monotonic()
        node = read(element)
        if node is None:
            stalled += time.monotonic() - asked
            if stalled >= STALL_LIMIT_S:
                raise BackendError(NOT_ANSWERING.format(app=app))
            continue
        bounds = node.bounds
        hidden = node.offscreen or (
            bounds is not None and clip is not None
            and not clip.contains(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2))
        if node.virtualized and bounds is not None and not hidden:
            lists.append(f'{node.role} "{node.name}"' if node.name else node.role)
        if bounds is not None and node.role in CLIPPING:
            clip = bounds if clip is None else clip.intersection(bounds)
        listed = bounds is not None and (not interactive_only or node.role in INTERACTIVE)
        if listed:
            # an element met again from another root (a ribbon's open drop-down is both a
            # window of its own and part of the ribbon's window) is listed once; its children
            # are still walked. Within one root, nested look-alikes may differ in how they
            # are pressed, so each is listed.
            key = (node.role, node.name, bounds)
            listed = seen.setdefault(key, root) == root
        if listed:
            eid = f"e{len(out) + 1}"
            elements[eid] = element
            out.append(UIElement(
                id=eid,
                role=node.role,
                name=_text(node.name),
                value=_text(node.value),
                enabled=node.enabled,
                focused=node.focused,
                bounds=bounds,
                hidden=hidden,
            ))
        if depth < MAX_DEPTH and node.children:
            stack.extend((child, depth + 1, clip, root) for child in reversed(node.children))
    out.note = " ".join(filter(None, [out.note, _list_note(lists)]))
    return out, elements


def press_with(cached: Callable[[int], object]) -> tuple[int, str, str] | None:
    """(pattern, interface, method) of the first pattern in PRESSES the element has, by its
    cached properties; LegacyIAccessible only when it names a default action. None: no press."""
    for pattern, available, interface, method in PRESSES:
        if cached(available) is not True:
            continue
        if pattern == LEGACY:
            action = cached(DEFAULT_ACTION)  # not a str when the element has none
            if not isinstance(action, str) or not action:
                continue
        return pattern, interface, method
    return None


def root_windows(
    scope: Literal["window", "app"], front: AppWindow, listed: list[WindowInfo],
    popups: list[int] | tuple[int, ...] = (),
) -> list[int]:
    """Handles of the windows a walk starts at, each once: first the app's open menus and
    drop-downs (popups: windows.popups, front to back; a context menu is never the active
    window), then the active window; or, for the app, every ordinary window of it (listed:
    list_windows, front to back), after the active window if it is none of them (a topmost
    one)."""
    if scope == "window":
        if front.window is None:
            raise BackendError(f"{front.app} has no active window readable through UI "
                               "Automation; try scope='app'.")
        ids = [front.window.id]
    else:
        ids = [w.id for w in listed if w.pid == front.pid]
        if front.window is not None and front.window.id not in ids:
            ids.insert(0, front.window.id)
    return list(dict.fromkeys([*popups, *(int(i) for i in ids)]))


def failure(hresult: int, element_id: str, app: str,
            action: Literal["press", "focus"]) -> BackendError:
    """The error for the agent when a COM call on an element failed with hresult."""
    code = hresult & 0xFFFFFFFF
    if code == UIA_E_ELEMENTNOTAVAILABLE:
        return BackendError(GONE.format(id=element_id))
    if action == "focus":
        if code == UIA_E_TIMEOUT:
            return BackendError(NOT_ANSWERING.format(app=app))
        return BackendError(f"Could not focus {element_id} (UI Automation error 0x{code:08X}).")
    if code == UIA_E_TIMEOUT:  # also while a dialog the press opened holds the answer back
        return BackendError(
            f"{app} did not answer the press of {element_id} in time (it may be busy, hung or "
            "showing a dialog the press opened); it may still have worked. Take a screenshot to "
            "check.")
    return BackendError(f"Pressing {element_id} reported UI Automation error 0x{code:08X}; it may "
                        "still have worked. Take a screenshot to check.")


_thread = threading.local()


def enter_mta() -> None:
    """Put this thread in COM's multithreaded apartment, once per thread; it stays there."""
    if getattr(_thread, "in_mta", False):
        return
    hr = api.ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
    if hr < 0:  # RPC_E_CHANGED_MODE: the thread is in a single-threaded apartment
        raise BackendError(
            f"UI Automation cannot be used on this thread (COM error 0x{hr & 0xFFFFFFFF:08X}).")
    _thread.in_mta = True


class _Client:
    """UI Automation's objects, made on a thread in the MTA and used from any thread in it."""

    def __init__(self) -> None:
        try:
            import comtypes.client

            cookie = api.HANDLE()  # never given back: the MTA stays while no thread is in it
            hr = api.ole32.CoIncrementMTAUsage(byref(cookie))
            if hr < 0:
                raise BackendError(f"CoIncrementMTAUsage failed: COM error 0x{hr & 0xFFFFFFFF:08X}")
            module = comtypes.client.GetModule("UIAutomationCore.dll")
            automation = comtypes.client.CreateObject(module.CUIAutomation8,
                                                      interface=module.IUIAutomation2)
            automation.ConnectionTimeout = UIA_TIMEOUT_MS
            automation.TransactionTimeout = UIA_TIMEOUT_MS
        except (ImportError, OSError, COMError, BackendError) as exc:
            raise BackendError(f"UI Automation is not available: {exc}") from None
        self._module = module
        self._automation = automation
        self._nodes = self._request(NODE_PROPERTIES)
        # the element's children in the control view (as ControlViewWalker finds them), each
        # with its properties, in the request that refreshes the element
        self._family = self._request(NODE_PROPERTIES, TREE_SCOPE_ELEMENT | TREE_SCOPE_CHILDREN)
        self._family.TreeFilter = automation.ControlViewCondition
        self._presses = self._request(
            [available for _, available, _, _ in PRESSES] + [DEFAULT_ACTION])

    def desktop_root(self) -> Any:
        return self._automation.GetRootElement()

    def _request(self, properties: list[int] | tuple[int, ...],
                 scope: int = TREE_SCOPE_ELEMENT) -> Any:
        """A cache request: these properties of the element (scope: and of its children),
        fetched with it in one call."""
        request = self._automation.CreateCacheRequest()
        request.TreeScope = scope
        for p in properties:
            request.AddProperty(p)
        return request

    def has_content(self, hwnd: int) -> bool:
        """Whether the window's element has children in the control view (a web view: whether
        its page's tree is built). A window that has gone or does not answer has nothing to
        wait for: True."""
        try:
            element = self._automation.ElementFromHandleBuildCache(hwnd, self._family)
            found = element.GetCachedChildren()
        except COMError:
            return True
        return bool(found) and found.Length > 0

    def roots(self, hwnds: list[int], app: str) -> list[Any]:
        """The windows' elements; a window that has closed meanwhile is left out."""
        found = []
        for hwnd in hwnds:
            try:
                found.append(self._automation.ElementFromHandleBuildCache(hwnd, self._nodes))
            except COMError as exc:
                if exc.hresult & 0xFFFFFFFF == UIA_E_TIMEOUT:
                    raise BackendError(NOT_ANSWERING.format(app=app)) from None
        return found

    def node(self, element: Any) -> Node | None:
        """The element's cached properties and its children, which come with theirs in one
        request to the app; None if the app did not answer."""
        children: list[object] = []
        try:
            found = element.BuildUpdatedCache(self._family).GetCachedChildren()
            if found:  # NULL when the element has no children
                children = [found.GetElement(k) for k in range(min(found.Length, MAX_VISITED))]
        except COMError as exc:
            if exc.hresult & 0xFFFFFFFF == UIA_E_TIMEOUT:
                return None
            # otherwise it has gone or its provider failed: no children
        r = element.CachedBoundingRectangle
        role = role_name(element.CachedControlType)
        cached = element.GetCachedPropertyValue

        def of_pattern(available: int, prop: int) -> object:
            return cached(prop) if cached(available) is True else None

        return Node(
            role=role,
            name=element.CachedName or "",
            value=shown_value(cached(VALUE), role, of_pattern(HAS_TOGGLE, TOGGLE_STATE),
                              of_pattern(HAS_SELECTION_ITEM, IS_SELECTED)),
            enabled=bool(element.CachedIsEnabled),
            focused=bool(element.CachedHasKeyboardFocus),
            bounds=rect_bounds(r.left, r.top, r.right, r.bottom),
            offscreen=bool(element.CachedIsOffscreen),
            children=children,
            virtualized=virtualized(cached(IS_ITEM_CONTAINER), cached(HORIZONTALLY_SCROLLABLE),
                                    cached(VERTICALLY_SCROLLABLE)),
        )

    def press(self, element: Any) -> bool:
        """Press with the first pattern in PRESSES the element has; False if it has none."""
        cached = element.BuildUpdatedCache(self._presses)
        choice = press_with(cached.GetCachedPropertyValue)
        if choice is None:
            return False
        pattern, interface, method = choice
        unknown = cached.GetCurrentPattern(pattern)
        if not unknown:  # the element dropped the pattern a moment ago
            return False
        getattr(unknown.QueryInterface(getattr(self._module, interface)), method)()
        return True


class UIATree:
    """Walks the active window or app; ids e1, e2, ... are valid until the next walk."""

    def __init__(self) -> None:
        self._elements: dict[str, object] = {}
        self._app = ""
        self._lock = threading.Lock()
        self._uia: _Client | None = None  # made on first use
        self._pages: set[int] = set()  # web views a walk has waited for

    def _client(self) -> _Client:
        enter_mta()
        with self._lock:
            if self._uia is None:
                self._uia = _Client()
            return self._uia

    def available(self) -> bool:
        """Whether UI Automation works here: its client is made and answers for the desktop."""
        return self._client().desktop_root() is not None

    def tree(
        self, scope: Literal["window", "app"], interactive_only: bool, max_elements: int,
        check: Callable[[], None] | None = None,
    ) -> ElementList:
        """check: see walk; None never ends it."""
        check = check or _go_on
        uia = self._client()
        front = windows.front_window()
        if front is None:
            raise BackendError(NO_FRONT)
        listed = windows.list_windows() if scope == "app" else []
        hwnds = root_windows(scope, front, listed, windows.popups(front.pid))
        empty = self._wait_for_pages(uia, hwnds, check)
        roots = uia.roots(hwnds, front.app)
        out, elements = walk(roots, uia.node, interactive_only, max_elements, app=front.app,
                             check=check)
        if empty:
            out.note = " ".join(filter(None, [out.note, PAGE_NOT_READY]))
        with self._lock:
            self._elements, self._app = elements, front.app
        return out

    def _wait_for_pages(self, uia: Any, hwnds: list[int], check: Callable[[], None]) -> bool:
        """Wait up to PAGE_WAIT_S for the web views in the windows that no walk has waited for
        yet to have elements; whether one is still empty. Each web view is waited for once: a
        blank page stays empty."""
        views = [view for hwnd in hwnds for view in windows.web_views(hwnd)]
        with self._lock:
            pending = [view for view in views if view not in self._pages]
            self._pages.update(views)
        deadline = time.monotonic() + PAGE_WAIT_S
        while pending:
            check()
            pending = [view for view in pending if not uia.has_content(view)]
            if not pending or time.monotonic() >= deadline:
                break
            time.sleep(PAGE_POLL_S)
        return bool(pending)

    def _element(self, element_id: str) -> tuple[Any, str]:
        """The element of the latest tree and the app it belongs to."""
        with self._lock:
            element, app = self._elements.get(element_id), self._app
        if element is None:
            raise BackendError(UNKNOWN_ID)
        return element, app

    def press(self, element_id: str) -> None:
        element, app = self._element(element_id)
        uia = self._client()
        try:
            pressed = uia.press(element)
        except COMError as exc:
            raise failure(exc.hresult, element_id, app, "press") from None
        if not pressed:
            raise Unsupported(f"{element_id} cannot be pressed through UI Automation.")

    def focus(self, element_id: str) -> None:
        element, app = self._element(element_id)
        enter_mta()
        try:
            element.SetFocus()
        except COMError as exc:
            raise failure(exc.hresult, element_id, app, "focus") from None
