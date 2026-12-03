"""Registry of input that is currently held down, with automatic release.

Anything pressed and not yet released (keys, mouse buttons, gamepads) is recorded
here with a callback that releases it. Entries are released when their duration ends,
when no tool call arrived for `idle_timeout_s` (the agent was interrupted), on stop,
and on shutdown — so a crash or an interrupted session never leaves input stuck.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass
class _Entry:
    release: Callable[[], None]
    expires_at: float | None


class HeldRegistry:
    def __init__(
        self, idle_timeout_s: float = 30.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._idle_timeout_s = idle_timeout_s
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._last_touch = clock()
        self._busy = 0

    def press(
        self,
        kind: str,
        name: str,
        release: Callable[[], None],
        duration_s: float | None = None,
    ) -> None:
        expires = None if duration_s is None else self._clock() + duration_s
        with self._lock:
            self._entries[f"{kind}:{name}"] = _Entry(release, expires)

    def release(self, kind: str, name: str) -> bool:
        with self._lock:
            entry = self._entries.pop(f"{kind}:{name}", None)
        if entry is None:
            return False
        self._call(f"{kind}:{name}", entry)
        return True

    def touch(self) -> None:
        with self._lock:
            self._last_touch = self._clock()

    @contextmanager
    def busy(self) -> Iterator[None]:
        """While a tool call runs, idle release is suspended (a long sequence is activity)."""
        with self._lock:
            self._busy += 1
        try:
            yield
        finally:
            with self._lock:
                self._busy -= 1
                self._last_touch = self._clock()

    def tick(self) -> list[str]:
        now = self._clock()
        with self._lock:
            idle = self._busy == 0 and now - self._last_touch >= self._idle_timeout_s
            if self._entries and idle:
                due = list(self._entries)
            else:
                due = [k for k, e in self._entries.items() if e.expires_at is not None
                       and now >= e.expires_at]
            popped = [(k, self._entries.pop(k)) for k in due]
        for key, entry in popped:
            self._call(key, entry)
        return [k for k, _ in popped]

    def release_all(self) -> list[str]:
        with self._lock:
            popped = list(self._entries.items())
            self._entries.clear()
        for key, entry in popped:
            self._call(key, entry)
        return [k for k, _ in popped]

    def held(self) -> list[str]:
        with self._lock:
            return list(self._entries)

    @staticmethod
    def _call(key: str, entry: _Entry) -> None:
        try:
            entry.release()
        except Exception as exc:  # a broken release must not keep other input stuck
            print(f"cua: failed to release {key}: {exc!r}", file=sys.stderr)


class Watchdog:
    """Background thread that keeps calling the given tick functions."""

    def __init__(self, *ticks: Callable[[], object], interval_s: float = 0.1) -> None:
        self._ticks = ticks
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cua-watchdog", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1)

    def _run(self) -> None:
        while not self._stop.wait(self._interval_s):
            for tick in self._ticks:
                tick()
