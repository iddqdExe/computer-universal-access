"""A Win32 test window in its own process, for live tests and `cua-mcp selftest`.

`python -m cua.win.testwindow [--title T] [--x X --y Y]` shows a window with a 600x400 client
area, in physical pixels (the process is Per-Monitor V2 aware): a "Target Button", a one-line
EDIT, a scrolling multi-line EDIT ("memo") holding "line 1" .. "line 200" and an 80x40 STATIC
patch of #FF00FF. They are standard controls, so UI Automation sees them as in any Win32 app.
The window makes itself the active window; --x and --y place its top left corner (default:
centred on the primary monitor).

Stdout, one flushed line each:
    ready <hwnd> <pid>           pid of the window's own process
    rect <name> <x> <y> <w> <h>  screen pixels of client, button, edit, memo and patch
    pressed                      on every press of the button
Stdin, one command per line:
    text    answers "text <the one-line EDIT's text>"
    top     answers "top <first visible line of the memo, from 0>"
    dialog  opens a message box owned by the window and answers "dialog <its hwnd>"
    quit    closes the window and exits, as does the end of stdin
"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from ctypes import byref, create_unicode_buffer, sizeof

from ..core.geometry import Rect
from . import api, dpi

TITLE = "cua-target-window"
BUTTON_TITLE = "Target Button"
CLIENT_SIZE = (600, 400)
PATCH_COLOR = 0xFF00FF  # #FF00FF as a COLORREF (0x00BBGGRR)
MEMO_LINES = 200
RECT_NAMES = ("client", "button", "edit", "memo", "patch")
COMMANDS = ("text", "top", "dialog", "quit")

_WS_CHILD, _WS_VISIBLE, _WS_TABSTOP, _WS_VSCROLL = 0x40000000, 0x10000000, 0x00010000, 0x00200000
_WS_CAPTION, _WS_SYSMENU, _WS_MINIMIZEBOX = 0x00C00000, 0x00080000, 0x00020000
_WS_CLIPCHILDREN, _WS_EX_CLIENTEDGE = 0x02000000, 0x00000200
_ES_MULTILINE, _ES_AUTOVSCROLL, _ES_AUTOHSCROLL, _ES_WANTRETURN = 0x0004, 0x0040, 0x0080, 0x1000
_STYLE = _WS_CAPTION | _WS_SYSMENU | _WS_MINIMIZEBOX | _WS_CLIPCHILDREN  # fixed size
_WM_DESTROY, _WM_SETFONT, _WM_COMMAND, _WM_CTLCOLORSTATIC = 0x0002, 0x0030, 0x0111, 0x0138
_WM_RUN = 0x8000  # WM_APP: wParam is an index into COMMANDS
_WM_FIND_DIALOG = 0x8001  # wParam counts the attempts
_EM_GETFIRSTVISIBLELINE = 0x00CE
_SW_SHOW, _SWP_NOZORDER, _SWP_NOACTIVATE = 5, 0x0004, 0x0010
_DWMWA_TRANSITIONS_FORCEDISABLED = 3
_SM_CXSCREEN, _SM_CYSCREEN = 0, 1
_COLOR_BTNFACE, _DEFAULT_GUI_FONT, _IDC_ARROW, _MB_OK, _GW_OWNER = 15, 17, 32512, 0, 4
_CLASS = "cua-test-window"
_BUTTON_ID = 1  # a click arrives as WM_COMMAND with wParam MAKEWPARAM(_BUTTON_ID, BN_CLICKED=0)

# name: (class, text, style, extended style, (x, y, width, height) in the client area);
# control ids count from _BUTTON_ID in this order
_CONTROLS = {
    "button": ("BUTTON", BUTTON_TITLE, _WS_TABSTOP, 0, (20, 20, 160, 40)),
    "edit": ("EDIT", "", _WS_TABSTOP | _ES_AUTOHSCROLL, _WS_EX_CLIENTEDGE, (200, 25, 380, 30)),
    "memo": ("EDIT", "", _WS_TABSTOP | _WS_VSCROLL | _ES_MULTILINE | _ES_AUTOVSCROLL
             | _ES_WANTRETURN, _WS_EX_CLIENTEDGE, (20, 80, 400, 300)),
    "patch": ("STATIC", "", 0, 0, (460, 80, 80, 40)),
}


class _Window:
    """The window and its controls; every method runs on the thread that created it."""

    def __init__(self, title: str, x: int | None, y: int | None) -> None:
        user32, gdi32 = api.user32, api.gdi32
        self.title = title
        self._instance = api.kernel32.GetModuleHandleW(None)
        self._wndproc = api.WNDPROC(self._handle)  # must outlive the window
        self._controls: dict[str, int] = {}
        wc = api.WNDCLASSEXW(cbSize=sizeof(api.WNDCLASSEXW), lpfnWndProc=self._wndproc,
                             hInstance=self._instance,
                             hCursor=user32.LoadCursorW(None, _IDC_ARROW),
                             hbrBackground=_COLOR_BTNFACE + 1, lpszClassName=_CLASS)
        api.check(user32.RegisterClassExW(byref(wc)), "RegisterClassExW")
        self._brush = api.check(gdi32.CreateSolidBrush(PATCH_COLOR), "CreateSolidBrush")
        self.hwnd = api.check(user32.CreateWindowExW(
            0, _CLASS, title, _STYLE, 0, 0, *CLIENT_SIZE, None, None, self._instance, None),
            "CreateWindowExW")
        self._place(x, y)
        font = gdi32.GetStockObject(_DEFAULT_GUI_FONT) or 0
        for control_id, (name, (cls, text, style, ex_style, box)) in enumerate(
                _CONTROLS.items(), start=_BUTTON_ID):
            control = api.check(user32.CreateWindowExW(
                ex_style, cls, text, _WS_CHILD | _WS_VISIBLE | style, *box, self.hwnd,
                control_id, self._instance, None), f"CreateWindowExW({cls})")
            user32.SendMessageW(control, _WM_SETFONT, font, 0)
            self._controls[name] = control
        memo = "\r\n".join(f"line {n}" for n in range(1, MEMO_LINES + 1))
        api.check(user32.SetWindowTextW(self._controls["memo"], memo), "SetWindowTextW")
        # no fade-in, and wait for the screen to show it: on screen once "ready" is printed
        no_transitions = api.BOOL(1)
        api.dwmapi.DwmSetWindowAttribute(self.hwnd, _DWMWA_TRANSITIONS_FORCEDISABLED,
                                         byref(no_transitions), sizeof(no_transitions))
        user32.ShowWindow(self.hwnd, _SW_SHOW)
        user32.UpdateWindow(self.hwnd)
        user32.SetForegroundWindow(self.hwnd)
        api.dwmapi.DwmFlush()

    def _place(self, x: int | None, y: int | None) -> None:
        """Size the window for a CLIENT_SIZE client area and move it to (x, y) or centre it."""
        user32 = api.user32
        outer, inner = api.RECT(), api.RECT()
        api.check(user32.GetWindowRect(self.hwnd, byref(outer)), "GetWindowRect")
        api.check(user32.GetClientRect(self.hwnd, byref(inner)), "GetClientRect")
        width = CLIENT_SIZE[0] + (outer.right - outer.left) - inner.right
        height = CLIENT_SIZE[1] + (outer.bottom - outer.top) - inner.bottom
        if x is None:
            x = max(0, (user32.GetSystemMetrics(_SM_CXSCREEN) - width) // 2)
        if y is None:
            y = max(0, (user32.GetSystemMetrics(_SM_CYSCREEN) - height) // 2)
        api.check(user32.SetWindowPos(self.hwnd, None, x, y, width, height,
                                      _SWP_NOZORDER | _SWP_NOACTIVATE), "SetWindowPos")

    def rects(self) -> dict[str, tuple[int, int, int, int]]:
        """Screen rectangles (x, y, width, height) of the client area and the controls."""
        user32 = api.user32
        origin, client = api.POINT(0, 0), api.RECT()
        user32.ClientToScreen(self.hwnd, byref(origin))
        user32.GetClientRect(self.hwnd, byref(client))
        found = {"client": (origin.x, origin.y, client.right, client.bottom)}
        for name, control in self._controls.items():
            r = api.RECT()
            user32.GetWindowRect(control, byref(r))
            found[name] = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        return found

    def run(self) -> None:
        msg = api.MSG()
        while api.user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            api.user32.TranslateMessage(byref(msg))
            api.user32.DispatchMessageW(byref(msg))

    def close(self) -> None:
        if api.user32.IsWindow(self.hwnd):
            api.user32.DestroyWindow(self.hwnd)
        api.gdi32.DeleteObject(self._brush)
        api.user32.UnregisterClassW(_CLASS, self._instance)

    def _handle(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == _WM_COMMAND and wparam == _BUTTON_ID:
            _say("pressed")
        elif msg == _WM_CTLCOLORSTATIC and lparam == self._controls.get("patch"):
            return self._brush
        elif msg == _WM_RUN:
            self._run(COMMANDS[wparam])
        elif msg == _WM_FIND_DIALOG:
            self._report_dialog(wparam)
        elif msg == _WM_DESTROY:
            api.user32.PostQuitMessage(0)
        else:
            return api.user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        return 0

    def _run(self, command: str) -> None:
        user32 = api.user32
        if command == "text":
            edit = self._controls["edit"]
            size = user32.GetWindowTextLengthW(edit) + 1
            text = create_unicode_buffer(size)
            user32.GetWindowTextW(edit, text, size)
            _say(f"text {text.value}")
        elif command == "top":
            memo = self._controls["memo"]
            _say(f"top {user32.SendMessageW(memo, _EM_GETFIRSTVISIBLELINE, 0, 0)}")
        elif command == "dialog":
            # the box runs its own message loop, which handles this message once the box exists
            user32.PostMessageW(self.hwnd, _WM_FIND_DIALOG, 0, 0)
            user32.MessageBoxW(self.hwnd, "A dialog owned by the test window.",
                               f"{self.title} dialog", _MB_OK)
        else:  # quit; a dialog's loop ends on it and passes it on to ours
            user32.PostQuitMessage(0)

    def _report_dialog(self, attempt: int) -> None:
        dialog = self._owned_dialog()
        if dialog:
            _say(f"dialog {dialog}")
        elif attempt < 100:
            time.sleep(0.01)
            api.user32.PostMessageW(self.hwnd, _WM_FIND_DIALOG, attempt + 1, 0)

    def _owned_dialog(self) -> int | None:
        dialog = None
        while dialog := api.user32.FindWindowExW(None, dialog, "#32770", None):
            if api.user32.GetWindow(dialog, _GW_OWNER) == self.hwnd:
                return dialog
        return None


def _say(line: str) -> None:
    print(line, flush=True)


def _read_commands(hwnd: int) -> None:
    """Post each stdin command to the window's thread; quit at the end of stdin.

    It reads the raw descriptor: a daemon thread blocked inside sys.stdin holds its lock, and
    the interpreter aborts at exit when it cannot take that lock."""
    pending = b""
    while chunk := os.read(0, 1024):
        *lines, pending = (pending + chunk).split(b"\n")
        for line in lines:
            command = line.decode("utf-8", "replace").strip()
            if command in COMMANDS:
                api.user32.PostMessageW(hwnd, _WM_RUN, COMMANDS.index(command), 0)
            elif command:
                print(f"unknown command {command!r}", file=sys.stderr, flush=True)
    api.user32.PostMessageW(hwnd, _WM_RUN, COMMANDS.index("quit"), 0)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m cua.win.testwindow",
                                     description="A Win32 test window for live tests.")
    parser.add_argument("--title", default=TITLE)
    parser.add_argument("--x", type=int)
    parser.add_argument("--y", type=int)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    dpi.enable()  # first, so the rects are physical pixels like the backend's coordinates
    window = _Window(args.title, args.x, args.y)
    try:
        _say(f"ready {window.hwnd} {os.getpid()}")
        for name, (x, y, width, height) in window.rects().items():
            _say(f"rect {name} {x} {y} {width} {height}")
        threading.Thread(target=_read_commands, args=(window.hwnd,), daemon=True).start()
        window.run()
    finally:
        window.close()


def _command(title: str, x: int | None, y: int | None) -> list[str]:
    command = [sys.executable, "-m", "cua.win.testwindow", "--title", title]
    if x is not None:
        command += ["--x", str(x)]
    if y is not None:
        command += ["--y", str(y)]
    return command


class TestWindowProcess:
    """The test window in its own process, driven over its stdin and stdout.

    pid comes from the "ready" line: from a venv, sys.executable is a launcher that runs the
    real interpreter as its child, so proc.pid is not the window's process."""

    __test__ = False  # not a pytest test class

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc
        self.hwnd = 0
        self.pid = 0
        self.rects: dict[str, Rect] = {}
        self._lines: list[str] = []
        self._stdout_done = False
        self._changed = threading.Condition()
        self._stderr: list[str] = []
        self._stdout_reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._stdout_reader.start()
        self._stderr_reader.start()

    @classmethod
    def start(cls, title: str = TITLE, x: int | None = None, y: int | None = None,
              timeout: float = 15.0) -> TestWindowProcess:
        """Start the window process and wait until its window is up and has said where."""
        proc = subprocess.Popen(
            _command(title, x, y), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, encoding="utf-8", errors="backslashreplace")
        window = cls(proc)
        try:
            hwnd, pid = window.wait_line("ready", timeout).split()
            window.hwnd, window.pid = int(hwnd), int(pid)
            for _ in RECT_NAMES:
                name, *box = window.wait_line("rect").split()
                window.rects[name] = Rect(*map(int, box))
        except BaseException:
            window.close()
            raise
        return window

    def send(self, command: str) -> str:
        """Send "text", "top" or "dialog" and return the answer without its first word."""
        assert self.proc.stdin is not None
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()
        return self.wait_line(command)

    def wait_line(self, prefix: str, timeout: float = 5.0) -> str:
        """The first unread line that starts with prefix, without it: "ready 1 2" -> "1 2".
        Other lines stay unread for later calls."""
        deadline = time.monotonic() + timeout
        with self._changed:
            while True:
                for k, line in enumerate(self._lines):
                    if line == prefix or line.startswith(prefix + " "):
                        del self._lines[k]
                        return line[len(prefix) + 1:]
                left = deadline - time.monotonic()
                if self._stdout_done or left <= 0:
                    break
                self._changed.wait(left)
            exited, unread = self._stdout_done, list(self._lines)
        if exited:
            self._stderr_reader.join(2)
            raise RuntimeError(f"the test window process ended before a {prefix!r} line; "
                               f"stderr: {''.join(self._stderr[-20:]).strip()!r}")
        raise TimeoutError(f"no {prefix!r} line from the test window in {timeout} s; "
                           f"unread lines: {unread}")

    def drain(self) -> list[str]:
        """Discard the unread lines and return them: call it before an action whose answer
        wait_line reads, so an earlier line cannot stand in for it."""
        with self._changed:
            lines, self._lines = self._lines, []
        return lines

    def close(self) -> None:
        """Quit the window process, kill it if it does not quit, and wait until it is gone."""
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                assert self.proc.stdin is not None
                self.proc.stdin.write("quit\n")
                self.proc.stdin.flush()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self._kill()
        with contextlib.suppress(OSError):
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        self._stdout_reader.join(2)
        self._stderr_reader.join(2)

    def _kill(self) -> None:
        if self.pid:
            with contextlib.suppress(OSError):
                os.kill(self.pid, signal.SIGTERM)  # TerminateProcess on Windows
        self.proc.kill()
        self.proc.wait(5)

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        with self.proc.stdout:
            for line in self.proc.stdout:
                with self._changed:
                    self._lines.append(line.rstrip("\r\n"))
                    self._changed.notify_all()
        with self._changed:
            self._stdout_done = True
            self._changed.notify_all()

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        with self.proc.stderr:
            self._stderr.extend(self.proc.stderr)


if __name__ == "__main__":
    main()
