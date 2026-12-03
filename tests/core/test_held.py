from cua.core.held import HeldRegistry


def test_idle_release_after_timeout():
    t = [0.0]
    r = HeldRegistry(30, clock=lambda: t[0])
    released = []
    r.press("key", "shift", lambda: released.append("shift"))
    t[0] = 29.9
    assert r.tick() == []
    r.touch()
    t[0] = 59.0
    assert r.tick() == []
    t[0] = 60.0
    assert r.tick() == ["key:shift"] and released == ["shift"]


def test_duration_release_and_failing_callback():
    t = [0.0]
    r = HeldRegistry(30, clock=lambda: t[0])
    r.press("mouse", "left", lambda: 1 / 0, duration_s=0.5)
    r.press("key", "a", lambda: None)
    t[0] = 0.5
    assert r.tick() == ["mouse:left"] and r.held() == ["key:a"]


def test_release_all_calls_each_once():
    r = HeldRegistry()
    calls = []
    r.press("key", "a", lambda: calls.append("a"))
    r.press("key", "b", lambda: calls.append("b"))
    assert sorted(r.release_all()) == ["key:a", "key:b"]
    assert sorted(calls) == ["a", "b"] and r.release_all() == []


def test_release_single_and_repress_replaces():
    r = HeldRegistry()
    calls = []
    r.press("key", "a", lambda: calls.append(1))
    r.press("key", "a", lambda: calls.append(2))
    assert r.release("key", "a") and calls == [2]
    assert not r.release("key", "a")


def test_busy_suspends_idle_release():
    t = [0.0]
    r = HeldRegistry(30, clock=lambda: t[0])
    r.press("key", "w", lambda: None)
    with r.busy():
        t[0] = 45.0
        assert r.tick() == []
    t[0] = 74.0  # busy exit counts as activity
    assert r.tick() == []
    t[0] = 76.0
    assert r.tick() == ["key:w"]
