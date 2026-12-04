"""cua.win.selftest: the report, how checks are run and recorded, and the command where it must
not run (runs anywhere; no check drives anything here)."""

import json
import re
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

import cua.cli as cli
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
    assert "Claude Code" in err and "computer" in err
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
