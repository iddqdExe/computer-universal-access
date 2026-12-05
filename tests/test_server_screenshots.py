"""Screenshot scale and the window kept after actions (group E)."""

import re

import pytest
from mcp.client import Client

from cua.config import Settings
from cua.core.backend import WindowInfo
from cua.core.geometry import Rect
from cua.fake import FakeBackend
from cua.server import build_server
from tests.core.conftest import EXT_LEFT, MAIN

pytestmark = pytest.mark.anyio

NOTES = WindowInfo("w7", "Notes", 42, "Ideas", Rect(100, 100, 800, 600))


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


def numbers(s):
    return [int(n) for n in re.findall(r"-?\d+", s)]


# --- scale ----------------------------------------------------------------------------


async def test_screenshot_scale_halves_the_image_and_keeps_clicks_true(server, fake):
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"display": 1, "scale": 0.5})
        await c.call_tool("click", {"x": 333, "y": 215.5, "screenshot": False})
    assert text(r).startswith('display 1 "Built-in", image 666x431 (scale 0.5), ')
    press = next(x for x in fake.calls if x[0] == "mouse_button")
    assert press[3:5] == pytest.approx((864, 558.5))


async def test_all_displays_scale(server):
    async with Client(server) as c:
        full = await c.call_tool("screenshot", {"display": "all"})
        half = await c.call_tool("screenshot", {"display": "all", "scale": 0.5})
    w = numbers(text(full).split("image ")[1])[0]
    assert f"image {w // 2}x" in text(half) and "(scale 0.5)" in text(half)


async def test_the_screenshot_after_an_action_keeps_the_scale(server):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1, "scale": 0.5})
        r = await c.call_tool("click", {"x": 10, "y": 10})
    assert r.content[1].text.startswith('display 1 "Built-in", image 666x431 (scale 0.5)')


async def test_a_new_screenshot_without_scale_resets_it(server):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1, "scale": 0.5})
        r = await c.call_tool("screenshot", {"display": 1})
    assert "image 1333x862, " in text(r) and "scale" not in text(r)


async def test_reported_coordinates_follow_the_display_scale(server, fake):
    fake.windows = [NOTES]
    fake.mouse_move(864, 558.5)
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        full_rows = text(await c.call_tool("list_windows", {}))
        full_cursor = text(await c.call_tool("cursor_position", {}))
        await c.call_tool("screenshot", {"display": 1, "scale": 0.5})
        half_rows = text(await c.call_tool("list_windows", {}))
        half_cursor = text(await c.call_tool("cursor_position", {}))
    for full, half in ((full_rows, half_rows), (full_cursor, half_cursor)):
        pairs = list(zip(numbers(full)[-4:], numbers(half)[-4:], strict=False))
        assert pairs and all(abs(f / 2 - h) <= 1 for f, h in pairs)


async def test_reported_notch_follows_the_display_scale(tmp_path):
    notched = Rect(0, 0, 1728, 1117)
    fake = FakeBackend([MAIN.__class__(0, "1", "Built-in", notched, 2.0, True,
                                       Rect(780, 0, 168, 32))])
    server, _ = build_server(fake, Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    async with Client(server) as c:
        full = text(await c.call_tool("list_displays", {}))
        await c.call_tool("screenshot", {"display": 1, "scale": 0.5})
        half = text(await c.call_tool("list_displays", {}))
    f0, f1 = numbers(full.split("at x ")[1])[:2]
    h0, h1 = numbers(half.split("at x ")[1])[:2]
    assert abs(f0 / 2 - h0) <= 1 and abs(f1 / 2 - h1) <= 1


@pytest.mark.parametrize("scale", [0.2, 1.5])
async def test_scale_out_of_range_is_refused(server, scale):
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"display": 1, "scale": scale})
    assert r.is_error and f"scale must be between 0.25 and 1.0, got {scale:g}." in text(r)


async def test_scale_with_high_detail_is_refused(server):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        r = await c.call_tool("screenshot", {"region": [0, 0, 100, 100], "detail": "high",
                                             "scale": 0.5})
    assert r.is_error and 'Pass scale or detail="high", not both.' in text(r)


async def test_a_scaled_window_screenshot_halves_its_density(server, fake):
    fake.windows = [NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7", "scale": 0.5})
        await c.call_tool("click", {"x": 0, "y": 0, "screenshot": False})
    assert text(r).startswith('window "Ideas" of Notes on display 1, image 309x231 (scale 0.5)')
    assert next(x for x in fake.calls if x[0] == "mouse_button")[3:5] == (100, 100)


# --- the window kept after actions ----------------------------------------------------

WINDOW = 'window "Ideas" of Notes on display 1, image 617x463'
GONE = "the window shown last is gone, so this shows the whole display"


def caption(result):
    """The caption of the screenshot an action returned."""
    return result.content[1].text


@pytest.fixture
def notes(fake):
    fake.windows = [NOTES]
    fake.front = 42
    return fake


@pytest.mark.parametrize("tool, args", [
    ("click", {"x": 10, "y": 10}),
    ("key", {"combo": "a"}),
    ("type_text", {"text": "x"}),
    ("wait", {"ms": 0}),
    ("scroll", {"x": 10, "y": 10, "direction": "down"}),
])
async def test_actions_after_a_window_screenshot_show_the_window_again(
    server, runtime, notes, tool, args
):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool(tool, args)
    assert not r.is_error and caption(r).startswith(WINDOW)
    assert caption(r).endswith("actions without display use this image's pixels")
    assert runtime.last_target == "frame"


async def test_window_mode_keeps_clicks_in_window_pixels(server, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        await c.call_tool("click", {"x": 0, "y": 0})
        await c.call_tool("click", {"x": 0, "y": 0, "screenshot": False})
    presses = [x[3:5] for x in notes.calls if x[0] == "mouse_button" and x[2]]
    assert presses == [(100, 100), (100, 100)]


async def test_window_mode_follows_a_moved_window(server, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows = [WindowInfo("w7", "Notes", 42, "Ideas", Rect(300, 200, 800, 600))]
        r = await c.call_tool("key", {"combo": "a"})
        await c.call_tool("click", {"x": 308.5, "y": 231.5, "screenshot": False})
    assert caption(r).startswith(WINDOW)
    press = next(x for x in notes.calls if x[0] == "mouse_button")
    assert press[3:5] == pytest.approx((700, 500), abs=1)


async def test_a_gone_window_ends_window_mode(server, runtime, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows = []
        r = await c.call_tool("key", {"combo": "cmd+w"})
        again = await c.call_tool("key", {"combo": "a"})
    assert caption(r).startswith('display 1 "Built-in", image 1333x862') and GONE in caption(r)
    assert runtime.last_target == 1 and GONE not in caption(again)


async def test_a_new_front_window_ends_window_mode(server, notes):
    new = WindowInfo("w8", "Notes", 42, "Untitled", Rect(-1000, 100, 500, 400))  # display 2
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows = [new, NOTES]
        r = await c.call_tool("key", {"combo": "cmd+n"})
    assert caption(r).startswith('display 2 "Ext"')
    assert 'Notes "Untitled" is now in front, so this shows the whole display' in caption(r)


async def test_another_app_in_front_ends_window_mode(server, notes):
    finder = WindowInfo("w1", "Finder", 9, "Home", Rect(500, 300, 400, 300))
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows, notes.front = [finder, NOTES], 9
        r = await c.call_tool("key", {"combo": "cmd+tab"})
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows, notes.front = [NOTES], 77  # an app without a window
        bare = await c.call_tool("key", {"combo": "cmd+tab"})
    assert caption(r).startswith('display 1 "Built-in"') and 'Finder "Home" is now in front' \
        in caption(r)
    assert caption(bare).startswith('display 1 "Built-in"') and "is now in front" in caption(bare)


async def test_a_sheet_of_the_window_keeps_window_mode(server, notes):
    sheet = WindowInfo("w9", "Notes", 42, "Save", Rect(250, 130, 500, 250))
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows = [sheet, NOTES]
        r = await c.call_tool("key", {"combo": "cmd+s"})
    assert caption(r).startswith(WINDOW)


async def test_screenshot_display_shows_the_whole_display(server, runtime, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("click", {"x": 10, "y": 10, "screenshot": "display"})
    assert caption(r).startswith('display 1 "Built-in", image 1333x862')
    assert runtime.last_target == 1


async def test_explicit_display_coordinates_show_the_display(server, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("click", {"x": 100, "y": 100, "display": 1})
    assert caption(r).startswith('display 1 "Built-in"')


async def test_a_plain_screenshot_after_a_window_shows_the_window(server, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("screenshot", {})
        notes.windows = []
        gone = await c.call_tool("screenshot", {})
    assert text(r).startswith(WINDOW)
    assert text(gone).startswith('display 1 "Built-in"') and GONE in text(gone)


async def test_a_sequence_shows_the_window(server, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("run_sequence", {"steps": [{"action": "screenshot"}]})
    captions = [p.text for p in r.content if getattr(p, "text", None)]
    assert sum(t.startswith(WINDOW) for t in captions) == 2  # the step and the final one


async def test_a_region_stays_one_off(server, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        await c.call_tool("screenshot", {"display": 1, "region": [100, 100, 400, 200]})
        r = await c.call_tool("key", {"combo": "a"})
    assert caption(r).startswith('display 1 "Built-in"')


async def test_window_mode_keeps_detail_and_scale(server, notes):
    async with Client(server) as c:
        sharp = await c.call_tool("screenshot", {"window": "w7", "detail": "high"})
        r = await c.call_tool("key", {"combo": "a"})
        await c.call_tool("screenshot", {"window": "w7", "scale": 0.5})
        small = await c.call_tool("key", {"combo": "a"})
    size = text(sharp).split(", ")[1]
    assert size in caption(r) and r.content[2].mime_type == "image/png"
    assert "image 309x231 (scale 0.5)" in caption(small)


async def test_click_element_in_window_mode_shows_the_window(server, notes):
    from cua.core.backend import UIElement

    notes.elements = [UIElement("e1", "AXButton", "OK", "", True, False, Rect(200, 200, 60, 20))]
    async with Client(server) as c:
        await c.call_tool("ui_tree", {})
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("click_element", {"element_id": "e1"})
    assert caption(r).startswith(WINDOW)


async def test_window_mode_reports_the_action_when_the_screenshot_fails(server, notes,
                                                                        monkeypatch):
    from cua.core.backend import BackendError

    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})

        def broken(display):
            raise BackendError("capture failed")

        monkeypatch.setattr(notes, "capture", broken)
        r = await c.call_tool("key", {"combo": "a"})
    assert not r.is_error and text(r).startswith("Pressed a")
    assert caption(r).startswith("screenshot failed: capture failed")


async def test_instructions_describe_window_mode():
    from cua.server import INSTRUCTIONS

    flat = " ".join(INSTRUCTIONS.split())
    assert 'screenshot="display"' in flat and "shows that window again" in flat
    assert "Working in one window" in flat and "keep showing it" in flat
    assert "scale=0.5" in flat


# --- final review fixes -----------------------------------------------------------------


async def test_a_window_closing_during_the_screenshot_never_fails_the_action(server, runtime,
                                                                              notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        real = notes.list_windows
        seen = []

        def closing():
            seen.append(1)
            return real() if len(seen) == 1 else []  # gone right after it was found

        notes.list_windows = closing
        r = await c.call_tool("key", {"combo": "a"})
    assert not r.is_error and text(r).startswith("Pressed a")


async def test_any_screenshot_error_after_an_action_is_reported_not_raised(server, runtime,
                                                                           notes, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError

    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})

        def broken(landed, settle):
            raise ToolError("No window")

        monkeypatch.setattr(runtime, "window_again", broken)
        r = await c.call_tool("key", {"combo": "a"})
    assert not r.is_error and text(r).startswith("Pressed a")
    assert caption(r).startswith("screenshot failed: No window")


async def test_a_failed_or_refused_screenshot_keeps_the_scale(server, runtime, fake,
                                                              monkeypatch):
    from cua.core.backend import BackendError

    fake.windows = [NOTES]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"display": 1})
        refused = await c.call_tool("screenshot", {"window": "w7", "display": 1,
                                                   "scale": 0.25})

        def broken(display):
            raise BackendError("capture failed")

        monkeypatch.setattr(fake, "capture", broken)
        failed = await c.call_tool("screenshot", {"display": 1, "scale": 0.5})
    assert refused.is_error and failed.is_error
    assert runtime.scales.get(1, 1.0) == 1.0 and runtime.scales.get("frame", 1.0) == 1.0


async def test_system_gestures_show_the_display_in_window_mode(server, notes):
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        r = await c.call_tool("gesture", {"kind": "mission_control"})
    assert caption(r).startswith('display 1 "Built-in"')


async def test_screenshot_description_mentions_window_mode(server):
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    flat = " ".join(tools["screenshot"].description.split())
    assert "after a window screenshot, that window again" in flat


# --- the frame widens to the window's menus and sheets ---------------------------------

WIDENED = "widened to show its menus or sheets that reach past the window"
MENU = WindowInfo("m1", "Notes", 42, "", Rect(400, 500, 200, 400), layer=101)  # y to 900


def frame_region(runtime):
    return runtime.last_space["frame"].region


async def test_a_menu_reaching_past_the_window_widens_the_frame(server, runtime, notes):
    notes.windows = [MENU, NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
        explicit = frame_region(runtime)
        again = await c.call_tool("key", {"combo": "down"})
    assert explicit == Rect(100, 100, 800, 800) == frame_region(runtime)
    assert text(r).startswith('window "Ideas" of Notes on display 1, image 617x617')
    assert WIDENED in text(r) and WIDENED in caption(again)


async def test_a_click_on_the_widened_part_lands_on_the_menu(server, notes):
    notes.windows = [MENU, NOTES]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        await c.call_tool("click", {"x": 400 * 617 / 800, "y": 750 * 617 / 800,
                                    "screenshot": False})
    press = next(x for x in notes.calls if x[0] == "mouse_button")
    assert press[3:5] == pytest.approx((500, 850), abs=1)


async def test_a_submenu_beside_the_menu_is_included(server, runtime, notes):
    submenu = WindowInfo("m2", "Notes", 42, "", Rect(602, 820, 250, 200), layer=101)
    notes.windows = [submenu, MENU, NOTES]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
    assert frame_region(runtime) == Rect(100, 100, 800, 920)


async def test_a_far_away_window_of_the_app_is_not_included(server, runtime, notes):
    status_item = WindowInfo("s1", "Notes", 42, "", Rect(1200, 0, 30, 24), layer=25)
    notes.windows = [status_item, NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
    assert frame_region(runtime) == NOTES.bounds and WIDENED not in text(r)


async def test_another_apps_menu_is_not_included(server, runtime, notes):
    finder_menu = WindowInfo("m3", "Finder", 9, "", Rect(400, 500, 200, 400), layer=101)
    notes.windows = [finder_menu, NOTES]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
    assert frame_region(runtime) == NOTES.bounds


async def test_a_wide_sheet_widens_the_frame(server, runtime, notes):
    sheet = WindowInfo("w9", "Notes", 42, "Save", Rect(50, 130, 900, 300))
    notes.windows = [sheet, NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
    assert frame_region(runtime) == Rect(50, 100, 900, 600) and WIDENED in text(r)


async def test_the_frame_shrinks_back_when_the_menu_closes(server, runtime, notes):
    notes.windows = [MENU, NOTES]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows = [NOTES]
        r = await c.call_tool("key", {"combo": "return"})
    assert frame_region(runtime) == NOTES.bounds
    assert caption(r).startswith(WINDOW) and WIDENED not in caption(r)


async def test_without_list_all_windows_sheets_still_widen_the_frame(server, runtime, notes,
                                                                     monkeypatch):
    from cua.core.backend import Unsupported

    def unsupported():
        raise Unsupported("not on this OS")

    monkeypatch.setattr(notes, "list_all_windows", unsupported)
    sheet = WindowInfo("w9", "Notes", 42, "Save", Rect(50, 130, 900, 300))
    notes.windows = [MENU, NOTES]
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        menu_only = frame_region(runtime)
        notes.windows = [sheet, MENU, NOTES]
        await c.call_tool("screenshot", {"window": "w7"})
    assert menu_only == NOTES.bounds and frame_region(runtime) == Rect(50, 100, 900, 600)


async def test_parts_are_not_reported_as_covering_the_window(server, notes):
    sheet = WindowInfo("w9", "Notes", 42, "Save", Rect(250, 130, 500, 250))
    finder = WindowInfo("w1", "Finder", 9, "Home", Rect(700, 600, 400, 300))
    notes.windows = [sheet, finder, NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
    assert 'partly covered by Finder "Home"' in text(r) and "Save" not in text(r)


async def test_instructions_mention_menus_past_the_window():
    from cua.server import INSTRUCTIONS

    assert "menus and sheets that reach past it" in " ".join(INSTRUCTIONS.split())


async def test_an_untitled_popup_of_the_app_keeps_window_mode_and_widens_it(server, runtime,
                                                                            notes):
    popup = WindowInfo("p1", "Notes", 42, "", Rect(150, 130, 600, 700))  # down to 830
    async with Client(server) as c:
        await c.call_tool("screenshot", {"window": "w7"})
        notes.windows = [popup, NOTES]
        r = await c.call_tool("type_text", {"text": "wiki"})
    assert caption(r).startswith('window "Ideas" of Notes') and "in front" not in caption(r)
    assert frame_region(runtime) == Rect(100, 100, 800, 730) and WIDENED in caption(r)


async def test_an_untitled_tooltip_is_not_reported_as_covering(server, notes):
    tip = WindowInfo("t1", "Notes", 42, "", Rect(300, 300, 200, 30))
    notes.windows = [tip, NOTES]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "w7"})
    assert "covered" not in text(r)
