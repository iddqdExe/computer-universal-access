"""Input lands where the agent aimed: activate-and-click, who got the input, the target check."""

import re
import time

import pytest
from mcp.client import Client

from cua.config import Settings
from cua.core import targeting
from cua.core.backend import UIElement, Unsupported, WindowInfo
from cua.core.geometry import Rect
from cua.fake import FakeBackend
from cua.server import INSTRUCTIONS, build_server
from tests.core.conftest import MAIN

pytestmark = pytest.mark.anyio

DOCS = WindowInfo("11", "Finder", 9, "Documents", Rect(100, 100, 600, 400))
NOTES = WindowInfo("21", "Notes", 42, "Ideas", Rect(800, 300, 600, 400))
IN_DOCS = (150, 150)
IN_NOTES = (900, 400)


@pytest.fixture
def fake():
    return FakeBackend([MAIN])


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


async def px(c, runtime, gx, gy):
    """Pixels of a display-1 screenshot for a global point."""
    if 1 not in runtime.last_space:
        await c.call_tool("screenshot", {"display": 1})
    x, y = runtime.last_space[1].from_global(gx, gy)
    return {"x": x, "y": y}


def calls(fake, name):
    return [i for i, c in enumerate(fake.calls) if c[0] == name]


def first_press(fake):
    return next(i for i, c in enumerate(fake.calls) if c[0] == "mouse_button" and c[2])


async def test_a_click_on_a_window_without_focus_raises_it_first(server, runtime, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS), "screenshot": False})
    assert text(r) == 'Clicked → Finder "Documents" (brought it to the front first).'
    assert fake.calls.index(("focus_window", "11")) < first_press(fake)


async def test_a_click_on_the_active_window_only_clicks(server, runtime, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS), "screenshot": False})
    assert text(r) == 'Clicked → Finder "Documents".'
    assert calls(fake, "focus_window") == []


async def test_a_double_click_in_a_background_window_raises_it_once(server, runtime, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS), "count": 2,
                                        "screenshot": False})
    assert not r.is_error
    assert len(calls(fake, "focus_window")) == 1
    assert len([c for c in fake.calls if c[0] == "mouse_button" and c[2]]) == 2


async def test_a_cmd_click_does_not_raise(server, runtime, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS), "modifiers": ["cmd"],
                                        "screenshot": False})
    assert text(r) == 'Clicked → Finder "Documents".'
    assert calls(fake, "focus_window") == []


async def test_drag_raises_the_window_under_the_press_point(server, runtime, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    async with Client(server) as c:
        a = await px(c, runtime, *IN_DOCS)
        b = await px(c, runtime, 400, 300)
        r = await c.call_tool("drag", {"x1": a["x"], "y1": a["y"], "x2": b["x"], "y2": b["y"],
                                       "screenshot": False})
    assert text(r).startswith('Dragged → Finder "Documents" (brought')
    assert fake.calls.index(("focus_window", "11")) < first_press(fake)


async def test_click_element_fallback_raises_the_window_first(server, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    fake.elements = [UIElement("e1", "AXButton", "OK", "", True, False, Rect(140, 140, 50, 20))]

    def broken(element_id):
        raise Unsupported("press not supported")

    fake.ui_press = broken
    async with Client(server) as c:
        await c.call_tool("ui_tree", {})
        r = await c.call_tool("click_element", {"element_id": "e1", "screenshot": False})
    assert '→ Finder "Documents"' in text(r)
    assert fake.calls.index(("focus_window", "11")) < first_press(fake)


async def test_click_element_through_accessibility_names_the_front_window(server, fake):
    fake.windows, fake.front = [DOCS], 9
    fake.elements = [UIElement("e1", "AXButton", "OK", "", True, False, Rect(140, 140, 50, 20))]
    async with Client(server) as c:
        await c.call_tool("ui_tree", {})
        r = await c.call_tool("click_element", {"element_id": "e1", "screenshot": False})
    assert text(r) == 'Pressed e1 → Finder "Documents".'


@pytest.mark.parametrize("tool, args, expected", [
    ("type_text", {"text": "hello"}, 'Typed 5 characters → Finder "Documents".'),
    ("key", {"combo": "cmd+v"}, 'Pressed cmd+v → Finder "Documents".'),
    ("key_down", {"combo": "shift"}, 'Holding shift → Finder "Documents".'),
    ("mouse_move_relative", {"dx": 5, "dy": 0}, 'Moved → Finder "Documents".'),
])
async def test_keyboard_actions_name_the_front_window(server, fake, tool, args, expected):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        if tool in ("type_text", "key"):
            args = {**args, "screenshot": False}
        r = await c.call_tool(tool, args)
        if tool == "key_down":
            released = await c.call_tool("key_up", {"combo": "shift"})
            assert text(released) == 'Released shift → Finder "Documents".'
    assert text(r) == expected


async def test_pointer_actions_name_the_window_under_the_point(server, runtime, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        p = await px(c, runtime, *IN_NOTES)
        moved = await c.call_tool("mouse_move", {**p, "screenshot": False})
        scrolled = await c.call_tool("scroll", {**p, "direction": "down", "screenshot": False})
        down = await c.call_tool("mouse_down", {})
        up = await c.call_tool("mouse_up", {})
        pinched = await c.call_tool("gesture", {"kind": "pinch", **p, "amount": 0.5,
                                                "screenshot": False})
    assert text(moved) == 'Moved → Notes "Ideas".'
    assert text(scrolled) == 'Scrolled → Notes "Ideas".'
    assert text(down) == 'left button down → Notes "Ideas".'
    assert text(up) == 'left button up → Notes "Ideas".'
    assert text(pinched) == 'pinch done → Notes "Ideas".'
    assert calls(fake, "focus_window") == []


async def test_nothing_is_named_when_the_front_app_is_unknown(server, runtime, fake):
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS), "screenshot": False})
    assert text(r) == "Clicked."
    assert calls(fake, "focus_window") == []


def test_instructions_say_where_input_goes():
    assert "→" in INSTRUCTIONS
    assert "brings it to the front first" in INSTRUCTIONS


CLAUDE = WindowInfo("51", "Claude", 7, "Claude", Rect(0, 33, 1728, 1084))


async def test_a_key_for_another_app_is_not_pressed_and_held_keys_are_released(server, fake):
    fake.windows, fake.front = [CLAUDE], 7
    async with Client(server) as c:
        await c.call_tool("key_down", {"combo": "shift"})
        r = await c.call_tool("key", {"combo": "cmd+v", "target": "iPhone Mirroring",
                                      "screenshot": False})
    assert r.is_error
    assert ('Not done: it would go to Claude "Claude", not to the target "iPhone Mirroring"'
            in text(r))
    assert ("key", "v", True) not in fake.calls
    assert ("key", "shift", False) in fake.calls


async def test_a_click_aimed_at_another_app_is_not_sent(server, runtime, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_NOTES), "target": "Finder",
                                        "screenshot": False})
    assert r.is_error and 'it would go to Notes "Ideas"' in text(r)
    assert calls(fake, "mouse_button") == [] and calls(fake, "focus_window") == []


async def test_a_matching_target_lets_the_input_through(server, runtime, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        clicked = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS),
                                              "target": "finder", "screenshot": False})
        typed = await c.call_tool("type_text", {"text": "hi", "target": "11",
                                                "screenshot": False})
    assert not clicked.is_error and not typed.is_error
    assert ("type_unicode", "hi") in fake.calls


async def test_scroll_and_mouse_down_check_the_window_under_the_point(server, runtime, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        p = await px(c, runtime, *IN_NOTES)
        scrolled = await c.call_tool("scroll", {**p, "direction": "down", "target": "Finder",
                                                "screenshot": False})
        await c.call_tool("mouse_move", {**p, "screenshot": False})
        down = await c.call_tool("mouse_down", {"target": "Finder"})
    assert scrolled.is_error and down.is_error
    assert calls(fake, "scroll") == [] and calls(fake, "mouse_button") == []


async def test_a_drag_onto_another_app_is_checked_only_at_the_press(server, runtime, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        a = await px(c, runtime, *IN_DOCS)
        b = await px(c, runtime, *IN_NOTES)
        r = await c.call_tool("drag", {"x1": a["x"], "y1": a["y"], "x2": b["x"], "y2": b["y"],
                                       "target": "Finder", "screenshot": False})
    assert not r.is_error, text(r)


async def test_a_menu_bar_click_for_the_front_target_app_goes_through(server, runtime, fake):
    fake.windows, fake.front = [DOCS], 9
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, 500, 10), "target": "Finder",
                                        "screenshot": False})
    assert not r.is_error, text(r)


async def test_a_window_target_may_be_sent_as_a_number(server, runtime, fake):
    fake.windows, fake.front = [DOCS], 9
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS), "target": 11,
                                        "screenshot": False})
    assert not r.is_error, text(r)


async def test_a_click_on_the_taskbar_passes_no_target_but_goes_without_one(server, runtime,
                                                                           fake):
    folder = WindowInfo("50", "Windows Explorer", 3, "Documents", Rect(100, 100, 600, 400),
                        exe="explorer")
    taskbar = WindowInfo("51", "Windows Explorer", 3, "", Rect(0, 1069, 1728, 48), layer=1,
                         exe="explorer", shell=True)
    fake.windows, fake.front = [taskbar, folder], 3
    async with Client(server) as c:
        p = await px(c, runtime, 500, 1090)
        refused = [await c.call_tool("click", {**p, "target": t, "screenshot": False})
                   for t in ("50", "explorer")]
        assert calls(fake, "mouse_button") == []
        clicked = await c.call_tool("click", {**p, "screenshot": False})
    assert [r.is_error for r in refused] == [True, True]
    assert 'it would go to Windows Explorer, not to the target "50"' in text(refused[0])
    assert not clicked.is_error and calls(fake, "mouse_button")


TARGETED = ["click", "drag", "key", "type_text", "scroll", "mouse_down"]


async def test_input_tools_take_a_target(server):
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert [n for n in TARGETED if "target" not in tools[n].input_schema["properties"]] == []


def test_instructions_explain_target():
    assert "target" in INSTRUCTIONS


TARGETED.append("run_sequence")


def front_moves_to_notes_on_shift(fake):
    def on_key(name, down):
        if (name, down) == ("shift", True):
            fake.windows.remove(NOTES)
            fake.windows.insert(0, NOTES)
            fake.front = 42

    fake.on_key = on_key


async def test_a_sequence_stops_at_the_step_that_would_go_elsewhere(server, runtime, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    async with Client(server) as c:
        p = await px(c, runtime, *IN_NOTES)
        r = await c.call_tool("run_sequence", {"steps": [
            {"action": "key", "combo": "a"}, {"action": "click", **p}],
            "target": "Finder", "screenshot": False})
    assert r.is_error
    assert ('Step 2 (click) was not run: it would go to Notes "Ideas", not to the target '
            '"Finder". Step 1 ran' in text(r))
    assert ("key", "a", True) in fake.calls
    assert calls(fake, "mouse_button") == []


async def test_another_app_taking_the_front_mid_sequence_stops_it_and_releases_keys(
        server, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    front_moves_to_notes_on_shift(fake)
    async with Client(server) as c:
        r = await c.call_tool("run_sequence", {"steps": [
            {"action": "key_down", "combo": "shift"}, {"action": "type", "text": "x"}],
            "target": "Finder", "screenshot": False})
    assert r.is_error and "Step 2 (type) was not run" in text(r)
    assert calls(fake, "type_unicode") == []
    assert ("key", "shift", False) in fake.calls


async def test_the_first_step_refused_says_no_step_ran(server, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    async with Client(server) as c:
        r = await c.call_tool("run_sequence", {"steps": [{"action": "key", "combo": "a"}],
                                               "target": "Finder", "screenshot": False})
    assert r.is_error and "Step 1 (key) was not run" in text(r) and "No step ran" in text(r)
    assert ("key", "a", True) not in fake.calls


async def test_a_click_step_raises_a_window_without_focus(server, runtime, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    async with Client(server) as c:
        p = await px(c, runtime, *IN_DOCS)
        r = await c.call_tool("run_sequence", {"steps": [{"action": "click", **p}],
                                               "screenshot": False})
    assert text(r) == ('Sequence done (1 steps) → Finder "Documents"; '
                       'step 1: brought it to the front first.')
    assert fake.calls.index(("focus_window", "11")) < first_press(fake)


async def test_a_sequence_names_where_its_input_went(server, fake):
    fake.windows, fake.front = [DOCS, NOTES], 9
    front_moves_to_notes_on_shift(fake)
    async with Client(server) as c:
        r = await c.call_tool("run_sequence", {"steps": [
            {"action": "key_down", "combo": "shift"}, {"action": "type", "text": "x"},
            {"action": "key_up", "combo": "shift"}], "screenshot": False})
    assert text(r) == ('Sequence done (3 steps); input went to step 1 → Finder "Documents", '
                       'step 2 → Notes "Ideas".')


CHAT = WindowInfo("51", "ChatGPT", 77, "Chat", Rect(400, 200, 500, 300))  # over part of DOCS


async def test_a_drag_does_not_raise_a_window_over_its_drop_point(server, runtime, fake):
    fake.windows, fake.front = [CHAT, DOCS], 77
    async with Client(server) as c:
        a = await px(c, runtime, *IN_DOCS)
        b = await px(c, runtime, 500, 300)  # inside DOCS's frame, under CHAT
        r = await c.call_tool("drag", {"x1": a["x"], "y1": a["y"], "x2": b["x"], "y2": b["y"],
                                       "screenshot": False})
    assert text(r) == ('Dragged → Finder "Documents" (left it in the background: bringing it '
                       'to the front would cover the drop point).')
    assert calls(fake, "focus_window") == []


async def test_a_raise_in_a_sequence_does_not_eat_the_waits_after_it(
        server, runtime, fake, monkeypatch):
    monkeypatch.setattr(targeting, "RAISE_WAIT_S", 0.3)
    fake.windows, fake.front = [NOTES, DOCS], 42
    fake.focus_takes_effect = False  # the raise waits the full 0.3 s
    async with Client(server) as c:
        p = await px(c, runtime, *IN_DOCS)
        t0 = time.perf_counter()
        await c.call_tool("run_sequence", {"steps": [
            {"action": "click", **p}, {"action": "wait", "ms": 300}], "screenshot": False})
        elapsed = time.perf_counter() - t0
    assert elapsed >= 0.55


async def test_focus_window_says_when_the_window_did_not_come_forward(server, fake, monkeypatch):
    monkeypatch.setattr(targeting, "RAISE_WAIT_S", 0.1)
    fake.windows, fake.front = [NOTES, DOCS], 42
    fake.focus_takes_effect = False
    async with Client(server) as c:
        r = await c.call_tool("focus_window", {"window_id": "11", "screenshot": False})
    assert not r.is_error
    assert text(r) == "Window 11 did not come to the front within 1 s."


async def test_instructions_name_exactly_the_tools_that_take_a_target(server):
    async with Client(server) as c:
        tools = (await c.list_tools()).tools
    with_target = {t.name for t in tools if "target" in t.input_schema["properties"]}
    flat = " ".join(INSTRUCTIONS.split())
    head = flat.split(" take an optional target")[0].rsplit(". ", 1)[-1]
    assert set(re.findall(r"[a-z_]+", head)) - {"and"} == with_target


TE_DOC = WindowInfo("61", "TextEdit", 71, "Untitled", Rect(100, 100, 600, 400))
TE_BUBBLE = WindowInfo("62", "TextEdit", 71, "", Rect(180, 200, 60, 22))  # autocorrect bubble


async def test_a_tiny_window_over_the_document_does_not_slow_or_block_input(
        server, runtime, fake):
    fake.windows, fake.front = [TE_BUBBLE, TE_DOC], 71
    async with Client(server) as c:
        click = await c.call_tool("click", {**await px(c, runtime, 400, 400),
                                            "screenshot": False})
        key = await c.call_tool("key", {"combo": "shift", "target": "61", "screenshot": False})
    assert text(click) == 'Clicked → TextEdit "Untitled".'
    assert text(key) == 'Pressed shift → TextEdit "Untitled".'


async def test_key_refused_when_input_blocked(server, fake):
    fake.windows, fake.front = [DOCS], 9
    fake.blocked = {9: "it runs as administrator"}
    async with Client(server) as c:
        r = await c.call_tool("key", {"combo": "a", "screenshot": False})
    assert r.is_error
    assert "Not done: it runs as administrator." in text(r)
    assert calls(fake, "key") == []


async def test_click_refused_when_window_under_point_is_blocked(server, runtime, fake):
    fake.windows, fake.front = [NOTES, DOCS], 42
    fake.blocked = {9: "it runs as administrator"}
    async with Client(server) as c:
        r = await c.call_tool("click", {**await px(c, runtime, *IN_DOCS), "screenshot": False})
    assert r.is_error
    assert "Not done: it runs as administrator." in text(r)
    assert calls(fake, "mouse_button") == []


async def test_a_blocked_sequence_step_is_refused_before_it_is_sent(server, fake):
    fake.windows, fake.front = [DOCS], 9
    fake.blocked = {9: "it runs as administrator"}
    async with Client(server) as c:
        r = await c.call_tool("run_sequence", {"steps": [{"action": "key", "combo": "a"}],
                                               "screenshot": False})
    assert r.is_error
    assert "it runs as administrator" in text(r)
    assert calls(fake, "key") == []


def count_lookups(fake):
    """Record each window lookup the backend is asked for."""
    looked: list[str] = []
    window_at, front_window = fake.window_at, fake.front_window
    fake.window_at = lambda gx, gy: looked.append("window_at") or window_at(gx, gy)
    fake.front_window = lambda: looked.append("front_window") or front_window()
    return looked


async def test_sequence_moves_look_up_no_window_where_nothing_can_block_input(
        server, runtime, fake):
    """As on the Mac before input could be blocked: a move step goes anywhere at once."""
    fake.windows, fake.front = [DOCS], 9
    async with Client(server) as c:
        p = await px(c, runtime, *IN_DOCS)
        looked = count_lookups(fake)
        r = await c.call_tool("run_sequence", {"steps": [
            {"action": "move", **p}, {"action": "move", **p, "duration_ms": 20}],
            "screenshot": False})
    assert not r.is_error and looked == []
    assert len(calls(fake, "mouse_move")) >= 2


async def test_a_sequence_move_onto_a_blocked_window_is_refused_where_input_can_be_blocked(
        server, runtime, fake):
    fake.may_block_input = True
    fake.windows, fake.front = [DOCS], 9
    fake.blocked = {9: "it runs as administrator"}
    async with Client(server) as c:
        p = await px(c, runtime, *IN_DOCS)
        r = await c.call_tool("run_sequence", {"steps": [{"action": "move", **p}],
                                               "screenshot": False})
    assert r.is_error
    assert "Step 1 (move) was not run: it runs as administrator. No step ran" in text(r)
    assert calls(fake, "mouse_move") == []


async def test_screenshot_window_by_exe(server, fake):
    fake.windows = [WindowInfo("10", "Блокнот", 7, "Doc", Rect(100, 100, 600, 400),
                               exe="notepad")]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": "notepad"})
    assert not r.is_error


async def test_screenshot_window_empty_name_does_not_match_an_empty_exe(server, fake):
    fake.windows = [WindowInfo("10", "Notes", 7, "Doc", Rect(100, 100, 600, 400))]
    async with Client(server) as c:
        r = await c.call_tool("screenshot", {"window": ""})
    assert r.is_error
    assert "No window" in text(r)


async def test_releasing_and_element_tools_work_while_input_is_blocked(server, fake):
    fake.windows, fake.front = [DOCS], 9
    fake.elements = [UIElement("e1", "AXButton", "OK", "", True, False, Rect(140, 140, 50, 20))]
    async with Client(server) as c:
        await c.call_tool("ui_tree", {})
        await c.call_tool("mouse_down", {})
        await c.call_tool("key_down", {"combo": "a"})
        await c.call_tool("key_down", {"combo": "b"})
        fake.blocked = {9: "it runs as administrator"}
        results = [
            await c.call_tool("mouse_up", {}),
            await c.call_tool("key_up", {"combo": "a"}),
            await c.call_tool("release_all", {}),
            await c.call_tool("click_element", {"element_id": "e1", "screenshot": False}),
            await c.call_tool("focus_element", {"element_id": "e1"}),
        ]
    assert [r.is_error for r in results] == [False] * 5
    assert not any("Not done" in text(r) for r in results)
    sent = [c[:3] for c in fake.calls if c[0] in ("mouse_button", "key")]
    assert sent[-3:] == [("mouse_button", "left", False), ("key", "a", False),
                         ("key", "b", False)]
    assert ("ui_press", "e1") in fake.calls and ("ui_focus", "e1") in fake.calls
