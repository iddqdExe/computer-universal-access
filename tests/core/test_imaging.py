import io

from PIL import Image, ImageDraw

from cua.core.geometry import (
    Rect,
    assign_indexes,
    fit_size,
    space_for_all,
    space_for_display,
    space_for_frame,
)
from cua.core.imaging import (
    composite,
    crop_for_zoom,
    downscale,
    encode_jpeg,
    encode_png,
    screen_still,
)

from .conftest import EXT_RIGHT, MAIN, solid


def _pt(space, gx, gy):
    x, y = space.from_global(gx, gy)
    return int(x), int(y)


def test_downscale_to_size_rgb():
    img = downscale(Image.new("RGBA", (3456, 2234), (10, 20, 30, 255)), fit_size(3456, 2234))
    assert img.size == (1333, 862) and img.mode == "RGB"


def test_composite_places_each_display():
    ds = assign_indexes([MAIN, EXT_RIGHT])
    s = space_for_all(ds, "fp")
    img = composite([(ds[0], solid((3456, 2234), "red")), (ds[1], solid((6016, 3384), "blue"))], s)
    assert img.size == (s.image_width, s.image_height)
    assert img.getpixel(_pt(s, 864, 558)) == (255, 0, 0)
    assert img.getpixel(_pt(s, 3232, 846)) == (0, 0, 255)
    assert img.getpixel(_pt(s, 100, 1500)) == (0, 0, 0)


def test_zoom_returns_full_res_detail():
    d = assign_indexes([MAIN])[0]
    s = space_for_display(d, "fp")
    full = solid(d.pixel_size, "black")
    full.paste((255, 255, 255), (1700, 1100, 1760, 1130))
    cx, cy = s.from_global(865, 557)
    z = crop_for_zoom(full, s, int(cx) - 20, int(cy) - 10, 40, 20)
    assert z.getpixel((z.width // 2, z.height // 2)) == (255, 255, 255)
    assert z.width * z.height <= 1_150_000
    assert z.width > 40  # more detail than the screenshot itself


def test_encoders_produce_decodable_images():
    img = solid((50, 40), "green")
    assert Image.open(io.BytesIO(encode_jpeg(img))).format == "JPEG"
    assert Image.open(io.BytesIO(encode_png(img))).size == (50, 40)


def _screen_with_box(top: int) -> Image.Image:
    img = solid((3456, 2234), "white")
    ImageDraw.Draw(img).rectangle((1200, top, 2200, top + 600), fill=(90, 90, 90))
    return img


def test_identical_frames_are_still():
    assert screen_still(_screen_with_box(400), _screen_with_box(400))


def test_a_blinking_text_caret_counts_as_still():
    a = _screen_with_box(400)
    b = a.copy()
    ImageDraw.Draw(b).rectangle((300, 300, 301, 336), fill="black")
    assert screen_still(a, b)


def test_a_sheet_still_sliding_by_a_few_pixels_counts_as_moving():
    assert not screen_still(_screen_with_box(400), _screen_with_box(404))


def test_composite_draws_a_frame_across_two_displays():
    ds = assign_indexes([MAIN, EXT_RIGHT])
    space = space_for_frame(Rect(1600, 100, 400, 300), ds, "fp", "normal")
    img = composite([(ds[0], solid(ds[0].pixel_size, "red")),
                     (ds[1], solid(ds[1].pixel_size, "blue"))], space)
    assert img.size == (190, 143)
    assert img.getpixel((10, 70)) == (255, 0, 0) and img.getpixel((150, 70)) == (0, 0, 255)
