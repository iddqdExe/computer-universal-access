"""Live clipboard and power requests: the real clipboard and `powercfg /requests`."""

import locale
import subprocess

import pytest

from cua.win import WinBackend, api

pytestmark = pytest.mark.live

REASON = "Claude computer control"


def test_clipboard_round_trip(backend):
    text = "Привет\r\nмир 😀"
    backend.clipboard_set(text)
    assert backend.clipboard_get() == text


def test_clipboard_empty_is_empty_string(backend):
    user32 = api.user32
    assert user32.OpenClipboard(None)
    try:
        assert user32.EmptyClipboard()
    finally:
        user32.CloseClipboard()
    assert backend.clipboard_get() == ""
    backend.clipboard_set("something")
    backend.clipboard_set("")
    assert backend.clipboard_get() == ""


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
