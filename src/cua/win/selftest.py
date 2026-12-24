"""`cua-mcp selftest`: the Windows backend checked end to end on a tester's own PC, with a report
folder to send back.

The checks drive the real mouse and keyboard, but only into a test window of their own
(cua.win.testwindow, in a process of its own): before input is sent, Windows itself is asked
whether that window is the active window and on top where the input goes. Notepad is started
and closed without edits; Esc is never sent. The run takes the lock a controlling server takes,
so it never fights a running server over the input, and the frame shows while checks run.

Privacy: the pictures saved show the test window's area only, and only while nothing covers
it, the monitors only with --full-screens; the report holds no clipboard text and no other
window's title (counts only), and the home folder and the user name are masked in it. On every
path the tester's clipboard is left as it was (plain text put back, anything more not touched),
keep-awake is off, the test window and the Notepads started are closed, no key or button is
left down and the tray icon and the hotkey are gone.
"""

from __future__ import annotations

import contextlib
import io
import json
import locale
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from ..config import load_settings
from ..core.actions import Actions
from ..core.backend import BackendError, UIElement, WindowInfo
from ..core.control import Control, InstanceLock
from ..core.geometry import Display, Rect
from ..core.held import HeldRegistry
from ..core.indicator import hotkey_label
from ..core.keys import parse_combo
from ..main import LOCK_NAME
from . import WinBackend, api, dpi, integrity, procs
from .power import REASON
from .testwindow import BUTTON_TITLE, TITLE, TestWindowProcess
from .ui import BORDER_WIDTH, ORANGE, WinUI

REPORT_VERSION = 1
PROMPT = "Не трогайте мышь и клавиатуру около минуты. Нажмите Enter, чтобы начать"
NOT_WINDOWS = "Самопроверка cua-mcp selftest работает только на Windows; ничего не сделано."
IN_USE = ("Компьютером сейчас управляет агент. Закройте Claude Code или Antigravity либо отключите "
          "там сервер computer (cua-computer) и запустите самопроверку снова; ничего не сделано.")
HOTKEY_NOTICE = ("В конце попросим нажать {label} — это проверка остановки; просьба появится в "
                 "этом окне")
HOTKEY_REQUEST = "Нажмите {label}, чтобы проверить остановку (жду {seconds} с)"
SUMMARY = "{passed} из {ran} проверок прошли; пришлите папку {out}"
SKIPPED_LINE = "Пропущены: {names}"

TEXT = "Привет, мир 😀"
CLIPBOARD_TEXT = "Привет\r\nмир 😀"
SCROLL_LINES = 5
WAIT_S = 3.0  # input reaches a window, and a window comes forward, a moment later
FRONT_WAIT_S = 2.0
FRAME_WAIT_S = 2.0
CLOSE_WAIT_S = 5.0
HOTKEY_WAIT_S = 15
TOLERANCE = 8  # per colour channel
MAGENTA = (255, 0, 255)
TREE_LIMIT = 300
TEXT_ROLES = ("Edit", "Document")  # the one-line EDIT, and the memo on some Windows versions
POWERCFG_TIMEOUT_S = 15

_WM_CLOSE, _GA_ROOT, _SW_MINIMIZE = 0x0010, 2, 6
# CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE: text, and the formats Windows makes of it
_TEXT_FORMATS = frozenset({1, 7, 13, 16})
COVERED = "picture not saved: the test window was covered"
_SM_CXSCREEN, _SM_CYSCREEN = 0, 1
_SM_VIRTUALSCREEN = (76, 77, 78, 79)
_CREATE_NO_WINDOW = 0x08000000
_STATUS = {True: "ok", False: "FAIL", None: "skipped"}


class CheckFailed(Exception):
    """What a check found wrong; the message is the report's detail as it is."""


class Skipped(Exception):
    """A check that cannot run here; no failure."""


@dataclass
class Context:
    backend: WinBackend
    target: TestWindowProcess
    out: Path
    full_screens: bool
    control: Control = field(default_factory=lambda: Control(HeldRegistry()))
    ui: WinUI | None = None
    yes: bool = True  # nobody is at the computer to ask
    system: dict[str, Any] = field(default_factory=dict)
    actions: Actions = field(init=False)

    def __post_init__(self) -> None:
        self.actions = Actions(self.backend, self.control.held, self.control)


@dataclass(frozen=True)
class Check:
    name: str
    run: Callable[[Context], str]  # the detail; an exception is a failure
    picture: bool = True  # a failure saves the test window; not after it was moved away


# --- running the checks and the report --------------------------------------------------------


def run(out: Path, yes: bool, full_screens: bool) -> int:
    """The selftest: 0 if every check that ran passed, 1 if one failed (or a server controls the
    computer), 2 off Windows."""
    if sys.platform != "win32":
        _say(NOT_WINDOWS)
        return 2
    if isinstance(sys.stderr, io.TextIOWrapper):  # Russian and emoji, also into a pipe
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    lock = InstanceLock(Path(tempfile.gettempdir()) / LOCK_NAME)
    if not lock.acquire():
        _say(IN_USE)
        return 1
    home, user = str(Path.home()), os.environ.get("USERNAME", "")
    try:
        with _recorded() as written:
            try:
                system, results = _run_all(out, yes, full_screens)
            except Exception as exc:  # the selftest itself broke: still a report to send
                traceback.print_exc()
                system, results = {}, [_result("selftest", False, 0, describe(exc))]
            report = scrub_all(report_dict(system, results), home, user)
            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
            skipped = [r["name"] for r in results if r["ok"] is None]
            if skipped:
                _say(SKIPPED_LINE.format(names=", ".join(skipped)))
            _say(summary_line(results, out.resolve()))
        (out / "stderr.txt").write_text(scrub(written.getvalue(), home, user), encoding="utf-8")
        return exit_code(results)
    finally:
        lock.release()


def run_checks(checks: list[Check], ctx: Context) -> list[dict[str, Any]]:
    """Run each check, the frame shown on every display meanwhile; a check that raises is
    recorded as failed (Skipped: as skipped) and the next one runs."""
    results = []
    for check in checks:
        started = time.perf_counter()
        ok: bool | None
        try:
            with ctx.control.acting(None):
                ok, detail = True, check.run(ctx)
        except Skipped as exc:
            ok, detail = None, f"skipped: {exc}"
        except Exception as exc:
            ok, detail = False, describe(exc)
            note = _save_window(ctx, f"{check.name}-failed.png") if check.picture else None
            if note:
                detail = f"{detail}; {note}"
        ms = round((time.perf_counter() - started) * 1000)
        results.append(_result(check.name, ok, ms, detail))
        _say(f"[{_STATUS[ok]}] {check.name} ({ms} ms): {detail}")
    return results


def _result(name: str, ok: bool | None, ms: int, detail: str) -> dict[str, Any]:
    return {"name": name, "ok": ok, "ms": ms, "detail": detail}


def describe(exc: BaseException) -> str:
    if isinstance(exc, CheckFailed):
        return str(exc)
    return f"{type(exc).__name__}: {exc}".rstrip(": ")


def exit_code(results: list[dict[str, Any]]) -> int:
    return 1 if any(r["ok"] is False for r in results) else 0


def report_dict(system: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    return {"version": REPORT_VERSION, "system": system,
            "checks": [{key: r[key] for key in ("name", "ok", "ms", "detail")} for r in results]}


def summary_line(results: list[dict[str, Any]], out: Path) -> str:
    ran = [r for r in results if r["ok"] is not None]
    return SUMMARY.format(passed=sum(r["ok"] is True for r in ran), ran=len(ran), out=out)


def scrub(text: str, home: str, user: str) -> str:
    """The text with the home folder (either slash, any case) as ~ and the user name, as a word
    of 3 letters or more, as <user>."""
    if home:
        parts = re.split(r"[\\/]+", home.rstrip("\\/"))
        text = re.sub(r"[\\/]+".join(map(re.escape, parts)), "~", text, flags=re.IGNORECASE)
    if len(user) >= 3:
        text = re.sub(rf"\b{re.escape(user)}\b", "<user>", text, flags=re.IGNORECASE)
    return text


def scrub_all(value: Any, home: str, user: str) -> Any:
    """scrub on every string in nested dicts and lists."""
    if isinstance(value, str):
        return scrub(value, home, user)
    if isinstance(value, dict):
        return {key: scrub_all(item, home, user) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub_all(item, home, user) for item in value]
    return value


def annotations(report: dict[str, Any]) -> list[str]:
    """GitHub Actions workflow commands: an error for each failed check and a notice that sums
    the run up, readable without a login through the check run's annotations."""
    checks = report["checks"]
    failed = [c["name"] for c in checks if c["ok"] is False]
    skipped = [c["name"] for c in checks if c["ok"] is None]
    lines = [f"::error title={_escape_property('selftest ' + c['name'])}::"
             f"{_escape_data(c['detail'])}" for c in checks if c["ok"] is False]
    ran = len(checks) - len(skipped)
    summary = f"{sum(c['ok'] is True for c in checks)} of {ran} checks passed"
    if failed:
        summary += f"; failed: {', '.join(failed)}"
    if skipped:
        summary += f"; skipped: {', '.join(skipped)}"
    return [*lines, f"::notice title=selftest::{_escape_data(summary)}"]


def _escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    return _escape_data(text).replace(":", "%3A").replace(",", "%2C")


def frame_in(image: Image.Image) -> bool:
    """Whether the orange frame is in a screenshot: every edge mostly orange (an orange window
    or wallpaper colours one edge or two)."""
    width, height = image.size
    w = BORDER_WIDTH
    edges = [(0, 0, w, height), (width - w, 0, width, height), (0, 0, width, w),
             (0, height - w, width, height)]
    return all(_share(image.crop(box), ORANGE) > 0.5 for box in edges)


def _share(image: Image.Image, colour: tuple[int, int, int]) -> float:
    pixels = image.width * image.height
    counted = image.convert("RGB").getcolors(pixels) or []
    return sum(n for n, c in counted if _near(c, colour)) / pixels


def _near(colour: tuple[int, ...], expected: tuple[int, ...]) -> bool:
    return all(abs(a - b) <= TOLERANCE for a, b in zip(colour, expected, strict=False))


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


class _Tee:
    """Stands in for sys.stderr: writes go through and are kept for stderr.txt."""

    def __init__(self, stream: Any, kept: io.StringIO) -> None:
        self._stream, self._kept = stream, kept

    def write(self, text: str) -> int:
        self._kept.write(text)
        return self._stream.write(text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


@contextlib.contextmanager
def _recorded() -> Iterator[io.StringIO]:
    kept, stream = io.StringIO(), sys.stderr
    sys.stderr = _Tee(stream, kept)  # type: ignore[assignment]
    try:
        yield kept
    finally:
        sys.stderr = stream


def _run_all(out: Path, yes: bool, full_screens: bool) -> tuple[dict[str, Any], list[dict]]:
    if not yes:
        _say(PROMPT)
        _say(HOTKEY_NOTICE.format(label=_hotkey_text(load_settings().hotkey)))
        sys.stdin.readline()
    out.mkdir(parents=True, exist_ok=True)
    backend = WinBackend()  # first: it makes the process Per-Monitor V2 aware
    released = _recover_held(backend)
    system = system_info(backend)
    system["released_held"] = released
    control = Control(HeldRegistry())
    ui = WinUI(control, load_settings(), backend)
    control.on_change = ui.on_state
    cursor: tuple[float, float] | None = None
    with contextlib.suppress(BackendError):  # put back at the end
        cursor = backend.cursor()
    target: TestWindowProcess | None = None
    ui.start()
    try:
        try:
            target = TestWindowProcess.start()
        except Exception as exc:
            return system, [_result("test_window", False, 0, describe(exc))]
        ctx = Context(backend, target, out, full_screens, control=control, ui=ui, yes=yes,
                      system=system)
        return system, run_checks(CHECKS, ctx)
    finally:
        _put_back(backend, control, ui, target, cursor)


def _recover_held(backend: WinBackend) -> list[str]:
    """Release what a server that died left held, as a server does at its start: the selftest's
    own input would write its record over that server's, and a key left down would skew the
    checks. What was released, for the report."""
    try:
        released = backend.recover_held(Path(tempfile.gettempdir()))
    except Exception as exc:
        _say(f"could not release what a server that died left held: {describe(exc)}")
        return []
    if released:
        _say(f"released {', '.join(released)} left held by a server that died")
    return released


def _put_back(backend: WinBackend, control: Control, ui: WinUI, target: TestWindowProcess | None,
              cursor: tuple[float, float] | None) -> None:
    """Leave the computer as the run found it; one step failing does not keep the next."""
    steps: list[Callable[[], object]] = [
        control.held.release_all, lambda: _release_input(backend),
        lambda: backend.keep_awake(False)]
    if target is not None:
        steps.append(target.close)
    steps.append(ui.stop)
    if cursor is not None:
        steps.append(lambda: backend.mouse_move(*cursor))
    for step in steps:
        try:
            step()
        except Exception as exc:
            _say(f"putting things back: {describe(exc)}")


def _release_input(backend: WinBackend) -> None:
    """Release the buttons and modifiers the backend still holds (a click cut short)."""
    held = backend._input
    for button in held.held_buttons():
        backend.mouse_button(button, False, *backend.cursor())  # type: ignore[arg-type]
    for key in held.held_modifiers():
        backend.key(key, False)


# --- what the system is -----------------------------------------------------------------------


def system_info(backend: WinBackend) -> dict[str, Any]:
    """Windows' version and edition, the UI language, the monitors and the DPI awareness; an
    item that cannot be read is "unknown"."""
    info: dict[str, Any] = {}
    items: dict[str, Callable[[], Any]] = {
        "windows": _windows_version,
        "ui_language": _ui_language,
        "monitors": lambda: [_monitor(d) for d in backend.displays()],
        "per_monitor_v2": dpi.is_per_monitor_v2,
        "elevated": _elevated,
        "python": platform.python_version,
    }
    for key, read in items.items():
        try:
            info[key] = read()
        except Exception as exc:
            info[key] = f"unknown ({describe(exc)})"
    return info


def _windows_version() -> dict[str, Any]:
    import winreg  # only Windows has it

    found: dict[str, Any] = {"release": platform.release(), "edition": platform.win32_edition(),
                             "version": platform.version()}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
        with contextlib.suppress(OSError):
            found["display_version"] = winreg.QueryValueEx(key, "DisplayVersion")[0]
        with contextlib.suppress(OSError):
            found["version"] += f".{winreg.QueryValueEx(key, 'UBR')[0]}"
    return found


def _ui_language() -> str:
    langid = api.kernel32.GetUserDefaultUILanguage() & 0xFFFF
    return locale.windows_locale.get(langid, f"{langid:#06x}")


def _elevated() -> bool:
    level = integrity.process_level(os.getpid())
    return level is not None and level >= integrity.HIGH


def _monitor(d: Display) -> dict[str, Any]:
    scale = re.search(r"\((\d+)%\)$", d.name)
    return {"index": d.index, "name": d.name, "primary": d.is_primary,
            "bounds": [round(v) for v in (d.bounds.x, d.bounds.y, d.bounds.width,
                                          d.bounds.height)],
            "scale_percent": int(scale.group(1)) if scale else None}


# --- helpers for the checks -------------------------------------------------------------------


def _expect(ok: object, finding: str) -> None:
    if not ok:
        raise CheckFailed(finding)


def _wait(condition: Callable[[], object], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _centre(r: Rect) -> tuple[int, int]:
    return int(r.x + r.width // 2), int(r.y + r.height // 2)


def _rect(ctx: Context, name: str) -> Rect:
    return ctx.target.rects[name]


def _ui(ctx: Context) -> WinUI:
    if ctx.ui is None:
        raise CheckFailed("the tray icon, the frame and the hotkey were not started")
    return ctx.ui


def _answer(ctx: Context, command: str, ok: Callable[[str], bool], timeout: float = WAIT_S
            ) -> str:
    """The test window's answer to a command, asked again until ok(answer) or the timeout: input
    waiting in its queue reaches it after a command sent later."""
    deadline = time.monotonic() + timeout
    while True:
        reply = ctx.target.send(command)
        if ok(reply) or time.monotonic() >= deadline:
            return reply
        time.sleep(0.05)


def _on_top_at(target: TestWindowProcess, points: list[tuple[int, int]]) -> bool:
    """Asked of Windows itself: the test window (or a control of it) is what shows at each
    point; windows clicks pass through (the frame) do not count."""
    user32 = api.user32
    for point in points:
        under = user32.WindowFromPoint(api.POINT(*point))
        if not under or user32.GetAncestor(under, _GA_ROOT) != target.hwnd:
            return False
    return True


def _front_and_on_top(target: TestWindowProcess) -> bool:
    """The test window is the active window, and on top at the centre of its client area and
    of each control, where input goes."""
    if api.user32.GetForegroundWindow() != target.hwnd:
        return False
    return _on_top_at(target, [_centre(r) for r in target.rects.values()])


def _uncovered(target: TestWindowProcess) -> bool:
    """Nothing covers the test window's client area: it shows at the centre and the corners."""
    c = target.rects["client"]
    left, top = int(c.x), int(c.y)
    right, bottom = left + int(c.width) - 1, top + int(c.height) - 1
    return _on_top_at(target, [_centre(c), (left, top), (right, top), (left, bottom),
                               (right, bottom)])


def _front(ctx: Context) -> None:
    """Before any input: the test window must be the active window on top, brought forward
    once if it is not; CheckFailed, with nothing sent, if it does not come."""
    if _wait(lambda: _front_and_on_top(ctx.target), FRONT_WAIT_S):
        return
    ctx.backend.focus_window(str(ctx.target.hwnd))
    _expect(_wait(lambda: _front_and_on_top(ctx.target), FRONT_WAIT_S),
            "the test window is not the active window on top; no input was sent")


def _display_of(ctx: Context, r: Rect) -> Display:
    point = _centre(r)
    found = next((d for d in ctx.backend.displays() if d.bounds.contains(*point)), None)
    if found is None:
        raise CheckFailed(f"no display is listed at {point}")
    return found


def _box(r: Rect, d: Display) -> tuple[int, int, int, int]:
    """r's box in a screenshot of d."""
    left, top = int(r.x - d.bounds.x), int(r.y - d.bounds.y)
    return left, top, left + int(r.width), top + int(r.height)


def _save_window(ctx: Context, name: str, image: Image.Image | None = None,
                 d: Display | None = None) -> str | None:
    """Save the test window's client area (out of image, a screenshot of d just taken, if
    given), but only while nothing covers it, so no other app's content is saved: then COVERED,
    the note why not. A picture that cannot be taken for another reason is left out."""
    try:
        client = _rect(ctx, "client")
        if not _uncovered(ctx.target):
            return COVERED
        if image is None or d is None:
            d = _display_of(ctx, client)
            image = ctx.backend.capture(d)
            if not _uncovered(ctx.target):  # something came up while it was taken
                return COVERED
        image.crop(_box(client, d)).save(ctx.out / name)
    except Exception:
        pass
    return None


def _click(ctx: Context, name: str) -> tuple[int, int]:
    point = _centre(_rect(ctx, name))
    ctx.actions.click(*point)
    return point


def _front_window_id(ctx: Context) -> str | None:
    front = ctx.backend.front_window()
    return front.window.id if front is not None and front.window is not None else None


def _same_place(bounds: Rect, r: Rect) -> bool:
    return all(abs(a - b) <= 2 for a, b in zip(
        (bounds.x, bounds.y, bounds.width, bounds.height), (r.x, r.y, r.width, r.height),
        strict=True))


def _one(elements: list[UIElement], what: str, match: Callable[[UIElement], bool]) -> UIElement:
    found = [e for e in elements if match(e)]
    _expect(len(found) == 1, f"{len(found)} elements are {what} among the {len(elements)} "
                             "of the test window")
    return found[0]


def _text_at(ctx: Context, elements: list[UIElement], name: str) -> UIElement:
    r = _rect(ctx, name)
    return _one(elements, f"text at the {name}",
                lambda e: e.role in TEXT_ROLES and _same_place(e.bounds, r))


def _notepad_pids() -> set[int]:
    """The running Notepads, Notepad of the Store too (its exe is Notepad.exe as well)."""
    return {pid for pid in procs.parent_pids() if procs.process_names(pid)[1] == "notepad"}


class _Notepads:
    """Notepads started from now on, and closing them: WM_CLOSE to their windows, then the end of
    the processes that started since if they are still there. A Notepad the tester had open
    is never touched: the check is skipped then."""

    def __init__(self, backend: WinBackend) -> None:
        listed = backend.list_windows()
        if any(w.exe == "notepad" for w in listed):
            raise Skipped("Notepad is open; close it and run the selftest again to check this")
        self.backend = backend
        self.windows_before = {w.id for w in listed}
        self.pids_before = _notepad_pids()

    def windows(self) -> list[WindowInfo]:
        return [w for w in self.backend.list_windows()
                if w.exe == "notepad" and w.id not in self.windows_before]

    def close(self) -> None:
        for w in self.windows():
            api.user32.PostMessageW(int(w.id), _WM_CLOSE, 0, 0)
        _wait(lambda: not self.windows() and not _notepad_pids() - self.pids_before,
              CLOSE_WAIT_S)
        for pid in _notepad_pids() - self.pids_before:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGTERM)  # TerminateProcess


@contextlib.contextmanager
def _notepads(ctx: Context) -> Iterator[_Notepads]:
    started = _Notepads(ctx.backend)
    try:
        yield started
    finally:
        started.close()


# --- the checks -------------------------------------------------------------------------------


def check_system(ctx: Context) -> str:
    s = ctx.system
    _expect(s.get("per_monitor_v2") is True,
            "the process is not Per-Monitor V2 DPI aware, so coordinates are scaled")
    w = s.get("windows")
    windows = (f"Windows {w.get('release')} {w.get('edition')} {w.get('display_version', '')} "
               f"({w.get('version')})" if isinstance(w, dict) else f"Windows {w}")
    monitors = s.get("monitors")
    count = len(monitors) if isinstance(monitors, list) else monitors
    return (f"{' '.join(windows.split())}, UI language {s.get('ui_language')}, monitors: "
            f"{count}, Per-Monitor V2, elevated: {s.get('elevated')}")


def check_displays(ctx: Context) -> str:
    displays = ctx.backend.displays()
    _expect(displays, "no display is listed (is the screen locked?)")
    _expect([d.index for d in displays] == list(range(1, len(displays) + 1)),
            f"displays are numbered {[d.index for d in displays]}")
    _expect([d.is_primary for d in displays].count(True) == 1 and displays[0].is_primary,
            "display 1 is not the one primary display")
    user32 = api.user32
    size = (user32.GetSystemMetrics(_SM_CXSCREEN), user32.GetSystemMetrics(_SM_CYSCREEN))
    _expect(displays[0].bounds == Rect(0, 0, *size),
            f"the primary display is at {displays[0].bounds}, the screen {size}")
    virtual = Rect(*(user32.GetSystemMetrics(i) for i in _SM_VIRTUALSCREEN))
    union = displays[0].bounds
    for d in displays[1:]:
        union = union.union(d.bounds)
    _expect(union == virtual, f"the displays cover {union}, the virtual screen is {virtual}")
    for d in displays:
        _expect(d.scale == 1.0 and re.fullmatch(r".+ \(\d+%\)", d.name),
                f"display {d.index} has scale {d.scale} and name {d.name!r}")
    return "; ".join(f"{d.index}: {d.name} {round(d.bounds.width)}x{round(d.bounds.height)} at "
                     f"{round(d.bounds.x)},{round(d.bounds.y)}" for d in displays)


def check_capture(ctx: Context) -> str:
    """Every display: its size, not black, the frame (shown now) left out; on the test window's
    display, the magenta patch exactly where the window says it is."""
    ui = _ui(ctx)
    _front(ctx)
    client, patch = _rect(ctx, "client"), _rect(ctx, "patch")
    ctx.backend.mouse_move(client.x + client.width - 10, client.y + client.height - 10)  # off it
    displays = ctx.backend.displays()
    for d in displays:
        _expect(_wait(lambda d=d: ui.overlay_visible(d.index), FRAME_WAIT_S),
                f"the frame did not show on display {d.index} (it shows only where Windows can "
                "leave it out of screenshots)")
        image = ctx.backend.capture(d)
        if ctx.full_screens:
            image.save(ctx.out / f"display-{d.index}.png")
        _expect(image.size == d.pixel_size,
                f"display {d.index}: the screenshot is {image.size}, the display {d.pixel_size}")
        _expect(image.getbbox() is not None, f"display {d.index}: the screenshot is black")
        _expect(not frame_in(image), f"display {d.index}: the frame is in the screenshot")
        if d.bounds.contains(*_centre(patch)):
            _save_window(ctx, "window.png", image, d)
            left, top, right, bottom = _box(patch, d)
            centre = image.getpixel(((left + right) // 2, (top + bottom) // 2))
            _expect(_near(centre, MAGENTA), f"the patch's centre is {centre}, not magenta")
            inside = [image.getpixel(p) for p in ((left, top), (right - 1, bottom - 1))]
            outside = [image.getpixel(p) for p in ((left - 1, top), (right, bottom - 1))]
            _expect([_near(c, MAGENTA) for c in inside + outside] == [True, True, False, False],
                    f"the patch is not where the window says: corners {inside}, beside them "
                    f"{outside}")
    return (f"{len(displays)} display(s): right size, not black, no frame; the patch exactly in "
            "place")


def check_windows(ctx: Context) -> str:
    _front(ctx)
    hwnd = str(ctx.target.hwnd)
    listed = ctx.backend.list_windows()
    mine = next((w for w in listed if w.id == hwnd), None)
    if mine is None:
        raise CheckFailed(f"the test window is not among the {len(listed)} windows listed")
    _expect((mine.pid, mine.title) == (ctx.target.pid, TITLE),
            f"the test window is listed with pid {mine.pid} and title {mine.title!r}")
    under = ctx.backend.window_at(*_centre(_rect(ctx, "patch")))
    _expect(under is not None and under.id == hwnd,
            "window_at the test window's patch gives another window")
    front = ctx.backend.front_window()
    _expect(front is not None and front.window is not None and front.window.id == hwnd,
            "front_window is not the test window")
    blocked = ctx.backend.input_blocked(front)
    _expect(blocked is None, f"input to the test window is refused: {blocked}")
    return (f"{len(listed)} windows listed; the test window among them, under its patch and in "
            "front; input to it is allowed")


def check_mouse(ctx: Context) -> str:
    """The pointer lands on the exact pixel: in the test window, and at the centre of every
    other display (a move only: nothing is clicked there). SetCursorPos puts right a move
    SendInput lands off its pixel, so the detail counts those: they tell of a wrong
    normalization."""
    _front(ctx)
    c = _rect(ctx, "client")
    right, bottom = int(c.x + c.width) - 3, int(c.y + c.height) - 3
    points = [_centre(_rect(ctx, "patch")), (int(c.x) + 2, int(c.y) + 2), (right, int(c.y) + 2),
              (int(c.x) + 2, bottom), (right, bottom)]
    others = [d for d in ctx.backend.displays() if not d.bounds.contains(*_centre(c))]
    points += [_centre(d.bounds) for d in others]
    missed, corrected = [], []
    moves = ctx.backend._input  # what SetCursorPos corrected
    for x, y in points:
        before = moves.corrected
        ctx.backend.mouse_move(x, y)
        if moves.corrected != before:
            corrected.append(f"({x}, {y})")
        at = ctx.backend.cursor()
        if at != (x, y):
            missed.append(f"({x}, {y}) -> ({at[0]:g}, {at[1]:g})")
    _expect(not missed, f"{len(missed)} of {len(points)} moves missed: {'; '.join(missed)}")
    where = f": {', '.join(corrected)}" if corrected else ""
    return (f"{len(points)} points on {len(others) + 1} display(s), each exact; SetCursorPos "
            f"corrected {len(corrected)} of them{where}")


def check_click(ctx: Context) -> str:
    _front(ctx)
    ctx.target.drain()
    _click(ctx, "button")
    try:
        ctx.target.wait_line("pressed", WAIT_S)
    except TimeoutError:
        raise CheckFailed(f"a click on {BUTTON_TITLE} did not press it in {WAIT_S:g} s") from None
    return f"a click pressed {BUTTON_TITLE}"


def check_type(ctx: Context) -> str:
    _front(ctx)
    _click(ctx, "edit")
    ctx.actions.type_text(TEXT)
    got = _answer(ctx, "text", lambda text: text == TEXT)
    _expect(got == TEXT, f"the edit holds {got!r}, not {TEXT!r}")
    return f"typed {TEXT!r} into the edit"


def check_keys(ctx: Context) -> str:
    _front(ctx)
    _click(ctx, "edit")
    if not _answer(ctx, "text", bool, timeout=0.3):
        ctx.actions.type_text("abc")
        _expect(_answer(ctx, "text", bool), "no text could be typed into the edit to select")
    for combo in ("ctrl+a", "backspace"):
        ctx.actions.press_combo(parse_combo(combo))
    left = _answer(ctx, "text", lambda text: text == "")
    _expect(left == "", f"ctrl+a, backspace left {left!r} in the edit")
    return "ctrl+a, backspace cleared the edit"


def check_scroll(ctx: Context) -> str:
    _front(ctx)
    x, y = _click(ctx, "memo")  # the wheel goes to the memo however wheel routing is set
    ctx.actions.scroll(x, y, "down", SCROLL_LINES)
    down = _answer(ctx, "top", lambda top: int(top) > 0)
    _expect(int(down) > 0, f"{SCROLL_LINES} lines down left the memo at its first line")
    ctx.actions.scroll(x, y, "up", SCROLL_LINES)
    up = _answer(ctx, "top", lambda top: top == "0")
    _expect(up == "0", f"{SCROLL_LINES} lines up left the memo at line {up}, not 0")
    return f"{SCROLL_LINES} lines down showed line {down} at the top, {SCROLL_LINES} up line 0"


def check_focus(ctx: Context) -> str:
    """Notepad comes in front of the test window; focus_window brings the test window back."""
    with _notepads(ctx) as notepads:
        _front(ctx)  # where the key launch_app may press goes
        ctx.backend.launch_app("notepad")
        _expect(_wait(lambda: _front_window_id(ctx) in {w.id for w in notepads.windows()},
                      WAIT_S), "Notepad did not come to the front")
        ctx.backend.focus_window(str(ctx.target.hwnd))
        _expect(_wait(lambda: _front_and_on_top(ctx.target), WAIT_S),
                "focus_window did not bring the test window back on top of Notepad")
    return "Notepad came to the front; focus_window brought the test window back on top"


def check_uia(ctx: Context) -> str:
    _front(ctx)
    elements = ctx.backend.ui_tree("window", True, TREE_LIMIT)
    button = _one(elements, BUTTON_TITLE, lambda e: (e.role, e.name) == ("Button", BUTTON_TITLE))
    _expect(_same_place(button.bounds, _rect(ctx, "button")),
            f"{BUTTON_TITLE} is at {button.bounds}, the window says {_rect(ctx, 'button')}")
    edit = _text_at(ctx, elements, "edit")
    _text_at(ctx, elements, "memo")
    ctx.target.drain()
    ctx.backend.ui_press(button.id)
    try:
        ctx.target.wait_line("pressed", WAIT_S)
    except TimeoutError:
        raise CheckFailed(f"ui_press of {BUTTON_TITLE} did not press it") from None
    ctx.backend.ui_focus(edit.id)
    _expect(_wait(lambda: _text_at(ctx, ctx.backend.ui_tree("window", True, TREE_LIMIT),
                                   "edit").focused, WAIT_S),
            "ui_focus did not give the edit the focus")
    return f"{len(elements)} elements; pressed {BUTTON_TITLE}; focused the edit"


def check_clipboard(ctx: Context) -> str:
    """Text with a line break and an emoji goes to the clipboard and comes back; the tester's
    plain text is put back. Only plain text can be: a clipboard with any other format (an
    image, files, a formatted copy from Word, Excel or a browser) is left alone."""
    formats = _clipboard_formats()
    if formats - _TEXT_FORMATS:
        raise Skipped("the clipboard holds more than plain text, which could not be put back; "
                      "it was left alone")
    empty = not formats
    saved = ctx.backend.clipboard_get()
    try:
        ctx.backend.clipboard_set(CLIPBOARD_TEXT)
        got = ctx.backend.clipboard_get()
        _expect(got == CLIPBOARD_TEXT, f"{len(CLIPBOARD_TEXT)} characters set, {len(got)} "
                                       "different ones read back")  # never the tester's text
    finally:
        if empty:
            _empty_clipboard()
        else:
            ctx.backend.clipboard_set(saved)
    return "text with a line break and an emoji went there and back; the clipboard was put back"


def _clipboard_formats() -> set[int]:
    """The formats on the clipboard (EnumClipboardFormats lists them only while it is open)."""
    user32 = api.user32
    _expect(_wait(lambda: user32.OpenClipboard(None), 1.0), "the clipboard is busy")
    try:
        formats: set[int] = set()
        listed = 0
        while listed := user32.EnumClipboardFormats(listed):
            formats.add(listed)
        return formats
    finally:
        user32.CloseClipboard()


def _empty_clipboard() -> None:
    user32 = api.user32
    _expect(_wait(lambda: user32.OpenClipboard(None), 1.0), "the clipboard is busy")
    try:
        user32.EmptyClipboard()
    finally:
        user32.CloseClipboard()


def check_keep_awake(ctx: Context) -> str:
    try:
        ctx.backend.keep_awake(True)
        on = _power_request_listed()
        ctx.backend.keep_awake(False)
        off = _power_request_listed()
    finally:
        ctx.backend.keep_awake(False)
    if on is None or off is None:
        return ("turned on and off without an error; powercfg /requests, which needs "
                "administrator rights, could not confirm it")
    _expect(on, "powercfg /requests does not list the request while it is on")
    _expect(not off, "powercfg /requests still lists the request after it was turned off")
    return "turned on and off; powercfg /requests listed it while it was on, not after"


def _power_request_listed() -> bool | None:
    """Whether powercfg /requests lists keep-awake's request; None if powercfg does not answer
    (it needs administrator rights). Only that is read of its output."""
    powercfg = Path(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "powercfg.exe")
    try:
        done = subprocess.run([str(powercfg), "/requests"], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=POWERCFG_TIMEOUT_S,
                              creationflags=_CREATE_NO_WINDOW, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    return REASON in done.stdout.decode(locale.getpreferredencoding(False), errors="replace")


def check_launch(ctx: Context) -> str:
    """launch_app("notepad") opens Notepad in front; it closes without edits, so without a
    question."""
    with _notepads(ctx) as notepads:
        _front(ctx)  # where the key launch_app may press goes
        started = time.perf_counter()
        ctx.backend.launch_app("notepad")
        ms = round((time.perf_counter() - started) * 1000)
        opened = notepads.windows()
        _expect(opened, "launch_app returned, but no new Notepad window is open")
        _expect(_wait(lambda: _front_window_id(ctx) in {w.id for w in opened}, WAIT_S),
                "Notepad's window did not come to the front")
        for w in opened:
            api.user32.PostMessageW(int(w.id), _WM_CLOSE, 0, 0)
        _expect(_wait(lambda: not notepads.windows(), CLOSE_WAIT_S),
                f"Notepad did not close without edits in {CLOSE_WAIT_S:g} s")
    return f"Notepad opened in {ms} ms in front and closed without a question"


def _hotkey_text(hotkey: str) -> str:
    """The stop hotkey as Windows writes it (Ctrl+Alt+Esc); as given if it is no combo."""
    try:
        return hotkey_label(parse_combo(hotkey), "win32")
    except ValueError:
        return hotkey


def check_hotkey(ctx: Context) -> str:
    """Only with a person there (no --yes): they press the stop hotkey, which stops control.
    The request is printed to the console, so the test window, on top of it until now, is
    minimized first (Windows activates the window below it; no input is sent for that)."""
    if ctx.yes:
        raise Skipped("--yes: nobody was asked to press the stop hotkey")
    ui = _ui(ctx)
    label = _hotkey_text(ui.settings.hotkey)
    _expect(ui.hotkey_ok, f"the stop hotkey {label} is not registered; another app may use it")
    with contextlib.suppress(Exception):  # the hotkey works whatever is in front
        api.user32.ShowWindowAsync(ctx.target.hwnd, _SW_MINIMIZE)
    _say(HOTKEY_REQUEST.format(label=label, seconds=HOTKEY_WAIT_S))
    stopped = _wait(lambda: ctx.control.state == "stopped", HOTKEY_WAIT_S)
    ctx.control.resume()
    _expect(stopped, f"no press of {label} came in {HOTKEY_WAIT_S} s")
    return f"{label} stopped control"


CHECKS = [
    Check("system", check_system),
    Check("displays", check_displays),
    Check("capture", check_capture),
    Check("windows", check_windows),
    Check("mouse", check_mouse),
    Check("click", check_click),
    Check("type", check_type),
    Check("keys", check_keys),
    Check("scroll", check_scroll),
    Check("focus", check_focus),
    Check("uia", check_uia),
    Check("clipboard", check_clipboard),
    Check("keep_awake", check_keep_awake),
    Check("launch", check_launch),
    Check("hotkey", check_hotkey, picture=False),  # the test window is minimized by then
]
