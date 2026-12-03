import threading

from cua.core.awake import KeepAwake
from cua.core.held import Watchdog


def make(hold_s=600.0):
    t = [0.0]
    changes = []
    return KeepAwake(changes.append, hold_s, clock=lambda: t[0]), t, changes


def test_a_call_keeps_awake_until_the_hold_after_the_last_call():
    k, t, changes = make()
    k.touch()
    k.touch()
    assert changes == [True]
    t[0] = 500.0
    k.touch()
    t[0] = 1099.9
    k.tick()
    assert changes == [True]
    t[0] = 1100.0
    k.tick()
    k.tick()
    assert changes == [True, False]


def test_a_call_after_the_hold_turns_it_on_again():
    k, t, changes = make()
    k.touch()
    t[0] = 600.0
    k.tick()
    k.touch()
    assert changes == [True, False, True]


def test_zero_hold_turns_the_feature_off():
    k, t, changes = make(0)
    k.touch()
    k.tick()
    k.release()
    assert changes == []


def test_release_turns_it_off_once():
    k, t, changes = make()
    k.touch()
    k.release()
    k.release()
    assert changes == [True, False]


def test_a_failing_os_call_never_fails_the_tool_call_and_is_retried(capsys):
    calls = []

    def set_awake(on):
        calls.append(on)
        raise OSError("no power management")

    k = KeepAwake(set_awake, 600, clock=lambda: 0.0)
    k.touch()
    k.touch()
    assert calls == [True, True]
    assert "keep awake" in capsys.readouterr().err


def test_watchdog_ticks_every_registered_ticker():
    seen = {"a": threading.Event(), "b": threading.Event()}
    dog = Watchdog(seen["a"].set, seen["b"].set, interval_s=0.01)
    dog.start()
    try:
        assert seen["a"].wait(1) and seen["b"].wait(1)
    finally:
        dog.stop()
