import pytest

from cua.core.geometry import (
    CoordinateError,
    Rect,
    assign_indexes,
    fit_size,
    home_display,
    layout_fingerprint,
    resolve_point,
    space_for_all,
    space_for_display,
    space_for_frame,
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


def test_normal_frame_keeps_the_display_screenshot_density():
    s = space_for_frame(Rect(100, 100, 800, 600), assign_indexes([MAIN, EXT_RIGHT]), "fp", "normal")
    assert (s.target, s.region, s.image_width, s.image_height) == (
        "frame", Rect(100, 100, 800, 600), 617, 463)


def test_high_frame_uses_native_pixels_within_the_limits():
    ds = assign_indexes([MAIN])
    small = space_for_frame(Rect(100, 100, 200, 100), ds, "fp", "high")
    big = space_for_frame(Rect(100, 100, 800, 600), ds, "fp", "high")
    assert (small.image_width, small.image_height) == (400, 200)
    assert (big.image_width, big.image_height) == (1238, 928)


def test_frame_is_clipped_to_the_screens():
    s = space_for_frame(Rect(1600, 1000, 400, 300), assign_indexes([MAIN]), "fp", "normal")
    assert s.region == Rect(1600, 1000, 128, 117) and (s.image_width, s.image_height) == (99, 90)


def test_frame_across_two_displays_takes_the_density_under_its_centre():
    ds = assign_indexes([MAIN, EXT_RIGHT])
    s = space_for_frame(Rect(1600, 100, 400, 300), ds, "fp", "normal")
    assert home_display(s.region, ds).index == 2
    assert (s.image_width, s.image_height) == (190, 143)


def test_frame_off_every_display_is_an_error():
    with pytest.raises(CoordinateError, match="not on any display"):
        space_for_frame(Rect(5000, 5000, 100, 100), assign_indexes([MAIN]), "fp", "normal")


def test_space_for_display_scales_the_image():
    d = assign_indexes([MAIN])[0]
    assert (space_for_display(d, "fp").image_width, space_for_display(d, "fp").image_height) \
        == (1333, 862)
    half = space_for_display(d, "fp", 0.5)
    assert (half.image_width, half.image_height) == (666, 431)
    everything = space_for_all(assign_indexes([MAIN, EXT_RIGHT]), "fp", 0.5)
    full = space_for_all(assign_indexes([MAIN, EXT_RIGHT]), "fp")
    assert everything.image_width == full.image_width // 2


def test_space_for_frame_scales_its_density():
    ds = assign_indexes([MAIN])
    full = space_for_frame(Rect(100, 100, 800, 600), ds, "fp", "normal")
    half = space_for_frame(Rect(100, 100, 800, 600), ds, "fp", "normal", 0.5)
    assert (full.image_width, full.image_height) == (617, 463)
    assert (half.image_width, half.image_height) == (309, 231)
