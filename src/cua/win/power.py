"""Power requests that keep Windows and its display from idle sleep.

They belong to this process: Windows drops them when it exits, even if it crashes.
"""

from __future__ import annotations

import ctypes
import threading

from ..core.backend import BackendError
from . import api

REASON = "Claude computer control"
POWER_REQUEST_CONTEXT_VERSION = 0
POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x1
POWER_REQUEST_DISPLAY_REQUIRED = 0
POWER_REQUEST_SYSTEM_REQUIRED = 1
_REQUESTS = (POWER_REQUEST_SYSTEM_REQUIRED, POWER_REQUEST_DISPLAY_REQUIRED)
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ES_DISPLAY_REQUIRED = 0x00000002  # without ES_CONTINUOUS: turns on a display that already sleeps


class SleepBlocker:
    def __init__(self) -> None:
        self._handle: int | None = None
        self._lock = threading.Lock()

    def set(self, on: bool) -> None:
        """All or nothing: a failed start holds no request. Safe from any thread."""
        with self._lock:
            if not on:
                self._release()
            elif self._handle is None:
                try:
                    self._start()
                except BackendError:
                    self._release()
                    raise
                api.kernel32.SetThreadExecutionState(ES_DISPLAY_REQUIRED)

    def _start(self) -> None:
        kernel32 = api.kernel32
        context = api.REASON_CONTEXT(
            Version=POWER_REQUEST_CONTEXT_VERSION, Flags=POWER_REQUEST_CONTEXT_SIMPLE_STRING)
        context.Reason.SimpleReasonString = REASON
        handle = api.checked(kernel32.PowerCreateRequest, ctypes.byref(context))
        if handle == _INVALID_HANDLE_VALUE:
            raise api.error("PowerCreateRequest")
        self._handle = handle
        for request in _REQUESTS:
            api.checked(kernel32.PowerSetRequest, handle, request)

    def _release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        for request in _REQUESTS:
            api.kernel32.PowerClearRequest(handle, request)
        api.kernel32.CloseHandle(handle)

    def __del__(self) -> None:
        try:
            self._release()
        except Exception:  # at interpreter exit the DLLs may be gone
            pass
