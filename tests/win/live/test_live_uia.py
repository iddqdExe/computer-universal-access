"""Live UI Automation: the test window's controls in the tree of the active window, a press of
its button and focus given to its one-line edit. UI Automation names the one-line EDIT an Edit
and the multi-line memo a Document (an Edit on some Windows versions).

Each test reads the tree of the active window, so it first makes sure that is the test window
(require_front), except the one that reads the test window by its handle. No mouse or keyboard
input is sent."""

import threading
import time

import pytest

from cua.core.backend import Unsupported
from cua.win import uia
from cua.win.testwindow import BUTTON_TITLE, TITLE

from .helpers import require_front

pytestmark = pytest.mark.live

WAIT_S = 3.0  # focus may show in the tree a moment later
TEXT_ROLES = {"Edit", "Document"}


def same_place(bounds, rect, tolerance=2):
    return all(abs(a - b) <= tolerance for a, b in zip(
        (bounds.x, bounds.y, bounds.width, bounds.height),
        (rect.x, rect.y, rect.width, rect.height), strict=True))


def button(elements):
    found = [e for e in elements if (e.role, e.name) == ("Button", BUTTON_TITLE)]
    assert len(found) == 1, elements
    return found[0]


def text_at(elements, rect):
    found = [e for e in elements if e.role in TEXT_ROLES and same_place(e.bounds, rect)]
    assert len(found) == 1, elements
    return found[0]


def test_ui_tree_lists_button_and_edits(backend, target):
    require_front(backend, target)
    elements = backend.ui_tree("window", True, 300)
    assert [e.id for e in elements] == [f"e{k}" for k in range(1, len(elements) + 1)]
    pressable = button(elements)
    assert same_place(pressable.bounds, target.rects["button"]), pressable
    assert pressable.enabled and not pressable.hidden
    assert len([e for e in elements if e.role in TEXT_ROLES]) == 2, elements
    edit, memo = text_at(elements, target.rects["edit"]), text_at(elements, target.rects["memo"])
    assert edit.role == "Edit", edit
    assert not edit.hidden and not memo.hidden
    assert memo.value.startswith("line 1 line 2 line 3"), memo

    everything = backend.ui_tree("window", False, 300)
    assert (everything[0].role, everything[0].name) == ("Window", TITLE), everything[:3]


def test_ui_press_button(backend, target):
    require_front(backend, target)
    read = []  # the tree is read on a thread that has ended before the press
    reader = threading.Thread(target=lambda: read.append(backend.ui_tree("window", True, 300)))
    reader.start()
    reader.join()
    assert read, "the tree was not read"
    pressable = button(read[0])
    target.drain()
    backend.ui_press(pressable.id)
    assert target.wait_line("pressed") == ""


def test_ui_focus_edit(backend, target):
    require_front(backend, target)
    rect = target.rects["edit"]
    backend.ui_focus(text_at(backend.ui_tree("window", True, 300), rect).id)
    deadline = time.monotonic() + WAIT_S
    while True:
        elements = backend.ui_tree("window", True, 300)
        if text_at(elements, rect).focused or time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    assert text_at(elements, rect).focused, elements
    assert not text_at(elements, target.rects["memo"]).focused


def test_ui_press_of_an_edit_is_unsupported(backend, target):
    require_front(backend, target)
    edit = text_at(backend.ui_tree("window", True, 300), target.rects["edit"])
    with pytest.raises(Unsupported, match=rf"^{edit.id} cannot be pressed through UI Automation"):
        backend.ui_press(edit.id)


def test_children_in_one_request_are_those_the_control_view_walker_finds(backend, target):
    """A node's children come in one cache request (the control view): over the whole test
    window, the same elements in the same order as ControlViewWalker gives them one request at
    a time."""
    client = backend._ui._client()
    (root,) = client.roots([target.hwnd], TITLE)
    walker = client._automation.ControlViewWalker

    def one_at_a_time(element):
        node = client.node(element)
        assert node is not None
        node.children = []
        child = walker.GetFirstChildElementBuildCache(element, client._nodes)
        while child:
            node.children.append(child)
            child = walker.GetNextSiblingElementBuildCache(child, client._nodes)
        return node

    def listed(read):
        out, _ = uia.walk([root], read, False, 1000)
        assert out.note == ""
        return [(e.role, e.name, e.value, e.enabled, e.bounds, e.hidden) for e in out]

    batched = listed(client.node)
    assert len(batched) >= 5 and ("Button", BUTTON_TITLE) in [e[:2] for e in batched], batched
    assert batched == listed(one_at_a_time)
