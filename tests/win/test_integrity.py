"""cua.win.integrity: the reasons input is refused, and integrity levels, the input desktop and
WinBackend.input_blocked over fake DLLs (runs on the Mac and on Windows)."""

import ctypes
import os
import struct
import types

import pytest

from cua.core.backend import AppWindow
from cua.win import WinBackend, api, displays, integrity
from cua.win.integrity import blocked_reason, desktop_locked

LOW, MEDIUM, MEDIUM_PLUS, HIGH, SYSTEM = 0x1000, 0x2000, 0x2100, 0x3000, 0x4000
REFUSED = "Windows does not let this app send input to it"
LOCKED = "the screen is locked or a Windows security prompt is open"
TOKEN_QUERY, TOKEN_INTEGRITY_LEVEL = 0x0008, 25
DESKTOP_READOBJECTS, UOI_NAME = 0x0001, 2


@pytest.fixture(autouse=True)
def no_windows_error(monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)  # not on a Mac
    monkeypatch.setattr(ctypes, "set_last_error", lambda code: 0, raising=False)


# --- the reasons ------------------------------------------------------------------------------

def test_blocked_when_target_integrity_higher():
    reason = blocked_reason(MEDIUM, HIGH, "Диспетчер задач")
    assert reason == ("Диспетчер задач runs as administrator, and Windows does not let this app "
                      "send input to it; ask the user to do this step")


@pytest.mark.parametrize(("own", "target"), [
    (MEDIUM, MEDIUM), (HIGH, HIGH), (MEDIUM, LOW), (HIGH, MEDIUM), (SYSTEM, SYSTEM)])
def test_not_blocked_for_same_or_lower(own, target):
    assert blocked_reason(own, target, "Notepad") is None


@pytest.mark.parametrize(("own", "target"), [(MEDIUM, None), (HIGH, None), (HIGH, SYSTEM)])
def test_blocked_when_level_unknown_for_system_process(own, target):
    reason = blocked_reason(own, target, "The app with pid 4")
    assert reason == ("The app with pid 4 is a protected or system process, and Windows does not "
                      "let this app send input to it; ask the user to do this step")
    assert REFUSED in reason


def test_blocked_below_administrator_when_the_target_has_more_rights():
    reason = blocked_reason(MEDIUM, MEDIUM_PLUS, "Broker")
    assert reason.startswith("Broker runs with more rights than this app, and " + REFUSED)


def test_blocked_when_input_desktop_is_winlogon():
    assert desktop_locked("Winlogon") is True
    assert desktop_locked(None) is True  # the secure desktop cannot be opened
    assert desktop_locked("Default") is False


def test_displays_empty_when_locked(monkeypatch):
    monkeypatch.setattr(integrity, "input_desktop_name", lambda: "Winlogon")
    assert displays.list_displays() == []


# --- the input desktop over a fake user32 -----------------------------------------------------

class FakeDesktop:
    """The input desktop as OpenInputDesktop opens it; None: this process may not open it."""

    def __init__(self) -> None:
        self.name: str | None = "Default"
        self.open: set[int] = set()
        self.fail = False  # GetUserObjectInformationW fails

    def OpenInputDesktop(self, flags, inherit, access):
        assert (flags, inherit, access) == (0, False, DESKTOP_READOBJECTS)
        if self.name is None:
            return None
        self.open.add(70)
        return 70

    def GetUserObjectInformationW(self, obj, index, info, length, needed):
        assert obj in self.open and index == UOI_NAME
        assert length == ctypes.sizeof(info)  # in bytes
        if self.fail:
            return 0
        info.value = self.name
        needed._obj.value = (len(self.name) + 1) * 2
        return 1

    def CloseDesktop(self, desktop):
        self.open.remove(desktop)
        return 1


@pytest.fixture
def desktop(fake_dll):
    d = FakeDesktop()
    fake_dll("user32", **{name: getattr(d, name) for name in (
        "OpenInputDesktop", "GetUserObjectInformationW", "CloseDesktop")})
    return d


def test_input_desktop_name_is_read_and_the_desktop_closed(desktop):
    assert integrity.input_desktop_name() == "Default"
    desktop.name = "Winlogon"
    assert integrity.input_desktop_name() == "Winlogon"
    assert desktop.open == set()


def test_an_input_desktop_that_cannot_be_opened_or_named_has_no_name(desktop):
    desktop.fail = True
    assert integrity.input_desktop_name() is None
    assert desktop.open == set()
    desktop.name = None
    assert integrity.input_desktop_name() is None


# --- integrity levels over a fake kernel32 and advapi32 ---------------------------------------

def _value(handle):
    """A handle passed as a number or as an api.HANDLE."""
    return handle.value if isinstance(handle, api.HANDLE) else handle


class FakeTokens:
    """Processes as kernel32 opens them and their tokens as advapi32 reads them. Every handle
    opened stays in `open` until it is closed."""

    def __init__(self) -> None:
        # pid -> (creation time, integrity level); None: its token may not be opened
        self.processes: dict[int, tuple[int, int | None]] = {
            10: (1000, MEDIUM), 20: (2000, HIGH), 30: (3000, None)}
        self.open: dict[int, tuple[str, int]] = {}  # handle -> ("process" or "token", pid)
        self.read: list[int] = []  # the pids whose token's integrity level was read
        self.fail = ""
        self._handles = 500

    def _new(self, kind: str, pid: int) -> int:
        self._handles += 1
        self.open[self._handles] = (kind, pid)
        return self._handles

    def OpenProcess(self, access, inherit, pid):
        assert (access, inherit) == (0x1000, False)  # PROCESS_QUERY_LIMITED_INFORMATION
        return self._new("process", pid) if pid in self.processes else None

    def CloseHandle(self, handle):
        self.open.pop(_value(handle))
        return 1

    def GetProcessTimes(self, handle, created, exited, kernel, user):
        if self.fail == "GetProcessTimes":
            return 0
        created._obj.value = self.processes[self.open[handle][1]][0]
        return 1

    def OpenProcessToken(self, process, access, token):
        kind, pid = self.open[process]
        assert kind == "process" and access == TOKEN_QUERY
        if self.processes[pid][1] is None:
            return 0  # access denied
        token._obj.value = self._new("token", pid)
        return 1

    def GetTokenInformation(self, token, kind, info, length, returned):
        what, pid = self.open[_value(token)]
        assert what == "token" and kind == TOKEN_INTEGRITY_LEVEL
        if self.fail == "GetTokenInformation":
            return 0
        self.read.append(pid)
        # a TOKEN_MANDATORY_LABEL, then the SID it points to: S-1-16-<level>
        buffer = info._obj
        label = api.TOKEN_MANDATORY_LABEL.from_buffer(buffer)
        sid = struct.pack("<BB6sI", 1, 1, b"\0\0\0\0\0\x10", self.processes[pid][1])
        offset = ctypes.sizeof(label)
        assert length == ctypes.sizeof(buffer) >= offset + len(sid)
        ctypes.memmove(ctypes.addressof(buffer) + offset, sid, len(sid))
        label.Label.Sid, label.Label.Attributes = ctypes.addressof(buffer) + offset, 0x20
        returned._obj.value = offset + len(sid)
        return 1

    def GetSidSubAuthorityCount(self, sid):
        return ctypes.cast(sid + 1, ctypes.POINTER(api.BYTE))

    def GetSidSubAuthority(self, sid, index):
        return ctypes.cast(sid + 8 + 4 * index, ctypes.POINTER(api.DWORD))


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(integrity, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    return now


@pytest.fixture
def tokens(fake_dll, monkeypatch, clock):
    t = FakeTokens()
    fake_dll("kernel32", **{name: getattr(t, name) for name in (
        "OpenProcess", "CloseHandle", "GetProcessTimes")})
    fake_dll("advapi32", **{name: getattr(t, name) for name in (
        "OpenProcessToken", "GetTokenInformation", "GetSidSubAuthorityCount",
        "GetSidSubAuthority")})
    monkeypatch.setattr(integrity, "_cache", {})
    return t


def test_process_level_is_the_last_rid_of_the_token_label(tokens):
    assert integrity.process_level(10) == MEDIUM
    assert integrity.process_level(20) == HIGH
    assert tokens.open == {}  # the processes and their tokens


def test_process_level_is_none_when_the_token_cannot_be_read(tokens):
    assert integrity.process_level(30) is None  # a protected or system process
    assert integrity.process_level(99) is None  # it has ended
    tokens.fail = "GetTokenInformation"
    assert integrity.process_level(10) is None
    assert tokens.open == {}
    tokens.fail = ""
    assert integrity.process_level(10) == MEDIUM  # the failure was not cached


def test_process_level_is_cached_for_two_seconds(tokens, clock):
    assert integrity.process_level(10) == integrity.process_level(10) == MEDIUM
    clock[0] += 1.9
    assert integrity.process_level(10) == MEDIUM
    assert tokens.read == [10]
    clock[0] += 0.2  # 2.1 s after it was read
    tokens.processes[10] = (1000, LOW)  # the process lowered its own level
    assert integrity.process_level(10) == LOW
    assert tokens.read == [10, 10]
    assert tokens.open == {}


def test_a_reused_pid_does_not_inherit_the_old_level(tokens):
    assert integrity.process_level(10) == MEDIUM
    tokens.processes[10] = (5000, HIGH)  # a new process with that pid
    assert integrity.process_level(10) == HIGH


def test_without_its_start_time_a_level_is_read_but_not_cached(tokens):
    tokens.fail = "GetProcessTimes"
    assert integrity.process_level(10) == integrity.process_level(10) == MEDIUM
    assert tokens.read == [10, 10]
    assert integrity._cache == {}


def test_the_level_cache_keeps_the_latest_processes(tokens, monkeypatch):
    monkeypatch.setattr(integrity, "MAX_CACHED", 2)
    for pid in (11, 12, 13):
        tokens.processes[pid] = (pid, MEDIUM)
        integrity.process_level(pid)
    assert list(integrity._cache) == [(12, 12), (13, 13)]


# --- WinBackend.input_blocked -----------------------------------------------------------------

ADMIN_APP = AppWindow(42, "Диспетчер задач", None)
PLAIN_APP = AppWindow(43, "Notepad", None)


@pytest.fixture
def levels(fake_dll, monkeypatch):
    """The input desktop and the processes' levels as integrity reports them; asked: the pids
    whose level was asked for."""
    fake_dll("user32", SetProcessDpiAwarenessContext=lambda context: 1)
    state = types.SimpleNamespace(desktop="Default", asked=[],
                                  levels={os.getpid(): MEDIUM, 42: HIGH, 43: MEDIUM})

    def process_level(pid):
        state.asked.append(pid)
        return state.levels.get(pid)

    monkeypatch.setattr(integrity, "input_desktop_name", lambda: state.desktop)
    monkeypatch.setattr(integrity, "process_level", process_level)
    return state


def test_input_blocked_refuses_an_elevated_window(levels):
    backend = WinBackend()
    assert backend.input_blocked(ADMIN_APP) == blocked_reason(MEDIUM, HIGH, "Диспетчер задач")
    assert backend.input_blocked(PLAIN_APP) is None
    assert backend.input_blocked(None) is None
    assert levels.asked == [os.getpid(), 42, 43]  # this process's own level is read once


def test_input_blocked_refuses_a_process_whose_level_is_unknown(levels):
    reason = WinBackend().input_blocked(AppWindow(4, "The app with pid 4", None))
    assert reason is not None and REFUSED in reason


@pytest.mark.parametrize("name", ["Winlogon", None])
def test_input_blocked_refuses_every_receiver_on_the_secure_desktop(levels, name):
    levels.desktop = name
    backend = WinBackend()
    assert [backend.input_blocked(r) for r in (None, PLAIN_APP, ADMIN_APP)] == [LOCKED] * 3
    assert levels.asked == []  # the desktop is asked first


def test_input_blocked_takes_this_process_for_medium_if_its_level_is_unknown(levels):
    levels.levels[os.getpid()] = None
    backend = WinBackend()
    assert backend.input_blocked(PLAIN_APP) is None
    assert backend.input_blocked(ADMIN_APP) is not None
