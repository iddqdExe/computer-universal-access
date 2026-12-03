"""Live tests for screenshots: after an action, and of one window."""

import base64
import dataclasses
import io

import pytest
from PIL import Image

from cua.core.imaging import screen_still

from .conftest import call
from .target_app import ANIMATE_TITLE

pytestmark = pytest.mark.live


def _image(content) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(content.data)))


def test_action_screenshot_shows_the_screen_after_an_animation(runtime, target):
    r = call(runtime, "ui_tree", {})
    assert not r.is_error, r.content[0].text
    line = next(ln for ln in r.content[0].text.splitlines()
                if f'AXButton "{ANIMATE_TITLE}"' in ln)
    r = call(runtime, "click_element", {"element_id": line.split()[0]})
    assert not r.is_error, r.content[0].text
    assert target.next_line(3) == "animating"
    assert target.next_line(0.1) == "animated"  # over before the tool answered
    fresh = call(runtime, "screenshot", {})
    assert screen_still(_image(r.content[2]), _image(fresh.content[1]))


def _target_window(runtime, target):
    return next(w for w in runtime.backend.list_windows() if w.title == target.title)


def test_window_screenshot_frames_the_target_app(runtime, target):
    win = _target_window(runtime, target)
    r = call(runtime, "screenshot", {"window": win.id})
    assert not r.is_error, r.content[0].text
    assert r.content[0].text.startswith(f'window "{target.title}"')
    frame = runtime.last_space["frame"].region
    assert dataclasses.astuple(frame) == pytest.approx(dataclasses.astuple(win.bounds), abs=1)


def test_click_in_window_screenshot_pixels_presses_its_button(runtime, target):
    call(runtime, "screenshot", {"window": _target_window(runtime, target).id})
    btn = next(e for e in runtime.backend.ui_tree("window", True, 300)
               if e.name == target.button_title)
    x, y = runtime.last_space["frame"].from_global(btn.bounds.x + btn.bounds.width / 2,
                                                    btn.bounds.y + btn.bounds.height / 2)
    r = call(runtime, "click", {"x": x, "y": y, "screenshot": False})
    assert not r.is_error, r.content[0].text
    assert target.next_line(3) == "pressed"
