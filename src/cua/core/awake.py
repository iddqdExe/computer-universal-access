"""Keeps the computer and its display awake while the agent works.

Any tool call turns it on; it ends `hold_s` after the last call, or on release.
A failing OS call is reported on stderr and retried on the next call: staying awake
helps, but it must never make a tool call fail.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable


class KeepAwake:
    def __init__(
        self, set_awake: Callable[[bool], None], hold_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._set_awake = set_awake
        self._hold_s = hold_s
        self._clock = clock
        self._lock = threading.Lock()
        self._on = False
        self._last = clock()

    def touch(self) -> None:
        if self._hold_s <= 0:
            return
        with self._lock:
            self._last = self._clock()
            if not self._on:
                self._on = self._change(True)

    def tick(self) -> None:
        with self._lock:
            if self._on and self._clock() - self._last >= self._hold_s:
                self._on = not self._change(False)

    def release(self) -> None:
        with self._lock:
            if self._on:
                self._on = not self._change(False)

    def _change(self, on: bool) -> bool:
        try:
            self._set_awake(on)
            return True
        except Exception as exc:
            print(f"cua: could not {'start' if on else 'stop'} keep awake: {exc!r}",
                  file=sys.stderr)
            return False
