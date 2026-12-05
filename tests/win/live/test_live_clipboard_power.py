"""Live clipboard and power requests: the real clipboard and `powercfg /requests`.

The clipboard tests put the person's plain text back afterwards; a clipboard holding anything
else is left alone and the tests are skipped (see the clipboard fixture)."""

import locale
import subprocess
import time

import pytest

from cua.win import WinBackend, api

from .helpers import unmet

pytestmark = pytest.mark.live

REASON = "Claude computer control"
# CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE: text, and the formats Windows makes of it
TEXT_FORMATS = frozenset({1, 7, 13, 16})
BUSY_WAIT_S = 1.0  # another program may hold the clipboard open for a moment


def _open_clipboard() -> bool:
    deadline = time.monotonic() + BUSY_WAIT_S
    while not api.user32.OpenClipboard(None):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def _formats() -> set[int]:
    """The formats on the clipboard (EnumClipboardFormats lists them only while it is open)."""
    if not _open_clipboard():
        unmet("the clipboard is busy")
    try:
        formats: set[int] = set()
        listed = 0
        while listed := api.user32.EnumClipboardFormats(listed):
            formats.add(listed)
        return formats
    finally:
        api.user32.CloseClipboard()


def _empty_clipboard() -> None:
    assert _open_clipboard(), "the clipboard is busy"
    try:
        assert api.user32.EmptyClipboard()
    finally:
        api.user32.CloseClipboard()


@pytest.fixture
def clipboard(backend):
    """The backend, for a test that writes to the real clipboard: afterwards the person's plain
    text is put back, and an empty clipboard is emptied again. Only plain text can be put back,
    so a clipboard with any other format (an image, files, a formatted copy from Word or a
    browser) skips the test and is left as it is."""
    formats = _formats()
    if formats - TEXT_FORMATS:
        unmet("the clipboard holds more than plain text, which could not be put back")
    saved = backend.clipboard_get() if formats else None
    try:
        yield backend
    finally:
        if saved is None:
            _empty_clipboard()
        else:
            backend.clipboard_set(saved)


def test_clipboard_round_trip(clipboard):
    text = "Привет\r\nмир 😀"
    clipboard.clipboard_set(text)
    assert clipboard.clipboard_get() == text


def test_clipboard_empty_is_empty_string(clipboard):
    _empty_clipboard()
    assert clipboard.clipboard_get() == ""
    clipboard.clipboard_set("something")
    clipboard.clipboard_set("")
    assert clipboard.clipboard_get() == ""


def _requests() -> str:
    out = subprocess.run(["powercfg", "/requests"], capture_output=True, check=True).stdout
    return out.decode(locale.getpreferredencoding(False), errors="replace")


def test_keep_awake_sets_and_clears_power_request():
    backend = WinBackend()
    try:
        backend.keep_awake(True)
        assert REASON in _requests()
    finally:
        backend.keep_awake(False)
    assert REASON not in _requests()
