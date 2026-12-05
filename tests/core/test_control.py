import threading
import time

import pytest

from cua.core.control import (
    CallScope,
    Control,
    ControlClaim,
    InstanceLock,
    Interrupted,
    Stopped,
)
from cua.core.held import HeldRegistry


def test_stop_releases_and_blocks_until_resume():
    r = HeldRegistry()
    c = Control(r)
    r.press("key", "a", lambda: None)
    c.stop("hotkey")
    assert r.held() == [] and c.state == "stopped"
    with pytest.raises(Stopped):
        c.check()
    with pytest.raises(Stopped):
        with c.acting(1):
            pass
    c.resume()
    c.check()
    assert c.state == "idle"


def test_acting_reports_states():
    seen = []
    c = Control(HeldRegistry(), on_change=lambda s, d: seen.append((s, d)))
    with c.acting(2):
        assert c.state == "active"
    assert seen == [("active", 2), ("idle", None)]


def test_stop_inside_acting_stays_stopped():
    seen = []
    c = Control(HeldRegistry(), on_change=lambda s, d: seen.append(s))
    with pytest.raises(Stopped):
        with c.acting(1):
            c.stop("hotkey")
            c.check()
    assert c.state == "stopped" and seen == ["active", "stopped"]


def test_instance_lock(tmp_path):
    a, b = InstanceLock(tmp_path / "l"), InstanceLock(tmp_path / "l")
    assert a.acquire() and not b.acquire()
    a.release()
    assert b.acquire()
    b.release()


class FakeLock:
    """InstanceLock: held by another server while other is True."""

    def __init__(self, other=False, delay=0.0):
        self.other = other
        self.delay = delay
        self.acquired = 0

    def acquire(self):
        time.sleep(self.delay)
        if self.other:
            return False
        self.acquired += 1
        return True


def test_control_is_taken_at_the_first_take_and_kept():
    lock, taken = FakeLock(), []
    claim = ControlClaim(lock, lambda: taken.append("ui"))
    assert not claim.taken and lock.acquired == 0  # nothing is taken at start
    assert claim.take() and claim.take()
    assert claim.taken and lock.acquired == 1 and taken == ["ui"]


def test_control_another_server_holds_is_taken_once_it_lets_go():
    lock, taken = FakeLock(other=True), []
    claim = ControlClaim(lock, lambda: taken.append("ui"))
    assert not claim.take() and not claim.take()
    assert not claim.taken and taken == []
    lock.other = False  # the controlling server exited
    assert claim.take() and taken == ["ui"]


def test_two_calls_taking_control_at_once_take_it_once_and_both_wait_for_on_taken():
    lock, taken, done = FakeLock(delay=0.05), [], []
    claim = ControlClaim(lock, lambda: (time.sleep(0.05), taken.append("ui")))

    def act():
        done.append((claim.take(), list(taken)))

    threads = [threading.Thread(target=act) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert lock.acquired == 1 and taken == ["ui"]
    assert done == [(True, ["ui"]), (True, ["ui"])]  # neither went on before the UI was up


def test_a_failure_on_taking_control_is_reported_and_control_is_still_taken(capsys):
    def broken():
        raise OSError("no tray")

    claim = ControlClaim(FakeLock(), broken)
    assert claim.take() and claim.taken
    assert "no tray" in capsys.readouterr().err


def _sleep_in_call(c, scope, seconds, outcome):
    def run():
        try:
            with c.call_scope(scope):
                c.sleep(seconds)
            outcome.append("slept")
        except Exception as exc:  # noqa: BLE001 - the test inspects what was raised
            outcome.append(exc)

    t = threading.Thread(target=run)
    t.start()
    return t


def test_cancelling_a_call_wakes_its_sleep_releases_input_and_interrupts_it():
    r = HeldRegistry()
    c = Control(r)
    r.press("key", "w", lambda: None)
    scope, outcome = CallScope(), []
    t = _sleep_in_call(c, scope, 5.0, outcome)
    time.sleep(0.1)
    start = time.monotonic()
    c.cancel(scope)
    t.join(2)
    assert time.monotonic() - start < 0.5
    assert isinstance(outcome[0], Interrupted)
    assert r.held() == [] and c.state == "idle"  # the next call needs no resume


def test_cancelling_one_call_leaves_another_alone():
    c = Control(HeldRegistry())
    mine, other = CallScope(), CallScope()
    c.cancel(other)
    with c.call_scope(mine):
        c.check()
        c.sleep(0.01)


def test_the_stop_hotkey_wakes_a_sleeping_call():
    c = Control(HeldRegistry())
    outcome = []
    t = _sleep_in_call(c, CallScope(), 5.0, outcome)
    time.sleep(0.1)
    start = time.monotonic()
    c.stop("hotkey")
    t.join(2)
    assert time.monotonic() - start < 0.5
    assert isinstance(outcome[0], Stopped)


def test_sleep_until_waits_for_the_deadline():
    c = Control(HeldRegistry())
    deadline = time.perf_counter() + 0.05
    c.sleep_until(deadline)
    assert time.perf_counter() >= deadline


def test_watch_raises_for_a_stop_after_it_or_a_cancel_of_its_call_only():
    c = Control(HeldRegistry())
    c.stop("hotkey")
    before = c.watch()
    before()  # stopped before the read began: reading works while stopped
    c.resume()
    scope, other = CallScope(), CallScope()
    with c.call_scope(scope):
        check = c.watch()
    check()
    c.cancel(other)
    check()  # another call's cancel
    c.cancel(scope)
    with pytest.raises(Interrupted):
        check()
    unscoped = c.watch()
    c.stop("hotkey")
    with pytest.raises(Stopped):
        unscoped()
    with pytest.raises(Stopped):
        before()  # a stop after it, though stopped before too
