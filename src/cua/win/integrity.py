"""Whether input can reach its receiver: integrity levels (UIPI) and the input desktop.

Windows drops, without an error, input a process sends to a window of a process at a higher
integrity level: an app run as administrator, a system process. While the lock screen or a UAC
prompt is up, input goes to the secure desktop, which no app can reach. Both are checked before
input is sent. A level is cached for a moment by pid and the process's start time, so a pid
Windows hands to a new process never brings back the old one's level.
"""

from __future__ import annotations

import os
import threading
import time
from ctypes import Structure, byref, create_unicode_buffer, sizeof

from . import api, procs

# the last RID of a token's mandatory label: an ordinary app runs at MEDIUM, one run as
# administrator at HIGH, services at SYSTEM
MEDIUM, HIGH, SYSTEM = 0x2000, 0x3000, 0x4000
USER_DESKTOP = "default"  # "Default", the user's desktop; the secure one is "Winlogon"
LOCKED_REASON = "the screen is locked or a Windows security prompt is open"
CACHE_S = 2.0  # a process may lower its own level
MAX_CACHED = 256  # processes; the oldest is forgotten first
TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25  # TokenIntegrityLevel of TOKEN_INFORMATION_CLASS
SECURITY_MAX_SID_SIZE = 68
DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2
_NAME_CHARS = 256

_cache: dict[tuple[int, int], tuple[float, int]] = {}  # (pid, start time) -> (read at, level)
_lock = threading.Lock()


class _Label(Structure):
    """What GetTokenInformation(TokenIntegrityLevel) writes: a TOKEN_MANDATORY_LABEL and, after
    it, the SID it points to."""

    _fields_ = [("label", api.TOKEN_MANDATORY_LABEL), ("sid", api.BYTE * SECURITY_MAX_SID_SIZE)]


def blocked_reason(own_level: int, target_level: int | None, app: str) -> str | None:
    """Why Windows drops input from a process at own_level to a window of app, whose process
    is at target_level (None: Windows does not say, as for a protected process); else None."""
    if target_level is not None and target_level <= own_level:
        return None
    if target_level is None or target_level >= SYSTEM:
        who = f"{app} is a protected or system process"
    elif target_level >= HIGH:
        who = f"{app} runs as administrator"
    else:
        who = f"{app} runs with more rights than this app"
    return (f"{who}, and Windows does not let this app send input to it; ask the user to do "
            "this step")


def desktop_locked(input_desktop_name: str | None) -> bool:
    """Whether input goes elsewhere than the user's desktop: to the lock screen or a UAC
    prompt on the secure desktop, which this process may not even open (None)."""
    return input_desktop_name is None or input_desktop_name.casefold() != USER_DESKTOP


def input_desktop_name() -> str | None:
    """The name of the desktop that gets input; None if this process may not open it."""
    user32 = api.user32
    desktop = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not desktop:
        return None
    try:
        name, needed = create_unicode_buffer(_NAME_CHARS), api.DWORD()
        if not user32.GetUserObjectInformationW(desktop, UOI_NAME, name, sizeof(name),
                                                byref(needed)):
            return None
        return name.value
    finally:
        user32.CloseDesktop(desktop)


def own_level() -> int:
    """This process's integrity level; MEDIUM, an ordinary app's, if Windows does not say."""
    level = process_level(os.getpid())
    return MEDIUM if level is None else level


def process_level(pid: int) -> int | None:
    """The integrity level of a running process; None if Windows does not say: the process has
    ended, or it is protected or a system process whose token this process may not read."""
    kernel32 = api.kernel32
    handle = kernel32.OpenProcess(procs.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        key, now = (pid, procs.start_time(handle)), time.monotonic()
        if key[1]:
            with _lock:
                known = _cache.get(key)
            if known is not None and now - known[0] < CACHE_S:
                return known[1]
        level = _token_level(handle)
    finally:
        kernel32.CloseHandle(handle)
    if level is not None and key[1]:
        with _lock:
            _cache.pop(key, None)  # put back last: the oldest is forgotten first
            if len(_cache) >= MAX_CACHED:
                del _cache[next(iter(_cache))]
            _cache[key] = (now, level)
    return level


def _token_level(process: int) -> int | None:
    """The last RID of the SID of the process token's mandatory label."""
    advapi32 = api.advapi32
    token = api.HANDLE()
    if not advapi32.OpenProcessToken(process, TOKEN_QUERY, byref(token)):
        return None
    try:
        label, size = _Label(), api.DWORD()
        if not advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, byref(label),
                                            sizeof(label), byref(size)):
            return None
        sid = label.label.Label.Sid
        count = advapi32.GetSidSubAuthorityCount(sid)[0] if sid else 0
        if not count:
            return None
        return advapi32.GetSidSubAuthority(sid, count - 1)[0]
    finally:
        api.kernel32.CloseHandle(token)
