"""Live tests for screenshots: after an action, and of one window."""

import base64
import dataclasses
import io

import pytest
from PIL import Image, ImageChops, ImageStat

from cua.core.imaging import screen_still

from .conftest import call
from .target_app import ANIMATE_TITLE, DELAY_TITLE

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


def _difference(a: Image.Image, b: Image.Image) -> float:
    """Mean grey-level difference of two pictures of the same place (0-255)."""
    size = (240, max(1, round(240 * a.height / a.width)))
    small = [im.convert("L").resize(size, Image.Resampling.BOX) for im in (a, b)]
    return ImageStat.Stat(ImageChops.difference(*small)).mean[0]


def test_window_screenshot_shows_what_the_display_shows_there(runtime, target):
    r = call(runtime, "screenshot", {"window": _target_window(runtime, target).id})
    assert not r.is_error, r.content[0].text
    frame_img, frame = _image(r.content[1]), runtime.last_space["frame"]
    d = call(runtime, "screenshot", {"display": runtime.frame_home})
    whole, space = _image(d.content[1]), runtime.last_space[runtime.frame_home]
    x0, y0 = space.from_global(frame.region.x, frame.region.y)
    x1, y1 = space.from_global(frame.region.x + frame.region.width,
                               frame.region.y + frame.region.height)
    box = (round(x0), round(y0), round(x1), round(y1))
    same = whole.crop(box).resize(frame_img.size)
    shifted = whole.crop((box[0] + 60, box[1] + 60, box[2] + 60, box[3] + 60))
    match = _difference(frame_img, same)
    assert match < 6  # about 2.5 measured; 4 px off is about 14
    assert _difference(frame_img, shifted.resize(frame_img.size)) > match + 20


def test_action_screenshot_shows_a_change_that_starts_late(runtime, target):
    runtime.settings = dataclasses.replace(runtime.settings, settle_ms=250)  # the default
    r = call(runtime, "ui_tree", {})
    assert not r.is_error, r.content[0].text
    line = next(ln for ln in r.content[0].text.splitlines()
                if f'AXButton "{DELAY_TITLE}"' in ln)
    r = call(runtime, "click_element", {"element_id": line.split()[0]})
    assert not r.is_error, r.content[0].text
    assert target.next_line(3) == "scheduled"
    assert target.next_line(0.1) == "changed"  # before the tool answered
    fresh = call(runtime, "screenshot", {})
    assert screen_still(_image(r.content[2]), _image(fresh.content[1]))


def test_a_click_after_a_window_screenshot_shows_the_window_again(runtime, target):
    first = call(runtime, "screenshot", {"window": _target_window(runtime, target).id})
    assert not first.is_error, first.content[0].text
    btn = next(e for e in runtime.backend.ui_tree("window", True, 300)
               if e.name == target.button_title)
    x, y = runtime.last_space["frame"].from_global(btn.bounds.x + btn.bounds.width / 2,
                                                    btn.bounds.y + btn.bounds.height / 2)
    r = call(runtime, "click", {"x": x, "y": y})
    assert not r.is_error, r.content[0].text
    assert target.next_line(3) == "pressed"
    assert r.content[1].text.startswith(f'window "{target.title}"'), r.content[1].text
    assert _image(r.content[2]).size == _image(first.content[1]).size


def test_a_popup_menu_past_the_window_is_in_the_window_screenshot(runtime):
    from .helpers import TargetApp
    from .target_app import POPUP_ITEMS

    app = TargetApp(popup=True)
    try:
        app.bring_to_front(runtime.backend)
        win = app.window(runtime.backend)
        first = call(runtime, "screenshot", {"window": win.id})
        assert not first.is_error, first.content[0].text
        popup = next(e for e in runtime.backend.ui_tree("window", True, 300)
                     if e.role == "AXPopUpButton")
        x, y = runtime.last_space["frame"].from_global(popup.bounds.x + popup.bounds.width / 2,
                                                        popup.bounds.y + popup.bounds.height / 2)
        opened = call(runtime, "click", {"x": x, "y": y})
        assert not opened.is_error, opened.content[0].text
        assert "widened" in opened.content[1].text, opened.content[1].text
        assert _image(opened.content[2]).height > _image(first.content[1]).height
        menu = next(w for w in runtime.backend.list_all_windows()
                    if w.pid == app.proc.pid and w.layer > 0)
        assert menu.bounds.y + menu.bounds.height > win.bounds.y + win.bounds.height
        x, y = runtime.last_space["frame"].from_global(
            menu.bounds.x + menu.bounds.width / 2, menu.bounds.y + menu.bounds.height - 14)
        chosen = call(runtime, "click", {"x": x, "y": y})
        assert not chosen.is_error, chosen.content[0].text
        assert app.next_line(3) == f"chose {POPUP_ITEMS[-1]}"
        assert "widened" not in chosen.content[1].text, chosen.content[1].text
        assert _image(chosen.content[2]).size == _image(first.content[1]).size
    finally:
        app.close()
