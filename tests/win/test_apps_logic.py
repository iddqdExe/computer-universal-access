"""cua.win.apps and the process walk of cua.win.procs: finding a program by name, launching it,
the app in front, bringing an app forward and the app Claude Code runs in, over fake DLLs, a fake
registry and a fake PowerShell (runs on the Mac and on Windows)."""

import ctypes
import json
import os
import subprocess
import sys
import threading
import types

import pytest

from cua.core.backend import AppWindow, BackendError, WindowInfo
from cua.core.geometry import Rect
from cua.win import WinBackend, api, apps, procs, windows

OWN = os.getpid()
NOTEPAD = r"C:\Windows\System32\notepad.exe"
CALCULATOR_ID = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
NOTEPAD_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\notepad.exe"
SEE_MASK = 0x40 | 0x100 | 0x400  # NOCLOSEPROCESS, NOASYNC, FLAG_NO_UI; never NO_CONSOLE (0x8000)
STA = 0x2 | 0x4  # COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE
WAIT_TIMEOUT = 0x102
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
GET_START_APPS = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                  "Get-StartApps | ConvertTo-Json -Compress")


@pytest.fixture(autouse=True)
def no_windows_error(monkeypatch):
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)  # not on a Mac
    monkeypatch.setattr(ctypes, "set_last_error", lambda code: 0, raising=False)


class Clock:
    """time as apps sees it: it moves only when apps sleeps or a fake call takes time."""

    def __init__(self):
        self.now = 100.0
        self.slept = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept += seconds
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(apps, "time", types.SimpleNamespace(monotonic=c.monotonic, sleep=c.sleep))
    return c


def window(pid, exe="notepad", app="Notepad", hwnd=0x1A2B, title="") -> WindowInfo:
    return WindowInfo(id=str(hwnd), app=app, pid=pid, title=title,
                      bounds=Rect(0, 0, 800, 600), exe=exe)


# --- names ----------------------------------------------------------------------------------


def test_parse_start_apps_object_and_array():
    one = '{"Name":"Калькулятор","AppID":"Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"}'
    many = ('[{"Name":"Блокнот","AppID":"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\\\notepad.exe"},'
            '{"Name":"Calculator","AppID":"Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"}]')
    assert apps.parse_start_apps(one) == [("Калькулятор", CALCULATOR_ID)]
    assert apps.parse_start_apps(many) == [("Блокнот", NOTEPAD_ID), ("Calculator", CALCULATOR_ID)]
    assert apps.parse_start_apps("\ufeff" + one + "\r\n") == [("Калькулятор", CALCULATOR_ID)]
    assert apps.parse_start_apps("") == apps.parse_start_apps("\r\n") == []  # no apps at all
    # an entry without a name or an AppID is left out
    assert apps.parse_start_apps('[{"Name":"A"},{"Name":null,"AppID":"b"},7]') == []
    with pytest.raises(ValueError):
        apps.parse_start_apps("Get-StartApps : The term is not recognized")


def test_match_name_ignores_case_and_extension():
    names = ["Paint", "notepad", "Блокнот"]
    assert apps.match_name("NOTEPAD.exe", names) == "notepad"
    assert apps.match_name(" блокнот.LNK ", names) == "Блокнот"
    assert apps.match_name("paint", ["Notepad.lnk", "Paint.exe"]) == "Paint.exe"
    assert apps.match_name("note", names) is None
    assert apps.match_name("notepad.txt", names) is None
    assert apps.match_name("", ["", ".exe"]) is None
    assert apps.match_name(".exe", ["", ".lnk"]) is None


def test_suggest_offers_up_to_three_close_names():
    names = ["notepad", "Notepad.exe", "notepad++", "Paint", "WordPad", "note"]
    assert apps.suggest("notepd", names) == ["notepad", "notepad++", "note"]
    assert apps.suggest("Блкнот", ["Блокнот", "Paint"]) == ["Блокнот"]
    assert apps.suggest("zzz", names) == []


def test_find_shortcut_in_nested_start_menu(tmp_path):
    user, common = tmp_path / "user", tmp_path / "common"
    (user / "Accessories").mkdir(parents=True)
    (common / "System Tools" / "More").mkdir(parents=True)
    notepad = common / "System Tools" / "More" / "Блокнот.lnk"
    notepad.write_bytes(b"")
    (user / "Accessories" / "Блокнот.txt").write_bytes(b"")  # not a shortcut
    (user / "Accessories" / "Paint.LNK").write_bytes(b"")
    (common / "Paint.lnk").write_bytes(b"")
    (common / "Folder.lnk").mkdir()  # a folder, not a shortcut
    dirs = [user, common, tmp_path / "missing"]
    assert apps.find_shortcut("блокнот", dirs) == notepad
    assert apps.find_shortcut("Блокнот.lnk", dirs) == notepad
    assert apps.find_shortcut("paint", dirs) == user / "Accessories" / "Paint.LNK"  # the user's
    assert apps.find_shortcut("Folder", dirs) is None
    assert apps.find_shortcut("Calculator", dirs) is None


def test_start_menu_dirs_are_the_users_then_all_users(monkeypatch):
    monkeypatch.setenv("APPDATA", "/users/me/roaming")
    monkeypatch.setenv("PROGRAMDATA", "/programdata")
    menu = ("Microsoft", "Windows", "Start Menu", "Programs")
    assert apps.start_menu_dirs() == [apps.Path("/users/me/roaming", *menu),
                                      apps.Path("/programdata", *menu)]
    monkeypatch.delenv("APPDATA")
    assert apps.start_menu_dirs() == [apps.Path("/programdata", *menu)]


# --- the search order -----------------------------------------------------------------------


class Lookups:
    """The three lookups of resolve, recording the order they are asked in."""

    def __init__(self, exes=None, shortcuts=(), store=()):
        self.exes, self.shortcuts, self.store = exes or {}, shortcuts, store
        self.asked = []

    def exe(self, name):
        self.asked.append("exe")
        if isinstance(self.exes, Exception):
            raise self.exes
        return self.exes.get(name)

    def shortcut(self):
        self.asked.append("shortcut")
        if isinstance(self.shortcuts, Exception):
            raise self.shortcuts
        return list(self.shortcuts)

    def start(self):
        self.asked.append("store")
        if isinstance(self.store, Exception):
            raise self.store
        return list(self.store)

    def resolve(self, name):
        return apps.resolve(name, self.exe, self.shortcut, self.start)


def test_launch_order_exe_then_shortcut_then_store():
    lnk = r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Блокнот.lnk"
    look = Lookups({"notepad": NOTEPAD}, [("Paint", r"C:\Paint.lnk"), ("Блокнот", lnk)],
                   [("Блокнот", NOTEPAD_ID), ("Calculator", CALCULATOR_ID)])
    assert look.resolve("notepad") == ("exe", NOTEPAD)
    assert look.asked == ["exe"]
    look.asked.clear()
    assert look.resolve("БЛОКНОТ") == ("shortcut", lnk)  # found before the Start menu's list
    assert look.asked == ["exe", "shortcut"]
    look.asked.clear()
    assert look.resolve("calculator") == ("store", CALCULATOR_ID)
    assert look.asked == ["exe", "shortcut", "store"]


def test_without_powershell_the_error_suggests_the_shortcuts_names():
    look = Lookups(shortcuts=[("Блокнот", r"C:\Блокнот.lnk"), ("Paint", r"C:\Paint.lnk")],
                   store=FileNotFoundError("powershell.exe"))
    with pytest.raises(BackendError,
                       match=r"^No application named 'Блкнот'\. Did you mean: Блокнот\?$"):
        look.resolve("Блкнот")
    assert look.asked == ["exe", "shortcut", "store"]


def test_a_lookup_that_fails_finds_nothing():
    look = Lookups(OSError("bad"), PermissionError("Start Menu"), [("Calculator", CALCULATOR_ID)])
    assert look.resolve("Calculator") == ("store", CALCULATOR_ID)
    look = Lookups(store=OSError("Get-StartApps failed"))
    with pytest.raises(BackendError, match=r"^No application named 'Calculator'\.$"):
        look.resolve("Calculator")


def test_suggestions_come_from_every_list():
    look = Lookups(shortcuts=[("Paint", r"C:\Paint.lnk")],
                   store=[("Calculator", CALCULATOR_ID), ("Paint 3D", "Microsoft.MSPaint!App")])
    with pytest.raises(BackendError, match=r"^No application named 'paint3d'\. "
                                           r"Did you mean: Paint 3D, Paint\?$"):
        look.resolve("paint3d")


def test_a_blank_name_is_looked_up_nowhere():
    look = Lookups()
    with pytest.raises(BackendError, match=r"^No application named ' '\.$"):
        look.resolve(" ")
    assert look.asked == []


# --- exes: a path, the search path, App Paths -----------------------------------------------


class FakeRegistry:
    """winreg with App Paths keys: (root, subkey) -> (default value, type)."""

    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = "HKCU", "HKLM"
    REG_SZ, REG_EXPAND_SZ = 1, 2

    def __init__(self, base):
        self.keys = {}
        self.opened = []
        self.closed = 0
        self.base = base

    def OpenKey(self, root, subkey):
        self.opened.append((root, subkey))
        if (root, subkey.lower()) not in self.keys:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        registry = self

        class Key:
            value = self.keys[root, subkey.lower()]

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                registry.closed += 1

        return Key()

    def QueryValueEx(self, key, name):
        assert name == ""  # the default value
        return key.value

    def ExpandEnvironmentStrings(self, text):
        return text.replace("%BASE%", str(self.base))


APP_PATHS = r"software\microsoft\windows\currentversion\app paths"


@pytest.fixture
def registry(monkeypatch, tmp_path):
    reg = FakeRegistry(tmp_path)
    monkeypatch.setitem(sys.modules, "winreg", reg)
    return reg


@pytest.fixture
def search_path(fake_dll, monkeypatch, tmp_path):
    """SearchPathW over the real files of the folders it is given, as Windows searches them."""
    asked = []  # (folders, name)

    def SearchPathW(path, name, extension, size, buffer, file_part):
        assert (extension, file_part) == (".exe", None)
        assert path is not None  # NULL would search the current folder too
        assert size == len(buffer)
        asked.append((path, name))
        full = name if "." in name else name + extension
        for folder in path.split(";"):
            if os.path.isfile(os.path.join(folder, full)):
                buffer.value = os.path.join(folder, full)
                return len(buffer.value)
        return 0

    fake_dll("kernel32", SearchPathW=SearchPathW)
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    return types.SimpleNamespace(asked=asked, bin=bin_dir)


def test_find_exe_takes_an_existing_path(tmp_path, search_path, registry):
    exe = tmp_path / "Tools" / "app.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    assert apps.find_exe(str(exe)) == str(exe)
    assert apps.find_exe(str(tmp_path / "Tools" / "gone.exe")) is None
    assert apps.find_exe(str(tmp_path / "Tools")) is None  # a folder is no program
    assert search_path.asked == [] and registry.opened == []  # a path is not searched for


@pytest.mark.parametrize("name", [r"Tools\app.exe", "./Tools/app.exe", r"..\app.exe"])
def test_find_exe_refuses_a_relative_path(tmp_path, monkeypatch, search_path, registry, name):
    (tmp_path / "Tools").mkdir()
    (tmp_path / "Tools" / "app.exe").write_bytes(b"MZ")
    monkeypatch.chdir(tmp_path / "Tools")
    with pytest.raises(BackendError, match=r"is a relative path; give the full path of the "
                                           r"program\.$"):
        apps.find_exe(name)
    assert search_path.asked == [] and registry.opened == []


def test_find_exe_on_the_search_path(search_path, registry):
    tool = search_path.bin / "cua-tool.exe"
    tool.write_bytes(b"MZ")
    assert apps.find_exe("cua-tool") == apps.find_exe("cua-tool.exe") == str(tool)
    assert registry.opened == []


def test_find_exe_never_takes_a_program_of_the_current_folder(tmp_path, monkeypatch,
                                                              search_path, registry):
    project = tmp_path / "project"  # the server's folder: a cloned repository, say
    (project / "sub").mkdir(parents=True)
    (project / "chrome.exe").write_bytes(b"MZ")
    (project / "sub" / "chrome.exe").write_bytes(b"MZ")
    monkeypatch.chdir(project)
    quoted = tmp_path / "Program Files"
    quoted.mkdir()
    monkeypatch.setenv("PATH", f'.;sub;;{search_path.bin}; "{quoted}" ')
    assert apps.find_exe("chrome") is None
    (folders, name), = search_path.asked
    assert folders == rf"C:\Windows\System32;C:\Windows;{search_path.bin};{quoted}"
    installed = quoted / "chrome.exe"
    installed.write_bytes(b"MZ")
    assert apps.find_exe("chrome") == str(installed)


def test_find_exe_under_app_paths_the_users_first(tmp_path, search_path, registry):
    mine, machines = tmp_path / "mine.exe", tmp_path / "chrome.exe"
    mine.write_bytes(b"MZ")
    machines.write_bytes(b"MZ")
    registry.keys["HKLM", APP_PATHS + r"\chrome.exe"] = (f"%BASE%{os.sep}chrome.exe",
                                                         registry.REG_EXPAND_SZ)
    assert apps.find_exe("chrome") == str(machines)
    assert registry.opened == [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\App Paths"
                                        r"\chrome.exe"),
                               ("HKLM", r"Software\Microsoft\Windows\CurrentVersion\App Paths"
                                        r"\chrome.exe")]
    registry.keys["HKCU", APP_PATHS + r"\chrome.exe"] = (f'"{mine}"', registry.REG_SZ)
    assert apps.find_exe("Chrome.exe") == str(mine)
    assert registry.closed == 2  # every key opened is closed


def test_find_exe_skips_a_registered_exe_that_is_gone(tmp_path, search_path, registry):
    chrome = tmp_path / "chrome.exe"
    chrome.write_bytes(b"MZ")
    registry.keys["HKCU", APP_PATHS + r"\chrome.exe"] = (str(tmp_path / "old.exe"),
                                                         registry.REG_SZ)
    registry.keys["HKLM", APP_PATHS + r"\chrome.exe"] = (str(chrome), registry.REG_SZ)
    assert apps.find_exe("chrome") == str(chrome)
    assert apps.find_exe("Блокнот") is None
    assert apps.find_exe("  ") is None


# --- Get-StartApps --------------------------------------------------------------------------


class FakePowerShell:
    def __init__(self, stdout=b"", returncode=0, stderr=b"", error=None):
        self.stdout, self.returncode, self.stderr, self.error = stdout, returncode, stderr, error
        self.runs = []

    def run(self, args, **kwargs):
        self.runs.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(args, self.returncode, self.stdout, self.stderr)


@pytest.fixture
def powershell(monkeypatch, clock):
    ps = FakePowerShell()
    monkeypatch.setattr(subprocess, "run", ps.run)
    monkeypatch.setattr(apps, "_cached", None)
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    return ps


# UTF-8 with a byte order mark, as PowerShell writes it once told to use UTF-8
START_APPS_JSON = "\ufeff{}\r\n".format(json.dumps(
    [{"Name": "Блокнот", "AppID": NOTEPAD_ID}, {"Name": "Calculator", "AppID": CALCULATOR_ID}],
    ensure_ascii=False)).encode("utf-8")


def test_start_apps_runs_powershell_without_a_window_or_the_servers_stdin(powershell):
    powershell.stdout = START_APPS_JSON
    assert apps.start_apps() == [("Блокнот", NOTEPAD_ID), ("Calculator", CALCULATOR_ID)]
    (args, kwargs), = powershell.runs
    assert args == [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-Command", GET_START_APPS]
    assert kwargs == dict(stdin=subprocess.DEVNULL, capture_output=True,
                          creationflags=0x08000000, timeout=15.0, check=False)


def test_start_apps_are_kept_for_a_minute(powershell, clock):
    powershell.stdout = START_APPS_JSON
    first = apps.start_apps()
    clock.now += 59
    assert apps.start_apps() == first and len(powershell.runs) == 1
    clock.now += 2
    assert apps.start_apps() == first and len(powershell.runs) == 2


@pytest.mark.parametrize("failure", [
    dict(returncode=1, stderr=b"Get-StartApps : running scripts is disabled"),
    dict(stdout=b"not json"),
    dict(error=subprocess.TimeoutExpired("powershell", 15)),
    dict(error=FileNotFoundError(2, "No such file")),
])
def test_start_apps_that_powershell_cannot_give_are_an_os_error_and_not_kept(powershell, failure):
    for name, value in failure.items():
        setattr(powershell, name, value)
    with pytest.raises(OSError):
        apps.start_apps()
    with pytest.raises(OSError):
        apps.start_apps()
    assert len(powershell.runs) == 2


# --- launching ------------------------------------------------------------------------------


class FakeShell:
    """ShellExecuteExW, the COM apartment of the thread that calls it, and the process handle it
    gives: GetProcessId, WaitForInputIdle (which takes `idle_s` of the clock) and CloseHandle."""

    def __init__(self, clock, fake_dll):
        self.clock = clock
        self.calls = []
        self.infos = []
        self.process = 0x99  # the handle ShellExecuteExW gives; None: no process started
        self.pid = 4321
        self.ok = True
        self.idle_s = 0.5
        self.idle_result = 0
        self.closed = []
        self.threads = []
        fake_dll("shell32", ShellExecuteExW=self.ShellExecuteExW)
        fake_dll("ole32", CoInitializeEx=self.CoInitializeEx, CoUninitialize=self.CoUninitialize)
        fake_dll("kernel32", GetProcessId=self.GetProcessId, CloseHandle=self.CloseHandle)
        fake_dll("user32", WaitForInputIdle=self.WaitForInputIdle)

    def CoInitializeEx(self, reserved, flags):
        self.calls.append(("CoInitializeEx", reserved, flags))
        self.threads.append(threading.current_thread())
        return 0

    def CoUninitialize(self):
        self.calls.append(("CoUninitialize",))

    def ShellExecuteExW(self, info):
        i = info._obj
        self.calls.append(("ShellExecuteExW",))
        self.threads.append(threading.current_thread())
        self.infos.append(dict(cbSize=i.cbSize, fMask=i.fMask, hwnd=i.hwnd, lpVerb=i.lpVerb,
                               lpFile=i.lpFile, lpParameters=i.lpParameters,
                               lpDirectory=i.lpDirectory, nShow=i.nShow))
        if not self.ok:
            return 0
        i.hProcess = self.process
        return 1

    def GetProcessId(self, handle):
        assert handle == self.process
        return self.pid

    def WaitForInputIdle(self, handle, milliseconds):
        self.calls.append(("WaitForInputIdle", handle, milliseconds))
        self.clock.now += self.idle_s
        return self.idle_result

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


@pytest.fixture
def shell(clock, fake_dll, monkeypatch):
    s = FakeShell(clock, fake_dll)
    s.windows = []  # (from this clock time on, the window) as list_windows lists them
    s.focused = []
    s.focus_fails = False

    def focus_window(window_id):
        s.focused.append(window_id)
        if s.focus_fails:
            raise BackendError(f"No window with id {window_id}; call list_windows for current ids.")

    monkeypatch.setattr(windows, "list_windows",
                        lambda: [w for at, w in s.windows if clock.now >= at])
    monkeypatch.setattr(windows, "focus_window", focus_window)
    monkeypatch.setattr(apps, "find_exe", lambda name: NOTEPAD if name.lower() == "notepad"
                        else None)
    monkeypatch.setattr(apps, "start_menu_shortcuts", lambda: [("Paint", r"C:\Menu\Paint.lnk")])
    monkeypatch.setattr(apps, "start_apps", lambda: [("Calculator", CALCULATOR_ID)])
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    return s


def test_launch_app_starts_an_exe_and_brings_its_window_forward(shell, clock):
    start = clock.now
    shell.windows = [(start + 2.0, window(4321, hwnd=0x10))]
    apps.launch_app("notepad")
    assert shell.infos == [dict(cbSize=112, fMask=SEE_MASK, hwnd=None, lpVerb=None,
                                lpFile=NOTEPAD, lpParameters=None, lpDirectory=None, nShow=1)]
    assert shell.calls == [("CoInitializeEx", None, STA), ("ShellExecuteExW",),
                           ("CoUninitialize",), ("WaitForInputIdle", 0x99, 10000)]
    # ShellExecuteExW runs on a thread of its own, in a single-threaded apartment
    assert shell.threads[0] is shell.threads[1] is not threading.current_thread()
    assert shell.closed == [0x99]
    assert shell.focused == ["16"]
    assert clock.now == pytest.approx(start + 2.0, abs=0.11)


def test_the_window_may_be_of_another_process_with_the_programs_name(shell, clock):
    # Chrome or the Store's Notepad hand the launch to a process of their own and exit
    shell.windows = [(0, window(1111, exe="chrome", app="Google Chrome", hwnd=0x11)),
                     (clock.now + 1.0, window(2222, exe="notepad", app="Блокнот", hwnd=0x12))]
    start = clock.now
    apps.launch_app("NOTEPAD")
    assert clock.now == pytest.approx(start + 1.0, abs=0.11)
    assert shell.focused == ["18"] and shell.closed == [0x99]


def test_an_open_window_of_the_program_does_not_end_the_wait_for_its_new_one(shell, clock):
    shell.windows = [(0, window(2222, hwnd=0x20)), (clock.now + 2.0, window(4321, hwnd=0x21))]
    start = clock.now
    apps.launch_app("notepad")
    assert clock.now == pytest.approx(start + 2.0, abs=0.11)
    assert shell.focused == ["33"]


def test_without_a_new_window_the_programs_open_window_comes_forward(shell, clock):
    # a program that brings its open window back instead of opening one
    shell.windows = [(0, window(1111, exe="chrome", app="Google Chrome", hwnd=0x11)),
                     (0, window(2222, hwnd=0x20))]
    start = clock.now
    apps.launch_app("notepad")
    assert clock.now == pytest.approx(start + 0.5 + 3.0, abs=0.11)
    assert shell.focused == ["32"]


def test_a_new_window_of_the_program_comes_before_another_new_window(shell, clock):
    at = clock.now + 1.0
    shell.windows = [(at, window(999, exe="outlook", app="Outlook", hwnd=0x30)),
                     (at, window(4321, hwnd=0x31))]
    apps.launch_app("notepad")
    assert shell.focused == ["49"]


def test_another_programs_new_window_does_not_end_the_wait(shell, clock):
    # another app's dialog opens while Notepad's window is still on its way
    shell.windows = [(clock.now + 0.6, window(999, exe="outlook", app="Outlook", hwnd=0x30)),
                     (clock.now + 2.0, window(4321, hwnd=0x31))]
    start = clock.now
    apps.launch_app("notepad")
    assert clock.now == pytest.approx(start + 2.0, abs=0.11)
    assert shell.focused == ["49"]


def test_another_programs_new_window_alone_never_comes_forward(shell, clock):
    shell.windows = [(clock.now + 1.0, window(999, exe="outlook", app="Outlook", hwnd=0x30))]
    start = clock.now
    apps.launch_app("notepad")
    assert clock.now == pytest.approx(start + 0.5 + 3.0, abs=0.11)  # the whole window wait
    assert shell.focused == []


def test_at_the_end_the_programs_open_window_comes_before_another_programs_new_one(shell,
                                                                                   clock):
    shell.windows = [(0, window(2222, hwnd=0x20)),
                     (clock.now + 1.0, window(999, exe="outlook", app="Outlook", hwnd=0x30))]
    start = clock.now
    apps.launch_app("notepad")
    assert clock.now == pytest.approx(start + 0.5 + 3.0, abs=0.11)
    assert shell.focused == ["32"]


def test_a_window_that_cannot_come_forward_does_not_fail_the_launch(shell, clock):
    shell.windows = [(clock.now + 1.0, window(4321, hwnd=0x10))]
    shell.focus_fails = True  # it closed at once
    apps.launch_app("notepad")
    assert shell.focused == ["16"]


def test_a_program_without_a_window_is_waited_for_three_seconds_after_it_started(shell, clock):
    shell.idle_s = 4.0
    start = clock.now
    apps.launch_app("notepad")
    assert clock.now == pytest.approx(start + 4.0 + 3.0, abs=0.11)
    assert shell.closed == [0x99] and shell.focused == []


def test_the_window_wait_ends_ten_seconds_after_the_launch(shell, clock):
    shell.idle_s = 8.5
    start = clock.now
    apps.launch_app("notepad")
    assert clock.now == pytest.approx(start + 10.0, abs=0.11)


def test_a_program_that_never_waits_for_input_did_not_start(shell, clock):
    shell.idle_s, shell.idle_result = 10.0, WAIT_TIMEOUT
    with pytest.raises(BackendError, match=r"^notepad did not start within 10 s\.$"):
        apps.launch_app("notepad")
    assert shell.closed == [0x99] and shell.focused == []
    shell.closed.clear()
    shell.windows = [(0, window(4321, hwnd=0x10))]  # yet a window of it is there: it did start
    apps.launch_app("notepad")
    assert shell.closed == [0x99] and shell.focused == ["16"]


def test_a_shortcut_opens_and_its_window_has_the_shortcuts_name(shell, clock):
    shell.process = None  # the program that took the shortcut was running already
    shell.windows = [(clock.now + 5.0, window(777, exe="mspaint", app="Paint", hwnd=0x50))]
    start = clock.now
    apps.launch_app("paint")
    assert [i["lpFile"] for i in shell.infos] == [r"C:\Menu\Paint.lnk"]
    assert not any(c[0] == "WaitForInputIdle" for c in shell.calls) and shell.closed == []
    assert clock.now == pytest.approx(start + 5.0, abs=0.11)  # no process to wait on: up to 10 s
    assert shell.focused == ["80"]


def test_an_app_of_the_start_menus_list_opens_through_the_shell(shell, clock):
    shell.process = 0x55  # explorer.exe, which hands the app to the shell and exits
    # its process is not named as the Start menu names it: its window is the new one
    shell.windows = [(0, window(1111, exe="chrome", app="Google Chrome", hwnd=0x11)),
                     (clock.now + 6.0, window(888, exe="calculatorapp", app="CalculatorApp",
                                              hwnd=0x40))]
    start = clock.now
    apps.launch_app("calculator")
    info, = shell.infos
    assert (info["lpFile"], info["lpParameters"]) == (r"C:\Windows\explorer.exe",
                                                      rf"shell:AppsFolder\{CALCULATOR_ID}")
    assert not any(c[0] == "WaitForInputIdle" for c in shell.calls)
    assert shell.closed == [0x55]
    assert clock.now == pytest.approx(start + 6.0, abs=0.11)
    assert shell.focused == ["64"]


def test_an_app_opened_through_the_shell_without_a_window_returns_after_ten_seconds(shell,
                                                                                     clock):
    start = clock.now
    apps.launch_app("Calculator")
    assert clock.now == pytest.approx(start + 10.0, abs=0.11)
    assert shell.focused == []


def test_an_app_running_already_that_took_the_request_comes_forward_after_three_seconds(shell,
                                                                                         clock):
    shell.windows = [(0, window(888, exe="calculatorapp", app="Calculator", hwnd=0x41))]
    start = clock.now
    apps.launch_app("Calculator")
    assert clock.now == pytest.approx(start + 3.0, abs=0.11)
    assert shell.focused == ["65"]


def test_a_failed_launch_names_the_windows_error(shell, monkeypatch):
    shell.ok = False
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 1223, raising=False)
    monkeypatch.setattr(ctypes, "FormatError", lambda code: "The operation was canceled by "
                                                            "the user. ", raising=False)
    with pytest.raises(BackendError, match=r"^Starting notepad failed: The operation was "
                                           r"canceled by the user\. \(error 1223\)$"):
        apps.launch_app("notepad")
    assert shell.calls[-1] == ("CoUninitialize",) and shell.closed == []


def test_an_unknown_program_is_not_launched(shell):
    with pytest.raises(BackendError, match=r"^No application named 'Calculater'\. "
                                           r"Did you mean: Calculator\?$"):
        apps.launch_app("Calculater")
    assert shell.calls == []


def test_start_menu_shortcuts_lists_both_start_menus(monkeypatch, tmp_path):
    user, common = tmp_path / "user", tmp_path / "common"
    (user / "Games").mkdir(parents=True)
    common.mkdir()
    (user / "Games" / "Solitaire.lnk").write_bytes(b"")
    (common / "Notepad.lnk").write_bytes(b"")
    monkeypatch.setattr(apps, "start_menu_dirs", lambda: [user, common])
    assert apps.start_menu_shortcuts() == [("Solitaire", str(user / "Games" / "Solitaire.lnk")),
                                           ("Notepad", str(common / "Notepad.lnk"))]


# --- the app in front, bringing an app forward ----------------------------------------------


def test_front_app_pid_is_the_foreground_windows_app(monkeypatch):
    monkeypatch.setattr(windows, "front_window", lambda: AppWindow(4321, "Calculator", None))
    assert apps.front_app_pid() == 4321
    monkeypatch.setattr(windows, "front_window", lambda: None)  # Windows is switching
    assert apps.front_app_pid() is None


@pytest.fixture
def desktop(monkeypatch):
    d = types.SimpleNamespace(windows=[], focused=[], running={OWN: 0})
    monkeypatch.setattr(windows, "list_windows", lambda: d.windows)
    monkeypatch.setattr(windows, "focus_window", d.focused.append)
    monkeypatch.setattr(procs, "parent_pids", lambda: d.running)
    return d


def test_activate_app_focuses_the_apps_front_window(desktop):
    desktop.windows = [window(10, hwnd=1), window(20, hwnd=2), window(10, hwnd=3)]
    apps.activate_app(10)
    apps.activate_app(20)
    assert desktop.focused == ["1", "2"]


def test_activate_app_of_a_running_app_without_windows_does_nothing(desktop):
    desktop.running[30] = 4
    apps.activate_app(30)
    assert desktop.focused == []


def test_activate_app_of_no_running_app_fails(desktop):
    with pytest.raises(BackendError, match=r"^No running app with pid 99\.$"):
        apps.activate_app(99)


# --- the app Claude Code runs in -------------------------------------------------------------


def test_parent_chain_walks_up_while_the_parents_run():
    parents = {50: 40, 40: 30, 30: 20, 20: 8, 4: 0, 0: 0}  # 8 has ended
    assert procs.parent_chain(50, parents) == [50, 40, 30, 20]
    assert procs.parent_chain(4, parents) == [4]  # System: its parent is the idle process 0
    assert procs.parent_chain(7, parents) == [7]  # not running
    assert procs.parent_chain(50, {50: 40, 40: 50}) == [50, 40]  # a loop of stale pids


def test_parent_chain_stops_at_a_parent_started_after_its_child():
    parents = {50: 40, 40: 30, 30: 20, 20: 0}
    # 40's parent ended and Windows gave its pid to a newer process
    started = {50: 500, 40: 400, 30: 450, 20: 100}
    assert procs.parent_chain(50, parents, lambda pid: started[pid]) == [50, 40]
    # a start time that cannot be read (0) is no reason to stop, yet the parent above it is
    # still compared with the child below it
    started = {50: 500, 40: 0, 30: 600, 20: 100}
    assert procs.parent_chain(50, parents, lambda pid: started[pid]) == [50, 40]
    started = {50: 500, 40: 0, 30: 300, 20: 100}
    assert procs.parent_chain(50, parents, lambda pid: started[pid]) == [50, 40, 30, 20]


def test_outermost_with_window():
    chain = [50, 40, 30, 20]
    assert apps.outermost_with_window(chain, {40, 20}.__contains__) == 20
    assert apps.outermost_with_window(chain, set().__contains__) is None


def test_outermost_with_window_stops_at_the_shell():
    # a terminal started from the taskbar is a child of explorer.exe, which has folder windows
    chain = [50, 40, 30, 20]
    assert apps.outermost_with_window(chain, {40, 30, 20}.__contains__, shell=30) == 40
    assert apps.outermost_with_window(chain, {30, 20}.__contains__, shell=30) is None
    assert apps.outermost_with_window(chain, {40, 20}.__contains__, shell=None) == 20


def test_host_app_pid_is_the_outermost_ancestor_with_a_window_below_the_shell(desktop,
                                                                              monkeypatch):
    # this process <- claude <- the terminal <- explorer.exe (the shell) <- userinit (ended)
    desktop.running = {OWN: 300, 300: 200, 200: 100, 100: 50}
    desktop.windows = [window(100, exe="explorer"), window(200, exe="windowsterminal")]
    monkeypatch.setattr(procs, "started_at", lambda pid: 0)
    monkeypatch.setattr(windows, "shell_pid", lambda: 100)
    names = {OWN: ("Python", "python"), 300: ("Claude", "claude")}
    monkeypatch.setattr(procs, "process_names", names.get)
    assert apps.host_app_pid() == 200
    monkeypatch.setattr(procs, "started_at", {OWN: 9, 300: 8, 200: 10, 100: 1}.get)
    assert apps.host_app_pid() is None  # 300's parent ended, its pid is a newer process's


def test_sibling_window_pid_finds_gui_process_sharing_ancestor_exe():
    # chain: cua-mcp (400) <- language_server (300) <- antigravity daemon (200) <- explorer (100)
    # window belongs to sibling antigravity GUI process (250), while explorer (100) and
    # powershell (500) also have visible windows.
    chain = [400, 300, 200, 100]
    exes = {400: "python", 300: "language_server", 200: "antigravity", 100: "explorer"}
    listed = [
        window(500, exe="powershell"),
        window(100, exe="explorer"),
        window(250, exe="antigravity"),
    ]
    assert apps.sibling_window_pid(chain, listed, exes.get, shell=100) == 250


def test_sibling_window_pid_ignores_generic_shells_and_runners():
    chain = [400, 300, 200, 100]
    exes = {400: "python", 300: "language_server", 200: "powershell", 100: "explorer"}
    listed = [
        window(500, exe="powershell"),
        window(600, exe="python"),
        window(100, exe="explorer"),
    ]
    assert apps.sibling_window_pid(chain, listed, exes.get, shell=100) is None


@pytest.mark.parametrize("cli", ["claude", "node"])
def test_sibling_window_pid_does_not_take_a_command_line_tool_for_an_app(cli):
    # the Claude Code CLI (300) in a console whose window belongs to no ancestor, while another
    # program of the same name, Claude Desktop (900), is open
    chain = [400, 300, 200, 100]
    exes = {400: "python", 300: cli, 200: "powershell", 100: "explorer"}
    assert apps.sibling_window_pid(chain, [window(900, exe=cli)], exes.get, shell=100) is None


def test_host_app_pid_falls_back_to_sibling_electron_window(desktop, monkeypatch):
    desktop.running = {OWN: 300, 300: 200, 200: 100}
    desktop.windows = [window(100, exe="explorer"), window(250, exe="antigravity")]
    monkeypatch.setattr(procs, "started_at", lambda pid: 0)
    monkeypatch.setattr(windows, "shell_pid", lambda: 100)
    names = {OWN: ("Python", "python"), 300: ("LS", "language_server"),
             200: ("Antigravity", "antigravity"), 100: ("Explorer", "explorer")}
    monkeypatch.setattr(procs, "process_names", lambda pid: names.get(pid, ("", "")))
    assert apps.host_app_pid() == 250


# --- processes over a fake kernel32 ----------------------------------------------------------


INVALID_HANDLE = ctypes.c_void_p(-1).value


class FakeSnapshot:
    def __init__(self):
        self.processes = [(0, 0), (4, 0), (100, 50), (OWN, 100)]  # (pid, parent pid)
        self.handle = 0x500
        self.closed = []
        self.opened = []
        self.times = {OWN: 1234}
        self._next = 0

    def CreateToolhelp32Snapshot(self, flags, pid):
        assert (flags, pid) == (0x2, 0)  # TH32CS_SNAPPROCESS
        return self.handle

    def _fill(self, snapshot, entry):
        assert snapshot == self.handle
        e = entry._obj
        assert e.dwSize == ctypes.sizeof(api.PROCESSENTRY32W)
        if self._next >= len(self.processes):
            return 0  # ERROR_NO_MORE_FILES
        e.th32ProcessID, e.th32ParentProcessID = self.processes[self._next]
        self._next += 1
        return 1

    def Process32FirstW(self, snapshot, entry):
        self._next = 0
        return self._fill(snapshot, entry)

    def Process32NextW(self, snapshot, entry):
        return self._fill(snapshot, entry)

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1

    def OpenProcess(self, access, inherit, pid):
        assert (access, inherit) == (0x1000, False)
        if pid not in self.times:
            return None
        self.opened.append(pid)
        return 0x700 + pid

    def GetProcessTimes(self, handle, created, exited, kernel, user):
        created._obj.value = self.times[handle - 0x700]
        return 1


@pytest.fixture
def snapshot(fake_dll):
    s = FakeSnapshot()
    fake_dll("kernel32", **{name: getattr(s, name) for name in (
        "CreateToolhelp32Snapshot", "Process32FirstW", "Process32NextW", "CloseHandle",
        "OpenProcess", "GetProcessTimes")})
    return s


def test_parent_pids_reads_a_snapshot_of_every_process_and_closes_it(snapshot):
    assert procs.parent_pids() == {0: 0, 4: 0, 100: 50, OWN: 100}
    assert snapshot.closed == [0x500]


def test_parent_pids_without_a_snapshot_fails(snapshot, monkeypatch):
    snapshot.handle = INVALID_HANDLE
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)
    with pytest.raises(BackendError, match=r"^CreateToolhelp32Snapshot failed$"):
        procs.parent_pids()
    assert snapshot.closed == []


def test_started_at_reads_the_creation_time_and_closes_the_process(snapshot):
    assert procs.started_at(OWN) == 1234
    assert snapshot.closed == [0x700 + OWN]
    assert procs.started_at(77) == 0  # cannot be opened: unknown


def test_structures_have_their_x64_size():
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("a 64-bit Python")
    assert ctypes.sizeof(api.SHELLEXECUTEINFOW) == 112
    assert api.SHELLEXECUTEINFOW.hProcess.offset == 104
    if ctypes.sizeof(ctypes.c_wchar) == 2:  # 4 bytes off Windows
        assert ctypes.sizeof(api.PROCESSENTRY32W) == 568


# --- the backend ------------------------------------------------------------------------------


def test_win_backend_launches_activates_and_finds_apps(fake_dll, monkeypatch):
    fake_dll("user32", SetProcessDpiAwarenessContext=lambda context: 1)
    done = []
    monkeypatch.setattr(apps, "launch_app", done.append)
    monkeypatch.setattr(apps, "activate_app", lambda pid: done.append(pid))
    monkeypatch.setattr(apps, "front_app_pid", lambda: 11)
    monkeypatch.setattr(apps, "host_app_pid", lambda: 22)
    backend = WinBackend()
    backend.launch_app("notepad")
    backend.activate_app(33)
    assert (backend.front_app_pid(), backend.host_app_pid(), done) == (11, 22, ["notepad", 33])
