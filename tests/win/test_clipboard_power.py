"""Clipboard and SleepBlocker logic against a fake user32 and kernel32."""

import ctypes

import pytest

from cua.core.backend import BackendError
from cua.win import api, clipboard, power

CF = clipboard.CF_UNICODETEXT
INVALID = ctypes.c_void_p(-1).value


class FakeSystem:
    """A clipboard and global memory with the calls the clipboard module makes."""

    def __init__(self, fake_dll, *, open_fails=0, set_ok=True, lock_ok=True):
        self.blocks: dict[int, ctypes.Array] = {}
        self.freed: list[int] = []
        self.clip: int | None = None
        self.opened = 0
        self.closed = 0
        self.open_calls = 0
        self.open_fails = open_fails
        self.set_ok = set_ok
        self.lock_ok = lock_ok
        self.windows = 0
        self.destroyed = 0
        fake_dll(
            "user32", CreateWindowExW=self._create, DestroyWindow=self._destroy,
            OpenClipboard=self._open, CloseClipboard=self._close,
            EmptyClipboard=self._empty, GetClipboardData=lambda fmt: self.clip,
            SetClipboardData=self._set, IsClipboardFormatAvailable=lambda fmt: int(
                fmt == CF and self.clip is not None))
        fake_dll(
            "kernel32", GlobalAlloc=self._alloc, GlobalLock=self._lock,
            GlobalUnlock=lambda h: 1, GlobalFree=self.freed.append,
            GlobalSize=lambda h: len(self.blocks[h]))

    def _create(self, *args):
        self.windows += 1
        return 1000 + self.windows

    def _destroy(self, hwnd):
        self.destroyed += 1

    def _open(self, hwnd):
        self.open_calls += 1
        if self.open_calls <= self.open_fails:
            return 0
        self.opened += 1
        return 1

    def _close(self):
        self.closed += 1
        return 1

    def _empty(self):
        self.clip = None
        return 1

    def _set(self, fmt, handle):
        if not self.set_ok:
            return None
        self.clip = handle
        return handle

    def _alloc(self, flags, size):
        handle = 5000 + len(self.blocks)
        self.blocks[handle] = ctypes.create_string_buffer(size)
        return handle

    def _lock(self, handle):
        return ctypes.addressof(self.blocks[handle]) if self.lock_ok else None


@pytest.fixture(autouse=True)
def no_last_error(monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)  # not on a Mac
    monkeypatch.setattr(ctypes, "set_last_error", lambda code: 0, raising=False)


@pytest.fixture
def system(fake_dll, monkeypatch):
    monkeypatch.setattr(clipboard.time, "sleep", lambda s: None)
    return lambda **kw: FakeSystem(fake_dll, **kw)


@pytest.mark.parametrize("text", ["", "abc", "Привет\r\nмир 😀", "😀😀"])
def test_text_round_trips(system, text):
    system()
    clipboard.set(text)
    assert clipboard.get() == text


def test_no_text_on_the_clipboard_is_an_empty_string(system):
    system()
    assert clipboard.get() == ""


def test_null_handle_is_an_empty_string(system, fake_dll):
    s = system()
    fake_dll("user32", **{**vars(api.user32), "IsClipboardFormatAvailable": lambda f: 1,
                          "GetClipboardData": lambda f: None})
    assert clipboard.get() == ""
    assert s.closed == s.opened == 1


def test_text_is_read_up_to_the_first_nul_and_not_past_the_block(system):
    s = system()
    s.blocks[1] = ctypes.create_string_buffer("ab\0cd".encode("utf-16-le"), 10)
    s.clip = 1
    assert clipboard.get() == "ab"
    s.blocks[2] = ctypes.create_string_buffer("xyz".encode("utf-16-le"), 6)  # no terminator
    s.clip = 2
    assert clipboard.get() == "xyz"


def test_clipboard_is_closed_and_window_destroyed_after_each_call(system):
    s = system()
    clipboard.set("a")
    clipboard.get()
    assert (s.opened, s.closed) == (2, 2)
    assert s.windows == s.destroyed == 2


def test_busy_clipboard_is_retried_then_reported(system):
    s = system(open_fails=10**6)
    with pytest.raises(BackendError, match="clipboard is busy in another app; try again"):
        clipboard.get()
    assert s.open_calls == 10
    assert s.closed == 0
    assert s.windows == s.destroyed == 1


def test_clipboard_that_frees_up_in_time_is_used(system):
    s = system(open_fails=9)
    clipboard.set("x")
    assert s.open_calls == 10
    assert s.closed == 1


def test_memory_is_freed_when_the_clipboard_refuses_it(system):
    s = system(set_ok=False)
    with pytest.raises(BackendError):
        clipboard.set("x")
    assert s.freed == [5000]
    assert s.closed == 1


def test_memory_is_not_freed_once_the_clipboard_owns_it(system):
    s = system()
    clipboard.set("x")
    assert s.freed == []
    assert s.closed == 1


def test_memory_is_freed_when_it_cannot_be_locked(system):
    s = system(lock_ok=False)
    with pytest.raises(BackendError):
        clipboard.set("x")
    assert s.freed == [5000]
    assert s.closed == 1


class FakePower:
    def __init__(self, fake_dll, *, fail_request=None, create=0x1234):
        self.calls: list[tuple] = []
        self.fail_request = fail_request
        self.create = create
        self.contexts: list[tuple] = []
        fake_dll(
            "kernel32", PowerCreateRequest=self._create, PowerSetRequest=self._set,
            PowerClearRequest=lambda h, r: self.calls.append(("clear", h, r)) or 1,
            CloseHandle=lambda h: self.calls.append(("close", h)) or 1,
            SetThreadExecutionState=lambda f: self.calls.append(("ses", f)) or 0)

    def _create(self, ref):
        ctx = ref._obj
        self.calls.append(("create",))
        self.contexts.append((ctx.Version, ctx.Flags, ctx.Reason.SimpleReasonString))
        return self.create

    def _set(self, h, r):
        self.calls.append(("set", h, r))
        return 0 if r == self.fail_request else 1

    def kinds(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def fake_power(fake_dll):
    return lambda **kw: FakePower(fake_dll, **kw)


def test_enabling_creates_one_request_with_both_kinds_and_wakes_the_display(fake_power):
    p = fake_power()
    blocker = power.SleepBlocker()
    blocker.set(True)
    assert p.contexts == [(0, 1, "Claude computer control")]
    assert p.calls == [("create",), ("set", 0x1234, 1), ("set", 0x1234, 0), ("ses", 2)]


def test_enabling_twice_is_idempotent(fake_power):
    p = fake_power()
    b = power.SleepBlocker()
    b.set(True)
    b.set(True)
    assert p.kinds().count("create") == 1


def test_disabling_twice_clears_and_closes_once(fake_power):
    p = fake_power()
    b = power.SleepBlocker()
    b.set(True)
    p.calls.clear()
    b.set(False)
    b.set(False)
    assert p.calls == [("clear", 0x1234, 1), ("clear", 0x1234, 0), ("close", 0x1234)]


def test_disabling_without_enabling_does_nothing(fake_power):
    p = fake_power()
    power.SleepBlocker().set(False)
    assert p.calls == []


def test_a_failed_second_request_holds_nothing(fake_power):
    p = fake_power(fail_request=0)
    b = power.SleepBlocker()
    with pytest.raises(BackendError):
        b.set(True)
    assert p.kinds()[-3:] == ["clear", "clear", "close"]
    assert "ses" not in p.kinds()
    p.fail_request = None
    p.calls.clear()
    b.set(True)  # nothing is held, so it starts again
    assert p.kinds().count("create") == 1


def test_a_failed_create_raises_and_holds_nothing(fake_power):
    p = fake_power(create=INVALID)
    with pytest.raises(BackendError):
        power.SleepBlocker().set(True)
    assert p.kinds() == ["create"]


def test_dropping_an_enabled_blocker_closes_its_request(fake_power):
    p = fake_power()
    b = power.SleepBlocker()
    b.set(True)
    del b
    assert p.kinds()[-1] == "close"
