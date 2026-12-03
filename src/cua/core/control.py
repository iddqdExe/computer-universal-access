"""Run state (idle / active / stopped), user stop, and the single-instance lock."""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from .held import HeldRegistry

State = Literal["idle", "active", "stopped"]

STOPPED_MESSAGE = "Stopped by the user with the hotkey. Ask the user before calling resume."


class Stopped(Exception):
    def __init__(self, message: str = STOPPED_MESSAGE) -> None:
        super().__init__(message)


class Control:
    def __init__(
        self,
        held: HeldRegistry,
        on_change: Callable[[State, int | None], None] = lambda state, display: None,
    ) -> None:
        self.held = held
        self.on_change = on_change
        self._lock = threading.Lock()
        self._state: State = "idle"

    @property
    def state(self) -> State:
        return self._state

    def stop(self, reason: str) -> None:
        with self._lock:
            self._state = "stopped"
        self.held.release_all()
        print(f"cua: stopped ({reason})", file=sys.stderr)
        self.on_change("stopped", None)

    def resume(self) -> None:
        with self._lock:
            if self._state != "stopped":
                return
            self._state = "idle"
        self.on_change("idle", None)

    def check(self) -> None:
        if self._state == "stopped":
            raise Stopped()

    @contextmanager
    def acting(self, display: int | None) -> Iterator[None]:
        with self._lock:
            if self._state == "stopped":
                raise Stopped()
            self._state = "active"
        self.on_change("active", display)
        try:
            yield
        finally:
            with self._lock:
                back_to_idle = self._state == "active"
                if back_to_idle:
                    self._state = "idle"
            if back_to_idle:
                self.on_change("idle", None)


class InstanceLock:
    """Non-blocking exclusive lock on a file: one controlling server per machine."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._fd: int | None = None

    def acquire(self) -> bool:
        fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is None:
            return
        if sys.platform == "win32":
            import msvcrt

            os.lseek(self._fd, 0, os.SEEK_SET)
            msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
        os.close(self._fd)
        self._fd = None
