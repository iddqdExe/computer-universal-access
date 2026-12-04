"""Screen capture with GDI: BitBlt of a monitor's rectangle, the cursor drawn on top.

BitBlt copies the monitor in physical pixels (the process is Per-Monitor V2 aware) into a
top-down 32 bpp DIB; CAPTUREBLT takes layered windows along. The screen holds no cursor, so it
is drawn in. Every DC and bitmap made here is released, also when a call fails. A display no
monitor shows any more is an error, as on macOS, not a black image.
"""

from __future__ import annotations

import ctypes
from contextlib import ExitStack
from ctypes import byref, sizeof

from PIL import Image

from ..core.backend import BackendError
from ..core.geometry import Display
from . import api

LOCKED_MESSAGE = "Screen capture failed; the screen may be locked. Ask the user to unlock it."
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
BI_RGB, DIB_RGB_COLORS = 0, 0
CURSOR_SHOWING = 0x1
DI_NORMAL = 0x0003
MONITOR_DEFAULTTONULL = 0


def bgra_to_image(raw: bytes, width: int, height: int) -> Image.Image:
    """An RGB image from top-down rows of 32-bit pixels, blue first (a DIB's BGRX)."""
    return Image.frombytes("RGB", (width, height), raw, "raw", "BGRX")


def capture(display: Display) -> Image.Image:
    user32, gdi32 = api.user32, api.gdi32
    x, y = round(display.bounds.x), round(display.bounds.y)
    width, height = display.pixel_size
    if not user32.MonitorFromRect(byref(api.RECT(x, y, x + width, y + height)),
                                  MONITOR_DEFAULTTONULL):
        raise BackendError(
            f"Display {display.index} is no longer connected; take a new screenshot.")
    with ExitStack() as release:  # releases in reverse order, on every path
        screen = api.checked(user32.GetDC, None)
        release.callback(user32.ReleaseDC, None, screen)
        memory = api.checked(gdi32.CreateCompatibleDC, screen)
        release.callback(gdi32.DeleteDC, memory)
        header = api.BITMAPINFOHEADER(
            biSize=sizeof(api.BITMAPINFOHEADER), biWidth=width, biHeight=-height,  # top-down
            biPlanes=1, biBitCount=32, biCompression=BI_RGB)
        bits = api.LPVOID()
        bitmap = api.checked(gdi32.CreateDIBSection, screen, byref(header), DIB_RGB_COLORS,
                             byref(bits), None, 0)
        release.callback(gdi32.DeleteObject, bitmap)
        previous = api.checked(gdi32.SelectObject, memory, bitmap)
        # back before the bitmap is deleted: GDI does not delete a selected one
        release.callback(gdi32.SelectObject, memory, previous)
        if not gdi32.BitBlt(memory, 0, 0, width, height, screen, x, y, SRCCOPY | CAPTUREBLT):
            raise BackendError(LOCKED_MESSAGE)
        _draw_cursor(memory, x, y)
        gdi32.GdiFlush()  # GDI batches drawing: the bits are complete only after the flush
        raw = ctypes.string_at(bits.value, width * height * 4)
    return bgra_to_image(raw, width, height)


def _draw_cursor(dc: int, x: int, y: int) -> None:
    """Draw the cursor where it is into dc, a copy of the screen whose top left is the global
    (x, y); nothing if it is hidden or Windows does not describe it."""
    user32, gdi32 = api.user32, api.gdi32
    cursor = api.CURSORINFO(cbSize=sizeof(api.CURSORINFO))
    if not (user32.GetCursorInfo(byref(cursor)) and cursor.flags & CURSOR_SHOWING
            and cursor.hCursor):
        return
    icon = api.ICONINFO()
    if not user32.GetIconInfo(cursor.hCursor, byref(icon)):
        return
    try:  # GetIconInfo made copies of the cursor's bitmaps; the caller deletes them
        user32.DrawIconEx(dc, cursor.ptScreenPos.x - icon.xHotspot - x,
                          cursor.ptScreenPos.y - icon.yHotspot - y, cursor.hCursor, 0, 0, 0,
                          None, DI_NORMAL)
    finally:
        for bitmap in (icon.hbmMask, icon.hbmColor):  # hbmColor is NULL for a mono cursor
            if bitmap:
                gdi32.DeleteObject(bitmap)
