"""Launching programs, the app in front, bringing an app forward and the app Claude Code runs in.

launch_app looks for a program by name in this order and stops at the first it finds: (1) an
existing full path, or an exe in Windows' folders, on PATH or registered under App Paths
("notepad", "chrome"), never in the current folder; (2) a Start menu shortcut of the user or of
all users, by its file name; (3) an app of the Start menu's list, Store apps among them, by the
name the Start menu shows ("Блокнот" on a Russian Windows), from PowerShell's Get-StartApps; it
opens through shell:AppsFolder. Names match without regard to case or an .exe or .lnk
extension. Without PowerShell, (1) and (2) still work. The window it opens comes to the front.

The pids are those of windows.list_windows: a UWP app's is that of its CoreWindow.
"""

from __future__ import annotations

import contextlib
import ctypes
import difflib
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from ctypes import byref, create_unicode_buffer, sizeof
from pathlib import Path, PureWindowsPath

from ..core.backend import BackendError, WindowInfo
from . import api, procs, windows

LAUNCH_TIMEOUT_S = 10.0
WINDOW_WAIT_S = 3.0  # programs without windows (tray utilities) must not stall a launch
START_APPS_TTL_S = 60.0
POWERSHELL_TIMEOUT_S = 15.0
MAX_SUGGESTIONS = 3
# PowerShell 5.1 writes in the OEM code page unless told otherwise; the names may be Cyrillic
GET_START_APPS = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                  "Get-StartApps | ConvertTo-Json -Compress")
CREATE_NO_WINDOW = 0x08000000
# ShellExecuteExW: give the process handle; finish before returning (its thread then ends); no
# error dialogs. Not SEE_MASK_NO_CONSOLE (0x8000): that would give a console program the server's
# console; without it, it gets a new console of its own, as from Win+R.
SEE_MASK = 0x00000040 | 0x00000100 | 0x00000400
_SW_SHOWNORMAL = 1
_COINIT_APARTMENTTHREADED, _COINIT_DISABLE_OLE1DDE = 0x2, 0x4
_WAIT_TIMEOUT = 0x102
_POLL_S = 0.1
_PATH_CHARS = 32768  # the longest path Windows has
_APP_PATHS = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
_START_MENU = ("Microsoft", "Windows", "Start Menu", "Programs")

# A list of the programs a lookup knows: (name, what to open)
Listing = Callable[[], list[tuple[str, str]]]

_cached: tuple[float, list[tuple[str, str]]] | None = None  # (when, Get-StartApps' list)
_cache_lock = threading.Lock()


def _key(name: str) -> str:
    key = name.strip().casefold()
    stem, dot, extension = key.rpartition(".")
    return stem if dot and extension in ("exe", "lnk") else key


def match_name(name: str, candidates: list[str]) -> str | None:
    """The first candidate that is the name, case and an .exe or .lnk extension aside."""
    key = _key(name)
    return next((c for c in candidates if _key(c) == key), None) if key else None


def suggest(name: str, candidates: list[str]) -> list[str]:
    """Up to three candidates closest to the name, the closest first."""
    by_key: dict[str, str] = {}
    for c in candidates:
        if _key(c):
            by_key.setdefault(_key(c), c)
    close = difflib.get_close_matches(_key(name), list(by_key), n=MAX_SUGGESTIONS)
    return [by_key[k] for k in close]


def parse_start_apps(json_text: str) -> list[tuple[str, str]]:
    """(name, AppID) of each app from Get-StartApps | ConvertTo-Json: an object for one app, an
    array for more, nothing for none. ValueError if it is not JSON."""
    text = json_text.lstrip("\ufeff").strip()
    if not text:
        return []
    data = json.loads(text)
    return [(item["Name"], item["AppID"]) for item in (data if isinstance(data, list) else [data])
            if isinstance(item, dict) and isinstance(item.get("Name"), str)
            and isinstance(item.get("AppID"), str)]


def _pick(name: str, listed: list[tuple[str, str]]) -> str | None:
    """What to open for the name in a listing, the first match if several have it."""
    found = match_name(name, [n for n, _ in listed])
    return next((target for n, target in listed if n == found), None)


def start_menu_dirs() -> list[Path]:
    """The Start menu's program folders: the user's, then that of all users."""
    return [Path(base, *_START_MENU)
            for base in (os.environ.get("APPDATA"), os.environ.get("PROGRAMDATA")) if base]


def _shortcuts_in(dirs: list[Path]) -> list[tuple[str, str]]:
    """(name, path) of the shortcuts in these folders and their subfolders, the first folder's
    first; a shortcut's name is its file's name without .lnk."""
    found: list[tuple[str, str]] = []
    for folder in dirs:
        found += sorted((p.stem, str(p)) for p in folder.rglob("*")
                        if p.suffix.lower() == ".lnk" and p.is_file())
    return found


def start_menu_shortcuts() -> list[tuple[str, str]]:
    return _shortcuts_in(start_menu_dirs())


def find_shortcut(name: str, dirs: list[Path]) -> Path | None:
    """The shortcut with this name in these folders or below them, the first folder's first."""
    found = _pick(name, _shortcuts_in(dirs))
    return None if found is None else Path(found)


def find_exe(name: str) -> str | None:
    """The file a name stands for: an existing full path, else an exe in Windows' folders or on
    PATH ("notepad") or registered under App Paths ("chrome", which is on no search path).

    The current folder is never searched: it is the server's, which is the user's project, and a
    chrome.exe planted there must not run for "chrome". So a relative path is refused too."""
    if PureWindowsPath(name).name != name:  # a path
        if not os.path.isabs(name):
            raise BackendError(f"'{name}' is a relative path; give the full path of the program.")
        return name if os.path.isfile(name) else None
    if not _key(name):
        return None
    found = create_unicode_buffer(_PATH_CHARS)
    length = api.kernel32.SearchPathW(_search_path(), name, ".exe", _PATH_CHARS, found, None)
    if 0 < length < _PATH_CHARS and os.path.isfile(found.value):
        return found.value
    return _app_path(name)


def _search_path() -> str:
    """The folders a bare name is looked for in, for SearchPathW: Windows' own, then those of PATH
    given by full path. Without it SearchPathW would search the current folder as well."""
    folders = [_system_file("System32"), _system_file()]
    for entry in os.environ.get("PATH", "").split(";"):
        entry = entry.strip().strip('"')
        if entry and os.path.isabs(entry):  # not ".", nor another folder relative to this one
            folders.append(entry)
    return ";".join(folders)


def _app_path(name: str) -> str | None:
    """The exe registered under App Paths for the name, the user's before the machine's."""
    import winreg  # only Windows has it

    exe = name if name.casefold().endswith(".exe") else f"{name}.exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"{_APP_PATHS}\{exe}") as key:
                value, kind = winreg.QueryValueEx(key, "")
        except OSError:
            continue
        if not isinstance(value, str):
            continue
        path = value.strip().strip('"')
        if kind == winreg.REG_EXPAND_SZ:
            path = winreg.ExpandEnvironmentStrings(path)
        if os.path.isfile(path):
            return path
    return None


def start_apps() -> list[tuple[str, str]]:
    """(name, AppID) of the apps of the Start menu's list, from Get-StartApps, kept for a minute.
    OSError if PowerShell cannot give it (missing, not allowed, too slow); that is not kept."""
    global _cached
    with _cache_lock:
        if _cached is not None and time.monotonic() - _cached[0] < START_APPS_TTL_S:
            return _cached[1]
        listed = _get_start_apps()
        _cached = (time.monotonic(), listed)
        return listed


def _get_start_apps() -> list[tuple[str, str]]:
    # Get-StartApps is a function of a script module, which the Restricted execution policy of a
    # Windows client (its default) does not load; a policy set by Group Policy still wins.
    # stdin: the server's is the MCP pipe, which a child must never read.
    command = [_system_file("System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
               "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-Command", GET_START_APPS]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                              creationflags=CREATE_NO_WINDOW, timeout=POWERSHELL_TIMEOUT_S,
                              check=False)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"Get-StartApps gave no answer in {POWERSHELL_TIMEOUT_S:.0f} s") from exc
    if done.returncode != 0:
        reason = done.stderr.decode("utf-8-sig", errors="replace").strip()
        raise OSError(f"Get-StartApps failed: {reason}")
    try:
        return parse_start_apps(done.stdout.decode("utf-8-sig", errors="replace"))
    except ValueError as exc:
        raise OSError(f"Get-StartApps gave no JSON: {exc}") from exc


def resolve(name: str, exe_lookup: Callable[[str], str | None], shortcut_lookup: Listing,
            store_lookup: Listing) -> tuple[str, str]:
    """What to open for a name: ("exe", a path), ("shortcut", a .lnk's path) or ("store", an
    AppID). exe_lookup is asked for the name, the other two list the programs they know; they
    are asked in this order until one has the name. A lookup that fails with OSError (PowerShell
    is not allowed, say) has nothing. BackendError if none has the name, with the closest names
    the lookups listed."""
    if not _key(name):
        raise BackendError(f"No application named '{name}'.")
    try:
        exe = exe_lookup(name)
    except OSError:
        exe = None
    if exe:
        return "exe", exe
    known: list[str] = []
    for kind, lookup in (("shortcut", shortcut_lookup), ("store", store_lookup)):
        try:
            listed = lookup()
        except OSError:
            continue
        target = _pick(name, listed)
        if target is not None:
            return kind, target
        known += [n for n, _ in listed]
    close = suggest(name, known)
    hint = f" Did you mean: {', '.join(close)}?" if close else ""
    raise BackendError(f"No application named '{name}'.{hint}")


def launch_app(name: str) -> None:
    """Start a program, open a shortcut or an app of the Start menu's list, wait for a window of
    it and bring that window to the front, as `open -a` does on the Mac.

    Up to 10 s for the program to start (to wait for input), then up to 3 s for the window, as on
    the Mac. An app opened through the shell has no process to wait on: it gets the 10 s for its
    window, or 3 s if a window of a program with its name is open already (that program took
    the request). Which window is the program's, _launched_window says."""
    kind, target = resolve(name, find_exe, start_menu_shortcuts, start_apps)
    if kind == "store":
        file, parameters = _system_file("explorer.exe"), rf"shell:AppsFolder\{target}"
        names = [name]
    else:
        file, parameters = target, None
        names = [name, PureWindowsPath(target).stem]
    before = windows.list_windows()
    running = any(_is_window_of(w, None, names) for w in before)
    deadline = time.monotonic() + LAUNCH_TIMEOUT_S
    handle = _shell_execute(name, file, parameters)
    pid, started = None, True
    window_deadline = min(deadline, time.monotonic() + WINDOW_WAIT_S) if running else deadline
    if handle:
        try:
            if kind != "store":  # explorer.exe hands the app to the shell's process and exits
                pid = api.kernel32.GetProcessId(handle) or None
                left_ms = max(0, int((deadline - time.monotonic()) * 1000))
                started = api.user32.WaitForInputIdle(handle, left_ms) != _WAIT_TIMEOUT
                window_deadline = min(deadline, time.monotonic() + WINDOW_WAIT_S)
        finally:
            api.kernel32.CloseHandle(handle)
    found = _launched_window(pid, names, {w.id for w in before}, window_deadline,
                             any_new=kind == "store")
    if found is None:
        if not started:
            raise BackendError(f"{name} did not start within {LAUNCH_TIMEOUT_S:.0f} s.")
        return
    with contextlib.suppress(BackendError):  # it started: a window closed already is no failure
        windows.focus_window(found.id)


def _launched_window(pid: int | None, names: list[str], seen: set[str], deadline: float,
                     any_new: bool) -> WindowInfo | None:
    """The launched program's window: a window not in `seen` (new since the launch) of the
    process or with the name, as soon as there is one; with any_new (an app opened through the
    shell: no process, and its process may be named otherwise than its Start menu name), any
    new window as soon as there is one. At the deadline, a window of the process or with the name
    that was open already (a program that brings its open window back instead of opening one).
    Else None: a new window of another program is never taken for it (another app's dialog
    must not come forward, nor get the key focus_window may press)."""
    while True:
        listed = windows.list_windows()
        new = [w for w in listed if w.id not in seen]
        found = next((w for w in new if _is_window_of(w, pid, names)), None)
        if found is None and any_new and new:
            found = new[0]
        if found is not None:
            return found
        if time.monotonic() >= deadline:
            return next((w for w in listed if _is_window_of(w, pid, names)), None)
        time.sleep(_POLL_S)


def _is_window_of(w: WindowInfo, pid: int | None, names: list[str]) -> bool:
    return w.pid == pid or any(match_name(n, [w.exe, w.app]) for n in names)


def _system_file(*parts: str) -> str:
    """A file of Windows itself, by its full path: no program of the same name elsewhere (the
    current folder, PATH) stands in for it."""
    return str(PureWindowsPath(os.environ.get("SystemRoot") or r"C:\Windows", *parts))


def _shell_execute(name: str, file: str, parameters: str | None) -> int | None:
    """ShellExecuteExW(file, parameters): a handle to the process it started, which the caller
    closes, or None if it started none (a program already running took the request).

    It runs on a thread of its own in a single-threaded COM apartment, as the shell's extensions
    expect and as .NET's Process.Start does: the server's threads are in the multithreaded one
    (see uia)."""
    ole32, shell32 = api.ole32, api.shell32  # loaded here, so the thread has nothing to raise
    info = api.SHELLEXECUTEINFOW(cbSize=sizeof(api.SHELLEXECUTEINFOW), fMask=SEE_MASK,
                                 lpFile=file, lpParameters=parameters, nShow=_SW_SHOWNORMAL)
    outcome: list[tuple[int, int]] = []  # (what ShellExecuteExW returned, its Windows error)

    def run() -> None:
        hr = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED | _COINIT_DISABLE_OLE1DDE)
        try:
            outcome.append((shell32.ShellExecuteExW(byref(info)), ctypes.get_last_error()))
        finally:
            if hr >= 0:
                ole32.CoUninitialize()

    thread = threading.Thread(target=run, name="cua-shell-execute", daemon=True)
    thread.start()
    thread.join()
    ok, code = outcome[0]
    if not ok:
        raise api.error(f"Starting {name}", code)
    return info.hProcess or None


def front_app_pid() -> int | None:
    """The pid of the foreground window's app; None while Windows switches the foreground."""
    front = windows.front_window()
    return None if front is None else front.pid


def activate_app(pid: int) -> None:
    """The app's front window comes forward (the list runs front to back); its other windows
    stay put. An app that runs without a window stays as it is."""
    window = next((w for w in windows.list_windows() if w.pid == pid), None)
    if window is not None:
        windows.focus_window(window.id)
    elif pid not in procs.parent_pids():
        raise BackendError(f"No running app with pid {pid}.")


# Never the host by name alone: the Claude Code CLI and Claude Desktop are both claude.exe.
NON_HOST_EXES = frozenset({
    "", "bash", "claude", "cmd", "conhost", "cua-mcp", "explorer", "git", "language_server",
    "node", "powershell", "pwsh", "python", "python3", "pythonw", "sh", "uv",
})


def outermost_with_window(chain: list[int], has_window: Callable[[int], bool],
                          shell: int | None = None) -> int | None:
    """The outermost process of a parent chain (nearest first) that has a window, below the
    shell: programs started from the Start menu, the taskbar or a folder window are children of
    the shell's process (explorer.exe), which has folder windows of its own."""
    host = None
    for pid in chain:
        if pid == shell:
            break
        if has_window(pid):
            host = pid
    return host


def sibling_window_pid(
    chain: list[int],
    listed: list[WindowInfo],
    exe_of: Callable[[int], str | None],
    shell: int | None = None,
) -> int | None:
    """When an app's background process spawns the server while a sibling process of the same
    executable owns the visible window (multi-process Electron / IDE setups), pick the frontmost
    window of the outermost such ancestor executable below the shell."""
    host = None
    for pid in chain:
        if pid == shell:
            break
        exe = (exe_of(pid) or "").lower()
        if exe in NON_HOST_EXES:
            continue
        match = next((w.pid for w in listed if w.exe.lower() == exe), None)
        if match is not None:
            host = match
    return host


def host_app_pid() -> int | None:
    """The host app (Antigravity, Claude, Windows Terminal, VS Code...): the outermost
    ancestor of this process with an ordinary window below the shell, or a sibling GUI window
    of that ancestor executable; None if none has one."""
    chain = procs.parent_chain(os.getpid(), procs.parent_pids(), procs.started_at)
    listed = windows.list_windows()
    with_window = {w.pid for w in listed}
    shell = windows.shell_pid()
    direct = outermost_with_window(chain, with_window.__contains__, shell)
    if direct is not None:
        return direct
    return sibling_window_pid(chain, listed, lambda pid: procs.process_names(pid)[1], shell)
