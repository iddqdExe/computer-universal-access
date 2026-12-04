"""Live SendInput: the mouse, keys, Unicode text and the wheel reach the test window.

Input reaches the window a moment after SendInput returns, and the window answers a command
before input that waits in its queue, so the answers are asked for until they change."""

import time

import pytest

from cua.win.input import tap_virtual_key

from .helpers import require_front

pytestmark = pytest.mark.live

TEXT = "Привет, мир 😀"
CLICK_HOLD_S = 0.06
VK_NUMLOCK = 0x90


def centre(rect):
    return int(rect.x + rect.width // 2), int(rect.y + rect.height // 2)


def answer(target, command, ok, timeout=3.0):
    """The window's answer to command, asked again until ok(answer) or the timeout."""
    deadline = time.monotonic() + timeout
    while True:
        reply = target.send(command)
        if ok(reply) or time.monotonic() >= deadline:
            return reply
        time.sleep(0.05)


def click(backend, x, y):
    backend.mouse_move(x, y)
    backend.mouse_button("left", True, x, y)
    try:
        time.sleep(CLICK_HOLD_S)
    finally:
        backend.mouse_button("left", False, x, y)


def type_into_edit(backend, target):
    click(backend, *centre(target.rects["edit"]))
    backend.type_unicode(TEXT)
    assert answer(target, "text", lambda text: text == TEXT) == TEXT


def test_mouse_move_lands_exactly(backend, target):
    require_front(backend, target)
    x, y = centre(target.rects["patch"])
    backend.mouse_move(x, y)
    assert backend.cursor() == (x, y)


def test_click_presses_button(backend, target):
    require_front(backend, target)
    target.drain()
    click(backend, *centre(target.rects["button"]))
    assert target.wait_line("pressed") == ""


def test_type_unicode_reaches_edit(backend, target):
    require_front(backend, target)
    type_into_edit(backend, target)


def test_ctrl_a_backspace_clears(backend, target):
    require_front(backend, target)
    type_into_edit(backend, target)
    backend.key("ctrl", True)
    try:
        backend.key("a", True)
        backend.key("a", False)
    finally:
        backend.key("ctrl", False)
    backend.key("backspace", True)
    backend.key("backspace", False)
    assert answer(target, "text", lambda text: text == "") == ""


def test_scroll_down_moves_memo(backend, target):
    require_front(backend, target)
    x, y = centre(target.rects["memo"])
    click(backend, x, y)  # the wheel goes to the memo however wheel routing is set
    backend.scroll(x, y, 0, -5, "lines", "none")
    assert int(answer(target, "top", lambda top: int(top) > 0)) > 0
    backend.scroll(x, y, 0, 5, "lines", "none")
    assert answer(target, "top", lambda top: top == "0") == "0"


def test_numpad_digits_are_digits_with_numlock_on_and_off(backend, target):
    """numpad8 is typed once with NumLock as it is and once with it toggled: by scan code it
    would be the Up arrow while NumLock is off. NumLock is left as it was."""
    require_front(backend, target)
    click(backend, *centre(target.rects["edit"]))

    def numpad8():
        backend.key("numpad8", True)
        backend.key("numpad8", False)

    numpad8()
    tap_virtual_key(VK_NUMLOCK)
    try:
        numpad8()
    finally:
        tap_virtual_key(VK_NUMLOCK)
    assert answer(target, "text", lambda text: text == "88") == "88"
