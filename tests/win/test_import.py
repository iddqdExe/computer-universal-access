"""cua.win imports everywhere; its DLLs load only on Windows. Runs on the Mac and on Windows."""

import ctypes
import importlib
import sys

import pytest

from cua.core.backend import BackendError

MODULES = ["cua.win", "cua.win.api", "cua.win.apps", "cua.win.dpi", "cua.win.integrity",
           "cua.win.procs", "cua.win.testwindow", "cua.win.uia", "cua.win.windows"]
DLLS = ["user32", "gdi32", "kernel32", "shell32", "dwmapi", "shcore", "advapi32", "version",
        "ole32"]


def test_every_win_module_imports_here():
    for name in MODULES:
        importlib.import_module(name)
    from cua.win import api

    if sys.platform != "win32":
        for dll in DLLS:
            with pytest.raises(BackendError, match="only available on Windows"):
                getattr(api, dll)
    else:
        assert all(getattr(api, dll) is getattr(api, dll) for dll in DLLS)  # loaded once


def test_an_unknown_api_name_is_an_attribute_error():
    from cua.win import api

    with pytest.raises(AttributeError):
        _ = api.no_such_dll


def test_check_passes_a_result_through_and_names_a_failed_call(monkeypatch):
    from cua.win import api

    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)
    with pytest.raises(BackendError, match=r"^SetForegroundWindow failed$"):  # no error set
        api.check(0, "SetForegroundWindow")
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(ctypes, "FormatError", lambda code: "Access is denied. ", raising=False)
    assert api.check(42, "GetWindowRect") == 42
    with pytest.raises(BackendError, match=r"^SetForegroundWindow failed: Access is denied\. "
                                           r"\(error 5\)$"):
        api.check(0, "SetForegroundWindow")


def test_checked_clears_the_windows_error_before_the_call(monkeypatch):
    from cua.win import api

    errors = [5]  # an earlier call's error

    def GetDC(hwnd):  # fails without setting an error, as GDI does
        return hwnd

    monkeypatch.setattr(ctypes, "set_last_error", errors.append, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: errors[-1], raising=False)
    with pytest.raises(BackendError, match=r"^GetDC failed$"):
        api.checked(GetDC, None)
    assert api.checked(GetDC, 42) == 42


def test_fake_dll_stands_in_for_a_dll_and_is_undone(fake_dll, monkeypatch):
    from cua.win import api

    if sys.platform == "win32":
        _ = api.user32  # loaded and cached: the fake must give the real one back
    before = vars(api).get("user32")
    fake = fake_dll("user32", IsWindow=lambda hwnd: 1)
    assert api.user32 is fake and api.user32.IsWindow(5) == 1
    monkeypatch.undo()
    assert vars(api).get("user32") is before
    with pytest.raises(ValueError, match="user23"):
        fake_dll("user23")


def test_win_backend_is_a_click_activating_win32_backend():
    from cua.win import WinBackend

    assert WinBackend.platform == "win32"
    assert WinBackend.click_activates is True
    assert WinBackend.may_block_input is True
