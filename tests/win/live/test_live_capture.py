"""Live displays and capture: the monitors Windows reports and GDI screenshots of them.

A screenshot has the cursor drawn in, so a test that reads the patch's colour first moves the
pointer off the patch, after require_front: the move goes to the test window."""

import ctypes
import re

import pytest

from cua.core.geometry import Rect
from cua.win import api

from .helpers import require_front, unmet

pytestmark = pytest.mark.live

SM_CXSCREEN, SM_CYSCREEN = 0, 1
CURSOR_SHOWING = 0x1
MAGENTA = (255, 0, 255)
TOLERANCE = 8


def centre(rect):
    return int(rect.x + rect.width // 2), int(rect.y + rect.height // 2)


def near(colour, expected):
    return all(abs(a - b) <= TOLERANCE for a, b in zip(colour, expected, strict=True))


def screenshot_of(backend, rect):
    """The display under rect's centre, its screenshot, and rect's box in the screenshot."""
    x, y = centre(rect)
    d = next(d for d in backend.displays() if d.bounds.contains(x, y))
    left, top = int(rect.x - d.bounds.x), int(rect.y - d.bounds.y)
    return d, backend.capture(d), (left, top, left + int(rect.width), top + int(rect.height))


def test_primary_is_display_1_with_screen_size(backend):
    primary = backend.displays()[0]
    assert (primary.index, primary.is_primary, primary.scale) == (1, True, 1.0)
    size = [api.user32.GetSystemMetrics(i) for i in (SM_CXSCREEN, SM_CYSCREEN)]
    assert primary.bounds == Rect(0, 0, *size)
    assert re.fullmatch(r"\\\\\.\\DISPLAY\d+", primary.id), primary.id
    assert re.fullmatch(r".+ \(\d+%\)", primary.name), primary.name


def test_capture_size_and_patch_colour(backend, target):
    require_front(backend, target)
    client = target.rects["client"]
    backend.mouse_move(client.x + client.width - 10, client.y + client.height - 10)
    d, image, (left, top, right, bottom) = screenshot_of(backend, target.rects["patch"])
    assert image.size == d.pixel_size
    colour = image.getpixel(((left + right) // 2, (top + bottom) // 2))
    assert near(colour, MAGENTA), colour
    # the patch is exactly where its rect says: its corners are in, the pixels beside them out
    inside = [image.getpixel(p) for p in ((left, top), (right - 1, bottom - 1))]
    outside = [image.getpixel(p) for p in ((left - 1, top), (right, bottom - 1))]
    assert [near(c, MAGENTA) for c in inside + outside] == [True, True, False, False], (
        inside, outside)


def test_capture_is_not_black(backend, target):  # the test window is on the primary display
    image = backend.capture(backend.displays()[0])
    assert max(high for _, high in image.getextrema()) >= 128


def test_capture_draws_the_cursor(backend, target):
    require_front(backend, target)
    patch = target.rects["patch"]
    backend.mouse_move(*centre(patch))  # the arrow points into the patch's lower right half
    cursor = api.CURSORINFO(cbSize=ctypes.sizeof(api.CURSORINFO))
    if not api.user32.GetCursorInfo(ctypes.byref(cursor)) or not cursor.flags & CURSOR_SHOWING:
        unmet("Windows shows no cursor")
    _, image, box = screenshot_of(backend, patch)
    crop = image.crop(box)
    covered = sum(n for n, colour in crop.getcolors(crop.width * crop.height)
                  if not near(colour, MAGENTA))
    assert covered >= 20, covered
