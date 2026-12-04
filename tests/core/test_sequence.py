import statistics
import time

import pytest

from cua.core.control import Control, Stopped
from cua.core.held import HeldRegistry
from cua.core.sequence import estimate_ms, parse_steps, run_sequence


def test_parse_valid_steps():
    steps = parse_steps([
        {"action": "key", "combo": "ctrl+c"},
        {"action": "click", "x": 10, "y": 20, "count": 2},
        {"action": "wait", "ms": 100},
        {"action": "type", "text": "hi", "mode": "keys"},
        {"action": "screenshot"},
    ])
    assert [s.action for s in steps] == ["key", "click", "wait", "type", "screenshot"]
    assert steps[1].button == "left" and steps[3].mode == "keys"


def test_bad_step_reports_index():
    with pytest.raises(ValueError, match="step 1"):
        parse_steps([{"action": "wait", "ms": 5}, {"action": "jump"}])


def test_too_long_rejected():
    with pytest.raises(ValueError, match="60000"):
        parse_steps([{"action": "wait", "ms": 61_000}])


def test_estimate_includes_holds_and_durations():
    steps = parse_steps([
        {"action": "wait", "ms": 100},
        {"action": "key", "combo": "a", "hold_ms": 50},
        {"action": "move", "x": 1, "y": 1, "duration_ms": 25},
    ])
    assert estimate_ms(steps) == 175


def test_absolute_deadlines():
    deadlines = []
    t = [0.0]
    steps = parse_steps([
        {"action": "wait", "ms": 100}, {"action": "key", "combo": "a"},
        {"action": "wait", "ms": 50}, {"action": "key", "combo": "b"},
    ])
    run_sequence(steps, perform=lambda s: t.__setitem__(0, t[0] + 0.03),
                 control=Control(HeldRegistry()), sleep_until=deadlines.append,
                 clock=lambda: t[0])
    assert deadlines == pytest.approx([0.1, 0.15])


def test_returns_screenshot_outputs():
    steps = parse_steps([{"action": "key", "combo": "a"}, {"action": "screenshot"}])
    out = run_sequence(steps, perform=lambda s: f"img-{s.action}",
                       control=Control(HeldRegistry()), sleep_until=lambda d: None,
                       clock=time.perf_counter)
    assert out == ["img-screenshot"]


def test_stop_mid_sequence_releases():
    held = HeldRegistry()
    c = Control(held)
    held.press("key", "w", lambda: None)
    steps = parse_steps([{"action": "key", "combo": "a"}, {"action": "key", "combo": "b"}])
    with pytest.raises(Stopped):
        run_sequence(steps, perform=lambda s: c.stop("hotkey"), control=c,
                     sleep_until=lambda d: None, clock=time.perf_counter)
    assert held.held() == []


def test_error_mid_sequence_releases():
    held = HeldRegistry()
    held.press("key", "w", lambda: None)

    def boom(step):
        raise RuntimeError("backend died")

    steps = parse_steps([{"action": "key", "combo": "a"}])
    with pytest.raises(RuntimeError):
        run_sequence(steps, perform=boom, control=Control(held),
                     sleep_until=lambda d: None, clock=time.perf_counter)
    assert held.held() == []


def test_precise_sleep_accuracy():
    control = Control(HeldRegistry())
    errs = []
    for _ in range(20):
        d = time.perf_counter() + 0.010
        control.sleep_until(d)
        errs.append(time.perf_counter() - d)
    assert statistics.median(errs) < 0.003 and min(errs) >= 0


def test_deadlines_include_nominal_step_durations():
    deadlines = []
    steps = parse_steps([
        {"action": "key", "combo": "a", "hold_ms": 50}, {"action": "wait", "ms": 100},
    ])
    run_sequence(steps, perform=lambda s: None, control=Control(HeldRegistry()),
                 sleep_until=deadlines.append, clock=lambda: 0.0)
    assert deadlines == pytest.approx([0.15])


def test_time_spent_preparing_a_step_moves_the_schedule():
    """Raising a window before a click must not eat the waits after it."""
    now = [0.0]
    deadlines: list[float] = []

    def prepare(step):
        now[0] += 0.5

    steps = parse_steps([{"action": "click", "x": 1, "y": 1}, {"action": "wait", "ms": 300}])
    run_sequence(steps, perform=lambda s: None, control=Control(HeldRegistry()),
                 sleep_until=deadlines.append, clock=lambda: now[0], prepare=prepare)
    assert deadlines == [pytest.approx(0.5 + estimate_ms(steps[:1]) / 1000 + 0.3)]
