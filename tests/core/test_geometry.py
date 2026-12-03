import pytest

from cua.core.geometry import (
    CoordinateError,
    Rect,
    assign_indexes,
    fit_size,
    layout_fingerprint,
    resolve_point,
    space_for_all,
    space_for_display,
)

from .conftest import EXT_LEFT, EXT_RIGHT, MAIN


def test_fit_size():
    assert fit_size(6016, 3384) == (1429, 804)
    assert fit_size(3456, 2234) == (1333, 862)
    assert fit_size(800, 600) == (800, 600)


def test_assign_indexes_primary_first_then_by_position():
    ordered = assign_indexes([EXT_RIGHT, EXT_LEFT, MAIN])
    assert [d.id for d in ordered] == ["1", "2", "3"]
    assert [d.index for d in ordered] == [1, 2, 3]


def test_display_pixel_size():
    assert MAIN.pixel_size == (3456, 2234)


def test_display_space_roundtrip_negative_origin():
    d = assign_indexes([MAIN, EXT_LEFT])[1]
    s = space_for_display(d, "fp")
    gx, gy = s.to_global(s.image_width / 2, s.image_height / 2)
    assert (round(gx), round(gy)) == (-1504, 346)
    assert s.from_global(gx, gy) == pytest.approx((s.image_width / 2, s.image_height / 2))


def test_resolve_point_outside_image():
    ds = assign_indexes([MAIN])
    s = space_for_display(ds[0], "fp")
    with pytest.raises(CoordinateError, match=rf"0\.\.{s.image_width - 1}"):
        resolve_point(s, s.image_width + 5, 10, ds)


def test_resolve_point_inside_returns_global():
    ds = assign_indexes([MAIN])
    s = space_for_display(ds[0], "fp")
    assert resolve_point(s, 0, 0, ds) == (0, 0)


def test_resolve_point_in_gap_of_all_space():
    ds = assign_indexes([MAIN, EXT_RIGHT])
    s = space_for_all(ds, "fp")
    x, y = s.from_global(100, 1500)
    with pytest.raises(CoordinateError, match="not on any display"):
        resolve_point(s, x, y, ds)


def test_fingerprint_changes_when_display_removed():
    assert layout_fingerprint([MAIN, EXT_RIGHT]) != layout_fingerprint([MAIN])
    assert layout_fingerprint([MAIN, EXT_RIGHT]) == layout_fingerprint([EXT_RIGHT, MAIN])


def test_intersection_of_rects():
    assert Rect(0, 0, 100, 100).intersection(Rect(50, 60, 100, 100)) == Rect(50, 60, 50, 40)
    empty = Rect(0, 0, 10, 10).intersection(Rect(20, 20, 5, 5))
    assert empty.width == 0 and empty.height == 0 and not empty.contains(20, 20)
