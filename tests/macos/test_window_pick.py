"""Which window is under a point and which one is active, from CoreGraphics window lists."""

from cua.core.backend import WindowInfo
from cua.core.geometry import Rect
from cua.macos import windows


def info(owner, pid, x, y, w, h, layer=0, name="", alpha=1.0, number=1):
    return {
        "kCGWindowOwnerName": owner, "kCGWindowOwnerPID": pid, "kCGWindowName": name,
        "kCGWindowLayer": layer, "kCGWindowAlpha": alpha, "kCGWindowNumber": number,
        "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h},
    }


def test_the_topmost_window_under_the_point_is_picked_with_its_layer():
    infos = [info("Dock", 5, 0, 1000, 1728, 117, layer=20, number=2),
             info("Finder", 9, 0, 0, 800, 600, name="Documents", number=3)]
    w = windows._pick_under(infos, 100, 1050, own_pid=1)
    assert (w.app, w.id, w.layer) == ("Dock", "2", 20)


def test_own_window_server_and_transparent_windows_are_skipped():
    infos = [info("Python", 1, 0, 0, 800, 600),
             info("Window Server", 77, 0, 0, 1728, 33, layer=24),
             info("Ghost", 8, 0, 0, 800, 600, alpha=0.0),
             info("Finder", 9, 0, 0, 800, 600, number=4)]
    assert windows._pick_under(infos, 10, 10, own_pid=1).id == "4"


def test_nothing_under_the_point_but_the_menu_bar_is_none():
    infos = [info("Window Server", 77, 0, 0, 1728, 33, layer=24)]
    assert windows._pick_under(infos, 10, 10, own_pid=1) is None


def test_the_right_and_bottom_edges_are_outside():
    infos = [info("Finder", 9, 0, 0, 800, 600)]
    assert windows._pick_under(infos, 800, 10, own_pid=1) is None
    assert windows._pick_under(infos, 10, 600, own_pid=1) is None


def test_the_active_window_is_the_topmost_one_only_if_the_front_app_owns_it():
    r = Rect(0, 0, 100, 100)
    chrome, finder = WindowInfo("1", "Chrome", 3, "a", r), WindowInfo("2", "Finder", 9, "b", r)
    assert windows._active_window(9, [chrome, finder]) is None
    assert windows._active_window(9, [finder, chrome]) is finder
    assert windows._active_window(9, []) is None


def test_tiny_windows_on_top_are_not_the_active_window():
    """TextEdit's autocorrect bubble is two tiny untitled windows over the document."""
    doc = WindowInfo("33646", "TextEdit", 7, "Untitled", Rect(185, 83, 586, 488))
    bubble = [WindowInfo("33649", "TextEdit", 7, "", Rect(183, 200, 60, 22)),
              WindowInfo("33648", "TextEdit", 7, "", Rect(175, 184, 75, 45))]
    assert windows._active_window(7, [*bubble, doc]) is doc


def test_list_all_windows_skips_own_transparent_and_window_server():
    infos = [info("Python", 1, 0, 0, 800, 600, number=1),
             info("Notes", 42, 400, 500, 200, 400, layer=101, number=2),
             info("Window Server", 77, 0, 0, 1728, 33, layer=24, number=3),
             info("Ghost", 8, 0, 0, 800, 600, alpha=0.0, number=4),
             info("Notes", 42, 100, 100, 800, 600, name="Ideas", number=5)]
    found = windows._visible(infos, own_pid=1)
    assert [(w.id, w.layer) for w in found] == [("2", 101), ("5", 0)]
