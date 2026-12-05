import pytest

from cua.core.actions import CLICK_HOLD_S, Actions
from cua.core.backend import BackendError
from cua.core.control import CallScope, Control, Interrupted, Stopped
from cua.core.held import HeldRegistry
from cua.core.keys import KeyNameError, parse_combo
from cua.fake import FakeBackend


@pytest.fixture
def fake():
    return FakeBackend()


@pytest.fixture
def held():
    return HeldRegistry()


@pytest.fixture
def control(held):
    return Control(held)


@pytest.fixture
def act(fake, held, control):
    return Actions(fake, held, control, sleep=lambda s: None)


def of(fake, name):
    return [c for c in fake.calls if c[0] == name]


def test_click_holds_the_button_like_a_person(fake, held, control):
    """Menus miss clicks whose release arrives at the same instant as the press."""
    act = Actions(fake, held, control, sleep=lambda s: fake.calls.append(("sleep", s)))
    act.click(10, 20)
    i = fake.calls.index(("mouse_button", "left", True, 10, 20, 1))
    assert fake.calls[i + 1] == ("sleep", CLICK_HOLD_S)
    assert fake.calls[i + 2] == ("mouse_button", "left", False, 10, 20, 1)
    assert CLICK_HOLD_S == 0.06


def test_double_click_sequence(act, fake):
    act.click(10, 20, count=2)
    assert of(fake, "mouse_button") == [
        ("mouse_button", "left", True, 10, 20, 1),
        ("mouse_button", "left", False, 10, 20, 1),
        ("mouse_button", "left", True, 10, 20, 2),
        ("mouse_button", "left", False, 10, 20, 2),
    ]


def test_click_with_modifiers_releases_them(act, fake, held):
    act.click(1, 1, modifiers=("cmd",))
    keys = [c[1:] for c in of(fake, "key")]
    assert keys == [("cmd", True), ("cmd", False)] and held.held() == []


def test_combo_order_and_release(act, fake, held):
    act.press_combo(parse_combo("cmd+shift+4"))
    assert [c[1:] for c in of(fake, "key")] == [
        ("cmd", True), ("shift", True), ("4", True), ("4", False), ("shift", False), ("cmd", False)]
    assert held.held() == []


def test_key_down_stays_held_until_key_up(act, fake, held):
    act.key_down(parse_combo("shift+w"))
    assert sorted(held.held()) == ["key:shift", "key:w"]
    act.key_up(parse_combo("shift+w"))
    assert held.held() == [] and of(fake, "key")[-1] == ("key", "shift", False)


def test_stop_during_repeat_releases(act, fake, held, control):
    def stop_on_a_up(name, down):
        if (name, down) == ("a", False):
            control.stop("hotkey")

    fake.on_key = stop_on_a_up
    with pytest.raises(Stopped):
        act.press_combo(parse_combo("shift+a"), repeat=3)
    assert held.held() == [] and ("key", "shift", False) in fake.calls
    assert len([c for c in of(fake, "key") if c[1:] == ("a", True)]) == 1


def test_mouse_down_up_tracked(act, fake, held):
    act.mouse_down("left")
    assert held.held() == ["mouse:left"]
    act.move(50, 60)
    assert of(fake, "mouse_move")[-1] == ("mouse_move", 50, 60, "left")
    act.mouse_up("left")
    assert held.held() == [] and of(fake, "mouse_button")[-1][1:3] == ("left", False)


def test_drag_moves_with_button_and_releases(act, fake, held):
    act.drag((0, 0), (100, 0), duration_ms=100)
    moves = of(fake, "mouse_move")
    assert moves[0] == ("mouse_move", 0, 0, None)
    assert moves[-1] == ("mouse_move", 100, 0, "left") and len(moves) > 3
    assert held.held() == []


def test_type_unicode(act, fake):
    act.type_text("Привет")
    assert of(fake, "type_unicode") == [("type_unicode", "Привет")]


def test_type_keys_mode_uses_shift(act, fake):
    act.type_text("Hi", mode="keys")
    assert [c[1:] for c in of(fake, "key")][:4] == [
        ("shift", True), ("h", True), ("h", False), ("shift", False)]


def test_type_keys_mode_rejects_before_typing(act, fake):
    with pytest.raises(KeyNameError):
        act.type_text("ok ж", mode="keys")
    assert of(fake, "key") == []


def test_line_scroll_single_event(act, fake):
    act.scroll(5, 5, "up", 3)
    assert of(fake, "scroll") == [("scroll", 5, 5, 0, 3, "lines", "none")]


def test_pixel_scroll_with_momentum_phases(act, fake):
    act.scroll(5, 5, "down", 120, unit="pixels", momentum=True)
    calls = of(fake, "scroll")
    phases = [c[6] for c in calls]
    assert phases[0] == "began" and "ended" in phases and phases[-1] == "momentum_end"
    assert phases.index("ended") < phases.index("momentum_begin")
    assert sum(c[4] for c in calls if c[6] in ("began", "changed")) == -120


def test_pinch_split_sums_to_amount(act, fake):
    act.gesture("pinch", 5, 5, amount=0.5, duration_ms=160)
    calls = of(fake, "gesture")
    assert calls[0][4] == "begin" and calls[-1][4] == "end"
    vals = [c[5] for c in calls if c[4] == "change"]
    assert len(vals) == 10 and sum(vals) == pytest.approx(0.5)


class NoPrintScreen(FakeBackend):
    """Like the Mac backend: some portable key names have no key on this keyboard."""

    def key(self, name, down):
        if name == "printscreen":
            raise BackendError("Key 'printscreen' does not exist on a Mac keyboard.")
        super().key(name, down)


def test_failed_key_down_releases_the_modifiers_it_pressed(held, control):
    fake = NoPrintScreen()
    act = Actions(fake, held, control, sleep=lambda s: None)
    with pytest.raises(BackendError):
        act.key_down(parse_combo("cmd+shift+printscreen"))
    assert held.held() == []
    assert of(fake, "key") == [("key", "cmd", True), ("key", "shift", True),
                               ("key", "shift", False), ("key", "cmd", False)]


def test_a_negative_hold_is_rejected_before_pressing(act, fake, held):
    with pytest.raises(ValueError, match="hold_ms"):
        act.press_combo(parse_combo("a"), hold_ms=-5)
    assert of(fake, "key") == [] and held.held() == []


def test_a_key_is_released_even_if_the_hold_fails(fake, held, control):
    def broken_sleep(seconds):
        raise RuntimeError("sleep failed")

    act = Actions(fake, held, control, sleep=broken_sleep)
    with pytest.raises(RuntimeError):
        act.press_combo(parse_combo("ctrl+a"), hold_ms=100)
    assert held.held() == []


def test_unicode_newlines_press_return(fake, act):
    act.type_text("ab\ncd\r\nef")
    assert [c for c in fake.calls if c[0] in ("type_unicode", "key")] == [
        ("type_unicode", "ab"), ("key", "enter", True), ("key", "enter", False),
        ("type_unicode", "cd"), ("key", "enter", True), ("key", "enter", False),
        ("type_unicode", "ef")]


def test_long_unicode_text_can_be_stopped_between_chunks(fake, held, control):
    act = Actions(fake, held, control, sleep=lambda s: None)
    typed = []

    def type_unicode(text):
        typed.append(text)
        control.stop("test")

    fake.type_unicode = type_unicode
    with pytest.raises(Stopped):
        act.type_text("x" * 500)
    assert len(typed) == 1 and len(typed[0]) < 500


@pytest.mark.parametrize("how", ["stop", "cancel"])
def test_a_stop_or_cancel_during_the_click_hold_still_releases_the_button(fake, held, control,
                                                                          how):
    """The button is pressed before the hold; whatever ends the hold, the release goes out."""
    scope = CallScope()

    def hold(seconds):
        if how == "stop":
            control.stop("hotkey")
        else:
            control.cancel(scope)
        control.check()  # as control.sleep does once it wakes

    act = Actions(fake, held, control, sleep=hold)
    with control.call_scope(scope), pytest.raises((Stopped, Interrupted)):
        act.click(10, 20, count=2, modifiers=("shift",))
    assert of(fake, "mouse_button") == [("mouse_button", "left", True, 10, 20, 1),
                                        ("mouse_button", "left", False, 10, 20, 1)]
    assert held.held() == [] and of(fake, "key")[-1] == ("key", "shift", False)
