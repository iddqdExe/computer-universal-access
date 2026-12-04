"""Live: a click on another app's window lands the first time, one window comes forward,
and input aimed at another window is not sent. Two target_app instances, one with three
windows; clicks only where a target_app window is on top, keys only shift."""

import time

import pytest

from .conftest import call, take_screenshot_space
from .helpers import TargetApp, assert_topmost, front_pid, pad_center, pump, wait_front

pytestmark = pytest.mark.live


@pytest.fixture
def apps():
    started = []

    def start(**kwargs):
        app = TargetApp(**kwargs)
        started.append(app)
        return app

    yield start
    for app in started:
        app.close()


def _order(backend, *windows):
    ids = [w.id for w in backend.list_windows()]
    return [ids.index(w.id) for w in windows]


def _wait_order(backend, top, middle, below, timeout=2.0):
    """Wait until top is above middle, and middle above every window in below."""
    deadline = time.monotonic() + timeout
    while True:
        t, m, *rest = _order(backend, top, middle, *below)
        if t < m < min(rest) or time.monotonic() >= deadline:
            return t, m, rest
        pump(0.05)


def _center(w):
    return w.bounds.x + w.bounds.width / 2, w.bounds.y + w.bounds.height / 2


def test_window_at_and_front_window_see_the_target_app(runtime, apps):
    a = apps(title="cua-target-a")
    a.bring_to_front(runtime.backend)
    w = a.window(runtime.backend)
    under = runtime.backend.window_at(*_center(w))
    assert (under.id, under.layer) == (w.id, 0)
    front = runtime.backend.front_window()
    assert front.pid == a.proc.pid and front.window.id == w.id


def test_a_click_in_an_inactive_apps_window_lands_the_first_time(runtime, apps):
    """The pad takes no first mouse, like a Finder list: without the raise this click
    would only activate the app (an NSButton would have taken it anyway)."""
    backend = runtime.backend
    a, b = apps(title="cua-target-a", dx=-250), apps(title="cua-target-b", dx=250)
    a.bring_to_front(backend)
    b.bring_to_front(backend)
    gx, gy = pad_center(a.window(backend))
    assert_topmost(a.proc.pid, gx, gy)
    index = next(d.index for d in backend.displays() if d.bounds.contains(gx, gy))
    x, y = take_screenshot_space(runtime, index).from_global(gx, gy)
    r = call(runtime, "click", {"x": x, "y": y, "display": index, "screenshot": False})
    assert not r.is_error, r.content[0].text
    assert a.next_line(2) == "clicked"
    assert a.next_line(0.5) is None
    assert "brought it to the front first" in r.content[0].text
    assert "cua-target-a" in r.content[0].text


def test_focus_window_brings_only_that_window_forward(runtime, apps):
    backend = runtime.backend
    a = apps(title="cua-target-a", windows=3)
    b = apps(title="cua-target-b")
    a1, a2, a3 = (a.window(backend, k) for k in (1, 2, 3))
    b.bring_to_front(backend)
    backend.focus_window(a2.id)
    wait_front(a.proc.pid)
    top, middle, rest = _wait_order(backend, a2, b.window(backend), [a1, a3])
    assert top < middle < min(rest), (top, middle, rest)


def test_activate_app_brings_only_the_main_window_forward(runtime, apps):
    backend = runtime.backend
    a = apps(title="cua-target-a", windows=3)
    b = apps(title="cua-target-b")
    a1, a2, a3 = (a.window(backend, k) for k in (1, 2, 3))
    backend.focus_window(a2.id)
    wait_front(a.proc.pid)
    b.bring_to_front(backend)
    backend.activate_app(a.proc.pid)
    wait_front(a.proc.pid)
    top, middle, rest = _wait_order(backend, a2, b.window(backend), [a1, a3])
    assert top < middle < min(rest), (top, middle, rest)


def test_a_key_aimed_at_another_window_is_not_pressed(runtime, apps):
    backend = runtime.backend
    a, b = apps(title="cua-target-a", dx=-250), apps(title="cua-target-b", dx=250)
    a.bring_to_front(backend)
    b.bring_to_front(backend)
    r = call(runtime, "key", {"combo": "shift", "target": a.window(backend).id,
                              "screenshot": False})
    assert r.is_error and "cua-target-b" in r.content[0].text, r.content[0].text
    assert front_pid() == b.proc.pid
    ok = call(runtime, "key", {"combo": "shift", "target": b.window(backend).id,
                               "screenshot": False})
    assert not ok.is_error, ok.content[0].text
    assert '→ Python "cua-target-b"' in ok.content[0].text
