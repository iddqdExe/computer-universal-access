import pytest

from cua.core.keys import parse_combo

from .conftest import call_click, take_screenshot_space
from .helpers import TestWindow, all_display_indexes, display, pump

pytestmark = pytest.mark.live


@pytest.fixture
def window_on():
    made = []

    def make(index, **kw):
        w = TestWindow(display(index), **kw)
        made.append(w)
        return w

    yield make
    for w in made:
        w.close()


@pytest.mark.parametrize("index", all_display_indexes())
def test_click_lands_on_button_on_every_display(index, runtime, window_on):
    win = window_on(index)
    space = take_screenshot_space(runtime, index)
    win.assert_on_top(*win.button_center())
    bx, by = space.from_global(*win.button_center())
    call_click(runtime, bx, by, index)
    pump(0.4)
    assert win.button_presses == 1


def test_unicode_typing_and_select_all(runtime, window_on):
    win = window_on(1)
    win.focus_text(runtime.actions)
    runtime.actions.type_text("Привет, world! 123")
    pump(0.4)
    assert win.text() == "Привет, world! 123"
    win.assert_focused_text()
    runtime.actions.press_combo(parse_combo("cmd+a"))
    runtime.actions.type_text("x")
    pump(0.3)
    assert win.text() == "x"


def test_keys_mode_typing(runtime, window_on):
    win = window_on(1)
    win.focus_text(runtime.actions)
    runtime.actions.type_text("Hi!", mode="keys")
    pump(0.3)
    assert win.text() in ("Hi!", "Рш!")  # keys mode follows the active layout (US or Russian)


def test_pixel_scroll_moves_content_down(runtime, window_on):
    win = window_on(1)
    win.assert_on_top(*win.scroll_center())
    y0 = win.scroll_offset()
    runtime.actions.scroll(*win.scroll_center(), "down", 400, unit="pixels", momentum=True)
    pump(0.6)
    assert win.scroll_offset() > y0


def test_line_scroll_up_after_down(runtime, window_on):
    win = window_on(1)
    win.assert_on_top(*win.scroll_center())
    runtime.actions.scroll(*win.scroll_center(), "down", 10)
    pump(0.3)
    y1 = win.scroll_offset()
    runtime.actions.scroll(*win.scroll_center(), "up", 5)
    pump(0.3)
    assert 0 < win.scroll_offset() < y1


def test_cursor_follows_move(runtime, window_on):
    win = window_on(1)
    gx, gy = win.button_center()
    runtime.actions.move(gx, gy, duration_ms=100)
    cx, cy = runtime.backend.cursor()
    assert abs(cx - gx) < 1 and abs(cy - gy) < 1


def test_mouse_down_right_after_move_presses_new_point(runtime, window_on):
    win = window_on(1)
    gx, gy = win.button_center()
    win.assert_on_top(gx, gy)
    runtime.actions.move(gx - 150, gy + 150)
    pump(0.2)
    runtime.actions.move(gx, gy)
    runtime.actions.mouse_down("left")
    runtime.actions.mouse_up("left")
    pump(0.4)
    assert win.button_presses == 1
