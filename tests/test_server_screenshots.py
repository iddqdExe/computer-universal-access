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
