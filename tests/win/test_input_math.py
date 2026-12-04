"""cua.win.input: its pure math, and the events Input sends with it over a fake user32 (runs on
the Mac and on Windows)."""

import ctypes

import pytest

from cua.core.backend import BackendError, Unsupported
from cua.core.geometry import Rect
from cua.win import WinBackend, api
from cua.win.input import PIXELS_PER_NOTCH, Input, normalize_absolute, utf16_units, wheel_delta

MOVE, ABSOLUTE, VIRTUALDESK, WHEEL, HWHEEL = 0x0001, 0x8000, 0x4000, 0x0800, 0x1000
LEFTDOWN, LEFTUP, RIGHTDOWN, RIGHTUP, MIDDLEDOWN, MIDDLEUP = 0x2, 0x4, 0x8, 0x10, 0x20, 0x40
EXTENDEDKEY, KEYUP, UNICODE, SCANCODE = 0x1, 0x2, 0x4, 0x8
MOUSE, KEYBOARD = 0, 1


def test_normalize_endpoints():
    virtual = Rect(0, 0, 1920, 1080)
    assert normalize_absolute(0, 0, virtual) == (0, 0)
    assert normalize_absolute(1919, 1079, virtual) == (65535, 65535)


def test_normalize_negative_origin():
    virtual = Rect(-2560, -300, 4480, 1440)
    assert normalize_absolute(-2560, -300, virtual) == (0, 0)
    xs = [normalize_absolute(x, 0, virtual)[0] for x in range(-2560, 1920)]
    assert all(a < b for a, b in zip(xs, xs[1:], strict=False))
    ys = [normalize_absolute(0, y, virtual)[1] for y in range(-300, 1140)]
    assert all(0 <= v <= 65535 for v in xs + ys)
    assert normalize_absolute(-9000, 9000, virtual) == (0, 65535)  # off the desk: its edge


def test_utf16_units_split_surrogates():
    assert utf16_units("a😀б") == [0x61, 0xD83D, 0xDE00, 0x431]


def test_wheel_delta():
    assert PIXELS_PER_NOTCH == 100
    assert wheel_delta(3, "lines", 3) == 120
    assert wheel_delta(1, "lines", 3) == 40
    assert wheel_delta(100, "pixels", 3) == 120
    assert wheel_delta(1, "pixels", 3) == 1  # never rounded away
    assert (wheel_delta(-3, "lines", 3), wheel_delta(-1, "pixels", 3)) == (-120, -1)
    assert wheel_delta(0, "pixels", 3) == 0
    assert wheel_delta(2, "lines", 6) == 40
    # wheel scrolling off (0) or a page per notch (WHEEL_PAGESCROLL): 3 lines a notch
    assert wheel_delta(3, "lines", 0) == wheel_delta(3, "lines", 0xFFFFFFFF) == 120


class FakeUser32:
    """A desk for Input: the cursor, the virtual screen and every SendInput call."""

    def __init__(self) -> None:
        self.virtual = (0, 0, 1920, 1080)
        self.cursor = (0, 0)
        self.batches: list[list[api.INPUT]] = []
        self.set_cursor: list[tuple[int, int]] = []
        self.accept: int | None = None  # the next SendInput inserts only this many events
        self.miss = (0, 0)  # an absolute move lands this far off its point
        self.swapped = 0
        self.lines = self.chars = 3

    def SendInput(self, count, events, size):
        assert size == ctypes.sizeof(api.INPUT)
        batch = [api.INPUT.from_buffer_copy(events[k]) for k in range(count)]
        self.batches.append(batch)
        sent, self.accept = (count if self.accept is None else self.accept), None
        for e in batch[:sent]:
            if e.type == MOUSE and e.mi.dwFlags & ABSOLUTE:
                x, y, w, h = self.virtual
                self.cursor = (x + round(e.mi.dx * (w - 1) / 65535) + self.miss[0],
                               y + round(e.mi.dy * (h - 1) / 65535) + self.miss[1])
        return sent

    def GetCursorPos(self, point):
        point._obj.x, point._obj.y = self.cursor
        return 1

    def SetCursorPos(self, x, y):
        self.set_cursor.append((x, y))
        self.cursor = (x, y)
        return 1

    def GetSystemMetrics(self, index):
        x, y, w, h = self.virtual
        return {76: x, 77: y, 78: w, 79: h, 23: self.swapped}[index]

    def SystemParametersInfoW(self, action, param, out, winini):
        out._obj.value = {0x68: self.lines, 0x6C: self.chars}[action]
        return 1

    def events(self):
        return [e for batch in self.batches for e in batch]


@pytest.fixture
def desk(fake_dll, monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)  # not on a Mac
    d = FakeUser32()
    names = ("SendInput", "GetCursorPos", "SetCursorPos", "GetSystemMetrics",
             "SystemParametersInfoW")
    fake_dll("user32", **{name: getattr(d, name) for name in names})
    return d


def keys(events):
    assert all(e.type == KEYBOARD for e in events)
    return [(e.ki.wVk, e.ki.wScan, e.ki.dwFlags) for e in events]


def mouse(events):
    assert all(e.type == MOUSE for e in events)
    return [(e.mi.dx, e.mi.dy, ctypes.c_int32(e.mi.mouseData).value, e.mi.dwFlags)
            for e in events]


def test_key_sends_the_scan_code_and_holds_modifiers_until_released(desk):
    i = Input()
    i.key("ctrl", True)
    i.key("left", True)
    i.key("left", False)
    assert i.held_modifiers() == {"ctrl"}
    i.key("ctrl", False)
    assert keys(desk.events()) == [
        (0xA2, 0x1D, SCANCODE), (0x25, 0x4B, SCANCODE | EXTENDEDKEY),
        (0x25, 0x4B, SCANCODE | EXTENDEDKEY | KEYUP), (0xA2, 0x1D, SCANCODE | KEYUP)]
    assert [len(b) for b in desk.batches] == [1, 1, 1, 1]
    assert i.held_modifiers() == set()


def test_numpad_digits_go_by_virtual_key_so_numlock_does_not_turn_them_into_arrows(desk):
    """By scan code, numpad 8 with NumLock off is the Up arrow; by virtual key it is 8. The scan
    code goes along for apps that read it."""
    i = Input()
    for name in ("numpad8", "numpad0", "8"):
        i.key(name, True)
        i.key(name, False)
    assert keys(desk.events()) == [
        (0x68, 0x48, 0), (0x68, 0x48, KEYUP), (0x60, 0x52, 0), (0x60, 0x52, KEYUP),
        (0x38, 0x09, SCANCODE), (0x38, 0x09, SCANCODE | KEYUP)]


def test_fn_and_unknown_keys_are_unsupported_and_send_nothing(desk):
    with pytest.raises(Unsupported, match=r"^Key 'fn' does not exist for Windows: "
                                          r"the keyboard handles it itself\.$"):
        Input().key("fn", True)
    with pytest.raises(Unsupported, match="'hyper'"):
        Input().key("hyper", True)
    assert desk.batches == []


def test_type_unicode_sends_utf16_units_down_and_up_twenty_to_a_call(desk):
    text = "ж" * 19 + "😀" + "ab"  # the pair would be units 20 and 21: it goes on together
    Input().type_unicode(text)
    assert [len(b) for b in desk.batches] == [2 * 19, 2 * 4]
    units = utf16_units(text)
    assert keys(desk.events()) == [
        (0, unit, UNICODE | up) for unit in units for up in (0, KEYUP)]
    desk.batches.clear()
    Input().type_unicode("x" * 45)
    assert [len(b) for b in desk.batches] == [40, 40, 10]


def test_a_short_send_raises_the_windows_error_and_lifts_a_half_typed_unit(desk, monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(ctypes, "FormatError", lambda code: "Access is denied. ", raising=False)
    desk.accept = 3  # "a" down and up, "b" down
    with pytest.raises(BackendError, match=r"^SendInput failed: Access is denied\. \(error 5\)$"):
        Input().type_unicode("abc")
    assert keys(desk.batches[1]) == [(0, ord("b"), UNICODE | KEYUP)]
    assert len(desk.batches) == 2


def test_a_key_or_button_that_did_not_go_down_is_not_held(desk):
    i = Input()
    desk.accept = 0
    with pytest.raises(BackendError, match="SendInput"):
        i.key("shift", True)
    desk.accept = 0
    with pytest.raises(BackendError, match="SendInput"):
        i.mouse_button("left", True, 0, 0)
    assert (i.held_modifiers(), i.held_buttons()) == (set(), set())


def test_mouse_move_is_an_absolute_move_on_the_virtual_desk(desk):
    desk.virtual = (-1920, -200, 3840, 1280)
    i = Input()
    i.mouse_move(-1000.4, 300.6, drag_button="left")
    nx, ny = normalize_absolute(-1000, 301, Rect(-1920, -200, 3840, 1280))
    assert mouse(desk.events()) == [(nx, ny, 0, MOVE | ABSOLUTE | VIRTUALDESK)]
    assert desk.set_cursor == []
    assert i.cursor() == (-1000.0, 301.0)


def test_a_move_that_lands_off_its_point_is_corrected_and_counted(desk):
    i = Input()
    i.mouse_move(400, 200)
    assert (desk.set_cursor, i.corrected) == ([], 0)
    desk.miss = (1, -1)
    i.mouse_move(500, 300)
    assert desk.set_cursor == [(500, 300)] and i.corrected == 1
    assert i.cursor() == (500.0, 300.0)


def test_mouse_move_relative_is_a_move_without_absolute(desk):
    Input().mouse_move_relative(-5, 7)
    assert mouse(desk.events()) == [(-5, 7, 0, MOVE)]


def test_a_button_moves_to_its_point_first_and_is_held_until_released(desk):
    desk.cursor = (10, 10)
    i = Input()
    i.mouse_button("left", True, 100, 50, click_count=2)
    assert i.held_buttons() == {"left"}
    i.mouse_button("left", False, 100, 50, click_count=2)  # already there: no move
    assert [f for *_, f in mouse(desk.events())] == [
        MOVE | ABSOLUTE | VIRTUALDESK, LEFTDOWN, LEFTUP]
    assert mouse(desk.events())[1:] == [(0, 0, 0, LEFTDOWN), (0, 0, 0, LEFTUP)]
    assert i.held_buttons() == set()


@pytest.mark.parametrize(("button", "swapped", "flags"), [
    ("right", 0, [RIGHTDOWN, RIGHTUP]), ("middle", 0, [MIDDLEDOWN, MIDDLEUP]),
    ("left", 1, [RIGHTDOWN, RIGHTUP]), ("right", 1, [LEFTDOWN, LEFTUP]),
    ("middle", 1, [MIDDLEDOWN, MIDDLEUP])])
def test_buttons_follow_the_primary_button_setting(desk, button, swapped, flags):
    desk.swapped = swapped  # a left-handed mouse: the primary button is the right one
    i = Input()
    i.mouse_button(button, True, 0, 0)
    i.mouse_button(button, False, 0, 0)
    assert [f for *_, f in mouse(desk.events())] == flags


def test_a_release_goes_out_even_when_the_move_before_it_fails(desk):
    i = Input()
    i.mouse_button("left", True, 0, 0)
    desk.accept = 0  # the move to (100, 50)
    with pytest.raises(BackendError, match="SendInput"):
        i.mouse_button("left", False, 100, 50)
    assert [f for *_, f in mouse(desk.events())] == [
        LEFTDOWN, MOVE | ABSOLUTE | VIRTUALDESK, LEFTUP]
    assert i.held_buttons() == set()


def test_scroll_turns_up_and_left_into_wheel_deltas_at_the_point(desk):
    desk.lines, desk.chars = 3, 6
    i = Input()
    i.scroll(100, 50, 0, -5, "lines", "none")  # 5 lines down
    i.scroll(100, 50, 2, 0, "lines", "none")  # 2 characters left
    i.scroll(100, 50, 0, 40, "pixels", "began")  # 40 px up
    i.scroll(100, 50, -1, 0, "pixels", "changed")  # 1 px right
    i.scroll(100, 50, 0, 0, "pixels", "ended")  # nothing to scroll: nothing sent
    first, *rest = mouse(desk.events())
    assert first[3] == MOVE | ABSOLUTE | VIRTUALDESK
    assert rest == [(0, 0, -200, WHEEL), (0, 0, -40, HWHEEL), (0, 0, 48, WHEEL),
                    (0, 0, 1, HWHEEL)]
    assert desk.cursor == (100, 50)


def test_a_long_scroll_is_split_into_deltas_a_wheel_message_holds(desk):
    Input().scroll(0, 0, 0, -1000, "lines", "none")  # -40000 would wrap round to +25536
    assert [d for *_, d, _ in mouse(desk.events())] == [-32760, -7240]


def test_wheel_sends_one_event_with_its_delta_after_moving_there(desk):
    i = Input()
    i.wheel(100, 50, 120)
    i.wheel(100, 50, 120, horizontal=True)  # the Backend's dx: > 0 scrolls left
    first, *rest = mouse(desk.events())
    assert first[3] == MOVE | ABSOLUTE | VIRTUALDESK
    assert rest == [(0, 0, 120, WHEEL), (0, 0, -120, HWHEEL)]


def test_win_backend_hands_out_the_input_methods(desk, fake_dll):
    fake_dll("user32", SetProcessDpiAwarenessContext=lambda context: 1,
             GetCursorPos=desk.GetCursorPos)
    backend = WinBackend()
    names = ("mouse_move", "mouse_button", "mouse_move_relative", "key", "type_unicode",
             "scroll")
    assert [n for n in names if getattr(backend, n) != getattr(backend._input, n)] == []
    desk.cursor = (7, 9)
    assert backend.cursor() == (7.0, 9.0)
