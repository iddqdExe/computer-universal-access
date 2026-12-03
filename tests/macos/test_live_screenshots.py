"""Live tests for the screenshot an action returns."""

import base64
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
