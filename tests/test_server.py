import dataclasses
import hashlib
import io
import json
import threading
import time

import anyio
import pytest
from mcp.client import Client
from PIL import Image as PILImage

import cua.server
from cua.config import Settings
from cua.core.backend import BackendError, ElementList, UIElement, Unsupported, WindowInfo
from cua.core.geometry import Rect, fit_size
from cua.fake import FakeBackend
from cua.server import INSTRUCTIONS, build_server, instructions
from tests.core.conftest import EXT_LEFT, EXT_RIGHT, MAIN

pytestmark = pytest.mark.anyio

EXPECTED_TOOL_NAMES = {
    "check_setup", "list_displays", "screenshot", "cursor_position",
    "mouse_move", "click", "drag", "mouse_down", "mouse_up", "mouse_move_relative",
    "scroll", "type_text", "key", "key_down", "key_up", "gesture", "run_sequence", "wait",
    "list_windows", "focus_window", "launch_app", "clipboard_get", "clipboard_set",
    "ui_tree", "click_element", "focus_element", "release_all", "resume", "record_audio",
}


@pytest.fixture
def fake():
    return FakeBackend([MAIN, EXT_LEFT])


@pytest.fixture
def built(fake, tmp_path):
    return build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))


@pytest.fixture
def server(built):
    return built[0]


@pytest.fixture
def runtime(built):
    return built[1]


def text(result):
    return result.content[0].text


async def test_tool_names(server):
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == EXPECTED_TOOL_NAMES and len(names) == 29


async def test_screenshot_returns_scaled_jpeg(server):
    async with Client(server) as c:
        shot = await c.call_tool("screenshot", {"display": 2})
    w, h = fit_size(6016, 3384)
    assert f"image {w}x{h}" in text(shot)
    img = PILImage.open(io.BytesIO(__import__("base64").b64decode(shot.content[1].data)))
    assert img.size == (w, h) and img.format == "JPEG"


async def test_screenshot_then_click_maps_to_global(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 2})
        w, h = fit_size(6016, 3384)
        r = await c.call_tool("click", {"x": w / 2, "y": h / 2, "screenshot": False})
    assert not r.is_error
    downs = [x for x in fake.calls if x[0] == "mouse_button" and x[2]]
    assert (round(downs[0][3]), round(downs[0][4])) == (-1504, 346)


async def test_action_returns_screenshot_by_default(server):
    async with Client(server) as c:
        r = await c.call_tool("key", {"combo": "cmd+a"})
    assert [type(x).__name__ for x in r.content] == ["TextContent", "TextContent", "ImageContent"]


async def test_layout_change_rejects_click(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 2})
        fake.set_displays([MAIN])
        r = await c.call_tool("click", {"x": 10, "y": 10})
    assert r.is_error and "take a new screenshot" in text(r)
    assert not [x for x in fake.calls if x[0] == "mouse_button"]


async def test_point_outside_image_is_error(server):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("click", {"x": 99999, "y": 1})
    assert r.is_error and "outside the image" in text(r)


async def test_observer_mode_blocks_actions(fake, tmp_path):
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path), observer=True)
    async with Client(server) as c:
        assert not (await c.call_tool("screenshot", {})).is_error
        r = await c.call_tool("key", {"combo": "a"})
    assert r.is_error and "Another agent session" in text(r)


VIEWING_MODE = ("mode: viewing (takes control at its first action, unless another session "
                "controls this computer)")


async def test_a_server_takes_control_at_its_first_action_not_at_start(fake, tmp_path):
    asked = []
    server, rt = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path),
                              take_control=lambda: asked.append("take") or True)
    async with Client(server) as c:
        assert VIEWING_MODE in text(await c.call_tool("check_setup", {}))
        assert not (await c.call_tool("screenshot", {})).is_error
        assert not (await c.call_tool("list_windows", {})).is_error
        assert asked == []  # viewing takes nothing
        assert not (await c.call_tool("key", {"combo": "a", "screenshot": False})).is_error
        assert not (await c.call_tool("key", {"combo": "b", "screenshot": False})).is_error
        setup = text(await c.call_tool("check_setup", {}))
    assert asked == ["take"]  # taken once, then kept
    assert "mode: controlling" in setup and not rt.observer
    assert [call[1] for call in fake.calls if call[:1] == ("key",)] == ["a", "a", "b", "b"]


async def test_an_action_while_another_session_controls_is_refused_until_it_lets_go(
        fake, tmp_path):
    free = [False]
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path),
                             take_control=lambda: free[0])
    async with Client(server) as c:
        refused = await c.call_tool("key", {"combo": "a", "screenshot": False})
        assert not [call for call in fake.calls if call[:1] == ("key",)]  # nothing was sent
        free[0] = True  # the controlling session exited
        later = await c.call_tool("key", {"combo": "a", "screenshot": False})
    assert refused.is_error and "Another agent session" in text(refused)
    assert not later.is_error


async def test_release_all_before_taking_control_has_nothing_to_release(fake, tmp_path):
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path),
                             take_control=lambda: False)
    async with Client(server) as c:
        r = await c.call_tool("release_all", {})
    assert not r.is_error and text(r) == "Released: nothing was held"


async def test_stopped_message_and_resume(server, runtime):
    runtime.control.stop("hotkey")
    async with Client(server) as c:
        r = await c.call_tool("key", {"combo": "a", "screenshot": False})
        assert r.is_error and "Ask the user before calling resume" in text(r)
        await c.call_tool("resume", {})
        assert not (await c.call_tool("key", {"combo": "a", "screenshot": False})).is_error


async def test_typed_text_not_logged(server, tmp_path):
    async with Client(server) as c:
        await c.call_tool("type_text", {"text": "my-secret", "screenshot": False})
    assert "my-secret" not in (tmp_path / "actions.log").read_text(encoding="utf-8")


async def test_run_sequence_maps_points_and_returns_step_shots(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("run_sequence", {"screenshot": False, "steps": [
            {"action": "click", "x": 0, "y": 0},
            {"action": "wait", "ms": 1},
            {"action": "key", "combo": "enter"},
            {"action": "screenshot", "display": 2},
        ]})
    assert not r.is_error
    assert [type(x).__name__ for x in r.content] == ["TextContent", "TextContent", "ImageContent"]
    assert ("mouse_button", "left", True, 0, 0, 1) in fake.calls
    assert ("key", "enter", True) in fake.calls


async def test_run_sequence_invalid_step(server):
    async with Client(server) as c:
        r = await c.call_tool("run_sequence", {"steps": [{"action": "teleport"}]})
    assert r.is_error and "step 0" in text(r)


async def test_system_gesture_uses_hotkey(server, fake):
    async with Client(server) as c:
        await c.call_tool("gesture", {"kind": "mission_control", "screenshot": False})
    assert [x[1:] for x in fake.calls if x[0] == "key"] == [
        ("ctrl", True), ("up", True), ("up", False), ("ctrl", False)]


async def test_click_element_falls_back_to_center(server, fake):
    fake.elements = [UIElement("e1", "AXButton", "OK", "", True, False, Rect(100, 100, 50, 20))]

    def broken(element_id):
        raise Unsupported("press not supported")

    fake.ui_press = broken
    async with Client(server) as c:
        tree = await c.call_tool("ui_tree", {})
        assert 'e1 AXButton "OK"' in text(tree)
        r = await c.call_tool("click_element", {"element_id": "e1", "screenshot": False})
    assert not r.is_error
    assert ("mouse_button", "left", True, 125, 110, 1) in fake.calls


async def test_click_element_does_not_click_after_a_failed_press(server, fake):
    """A press that errors may still have happened (e.g. it opened a modal dialog)."""
    fake.elements = [UIElement("e1", "AXButton", "OK", "", True, False, Rect(100, 100, 50, 20))]

    def failed(element_id):
        raise BackendError("pressing e1 reported an error; it may still have worked")

    fake.ui_press = failed
    async with Client(server) as c:
        await c.call_tool("ui_tree", {})
        r = await c.call_tool("click_element", {"element_id": "e1", "screenshot": False})
    assert r.is_error and "may still have worked" in text(r)
    assert not [call for call in fake.calls if call[0] == "mouse_button"]


async def test_ui_tree_marks_elements_scrolled_out_of_view(server, fake):
    fake.elements = [
        UIElement("e1", "AXButton", "Top", "", True, False, Rect(100, 100, 50, 20)),
        UIElement("e2", "AXButton", "Deep", "", True, False, Rect(100, 900, 50, 20), hidden=True),
    ]
    async with Client(server) as c:
        rows = text(await c.call_tool("ui_tree", {})).splitlines()
    assert rows[0].startswith('e1 AXButton "Top" display 1')
    assert rows[1] == 'e2 AXButton "Deep" out of view (scroll to it)'


async def test_ui_tree_ends_with_the_note_of_an_incomplete_list(server, fake):
    elements = [UIElement("e1", "Button", "OK", "", True, False, Rect(100, 100, 50, 20))]
    fake.elements = elements
    async with Client(server) as c:
        whole = text(await c.call_tool("ui_tree", {}))
        fake.ui_tree = lambda *args: ElementList(elements, note="Only part of the elements.")
        part = text(await c.call_tool("ui_tree", {}))
    assert len(whole.splitlines()) == 1  # a plain list, as the Mac gives: no note
    assert part == f"{whole}\nOnly part of the elements."


def test_a_backend_that_can_end_a_walk_gets_the_control(tmp_path):
    class Binding(FakeBackend):
        bound = None

        def bind_control(self, control):
            self.bound = control

    backend = Binding([MAIN])
    _, rt = build_server(backend, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    assert backend.bound is rt.control


async def test_click_element_does_not_click_blindly_at_an_element_out_of_view(server, fake):
    fake.elements = [
        UIElement("e1", "AXButton", "Deep", "", True, False, Rect(100, 900, 50, 20), hidden=True)]

    def unsupported(element_id):
        raise Unsupported("press not supported")

    fake.ui_press = unsupported
    async with Client(server) as c:
        await c.call_tool("ui_tree", {})
        r = await c.call_tool("click_element", {"element_id": "e1", "screenshot": False})
    assert r.is_error and "out of view" in text(r)
    assert not [call for call in fake.calls if call[0] == "mouse_button"]


async def test_focus_window_returns_a_screenshot_of_the_window_display(server, fake):
    on_ext = Rect(EXT_LEFT.bounds.x + 100, EXT_LEFT.bounds.y + 100, 800, 600)
    fake.windows = [WindowInfo("w7", "Notes", 42, "Ideas", on_ext)]
    async with Client(server) as c:
        r = await c.call_tool("focus_window", {"window_id": "w7"})
    assert text(r) == "Focused."
    assert r.content[1].text.startswith("display 2 ")
    assert r.content[2].mime_type == "image/jpeg"
    assert ("focus_window", "w7") in fake.calls


async def test_launch_app_returns_a_screenshot_of_the_front_window_display(server, fake):
    on_ext = Rect(EXT_LEFT.bounds.x + 100, EXT_LEFT.bounds.y + 100, 800, 600)
    fake.windows = [WindowInfo("w1", "TextEdit", 5, "Untitled", on_ext),
                    WindowInfo("w2", "Finder", 6, "Home", Rect(100, 100, 400, 300))]
    async with Client(server) as c:
        r = await c.call_tool("launch_app", {"name": "TextEdit"})
        quiet = await c.call_tool("launch_app", {"name": "TextEdit", "screenshot": False})
    assert text(r) == "Launched TextEdit."
    assert r.content[1].text.startswith("display 2 ")
    assert len(quiet.content) == 1


async def test_instructions_say_the_frame_and_icon_are_left_out_of_screenshots():
    assert "left out of screenshots on purpose" in INSTRUCTIONS


@pytest.mark.parametrize("tool,args", [
    ("key", {"combo": "a", "hold_ms": -5}),
    ("key", {"combo": "a", "hold_ms": 60_001}),
    ("key", {"combo": "a", "repeat": 0}),
    ("key", {"combo": "a", "repeat": 100, "hold_ms": 1000}),  # 100 s in total
    ("click", {"x": 1, "y": 1, "count": 0}),
    ("mouse_move", {"x": 1, "y": 1, "duration_ms": 600_000}),
    ("drag", {"x1": 1, "y1": 1, "x2": 5, "y2": 5, "duration_ms": -1}),
    ("gesture", {"kind": "pinch", "amount": 0.5, "duration_ms": 600_000}),
    ("type_text", {"text": "a" * 200, "interval_ms": 1000}),  # 200 s in total
])
async def test_out_of_range_timings_are_rejected_before_any_input(server, fake, tool, args):
    async with Client(server) as c:
        r = await c.call_tool(tool, {**args, "screenshot": False})
    assert r.is_error
    inputs = ("key", "mouse_button", "mouse_move", "gesture", "type_unicode")
    assert not [call for call in fake.calls if call[0] in inputs]


async def test_region_screenshot_keeps_the_density_and_takes_clicks(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("screenshot", {"region": [100, 100, 400, 200]})
        await c.call_tool("click", {"x": 0, "y": 0, "screenshot": False})
    assert text(r).startswith("region (100,100,400,200) of display 1, image 400x200")
    press = next(x for x in fake.calls if x[0] == "mouse_button")
    assert press[3:5] == pytest.approx((100 * 1728 / 1333, 100 * 1117 / 862))


async def test_high_detail_region_is_a_sharper_png(server):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("screenshot", {"region": [100, 100, 400, 200], "detail": "high"})
    assert "image 1037x518" in text(r) and r.content[1].mime_type == "image/png"


async def test_after_an_action_in_a_frame_the_screenshot_is_the_whole_display(server, runtime):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"region": [100, 100, 400, 200]})
        r = await c.call_tool("click", {"x": 10, "y": 10})
        plain = await c.call_tool("screenshot", {})
    assert r.content[1].text.startswith('display 1 "Built-in", image 1333x862')
    assert runtime.last_target == 1 and text(plain).startswith("display 1 ")


async def test_sequence_screenshot_after_a_frame_shows_the_display(server):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"region": [100, 100, 400, 200]})
        r = await c.call_tool("run_sequence", {"steps": [{"action": "screenshot"}],
                                               "screenshot": False})
    assert not r.is_error and any('display 1 "Built-in"' in getattr(p, "text", "")
                                  for p in r.content)


async def test_click_in_the_gap_of_a_frame_is_refused(tmp_path):
    fake = FakeBackend([MAIN, EXT_RIGHT])  # 1117 and 1692 pt tall: a gap under MAIN
    server, rt = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": "all"})
        everything = rt.last_space["all"]
        x0, y0 = everything.from_global(1600, 1000)  # MAIN's corner and EXT_RIGHT's edge
        x1, y1 = everything.from_global(2000, 1300)
        await c.call_tool("screenshot", {"display": "all", "region": [x0, y0, x1 - x0, y1 - y0]})
        x, y = rt.last_space["frame"].from_global(1700, 1150)  # below MAIN, left of EXT_RIGHT
        r = await c.call_tool("click", {"x": x, "y": y, "screenshot": False})
    assert r.is_error and "not on any display" in text(r)


async def test_layout_change_after_a_frame_rejects_the_click(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"region": [100, 100, 400, 200]})
        fake.set_displays([MAIN])
        r = await c.call_tool("click", {"x": 10, "y": 10, "screenshot": False})
    assert r.is_error and "layout changed" in text(r)


@pytest.mark.parametrize("args, message", [
    ({"window": "w1", "display": 1}, "window"),
    ({"window": "w1", "region": [0, 0, 10, 10]}, "window"),
    ({"region": [10, 10, 0, 5]}, "region"),
    ({"region": [10, 10, 5]}, "region"),
    ({"region": [2000, 10, 10, 10]}, "outside"),
])
async def test_bad_screenshot_arguments_are_errors(server, args, message):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("screenshot", args)
    assert r.is_error and message in text(r)


async def test_instructions_explain_window_and_region_screenshots():
    assert 'detail="high"' in INSTRUCTIONS and "zoom" not in INSTRUCTIONS
    assert "pass display=N" in INSTRUCTIONS


async def test_list_displays_text(server):
    async with Client(server) as c:
        r = await c.call_tool("list_displays", {})
    lines = text(r).splitlines()
    assert lines[0].startswith('1: "Built-in" 3456x2234px') and "primary" in lines[0]
    assert lines[1].startswith('2: "Ext" 6016x3384px, origin (-3008,-500)')


async def test_list_displays_shows_the_camera_notch_in_screenshot_pixels(fake, tmp_path):
    notched = dataclasses.replace(MAIN, notch=Rect(772, 0, 184, 33))
    fake.set_displays([notched])
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("list_displays", {})
    # screenshots of 1728x1117 pt at scale 2 are 1333x862: x scales by 1333/1728
    assert "camera notch in the menu bar at x 596-737" in text(r)


async def test_instructions_explain_menus_and_the_notch():
    assert "clicking the title of the open menu closes it" in INSTRUCTIONS
    assert "camera notch" in INSTRUCTIONS


async def test_check_setup_opens_missing_settings(server, fake):
    fake.granted["screen_recording"] = False
    async with Client(server) as c:
        r = await c.call_tool("check_setup", {})
    assert "screen_recording: missing" in text(r)
    assert ("open_permission_settings", "screen_recording") in fake.calls
    assert "Fake backend: nothing to set up." in text(r)  # how to grant it


async def test_check_setup_does_not_claim_a_settings_page_that_did_not_open(server, fake):
    fake.granted["screen_recording"] = False
    fake.open_permission_settings = lambda name: False
    async with Client(server) as c:
        r = await c.call_tool("check_setup", {})
    assert "screen_recording: missing" in text(r)
    assert "opened the settings page" not in text(r)


async def test_check_setup_says_when_it_opened_a_settings_page(server, fake):
    fake.granted["screen_recording"] = False
    async with Client(server) as c:
        r = await c.call_tool("check_setup", {})
    assert "opened the settings page for screen_recording" in text(r)


async def test_check_setup_gives_no_setup_hints_when_everything_is_granted(server):
    async with Client(server) as c:
        r = await c.call_tool("check_setup", {})
    assert "accessibility: granted" in text(r)
    assert "nothing to set up" not in text(r)


async def test_held_key_released_by_release_all(server, runtime):
    async with Client(server) as c:
        await c.call_tool("key_down", {"combo": "shift"})
        assert runtime.held.held() == ["key:shift"]
        r = await c.call_tool("release_all", {})
    assert "key:shift" in text(r) and runtime.held.held() == []


class AnimatedFake(FakeBackend):
    """The screen changes colour on each capture for `moving` captures, then holds."""

    def __init__(self, moving: int):
        super().__init__([MAIN])
        self.moving = moving
        self.captures = 0

    def capture(self, display):
        self.captures += 1
        step = min(self.captures, self.moving + 1)
        return PILImage.new("RGB", display.pixel_size, (0, step * 50 % 250, 0))


async def test_action_screenshot_waits_for_the_screen_to_stop_changing(tmp_path):
    import base64

    fake = AnimatedFake(moving=3)
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("mouse_move", {"x": 10, "y": 10})
    img = PILImage.open(io.BytesIO(base64.b64decode(r.content[2].data)))
    assert abs(img.getpixel((5, 5))[1] - 200) <= 6  # the settled frame, not a mid-animation one
    assert fake.captures >= 5  # 4 changing frames, then repeats for STILL_SPAN_S


class LateFake(FakeBackend):
    """The screen stays the same for `delay_s` after the mouse moves, then changes once."""

    def __init__(self, delay_s: float):
        super().__init__([MAIN])
        self.delay_s = delay_s
        self.moved_at: float | None = None

    def mouse_move(self, gx, gy, drag_button=None):
        super().mouse_move(gx, gy, drag_button)
        self.moved_at = time.monotonic()

    def capture(self, display):
        late = self.moved_at is not None and time.monotonic() - self.moved_at >= self.delay_s
        return PILImage.new("RGB", display.pixel_size, (0, 200 if late else 0, 0))


async def test_settling_pauses_between_captures(tmp_path):
    fake = AnimatedFake(moving=0)  # still from the start
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("mouse_move", {"x": 10, "y": 10})
    assert not r.is_error and fake.captures <= 12  # not a capture loop for STILL_SPAN_S


async def test_action_screenshot_catches_a_change_that_starts_late(tmp_path):
    import base64

    fake = LateFake(delay_s=0.2)
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("mouse_move", {"x": 10, "y": 10})
    img = PILImage.open(io.BytesIO(base64.b64decode(r.content[2].data)))
    assert abs(img.getpixel((5, 5))[1] - 200) <= 6  # after the change, not before it


async def test_action_screenshot_gives_up_waiting_on_a_screen_that_never_settles(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(cua.server, "STILL_WAIT_S", 0.3)
    fake = AnimatedFake(moving=10_000)
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        start = time.monotonic()
        r = await c.call_tool("mouse_move", {"x": 10, "y": 10})
        elapsed = time.monotonic() - start
    assert "image" in r.content[1].text and fake.captures >= 2
    assert elapsed < 1.0


async def test_plain_screenshot_does_not_wait(tmp_path):
    fake = AnimatedFake(moving=10_000)
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        await c.call_tool("screenshot", {})
    assert fake.captures == 1


class NoCapture(FakeBackend):
    def capture(self, display):
        raise BackendError("Screen capture timed out; run check_setup.")


async def test_an_action_that_happened_is_not_reported_as_failed_when_its_screenshot_fails(
    tmp_path,
):
    fake = NoCapture([MAIN])
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("type_text", {"text": "hello"})
    assert not r.is_error
    assert text(r) == "Typed 5 characters."
    assert "screenshot failed: Screen capture timed out" in r.content[1].text
    assert ("type_unicode", "hello") in fake.calls


async def test_indicator_after_a_region_screenshot_marks_its_display(server, runtime):
    seen = []
    runtime.control.on_change = lambda state, display: seen.append((state, display))
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 2, "region": [10, 10, 200, 100]})
        await c.call_tool("key", {"combo": "a", "screenshot": False})
        await c.call_tool("type_text", {"text": "b", "screenshot": False})
    assert [d for s, d in seen if s == "active"] == [2, 2]


async def test_region_with_a_non_finite_number_is_an_error(server):
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"display": 1, "region": [float("nan"), 0, 10, 10]})
    assert r.is_error and "region" in text(r)


NOTES = WindowInfo("w7", "Notes", 42, "Ideas", Rect(100, 100, 800, 600))


async def test_window_screenshot_frames_the_window_and_takes_clicks(server, fake):
    fake.windows = [NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
        await c.call_tool("click", {"x": 0, "y": 0, "screenshot": False})
    assert text(r).startswith('window "Ideas" of Notes on display 1, image 617x463')
    assert "covered" not in text(r)
    assert next(x for x in fake.calls if x[0] == "mouse_button")[3:5] == (100, 100)


async def test_window_by_app_name_takes_its_front_window(server, fake):
    back = WindowInfo("w8", "Notes", 42, "Old", Rect(900, 100, 300, 200))
    fake.windows = [NOTES, back]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "notes"})
    assert text(r).startswith('window "Ideas" of Notes')


async def test_window_covered_by_another_says_so(server, fake):
    fake.windows = [WindowInfo("w1", "Finder", 9, "Home", Rect(500, 300, 400, 300)), NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
    assert 'partly covered by Finder "Home"' in text(r)


async def test_unknown_window_is_an_error(server, fake):
    fake.windows = [NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "Safari"})
    assert r.is_error and "call list_windows" in text(r)


async def test_window_off_every_display_is_an_error(server, fake):
    fake.windows = [WindowInfo("w9", "Ghost", 1, "Far", Rect(20000, 20000, 300, 200))]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w9"})
    assert r.is_error and "not on any display" in text(r)


async def test_instructions_say_which_pixels_actions_use_after_a_frame():
    assert "never of a window or region" in INSTRUCTIONS
    assert "cursor_position" in INSTRUCTIONS and "display pixels again" in INSTRUCTIONS


async def test_frame_captions_say_actions_use_their_pixels(server, fake):
    fake.windows = [NOTES]
    async with Client(server) as c:
        w = await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("screenshot", {"display": 1, "region": [10, 10, 100, 100]})
    for shot in (w, r):
        assert text(shot).endswith("actions without display use this image's pixels")


async def test_a_region_after_a_region_of_all_displays_keeps_that_base(server, runtime):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": "all"})
        first = await c.call_tool("screenshot", {"region": [10, 300, 200, 100]})
        frame = runtime.last_space["frame"].region
        second = await c.call_tool("screenshot", {"region": [10, 300, 200, 100]})
    assert runtime.last_space["frame"].region == frame
    for shot in (first, second):
        assert text(shot).startswith("region (10,300,200,100) of all displays on display 2,")


async def test_a_region_after_a_window_is_in_pixels_of_its_display(server, fake):
    fake.windows = [NOTES]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("screenshot", {"region": [100, 100, 400, 200]})
    assert text(r).startswith("region (100,100,400,200) of display 1, image 400x200")


async def test_a_window_id_may_be_sent_as_a_number(server, fake):
    fake.windows = [dataclasses.replace(NOTES, id="7")]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": 7})
    assert not r.is_error and text(r).startswith('window "Ideas" of Notes')


async def test_any_tool_call_keeps_the_computer_awake(server, fake):
    async with Client(server) as c:
        await c.call_tool("cursor_position", {})
        r = await c.call_tool("screenshot", {"display": 9})
    assert r.is_error and fake.awake == [True]


NOTCHED = dataclasses.replace(MAIN, notch=Rect(772, 0, 184, 33))
UNDER_NOTCH = (666, 10)  # screenshot pixels: global (864, 13), the middle of the notch


@pytest.fixture
def notched(tmp_path):
    fake = FakeBackend([NOTCHED])
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    return server, fake


def _presses(fake):
    return [x for x in fake.calls if x[0] == "mouse_button"]


@pytest.mark.parametrize("tool,args", [
    ("click", {"x": UNDER_NOTCH[0], "y": UNDER_NOTCH[1]}),
    ("drag", {"x1": UNDER_NOTCH[0], "y1": UNDER_NOTCH[1], "x2": 100, "y2": 100}),
    ("run_sequence", {"steps": [{"action": "click", "x": UNDER_NOTCH[0], "y": UNDER_NOTCH[1]}]}),
    ("run_sequence", {"steps": [{"action": "move", "x": UNDER_NOTCH[0], "y": UNDER_NOTCH[1]},
                                {"action": "mouse_down"}, {"action": "mouse_up"}]}),
])
async def test_pressing_under_the_camera_notch_is_refused(notched, tool, args):
    server, fake = notched
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool(tool, {**args, "screenshot": False})
    assert r.is_error and "camera notch" in text(r) and not _presses(fake)


@pytest.mark.parametrize("tool", ["click", "mouse_down"])
async def test_pressing_with_the_cursor_under_the_notch_is_refused(notched, tool):
    server, fake = notched
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        moved = await c.call_tool("mouse_move", {"x": UNDER_NOTCH[0], "y": UNDER_NOTCH[1],
                                                 "screenshot": False})
        r = await c.call_tool(tool, {"screenshot": False} if tool == "click" else {})
    assert not moved.is_error  # pointing there is harmless
    assert r.is_error and "camera notch" in text(r) and not _presses(fake)


async def test_a_drag_may_end_under_the_notch(notched):
    """Dropping at the top edge (a window to fill the screen) is fine: no menu pushes it."""
    server, fake = notched
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("drag", {"x1": 600, "y1": 400, "x2": UNDER_NOTCH[0],
                                       "y2": UNDER_NOTCH[1], "screenshot": False})
    assert not r.is_error and _presses(fake)


async def test_clicking_beside_the_notch_works(notched):
    server, fake = notched
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("click", {"x": 760, "y": 10, "screenshot": False})
    assert not r.is_error and _presses(fake)


async def test_click_element_never_falls_back_to_a_click_under_the_notch(notched):
    server, fake = notched
    fake.elements = [UIElement("e1", "AXMenuBarItem", "Wi-Fi", "", True, False,
                               Rect(850, 2, 28, 24))]

    def broken(element_id):
        raise Unsupported("press not supported")

    fake.ui_press = broken
    async with Client(server) as c:
        await c.call_tool("ui_tree", {})
        r = await c.call_tool("click_element", {"element_id": "e1", "screenshot": False})
    assert r.is_error and "camera notch" in text(r) and not _presses(fake)


@pytest.mark.parametrize("tool,args", [
    ("screenshot", {}), ("screenshot", {"display": "all"}),
    ("screenshot", {"region": [0, 0, 10, 10]}), ("click", {"x": 1, "y": 1}),
])
async def test_without_an_active_display_tools_say_it_may_be_asleep(server, fake, tool, args):
    fake.set_displays([])
    async with Client(server) as c:
        r = await c.call_tool(tool, args)
    assert r.is_error and "No display is active" in text(r)


# --- deferred minors: screenshots ------------------------------------------------------


async def test_a_region_crossing_the_edge_is_clipped_to_the_screenshot(server):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("screenshot", {"region": [1200, 700, 200, 200]})
        left = await c.call_tool("screenshot", {"display": 1, "region": [-50, 10, 100, 100]})
    assert text(r).startswith("region (1200,700,133,162) of display 1, image 133x162")
    assert "clipped" in text(r)
    assert text(left).startswith("region (0,10,50,100) of display 1")


async def test_a_region_clipped_at_a_gap_says_what_it_shows(tmp_path):
    fake = FakeBackend([MAIN, EXT_RIGHT])
    server, rt = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": "all"})
        everything = rt.last_space["all"]
        x0, y0 = everything.from_global(1500, 1000)
        x1, y1 = everything.from_global(1700, 1300)  # below MAIN: only MAIN is touched
        r = await c.call_tool("screenshot", {"region": [x0, y0, x1 - x0, y1 - y0]})
    _, bottom = everything.from_global(1700, 1117)
    assert text(r).startswith(
        f"region ({round(x0)},{round(y0)},{round(x1 - x0)},{round(bottom - y0)}) of all displays")
    assert "clipped" in text(r)


async def test_after_a_click_in_a_frame_the_screenshot_shows_where_it_landed(server, fake, runtime):
    fake.windows = [WindowInfo("w7", "Notes", 42, "Ideas", Rect(-300, 100, 800, 600))]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})  # home: display 1 (its centre)
        x, y = runtime.last_space["frame"].from_global(-100, 300)  # on display 2
        r = await c.call_tool("click", {"x": x, "y": y})
    assert r.content[1].text.startswith('display 2 "Ext"')


async def test_region_schema_asks_for_four_numbers(server):
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    region = tools["screenshot"].input_schema["properties"]["region"]
    array = next(s for s in region.get("anyOf", [region]) if s.get("type") == "array")
    assert array["minItems"] == 4 and array["maxItems"] == 4


async def test_a_window_under_a_bigger_one_is_covered_not_partly(server, fake):
    fake.windows = [WindowInfo("w1", "Finder", 9, "Home", Rect(50, 50, 1000, 800)), NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
    assert 'covered by Finder "Home"' in text(r) and "partly" not in text(r)


async def test_a_window_over_only_the_offscreen_part_does_not_cover(server, fake):
    fake.windows = [WindowInfo("w1", "Finder", 9, "Home", Rect(1800, 100, 300, 300)),
                    WindowInfo("w7", "Notes", 42, "Ideas", Rect(1600, 100, 400, 300))]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
    assert not r.is_error and "covered" not in text(r)


async def test_screenshot_after_its_display_is_unplugged_shows_display_1(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 2})
        fake.set_displays([MAIN])
        r = await c.call_tool("screenshot", {})
    assert not r.is_error and text(r).startswith("display 1 ")
    assert "display 2 is no longer connected" in text(r)


async def test_a_too_large_high_detail_png_is_sent_as_jpeg(server, monkeypatch):
    monkeypatch.setattr(cua.server, "MAX_PNG_BYTES", 100)
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"display": 1, "region": [0, 0, 300, 200],
                                             "detail": "high"})
    assert r.content[1].mime_type == "image/jpeg"


async def test_a_click_at_the_cursor_in_a_frame_shows_its_display(server, fake):
    fake.windows = [WindowInfo("w7", "Notes", 42, "Ideas", Rect(-1000, 100, 400, 300))]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        await c.call_tool("mouse_move", {"x": 10, "y": 10, "screenshot": False})
        r = await c.call_tool("click", {})
    assert r.content[1].text.startswith('display 2 "Ext"')


async def test_scroll_in_a_region_takes_its_pixels(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1, "region": [100, 100, 400, 200]})
        await c.call_tool("scroll", {"x": 0, "y": 0, "direction": "down", "screenshot": False})
    scroll = next(x for x in fake.calls if x[0] == "scroll")
    assert scroll[1:3] == pytest.approx((100 * 1728 / 1333, 100 * 1117 / 862))


async def test_plain_screenshot_after_a_window_shows_its_display(server, fake):
    fake.windows = [WindowInfo("w7", "Notes", 42, "Ideas", Rect(-1000, 100, 400, 300))]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("screenshot", {})
    assert text(r).startswith('display 2 "Ext"')


# --- deferred minors: windows, input, apps ---------------------------------------------


async def test_focus_window_takes_a_numeric_id(server, fake):
    fake.windows = [dataclasses.replace(NOTES, id="7")]
    async with Client(server) as c:
        r = await c.call_tool("focus_window", {"window_id": 7, "screenshot": False})
    assert not r.is_error and ("focus_window", "7") in fake.calls


@pytest.mark.parametrize("tool,args", [
    ("click", {"x": 10}), ("click", {"y": 10}),
    ("gesture", {"kind": "pinch", "amount": 0.5, "y": 10}),
])
async def test_half_a_point_is_an_error_not_a_press_at_the_cursor(server, fake, tool, args):
    async with Client(server) as c:
        r = await c.call_tool(tool, {**args, "screenshot": False})
    assert r.is_error and "both x and y" in text(r)
    assert not [x for x in fake.calls if x[0] in ("mouse_button", "gesture")]


# --- deferred minors: server robustness ----------------------------------------------


class StuckFake(FakeBackend):
    """Pressing "a" hangs until the test lets it go."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.pressing = threading.Event()
        self.let_go = threading.Event()

    def key(self, name, down):
        if name == "a" and down:
            self.pressing.set()
            self.let_go.wait(10)
        super().key(name, down)


async def test_release_all_does_not_wait_for_a_running_action(tmp_path):
    fake = StuckFake([MAIN, EXT_LEFT])
    server, rt = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        await c.call_tool("key_down", {"combo": "shift"})
        async with anyio.create_task_group() as tg:
            tg.start_soon(c.call_tool, "key", {"combo": "a", "screenshot": False})
            try:
                assert await anyio.to_thread.run_sync(fake.pressing.wait, 5)
                with anyio.fail_after(2):
                    r = await c.call_tool("release_all", {})
            finally:
                fake.let_go.set()
    assert "key:shift" in text(r) and rt.held.held() == []
    assert ("key", "shift", False) in fake.calls


async def test_a_view_only_server_still_refuses_release_all(fake, tmp_path):
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path), observer=True)
    async with Client(server) as c:
        r = await c.call_tool("release_all", {})
    assert r.is_error and "Another agent session" in text(r)


async def test_record_audio_returns_clip_summary_and_respects_stop(server, runtime, fake):
    async with Client(server) as c:
        r = await c.call_tool("record_audio", {"duration_s": 2.0, "source": "system"})
        assert not r.is_error
        body = text(r)
        assert "2.0s" in body and "Fake Loopback" in body and ".wav" in body
        runtime.control.stop("hotkey")
        stopped = await c.call_tool("record_audio", {"duration_s": 1.0})
        assert stopped.is_error and "Stopped by the user" in text(stopped)


async def test_record_audio_takes_control_and_shows_it(fake, tmp_path):
    # on Windows the tray icon and the stop hotkey come with control
    asked, states = [], []
    record = fake.record_audio
    fake.record_audio = lambda *a, **k: states.append(rt.control.state) or record(*a, **k)
    server, rt = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path),
                              take_control=lambda: asked.append("take") or True)
    async with Client(server) as c:
        assert not (await c.call_tool("record_audio", {"source": "mic"})).is_error
    assert asked == ["take"] and states == ["active"]


async def test_record_audio_is_refused_while_another_session_controls(fake, tmp_path):
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path),
                             take_control=lambda: False)
    async with Client(server) as c:
        r = await c.call_tool("record_audio", {"source": "mic"})
    assert r.is_error and "Another agent session" in text(r)
    assert not [call for call in fake.calls if call[0] == "record_audio"]


async def test_the_stop_hotkey_ends_a_recording(fake, tmp_path):
    def slow(duration_s, source, device, *, check):
        rt.control.stop("hotkey")  # the user presses it while this records
        check()
        raise AssertionError("still recording")

    fake.record_audio = slow
    server, rt = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("record_audio", {"source": "mic", "duration_s": 60})
    assert r.is_error and "Stopped by the user" in text(r)


async def test_a_recording_shorter_than_asked_says_so(fake, tmp_path):
    record = fake.record_audio
    fake.record_audio = lambda *a, **k: dataclasses.replace(record(*a, **k), duration_s=0.9)
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("record_audio", {"duration_s": 4.0})
    assert text(r).startswith("Recorded 0.9s of 4.0s (system")


async def test_an_error_of_the_system_reaches_the_agent_and_the_log(fake, tmp_path):
    def broken(*args, **kwargs):
        raise OSError(-9999, "Unanticipated host error")

    fake.record_audio = broken
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        r = await c.call_tool("record_audio", {})
    assert r.is_error and "Unanticipated host error" in text(r)
    assert "-> ERROR: " in (tmp_path / "actions.log").read_text(encoding="utf-8")


async def test_a_backend_that_cannot_record_offers_no_record_audio(fake, tmp_path):
    fake.record_audio = None  # the macOS backend has none
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == EXPECTED_TOOL_NAMES - {"record_audio"}


# --- final review fixes ---------------------------------------------------------------


async def test_type_text_says_a_newline_presses_return(server):
    async with Client(server) as c:
        tool = next(t for t in (await c.list_tools()).tools if t.name == "type_text")
    assert "Return" in tool.description and "shift+enter" in tool.description


async def test_an_action_after_its_display_was_unplugged_is_not_reported_failed(server, fake):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 2})
        fake.set_displays([MAIN])
        r = await c.call_tool("type_text", {"text": "hi"})
    assert not r.is_error, text(r)
    assert r.content[1].text.startswith('display 1 "Built-in"')


# --- hand-back: the Claude window comes forward when the agent needs the user -----------


def handback_settings(tmp_path):
    return Settings("ctrl+alt+esc", 30.0, 0, tmp_path, session_id="s1",
                    handback_dir=tmp_path / "hb")


async def test_actions_mark_the_session_and_views_do_not(fake, tmp_path):
    server, _ = build_server(fake, handback_settings(tmp_path))
    marker = tmp_path / "hb" / "s1.json"
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        assert not marker.exists()
        await c.call_tool("click", {"x": 10, "y": 10, "screenshot": False})
    assert json.loads(marker.read_text()) == {"host_pid": 1000, "restore_pid": None}


async def test_the_next_call_returns_the_app_a_prompt_took_the_front_from(fake, tmp_path):
    server, _ = build_server(fake, handback_settings(tmp_path))
    (tmp_path / "hb").mkdir()
    (tmp_path / "hb" / "s1.json").write_text(json.dumps({"host_pid": 1000, "restore_pid": 77}))
    fake.front = 1000
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"display": 1})
    assert not r.is_error and ("activate_app", 77) in fake.calls


async def test_no_app_is_brought_back_while_the_user_has_stopped_the_agent(fake, tmp_path):
    server, rt = build_server(fake, handback_settings(tmp_path))
    (tmp_path / "hb").mkdir()
    (tmp_path / "hb" / "s1.json").write_text(json.dumps({"host_pid": 1000, "restore_pid": 77}))
    fake.front = 1000
    rt.control.stop("hotkey")
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
    assert ("activate_app", 77) not in fake.calls


async def test_a_view_only_server_never_marks(fake, tmp_path):
    server, _ = build_server(fake, handback_settings(tmp_path), observer=True)
    async with Client(server) as c:
        r = await c.call_tool("click", {"x": 10, "y": 10, "screenshot": False})
    assert r.is_error and not (tmp_path / "hb").exists()


def test_windows_instructions():
    text = " ".join(instructions("win32").split())
    for part in ("cmd is the Windows key", "ctrl+c", "tray", "administrator",
                 'list_windows shows the exe name in brackets', 'target="notepad"'):
        assert part in text
    for part in ("notch", "menu bar icon", "not with cmd"):
        assert part not in text


def test_mac_instructions_unchanged():
    assert instructions("darwin") == INSTRUCTIONS
    assert instructions("fake") == INSTRUCTIONS
    # snapshot of the text as it was before it became platform-specific
    assert hashlib.sha256(INSTRUCTIONS.encode()).hexdigest() == (
        "f8ab8623aae67b0a4d8c290bc5921199db99630b5b4986240670129333ddcd9d"
    )
    assert "camera notch" in INSTRUCTIONS and "(not with cmd)" in INSTRUCTIONS


async def test_list_windows_shows_an_exe_name_that_differs_from_the_app_name(server, fake):
    """On a Russian Windows Notepad is "Блокнот"; its exe name works as a target too."""
    fake.windows = [
        WindowInfo("10", "Блокнот", 7, "a.txt", Rect(100, 100, 600, 400), exe="notepad"),
        WindowInfo("11", "Notepad", 8, "b.txt", Rect(100, 100, 600, 400), exe="notepad"),
        WindowInfo("12", "Finder", 9, "Documents", Rect(100, 100, 600, 400)),  # as on a Mac
    ]
    async with Client(server) as c:
        rows = text(await c.call_tool("list_windows", {})).splitlines()
    assert [row.split(" — ")[0] for row in rows] == ["10 Блокнот (notepad)", "11 Notepad",
                                                     "12 Finder"]
    assert rows[2].startswith('12 Finder — "Documents" display 1 (')  # the Mac's row as before


async def test_gesture_description_covers_windows(server):
    async with Client(server) as c:
        tool = next(t for t in (await c.list_tools()).tools if t.name == "gesture")
    assert "Windows" in tool.description and "pinch" in tool.description
