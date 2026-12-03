"""Live test: clicks on menu bar titles open and close menus every time."""

import time

import pytest

from .helpers import focused_app_pid, menu_title_center, open_menu_count

pytestmark = pytest.mark.live


def _click(runtime, target, point):
    if focused_app_pid() != target.proc.pid:
        pytest.fail("the target app is not in front; not clicking the menu bar")
    runtime.actions.click(*point)
    time.sleep(0.4)


def test_clicks_open_and_close_a_menu_every_time(runtime, target):
    alpha = menu_title_center(target.proc.pid, "Alpha")
    results = []
    for _ in range(6):
        _click(runtime, target, alpha)
        results.append(open_menu_count(target.proc.pid) == 1)
        _click(runtime, target, alpha)
        results.append(open_menu_count(target.proc.pid) == 0)
    assert all(results), results
