import threading
import time

import pytest

from cua.core import targeting
from cua.core.backend import AppWindow, BackendError, WindowInfo
from cua.core.control import Control, Stopped
from cua.core.geometry import Rect
from cua.core.held import HeldRegistry
from cua.core.targeting import (
    WrongTarget,
    arrow,
    bring_forward,
    check_target,
    describe,
    front_receiver,
    pointer_receiver,
    summarize_sequence,
)
from cua.fake import FakeBackend

DOCS = WindowInfo("11", "Finder", 9, "Documents", Rect(100, 100, 600, 400))
HOME = WindowInfo("12", "Finder", 9, "Home", Rect(800, 100, 600, 400))
NOTES = WindowInfo("21", "Notes", 42, "Ideas", Rect(300, 300, 600, 400))
MENU = WindowInfo("31", "Finder", 9, "", Rect(120, 120, 200, 300), layer=101)
SHEET = WindowInfo("13", "Finder", 9, "", Rect(200, 130, 400, 200))
DOCK = WindowInfo("41", "Dock", 5, "Dock", Rect(0, 1050, 1728, 67), layer=20)


@pytest.fixture
def fake():
    return FakeBackend()


@pytest.fixture
def control():
    return Control(HeldRegistry(30))


def focused(fake):
    return [c for c in fake.calls if c[0] == "focus_window"]


def test_a_window_without_focus_is_brought_to_the_front_before_the_press(fake, control):
    fake.windows, fake.front = [NOTES, DOCS], 42
    r = pointer_receiver(fake, 150, 150)
    assert bring_forward(fake, control, r, ()) == "brought it to the front first"
    assert ("focus_window", "11") in fake.calls


def test_the_active_window_is_not_raised(fake, control):
    fake.windows, fake.front = [DOCS, NOTES], 9
    assert bring_forward(fake, control, pointer_receiver(fake, 150, 150), ()) == ""
    assert focused(fake) == []


def test_another_window_of_the_front_app_is_raised(fake, control):
    fake.windows, fake.front = [DOCS, HOME], 9
    bring_forward(fake, control, pointer_receiver(fake, 900, 200), ())
    assert focused(fake) == [("focus_window", "12")]


@pytest.mark.parametrize("windows, point, modifiers", [
    ([MENU, NOTES, DOCS], (150, 150), ()),
    ([DOCK, NOTES, DOCS], (500, 1060), ()),
    ([NOTES, DOCS], (150, 150), ("cmd",)),
])
def test_menus_the_dock_and_cmd_clicks_raise_nothing(fake, control, windows, point, modifiers):
    fake.windows, fake.front = windows, 42
    assert bring_forward(fake, control, pointer_receiver(fake, *point), modifiers) == ""
    assert focused(fake) == []


def test_a_point_over_the_menu_bar_goes_to_the_front_app(fake):
    fake.windows, fake.front = [DOCS], 9
    assert describe(pointer_receiver(fake, 500, 10)) == 'Finder "Documents"'


def test_raising_that_fails_still_lets_the_click_through(fake, control):
    fake.windows, fake.front = [NOTES, DOCS], 42

    def gone(window_id):
        raise BackendError("gone")

    fake.focus_window = gone
    note = bring_forward(fake, control, pointer_receiver(fake, 150, 150), ())
    assert note == "could not bring it to the front first: gone"


def test_a_window_that_does_not_come_forward_is_reported(fake, control, monkeypatch):
    monkeypatch.setattr(targeting, "RAISE_WAIT_S", 0.1)
    fake.windows, fake.front, fake.focus_takes_effect = [NOTES, DOCS], 42, False
    note = bring_forward(fake, control, pointer_receiver(fake, 150, 150), ())
    assert note.startswith("it did not come to the front within 1 s")


def test_stopping_during_the_wait_stops_at_once(fake, control, monkeypatch):
    monkeypatch.setattr(targeting, "RAISE_WAIT_S", 5)
    fake.windows, fake.front, fake.focus_takes_effect = [NOTES, DOCS], 42, False
    threading.Timer(0.05, control.stop, ["hotkey"]).start()
    start = time.monotonic()
    with pytest.raises(Stopped):
        bring_forward(fake, control, pointer_receiver(fake, 150, 150), ())
    assert time.monotonic() - start < 1


@pytest.mark.parametrize("receiver, text", [
    (AppWindow(9, "Finder", DOCS), 'Finder "Documents"'),
    (AppWindow(9, "Finder", MENU), "Finder"),
    (AppWindow(9, "Finder", None), "Finder (no window)"),
    (None, "an unknown app"),
])
def test_receivers_are_described(receiver, text):
    assert describe(receiver) == text


def test_no_arrow_when_the_receiver_is_unknown():
    assert arrow(None) == ""
    assert arrow(AppWindow(9, "Finder", DOCS)) == ' → Finder "Documents"'


def test_an_app_name_target_matches_whatever_the_case(fake):
    check_target(fake, "finder", AppWindow(9, "Finder", DOCS))


def test_a_different_app_is_the_wrong_target(fake):
    with pytest.raises(WrongTarget) as e:
        check_target(fake, "Finder", AppWindow(42, "Notes", NOTES))
    assert str(e.value) == 'it would go to Notes "Ideas", not to the target "Finder"'


def test_a_target_that_is_only_the_window_s_title_says_what_a_target_takes(fake):
    calculator = WindowInfo(id="5442114", app="Windows Calculator", pid=50, title="Calculator",
                            bounds=Rect(0, 0, 100, 100), exe="win32calc")
    with pytest.raises(WrongTarget) as e:
        check_target(fake, "calculator", AppWindow(50, "Windows Calculator", calculator))
    assert str(e.value) == (
        'it would go to Windows Calculator "Calculator", not to the target "calculator", which '
        'is the title of its window; a target is the app ("Windows Calculator" or "win32calc") '
        'or a window id (5442114)')
    with pytest.raises(WrongTarget) as e:  # no exe name on a Mac
        check_target(fake, "Ideas", AppWindow(42, "Notes", NOTES))
    assert str(e.value).endswith('a target is the app ("Notes") or a window id (21)')


def test_a_window_target_takes_its_menus_and_sheets(fake):
    fake.windows = [DOCS, HOME]
    check_target(fake, "11", AppWindow(9, "Finder", MENU))
    check_target(fake, "11", AppWindow(9, "Finder", SHEET))
    with pytest.raises(WrongTarget):
        check_target(fake, "11", AppWindow(9, "Finder", HOME))


def test_a_window_target_that_is_gone_is_refused(fake):
    fake.windows = [DOCS]
    with pytest.raises(WrongTarget, match="window 99 is not on screen"):
        check_target(fake, "99", AppWindow(9, "Finder", DOCS))


def test_an_unknown_receiver_is_never_the_target(fake):
    with pytest.raises(WrongTarget, match="an unknown app"):
        check_target(fake, "Finder", None)


@pytest.mark.parametrize("count, receivers, notes, text", [
    (2, [], [], "Sequence done (2 steps)."),
    (3, [(1, "A"), (3, "A")], [], "Sequence done (3 steps) → A."),
    (4, [(1, "A"), (2, "A"), (4, "B")], [],
     "Sequence done (4 steps); input went to steps 1–2 → A, step 4 → B."),
    (1, [(1, "A")], ["step 1: brought it to the front first"],
     "Sequence done (1 steps) → A; step 1: brought it to the front first."),
])
def test_sequence_summaries(count, receivers, notes, text):
    assert summarize_sequence(count, receivers, notes) == text


DESKTOP = WindowInfo("1", "Finder", 9, "", Rect(0, 0, 1728, 1117), layer=-2147483603)
INFO = WindowInfo("14", "Finder", 9, "Documents Info", Rect(150, 150, 250, 300))
NARROW = WindowInfo("16", "Finder", 9, "Narrow", Rect(500, 100, 300, 400))
WIDE_SHEET = WindowInfo("17", "Finder", 9, "", Rect(400, 128, 500, 250))


def test_a_window_target_refuses_the_desktop_of_its_app(fake):
    fake.windows = [DOCS, DESKTOP]
    with pytest.raises(WrongTarget):
        check_target(fake, "11", AppWindow(9, "Finder", DESKTOP))


def test_a_window_target_refuses_a_smaller_titled_window_of_its_app_over_it(fake):
    fake.windows = [INFO, DOCS]
    with pytest.raises(WrongTarget, match='Finder "Documents Info"'):
        check_target(fake, "11", AppWindow(9, "Finder", INFO))


def test_a_window_target_takes_a_sheet_wider_than_itself(fake):
    fake.windows = [WIDE_SHEET, NARROW]
    check_target(fake, "16", AppWindow(9, "Finder", WIDE_SHEET))


def test_a_sheet_of_another_window_is_not_the_target(fake):
    fake.windows = [WIDE_SHEET, NARROW, DOCS]
    with pytest.raises(WrongTarget):
        check_target(fake, "11", AppWindow(9, "Finder", WIDE_SHEET))


# Measured on macOS 27: TextEdit's Save sheet and its document window, in points.
DOC = WindowInfo("33575", "TextEdit", 38172, "Untitled", Rect(185, 83, 586, 488))
SAVE = WindowInfo("33599", "TextEdit", 38172, "Save", Rect(283, 218, 390, 218))


def test_a_window_target_takes_its_titled_save_sheet(fake):
    fake.windows = [SAVE, DOC]
    check_target(fake, "33575", AppWindow(38172, "TextEdit", SAVE))


def test_a_sheet_under_a_tall_toolbar_is_still_the_target(fake):
    lower = WindowInfo("33600", "TextEdit", 38172, "", Rect(283, 283, 390, 218))  # 200 pt down
    fake.windows = [lower, DOC]
    check_target(fake, "33575", AppWindow(38172, "TextEdit", lower))


def test_a_centred_window_of_the_app_far_below_the_top_is_not_its_sheet(fake):
    far = WindowInfo("33601", "TextEdit", 38172, "Notes", Rect(283, 383, 390, 150))  # 300 pt
    fake.windows = [far, DOC]
    with pytest.raises(WrongTarget):
        check_target(fake, "33575", AppWindow(38172, "TextEdit", far))


# TextEdit's autocorrect bubble, measured on macOS 27: two tiny untitled windows over DOC.
BUBBLE = WindowInfo("33649", "TextEdit", 38172, "", Rect(183, 200, 60, 22))
BUBBLE_FRAME = WindowInfo("33648", "TextEdit", 38172, "", Rect(175, 184, 75, 45))


def test_a_tiny_window_on_top_is_not_the_front_window(fake):
    fake.windows, fake.front = [BUBBLE, BUBBLE_FRAME, DOC], 38172
    assert front_receiver(fake).window == DOC


def test_a_click_on_the_document_under_a_tiny_window_raises_nothing(fake, control):
    fake.windows, fake.front = [BUBBLE, BUBBLE_FRAME, DOC], 38172
    assert bring_forward(fake, control, pointer_receiver(fake, 400, 400), ()) == ""
    assert focused(fake) == []


def test_a_tiny_window_itself_is_never_raised(fake, control):
    fake.windows, fake.front = [BUBBLE, BUBBLE_FRAME, DOC, NOTES], 42
    assert bring_forward(fake, control, AppWindow(38172, "TextEdit", BUBBLE), ()) == ""
    assert focused(fake) == []


def test_a_window_target_takes_the_tiny_windows_of_its_app_over_it(fake):
    fake.windows = [BUBBLE, BUBBLE_FRAME, DOC]
    check_target(fake, "33575", AppWindow(38172, "TextEdit", BUBBLE))
    check_target(fake, "33575", AppWindow(38172, "TextEdit", BUBBLE_FRAME))


def test_part_of_counts_an_owned_dialog(fake):
    tw = WindowInfo("10", "Notepad", 7, "Doc", Rect(100, 100, 600, 400))
    dialog = WindowInfo("11", "Notepad", 8, "Save", Rect(900, 700, 300, 200), owner="10")
    fake.windows = [dialog, tw]
    check_target(fake, "10", AppWindow(dialog.pid, dialog.app, dialog))


def test_a_window_of_another_owner_is_not_part_of_the_target(fake):
    tw = WindowInfo("10", "Notepad", 7, "Doc", Rect(100, 100, 600, 400))
    other = WindowInfo("11", "Notepad", 8, "Save", Rect(900, 700, 300, 200), owner="99")
    fake.windows = [other, tw]
    with pytest.raises(WrongTarget):
        check_target(fake, "10", AppWindow(other.pid, other.app, other))


def test_target_matches_exe(fake):
    w = WindowInfo("10", "Блокнот", 7, "Doc", Rect(100, 100, 600, 400), exe="notepad")
    fake.windows = [w]
    check_target(fake, "Notepad", AppWindow(7, "Блокнот", w))


def test_bring_forward_skips_when_click_activates(fake, control):
    fake.windows, fake.front = [NOTES, DOCS], 42
    fake.click_activates = True
    r = pointer_receiver(fake, 150, 150)
    assert bring_forward(fake, control, r, ()) == ""
    assert focused(fake) == []


def test_an_empty_target_never_matches_an_empty_exe(fake):
    w = WindowInfo("10", "Notes", 7, "Doc", Rect(100, 100, 600, 400))
    fake.windows = [w]
    with pytest.raises(WrongTarget):
        check_target(fake, "", AppWindow(7, "Notes", w))


# Windows: File Explorer's folder windows share explorer.exe with the taskbar
FOLDER = WindowInfo("50", "Windows Explorer", 3, "Documents", Rect(100, 100, 800, 600),
                    exe="explorer")
FOLDER_MENU = WindowInfo("52", "Windows Explorer", 3, "", Rect(150, 150, 200, 300), layer=1,
                         exe="explorer")
TASKBAR = WindowInfo("51", "Windows Explorer", 3, "", Rect(0, 1032, 1920, 48), layer=1,
                     exe="explorer", shell=True)


def test_a_shell_window_is_never_part_of_a_window_target(fake):
    fake.windows = [TASKBAR, FOLDER_MENU, FOLDER]
    r = pointer_receiver(fake, 500, 1050)
    assert r.window == TASKBAR
    with pytest.raises(WrongTarget, match='^it would go to Windows Explorer, not to the target '
                                          '"50"$'):
        check_target(fake, "50", r)
    check_target(fake, "50", pointer_receiver(fake, 200, 200))  # the folder's context menu


def test_a_shell_window_never_satisfies_an_app_name_target(fake):
    for name in ("explorer", "Windows Explorer"):
        with pytest.raises(WrongTarget):
            check_target(fake, name, AppWindow(3, "Windows Explorer", TASKBAR))
        check_target(fake, name, AppWindow(3, "Windows Explorer", FOLDER))
        check_target(fake, name, AppWindow(3, "Windows Explorer", FOLDER_MENU))
