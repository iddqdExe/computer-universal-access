"""Display enumeration on this Mac (reads the screen setup only, no input)."""

from AppKit import NSScreen

from cua.macos.displays import list_displays


def test_notch_is_reported_for_screens_that_have_one():
    has_notch = any(s.auxiliaryTopLeftArea().size.width > 0 for s in NSScreen.screens())
    notched = [d for d in list_displays() if d.notch is not None]
    assert bool(notched) == has_notch
    for d in notched:
        n, b = d.notch, d.bounds
        assert b.x <= n.x and n.x + n.width <= b.x + b.width
        assert n.y == b.y and 20 <= n.height <= 60
        assert 100 <= n.width <= 300
        assert abs((n.x + n.width / 2) - (b.x + b.width / 2)) < 5  # centered
