"""Program names of processes, the process a UWP app's window belongs to, and parent processes.

A program's name is the FileDescription in its exe's version resource ("Google Chrome"; on a
Russian Windows "Блокнот"), else the exe's name; the exe's name without extension, in lower
case ("notepad"), comes along so the agent can name a program in any language. Names are
cached by pid and the process's start time, so a pid Windows hands to a new process never
brings back the old one's name.
"""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import byref, create_unicode_buffer, sizeof
from pathlib import PureWindowsPath

from . import api

CORE_WINDOW_CLASS = "Windows.UI.Core.CoreWindow"
MAX_CACHED = 256  # processes; the oldest is forgotten first
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000  # granted for elevated and protected processes too
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_PATH_CHARS = 32768  # the longest path Windows has
_TRANSLATION = r"\VarFileInfo\Translation"

_cache: dict[tuple[int, int], tuple[str, str]] = {}  # (pid, start time) -> names
_lock = threading.Lock()


def app_names(file_description: str | None, exe_path: str) -> tuple[str, str]:
    """(program name, exe name in lower case) from the exe's FileDescription and path."""
    stem = PureWindowsPath(exe_path).stem
    return (file_description or "").strip() or stem, stem.lower()


def uwp_app_pid(frame_pid: int, children: list[tuple[str, int]]) -> int:
    """The process of a UWP app whose ApplicationFrameWindow has these children (class, pid):
    that of its CoreWindow. A suspended app's CoreWindow leaves the frame: then the frame's."""
    return next((pid for cls, pid in children if cls == CORE_WINDOW_CLASS), frame_pid)


def process_names(pid: int) -> tuple[str, str]:
    """(program name, exe name) of a running process. One that cannot be asked (it has just
    ended, or it is a system process) is named by its pid, with no exe name."""
    kernel32 = api.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return _unknown(pid)
    try:
        key = (pid, start_time(handle))
        if key[1]:
            with _lock:
                known = _cache.get(key)
            if known is not None:
                return known
        path = _image_path(handle)
    finally:
        kernel32.CloseHandle(handle)
    if not path:
        return _unknown(pid)
    names = app_names(_file_description(path), path)
    if key[1]:
        with _lock:
            if len(_cache) >= MAX_CACHED:
                del _cache[next(iter(_cache))]
            _cache[key] = names
    return names


def _unknown(pid: int) -> tuple[str, str]:
    return f"The app with pid {pid}", ""


def start_time(handle: int) -> int:
    """When the process started (FILETIME ticks); 0 if Windows does not say."""
    created, exited, kernel, user = (api.FILETIME() for _ in range(4))
    if not api.kernel32.GetProcessTimes(handle, byref(created), byref(exited), byref(kernel),
                                        byref(user)):
        return 0
    return created.value


def started_at(pid: int) -> int:
    """When the process with this pid started (FILETIME ticks); 0 if it cannot be asked."""
    kernel32 = api.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return 0
    try:
        return start_time(handle)
    finally:
        kernel32.CloseHandle(handle)


def parent_pids() -> dict[int, int]:
    """The parent pid of every running process, from a snapshot of the process list. A parent
    may have ended since, and Windows may have given its pid to a newer process."""
    kernel32 = api.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        raise api.error("CreateToolhelp32Snapshot")
    try:
        found: dict[int, int] = {}
        entry = api.PROCESSENTRY32W(dwSize=sizeof(api.PROCESSENTRY32W))
        more = kernel32.Process32FirstW(snapshot, byref(entry))
        while more:
            found[entry.th32ProcessID] = entry.th32ParentProcessID
            more = kernel32.Process32NextW(snapshot, byref(entry))
        return found
    finally:
        kernel32.CloseHandle(snapshot)


def parent_chain(pid: int, parents: dict[int, int],
                 started: Callable[[int], int] | None = None) -> list[int]:
    """pid and its ancestors, nearest first, by parent_pids. The walk ends at a parent that is no
    longer running, at the idle process (pid 0) and at a loop; given when processes started
    (started: FILETIME ticks, 0 if unknown), also at a parent started after its child: the
    parent ended and Windows gave its pid to a newer process."""
    chain = [pid]
    born = started(pid) if started else 0
    while True:
        parent = parents.get(chain[-1], 0)
        if not parent or parent not in parents or parent in chain:
            return chain
        parent_born = started(parent) if started else 0
        if born and parent_born > born:
            return chain
        chain.append(parent)
        born = parent_born or born  # unknown: the next parent must be older than the child


def _image_path(handle: int) -> str | None:
    path, size = create_unicode_buffer(_PATH_CHARS), api.DWORD(_PATH_CHARS)
    if not api.kernel32.QueryFullProcessImageNameW(handle, 0, path, byref(size)):
        return None
    return path.value


def _file_description(path: str) -> str | None:
    """FileDescription in the language and code page the version resource lists first; Windows
    reads it from the exe's MUI file for the user's language when there is one."""
    version = api.version
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None
    block = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path, 0, size, block):
        return None
    value, length = api.LPVOID(), api.UINT()
    if (not version.VerQueryValueW(block, _TRANSLATION, byref(value), byref(length))
            or length.value < ctypes.sizeof(api.WORD) * 2):
        return None
    language, code_page = (api.WORD * 2).from_address(value.value)
    key = rf"\StringFileInfo\{language:04X}{code_page:04X}\FileDescription"
    if not version.VerQueryValueW(block, key, byref(value), byref(length)) or not length.value:
        return None
    return ctypes.wstring_at(value.value, length.value).split("\0", 1)[0]
