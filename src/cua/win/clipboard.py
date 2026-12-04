"""The clipboard as text (CF_UNICODETEXT).

Every call opens the clipboard on its own hidden message-only window as owner and closes it on
every path; another app may hold it for a moment, so opening is retried.
"""

from __future__ import annotations

import ctypes
import time
from collections.abc import Iterator
from contextlib import contextmanager

from ..core.backend import BackendError
from . import api

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
_HWND_MESSAGE = ctypes.c_void_p(-3)  # the parent of a window that only receives messages
_OPEN_TRIES = 10
_OPEN_PAUSE = 0.02
_BUSY = "The clipboard is busy in another app; try again."


@contextmanager
def _open() -> Iterator[None]:
    user32 = api.user32
    owner = api.check(user32.CreateWindowExW(
        0, "STATIC", None, 0, 0, 0, 0, 0, _HWND_MESSAGE, None, None, None), "CreateWindowExW")
    try:
        for attempt in range(_OPEN_TRIES):
            ctypes.set_last_error(0)
            if user32.OpenClipboard(owner):
                break
            if attempt < _OPEN_TRIES - 1:
                time.sleep(_OPEN_PAUSE)
        else:
            raise BackendError(_BUSY)
        try:
            yield
        finally:
            user32.CloseClipboard()
    finally:
        user32.DestroyWindow(owner)


def get() -> str:
    """The text on the clipboard, "" if there is none."""
    with _open():
        user32, kernel32 = api.user32, api.kernel32
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        size = kernel32.GlobalSize(handle)
        ctypes.set_last_error(0)
        view = api.check(kernel32.GlobalLock(handle), "GlobalLock")
        try:
            raw = ctypes.string_at(view, size)  # never past the block
        finally:
            kernel32.GlobalUnlock(handle)
    return raw[: size // 2 * 2].decode("utf-16-le", errors="replace").split("\0", 1)[0]


def set(text: str) -> None:
    """Replace the clipboard with this text (only text is left on it)."""
    data = (text + "\0").encode("utf-16-le", errors="surrogatepass")
    with _open():
        user32, kernel32 = api.user32, api.kernel32
        api.checked(user32.EmptyClipboard)
        ctypes.set_last_error(0)
        handle = api.check(kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data)), "GlobalAlloc")
        try:
            view = api.check(kernel32.GlobalLock(handle), "GlobalLock")
            try:
                ctypes.memmove(view, data, len(data))
            finally:
                kernel32.GlobalUnlock(handle)
            api.checked(user32.SetClipboardData, CF_UNICODETEXT, handle)
        except BaseException:
            kernel32.GlobalFree(handle)  # the clipboard owns it only once it took it
            raise
