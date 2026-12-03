"""Power assertions that keep the Mac and its display from idle sleep.

They belong to this process: macOS drops them when it exits, even if it crashes.
"""

from __future__ import annotations

import ctypes
import ctypes.util

from ..core.backend import BackendError

ASSERTION_NAME = "Claude computer control"
_KINDS = ("PreventUserIdleSystemSleep", "PreventUserIdleDisplaySleep")
_LEVEL_ON = 255
_USER_ACTIVE_LOCAL = 0  # kIOPMUserActiveLocal
_UTF8 = 0x08000100

_iokit = ctypes.cdll.LoadLibrary(ctypes.util.find_library("IOKit"))
_cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
_cf.CFStringCreateWithCString.restype = ctypes.c_void_p
_cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
_iokit.IOPMAssertionCreateWithName.restype = ctypes.c_int32
_iokit.IOPMAssertionCreateWithName.argtypes = [
    ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
_iokit.IOPMAssertionDeclareUserActivity.restype = ctypes.c_int32
_iokit.IOPMAssertionDeclareUserActivity.argtypes = [
    ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
_iokit.IOPMAssertionRelease.restype = ctypes.c_int32
_iokit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]


def _cfstr(text: str) -> int:
    return _cf.CFStringCreateWithCString(None, text.encode(), _UTF8)  # kept for the process


_NAME = _cfstr(ASSERTION_NAME)
_KIND_REFS = {kind: _cfstr(kind) for kind in _KINDS}


class SleepBlocker:
    def __init__(self) -> None:
        self._ids: dict[str, int] = {}

    def set(self, on: bool) -> None:
        """All or nothing: a failed start holds no assertion."""
        if not on:
            self._release()
        elif not self._ids:
            try:
                for kind in _KINDS:
                    aid = ctypes.c_uint32()
                    rc = _iokit.IOPMAssertionCreateWithName(
                        _KIND_REFS[kind], _LEVEL_ON, _NAME, ctypes.byref(aid))
                    if rc != 0:
                        raise BackendError(
                            f"Could not keep the Mac awake ({kind}: {rc & 0xFFFFFFFF:#x}).")
                    self._ids[kind] = aid.value
            except BackendError:
                self._release()
                raise
            aid = ctypes.c_uint32()  # turns on a display that already sleeps
            if _iokit.IOPMAssertionDeclareUserActivity(
                    _NAME, _USER_ACTIVE_LOCAL, ctypes.byref(aid)) == 0:
                self._ids["UserIsActive"] = aid.value

    def _release(self) -> None:
        while self._ids:
            _, aid = self._ids.popitem()
            _iokit.IOPMAssertionRelease(aid)
