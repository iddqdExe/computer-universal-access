"""Run state (idle / active / stopped), user stop, call cancellation, and the
single-instance lock."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from .held import HeldRegistry

State = Literal["idle", "active", "stopped"]

STOPPED_MESSAGE = "Stopped by the user with the hotkey. Ask the user before calling resume."
INTERRUPTED_MESSAGE = "The call was cancelled; everything held was released."


class Stopped(Exception):
    def __init__(self, message: str = STOPPED_MESSAGE) -> None:
        super().__init__(message)


class Interrupted(Exception):
    def __init__(self, message: str = INTERRUPTED_MESSAGE) -> None:
        super().__init__(message)


class CallScope:
    """One tool call; cancelling it wakes its sleeps and makes its next check raise."""

    def __init__(self) -> None:
        self.wake = threading.Event()
        self.cancelled = False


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
        self._scopes: set[CallScope] = set()
        self._local = threading.local()
        self._stops = 0  # how many times the user stopped

    @property
    def state(self) -> State:
        return self._state

    def stop(self, reason: str) -> None:
        with self._lock:
            self._state = "stopped"
            self._stops += 1
            scopes = list(self._scopes)
        for scope in scopes:
            scope.wake.set()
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
        scope = self._scope()
        if scope is not None and scope.cancelled:
            raise Interrupted()

    # --- calls: cancellation and sleeps that wake on stop or cancel ------------------

    def _scope(self) -> CallScope | None:
        return getattr(self._local, "scope", None)

    @contextmanager
    def call_scope(self, scope: CallScope) -> Iterator[None]:
        """Run the body as `scope` on this thread."""
        with self._lock:
            self._scopes.add(scope)
        self._local.scope = scope
        try:
            yield
        finally:
            self._local.scope = None
            with self._lock:
                self._scopes.discard(scope)

    def watch(self) -> Callable[[], None]:
        """A check for a long read on this thread (a ui_tree walk), which works while stopped:
        it raises Stopped once the user stops after this call, Interrupted once this thread's
        call is cancelled; a stop before this call does not count."""
        stops, scope = self._stops, self._scope()

        def check() -> None:
            if self._stops != stops:
                raise Stopped()
            if scope is not None and scope.cancelled:
                raise Interrupted()

        return check

    def cancel(self, scope: CallScope) -> None:
        """The client gave up on this call: stop it and release everything held."""
        scope.cancelled = True
        scope.wake.set()
        self.held.release_all()

    def sleep(self, seconds: float) -> None:
        scope = self._scope()
        if scope is None:
            time.sleep(seconds)
        else:
            scope.wake.wait(seconds)
        self.check()

    def sleep_until(self, deadline: float, clock: Callable[[], float] = time.perf_counter) -> None:
        """Sleep to within 2 ms of the deadline, then spin for precision."""
        remaining = deadline - clock()
        if remaining > 0.002:
            self.sleep(remaining - 0.002)
        while clock() < deadline:
            pass
        self.check()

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
