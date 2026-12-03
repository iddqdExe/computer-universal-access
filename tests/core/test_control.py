import pytest

from cua.core.control import Control, InstanceLock, Stopped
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
