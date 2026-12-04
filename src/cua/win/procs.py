"""Program names of processes, and the process a UWP app's window belongs to.

A program's name is the FileDescription in its exe's version resource ("Google Chrome"; on a
Russian Windows "Блокнот"), else the exe's name; the exe's name without extension, in lower
case ("notepad"), comes along so the agent can name a program in any language. Names are
cached by pid and the process's start time, so a pid Windows hands to a new process never
brings back the old one's name.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import byref, create_unicode_buffer
from pathlib import PureWindowsPath

from . import api

CORE_WINDOW_CLASS = "Windows.UI.Core.CoreWindow"
MAX_CACHED = 256  # processes; the oldest is forgotten first
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000  # granted for elevated and protected processes too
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
        key = (pid, _start_time(handle))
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


def _start_time(handle: int) -> int:
    """When the process started (FILETIME ticks); 0 if Windows does not say."""
    created, exited, kernel, user = (api.FILETIME() for _ in range(4))
    if not api.kernel32.GetProcessTimes(handle, byref(created), byref(exited), byref(kernel),
                                        byref(user)):
        return 0
    return created.value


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
