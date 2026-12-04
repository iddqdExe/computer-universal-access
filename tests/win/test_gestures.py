"""cua.win.gestures: a pinch as Ctrl and the wheel, and what Windows cannot do (runs anywhere)."""

import pytest

from cua.core.backend import Unsupported
from cua.win import WinBackend, gestures
from cua.win.gestures import Pinch


class Rig:
    def __init__(self, ctrl_held=False):
        self.events: list = []
        self.pinch = Pinch(lambda k, down: self.events.append((k, down)),
                           lambda delta: self.events.append(delta), lambda: ctrl_held)

    def run(self, values, end=True):
        self.pinch.step("begin", 0.0)
        for v in values:
            self.pinch.step("change", v)
        if end:
            self.pinch.step("end", 0.0)
        return self.events

    @property
    def deltas(self):
        return [e for e in self.events if isinstance(e, int)]


def test_pinch_half_is_five_ctrl_notches():
    rig = Rig()
    events = rig.run([0.1] * 5)
    assert events[0] == ("ctrl", True) and events[-1] == ("ctrl", False)
    assert sum(rig.deltas) == 600
    assert all(d % 120 == 0 for d in rig.deltas)


def test_pinch_out_is_negative():
    rig = Rig()
    rig.run([-0.05] * 10)
    assert sum(rig.deltas) == -600


def test_a_fraction_of_a_notch_is_kept_and_sent_at_the_end():
    rig = Rig()
    rig.run([0.04, 0.04, 0.04])  # 0.12: a notch, and 0.02 of one left
    assert rig.deltas == [120, 24]
    assert rig.events[-1] == ("ctrl", False)


def test_ctrl_is_released_when_the_wheel_fails_and_when_begin_fails():
    events = []

    def wheel(delta):
        raise RuntimeError("wheel")

    pinch = Pinch(lambda k, down: events.append((k, down)), wheel)
    pinch.step("begin", 0.0)
    with pytest.raises(RuntimeError):
        pinch.step("change", 0.2)
    pinch.step("end", 0.0)
    assert events == [("ctrl", True), ("ctrl", False)]

    calls = []

    def key(name, down):
        calls.append(down)
        if down:
            raise RuntimeError("key")

    with pytest.raises(RuntimeError):
        Pinch(key, lambda d: None).step("begin", 0.0)
    assert calls == [True, False]


def test_ctrl_held_by_the_agent_is_not_released_by_the_pinch():
    rig = Rig(ctrl_held=True)
    rig.run([0.1])
    assert rig.events == [120]


def test_rotate_swipe_smart_zoom_unsupported():
    backend = WinBackend.__new__(WinBackend)  # no Windows needed to refuse
    for kind in ("rotate", "swipe", "smart_zoom"):
        for phase in ("begin", "change", "end"):
            with pytest.raises(Unsupported, match=f"^{kind} is not available on Windows.$"):
                backend.gesture(kind, 10, 20, phase, 0.1)


def test_system_gestures_use_windows_key():
    backend = WinBackend.__new__(WinBackend)
    assert gestures.SYSTEM_GESTURES == {
        "mission_control": "cmd+tab", "show_desktop": "cmd+d",
        "next_space": "ctrl+cmd+right", "previous_space": "ctrl+cmd+left"}
    assert backend.system_gesture_combo("show_desktop") == "cmd+d"
    assert backend.system_gesture_combo("app_expose") is None


def test_backend_pinch_goes_to_the_point_with_ctrl(monkeypatch):
    backend = WinBackend.__new__(WinBackend)
    log = []

    class FakeInput:
        def key(self, name, down):
            log.append((name, down))

        def wheel(self, gx, gy, delta):
            log.append((gx, gy, delta))

        def held_modifiers(self):
            return set()

    backend._input = FakeInput()
    backend._pinch = None
    for phase, value in (("begin", 0), ("change", 0.1), ("end", 0)):
        backend.gesture("pinch", 5, 6, phase, value)
    assert log == [("ctrl", True), (5, 6, 120), ("ctrl", False)]
