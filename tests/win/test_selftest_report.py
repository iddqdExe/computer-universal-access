"""cua.win.selftest: the report, how checks are run and recorded, and the command where it must
not run (runs anywhere; no check drives anything here)."""

import io
import json
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

import cua.cli as cli
from cua.config import load_settings
from cua.core.geometry import Display, Rect
from cua.win import selftest

GRAY = (40, 40, 40)


def never(*args, **kwargs):
    raise AssertionError("the selftest went further than it may")


def context(tmp_path):
    return selftest.Context(backend=None, target=None, out=tmp_path, full_screens=False)


def result(name, ok, detail="", ms=1):
    return {"name": name, "ok": ok, "ms": ms, "detail": detail}


def test_report_schema():
    system = {"windows": {"release": "11", "build": 26100}, "per_monitor_v2": True}
    results = [result("displays", True, "1: 1024x768", 12), result("click", False, "no press"),
               result("hotkey", None, "skipped: --yes")]
    report = selftest.report_dict(system, results)
    assert list(report) == ["version", "system", "checks"]
    assert report["version"] == 1 and report["system"] == system
    assert [list(c) for c in report["checks"]] == [["name", "ok", "ms", "detail"]] * 3
    for check in report["checks"]:
        assert isinstance(check["name"], str) and isinstance(check["detail"], str)
        assert type(check["ms"]) is int and check["ok"] in (True, False, None)
    assert json.loads(json.dumps(report)) == report


def test_failed_check_is_recorded_not_raised(tmp_path):
    ran = []

    def broken(ctx):
        ran.append("broken")
        raise RuntimeError("the window went away")

    def fine(ctx):
        ran.append("fine")
        return "all good"

    results = selftest.run_checks(
        [selftest.Check("broken", broken), selftest.Check("fine", fine)], context(tmp_path))
    assert ran == ["broken", "fine"]
    assert [(r["name"], r["ok"]) for r in results] == [("broken", False), ("fine", True)]
    assert results[0]["detail"] == "RuntimeError: the window went away"
    assert results[1]["detail"] == "all good"
    assert all(type(r["ms"]) is int and r["ms"] >= 0 for r in results)


def test_a_finding_is_its_own_detail_and_a_skip_is_no_failure(tmp_path):
    def finding(ctx):
        raise selftest.CheckFailed("the edit holds 'abc'")

    def skip(ctx):
        raise selftest.Skipped("nobody to press it")

    results = selftest.run_checks(
        [selftest.Check("type", finding), selftest.Check("hotkey", skip)], context(tmp_path))
    assert [(r["ok"], r["detail"]) for r in results] == [
        (False, "the edit holds 'abc'"), (None, "skipped: nobody to press it")]
    assert selftest.exit_code(results[1:]) == 0
    assert selftest.exit_code(results) == 1
    assert selftest.exit_code([result("a", True), result("b", None)]) == 0


def test_checks_show_the_frame_while_they_run(tmp_path):
    ctx = context(tmp_path)
    seen = []
    ctx.control.on_change = lambda state, display: seen.append((state, display))
    selftest.run_checks([selftest.Check("one", lambda c: c.control.state)], ctx)
    assert seen == [("active", None), ("idle", None)]


def test_a_stop_from_the_hotkey_fails_the_checks_after_it(tmp_path):
    ctx = context(tmp_path)
    ctx.control.stop("hotkey")
    results = selftest.run_checks([selftest.Check("click", never)], ctx)
    assert results[0]["ok"] is False and "Stopped by the user" in results[0]["detail"]


def test_selftest_on_non_windows_exits_2(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["cua-mcp", "selftest"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "make_backend", never)
    monkeypatch.setattr(selftest, "WinBackend", never)
    monkeypatch.setattr(selftest, "InstanceLock", never)
    monkeypatch.setattr(selftest.TestWindowProcess, "start", never)
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 2
    out = capsys.readouterr()
    assert "только на Windows" in out.err and out.out == ""
    assert list(tmp_path.iterdir()) == []  # no report folder either


class HeldLock:
    """The instance lock while a server of Claude Code controls the computer."""

    def __init__(self, path):
        self.path = path

    def acquire(self):
        return False

    def release(self):
        raise AssertionError("a lock that was not taken is not released")


def test_selftest_leaves_a_computer_in_use_alone(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(selftest, "InstanceLock", HeldLock)
    monkeypatch.setattr(selftest, "WinBackend", never)
    monkeypatch.setattr(selftest.TestWindowProcess, "start", never)
    assert selftest.run(tmp_path / "report", yes=False, full_screens=False) == 1
    err = capsys.readouterr().err
    assert all(name in err for name in ("Claude Code", "Antigravity", "computer"))
    assert not (tmp_path / "report").exists()


def test_the_command_passes_its_options(monkeypatch):
    calls = []
    monkeypatch.setattr(selftest, "run", lambda out, yes, full_screens: calls.append(
        (out, yes, full_screens)) or 0)
    monkeypatch.setattr(sys, "argv", ["cua-mcp", "selftest", "--yes", "--full-screens",
                                      "--out", "report"])
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 0 and calls == [(Path("report"), True, True)]
    monkeypatch.setattr(sys, "argv", ["cua-mcp", "selftest"])
    with pytest.raises(SystemExit):
        cli.main()
    out, yes, full_screens = calls[1]
    assert (yes, full_screens) == (False, False)
    assert re.fullmatch(r"cua-selftest-\d{8}-\d{6}", str(out)), out


def test_the_summary_counts_the_checks_that_ran():
    results = [result("a", True), result("b", False), result("c", True), result("hotkey", None)]
    assert selftest.summary_line(results, Path("C:/x/report")) == (
        f"2 из 3 проверок прошли; пришлите папку {Path('C:/x/report')}")


def test_scrub_hides_the_home_folder_and_the_user_name():
    text = (r"C:\Users\Ivan\AppData\Local\Temp\x failed; c:\users\ivan\y; IVAN-PC\Ivan; "
            "C:/Users/Ivan/z; Ivanov")
    assert selftest.scrub(text, r"C:\Users\Ivan", "Ivan") == (
        r"~\AppData\Local\Temp\x failed; ~\y; <user>-PC\<user>; ~/z; Ivanov")
    assert selftest.scrub("C:\\Users\\Al\\x", "C:\\Users\\Al", "Al") == "~\\x"  # short: path only
    nested = {"a": ["C:\\Users\\Ivan\\x", 3, None], "b": {"c": "Ivan"}}
    assert selftest.scrub_all(nested, r"C:\Users\Ivan", "Ivan") == {
        "a": ["~\\x", 3, None], "b": {"c": "<user>"}}


def test_annotations_name_each_failed_check_and_sum_up():
    report = selftest.report_dict({}, [
        result("click", False, "no press, 100%\nin 3 s"), result("type", True, "typed"),
        result("hotkey", None, "skipped: --yes"), result("uia", False, "e1: gone")])
    assert selftest.annotations(report) == [
        "::error title=selftest click::no press, 100%25%0Ain 3 s",
        "::error title=selftest uia::e1: gone",
        "::notice title=selftest::1 of 3 checks passed; failed: click, uia; skipped: hotkey",
    ]


def framed(size, sides):
    image = Image.new("RGB", size, GRAY)
    draw = ImageDraw.Draw(image)
    width, height = size
    boxes = {"left": (0, 0, 3, height - 1), "right": (width - 4, 0, width - 1, height - 1),
             "top": (0, 0, width - 1, 3), "bottom": (0, height - 4, width - 1, height - 1)}
    for side in sides:
        draw.rectangle(boxes[side], fill=selftest.ORANGE)
    return image


def test_the_frame_is_told_from_orange_on_screen():
    assert selftest.frame_in(framed((320, 200), ["left", "right", "top", "bottom"]))
    assert not selftest.frame_in(framed((320, 200), []))
    assert not selftest.frame_in(framed((320, 200), ["left", "top"]))  # an orange window there


# --- failure pictures and the clipboard, against a fake user32 --------------------------------

HWND, CONTROL, OTHER = 5, 6, 9  # the test window, one of its controls, another app's window
CLIENT = Rect(100, 100, 600, 400)
CLIENT_POINTS = [(400, 300), (100, 100), (699, 100), (100, 499), (699, 499)]  # centre, corners


class Screen:
    """A backend with one grey display; counts its screenshots."""

    def __init__(self):
        self.captured = 0

    def displays(self):
        return [Display(1, "d1", "Display (100%)", Rect(0, 0, 800, 600), 1.0, True)]

    def capture(self, display):
        self.captured += 1
        return Image.new("RGB", (800, 600), GRAY)


def failing(ctx):
    raise selftest.CheckFailed("no press")


def window_context(tmp_path, fake_dll, covered_at=None):
    """The test window's client area, all its own, but for another window at one point."""

    def window_from_point(point):
        return OTHER if (point.x, point.y) == covered_at else CONTROL

    fake_dll("user32", WindowFromPoint=window_from_point,
             GetAncestor=lambda hwnd, flag: HWND if hwnd == CONTROL else hwnd)
    target = SimpleNamespace(hwnd=HWND, rects={"client": CLIENT})
    return selftest.Context(backend=Screen(), target=target, out=tmp_path, full_screens=False)


@pytest.mark.parametrize("covered_at", CLIENT_POINTS)
def test_no_failure_picture_while_another_window_covers_the_test_window(tmp_path, fake_dll,
                                                                         covered_at):
    ctx = window_context(tmp_path, fake_dll, covered_at)
    results = selftest.run_checks([selftest.Check("click", failing)], ctx)
    assert results[0]["detail"] == "no press; picture not saved: the test window was covered"
    assert list(tmp_path.iterdir()) == [] and ctx.backend.captured == 0


def test_a_failure_picture_shows_the_test_window_alone(tmp_path, fake_dll):
    ctx = window_context(tmp_path, fake_dll)
    results = selftest.run_checks([selftest.Check("click", failing)], ctx)
    assert results[0]["detail"] == "no press"
    with Image.open(tmp_path / "click-failed.png") as picture:
        assert picture.size == (CLIENT.width, CLIENT.height)


class Clipboard:
    """A backend's clipboard holding the tester's text; records what is set."""

    def __init__(self, text):
        self.text, self.set = text, []

    def clipboard_get(self):
        return self.text

    def clipboard_set(self, text):
        self.set.append(text)
        self.text = text


def clipboard_formats(fake_dll, formats):
    """user32's clipboard with these formats listed (EnumClipboardFormats); the calls made."""
    calls = []

    def enum(previous):
        listed = [0, *formats, 0]
        return listed[listed.index(previous) + 1]

    fake_dll("user32", OpenClipboard=lambda owner: calls.append("open") or 1,
             CloseClipboard=lambda: calls.append("close") or 1, EnumClipboardFormats=enum,
             EmptyClipboard=lambda: calls.append("empty") or 1)
    return calls


def clipboard_context(tmp_path, text):
    return selftest.Context(backend=Clipboard(text), target=None, out=tmp_path,
                            full_screens=False)


@pytest.mark.parametrize("extra", [0xC0F1, 2, 8])  # "HTML Format" (registered), a bitmap, a DIB
def test_the_clipboard_check_leaves_more_than_plain_text_alone(tmp_path, fake_dll, extra):
    calls = clipboard_formats(fake_dll, [13, 16, 1, 7, extra])
    ctx = clipboard_context(tmp_path, "the tester's text")
    with pytest.raises(selftest.Skipped, match="more than plain text"):
        selftest.check_clipboard(ctx)
    assert ctx.backend.set == [] and calls == ["open", "close"]


def test_the_clipboard_check_puts_plain_text_back(tmp_path, fake_dll):
    clipboard_formats(fake_dll, [13, 16, 1, 7])  # text, and the formats Windows makes of it
    ctx = clipboard_context(tmp_path, "the tester's text")
    assert selftest.check_clipboard(ctx).endswith("the clipboard was put back")
    assert ctx.backend.set == [selftest.CLIPBOARD_TEXT, "the tester's text"]


def test_an_empty_clipboard_is_left_empty(tmp_path, fake_dll):
    calls = clipboard_formats(fake_dll, [])
    ctx = clipboard_context(tmp_path, "")
    assert selftest.check_clipboard(ctx).endswith("the clipboard was put back")
    assert ctx.backend.set == [selftest.CLIPBOARD_TEXT]
    assert calls[-3:] == ["open", "empty", "close"]


class StartupBackend:
    """WinBackend as _run_all starts it; records the order of what it is asked."""

    released = ["shift"]

    def __init__(self, order):
        self.order = order
        order.append("backend")

    def recover_held(self, tempdir):
        self.order.append(("recover", tempdir))
        if isinstance(self.released, Exception):
            raise self.released
        return self.released

    def cursor(self):
        return (0.0, 0.0)


def start_selftest(monkeypatch, released=("shift",)):
    """_run_all up to the test window, which does not start; the order of what it did."""
    order = []
    monkeypatch.setattr(StartupBackend, "released", released)
    monkeypatch.setattr(selftest, "WinBackend", lambda: StartupBackend(order))
    monkeypatch.setattr(selftest, "system_info", lambda backend: order.append("system") or {})
    monkeypatch.setattr(selftest, "WinUI", lambda control, settings, backend: SimpleNamespace(
        on_state=None, start=lambda: order.append("ui")))

    def no_window():
        raise OSError("no window")

    monkeypatch.setattr(selftest, "TestWindowProcess", SimpleNamespace(start=no_window))
    monkeypatch.setattr(selftest, "_put_back", lambda *args: order.append("put back"))
    return order


def test_the_selftest_first_releases_what_a_server_that_died_left_held(monkeypatch, tmp_path,
                                                                       capsys):
    """Before the selftest's own input writes the record of held keys over the dead server's."""
    order = start_selftest(monkeypatch, released=["shift", "left"])
    system, results = selftest._run_all(tmp_path, yes=True, full_screens=False)
    assert order == ["backend", ("recover", Path(tempfile.gettempdir())), "system", "ui",
                     "put back"]
    assert system == {"released_held": ["shift", "left"]}
    assert results[0]["name"] == "test_window"
    assert "released shift, left left held by a server that died" in capsys.readouterr().err


def test_a_failed_release_of_what_a_dead_server_held_does_not_stop_the_selftest(
        monkeypatch, tmp_path, capsys):
    start_selftest(monkeypatch, released=OSError("the file is locked"))
    system, _ = selftest._run_all(tmp_path, yes=True, full_screens=False)
    assert system == {"released_held": []}
    assert "could not release what a server that died left held: OSError: the file is locked" in (
        capsys.readouterr().err)


class Pointer:
    """A backend whose moves land exactly, SendInput's alone or put right by SetCursorPos (at
    the points in corrected_at), which Input counts."""

    def __init__(self, corrected_at):
        self._input = SimpleNamespace(corrected=0)
        self.corrected_at = corrected_at
        self.at = (0, 0)

    def displays(self):
        return [Display(1, "d1", "Display (100%)", Rect(0, 0, 800, 600), 1.0, True),
                Display(2, "d2", "Display (150%)", Rect(800, 0, 800, 600), 1.0, False)]

    def mouse_move(self, x, y):
        if (x, y) in self.corrected_at:
            self._input.corrected += 1
        self.at = (x, y)

    def cursor(self):
        return float(self.at[0]), float(self.at[1])


def mouse_context(tmp_path, monkeypatch, corrected_at):
    monkeypatch.setattr(selftest, "_front", lambda ctx: None)
    target = SimpleNamespace(rects={"client": CLIENT, "patch": Rect(380, 280, 40, 40)})
    return selftest.Context(backend=Pointer(corrected_at), target=target, out=tmp_path,
                            full_screens=False)


def test_the_mouse_check_counts_the_moves_setcursorpos_corrected(tmp_path, monkeypatch):
    """Each move ends on its pixel either way; how many SendInput missed is what tells of a
    wrong normalization (on several monitors, say)."""
    ctx = mouse_context(tmp_path, monkeypatch, corrected_at={(1200, 300), (102, 102)})
    assert selftest.check_mouse(ctx) == (
        "6 points on 2 display(s), each exact; SetCursorPos corrected 2 of them: (102, 102), "
        "(1200, 300)")
    ctx = mouse_context(tmp_path, monkeypatch, corrected_at=set())
    assert selftest.check_mouse(ctx) == (
        "6 points on 2 display(s), each exact; SetCursorPos corrected 0 of them")


def test_the_start_prompt_announces_the_hotkey_step(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("CUA_HOTKEY", raising=False)
    start_selftest(monkeypatch, released=[])
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    selftest._run_all(tmp_path, yes=False, full_screens=False)
    lines = capsys.readouterr().err.splitlines()
    assert lines[:2] == [selftest.PROMPT, "В конце попросим нажать Ctrl+Alt+Esc — это проверка "
                                          "остановки; просьба появится в этом окне"]


def test_the_hotkey_request_comes_with_the_test_window_out_of_the_way(monkeypatch, tmp_path,
                                                                      fake_dll):
    """The console asks; the test window, on top of it until now, is minimized first (no
    input is sent for that)."""
    monkeypatch.delenv("CUA_HOTKEY", raising=False)
    calls = []
    fake_dll("user32", ShowWindowAsync=lambda hwnd, show: calls.append(("show", hwnd, show)) or 1)
    ui = SimpleNamespace(settings=load_settings({}), hotkey_ok=True)
    ctx = selftest.Context(backend=None, target=SimpleNamespace(hwnd=HWND), out=tmp_path,
                           full_screens=False, ui=ui, yes=False)

    def say(line):  # the tester reads the request and presses the hotkey
        calls.append(("say", line))
        if line.startswith("Нажмите"):
            ctx.control.stop("hotkey")

    monkeypatch.setattr(selftest, "_say", say)
    assert selftest.check_hotkey(ctx) == "Ctrl+Alt+Esc stopped control"
    assert calls == [("show", HWND, 6),  # SW_MINIMIZE
                     ("say", "Нажмите Ctrl+Alt+Esc, чтобы проверить остановку (жду 15 с)")]
    assert ctx.control.state == "idle"


def test_no_failure_picture_of_a_check_that_moves_the_test_window_away(tmp_path, monkeypatch):
    monkeypatch.setattr(selftest, "_save_window", never)
    results = selftest.run_checks([selftest.Check("hotkey", failing, picture=False)],
                                  context(tmp_path))
    assert results[0]["detail"] == "no press"
    hotkey = next(c for c in selftest.CHECKS if c.name == "hotkey")
    assert hotkey.picture is False
    assert [c.name for c in selftest.CHECKS if not c.picture] == ["hotkey"]
