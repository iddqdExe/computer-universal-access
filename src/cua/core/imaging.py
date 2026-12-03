"""Screenshot scaling, multi-display composite, zoom crops and encoding."""

from __future__ import annotations

import io

from PIL import Image

from .geometry import Display, ImageSpace, fit_size


def downscale(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    img = img.convert("RGB")
    if img.size == size:
        return img
    return img.resize(size, Image.Resampling.LANCZOS)


def composite(shots: list[tuple[Display, Image.Image]], space: ImageSpace) -> Image.Image:
    """Lay every display's capture out where it sits in `space`; gaps stay black."""
    canvas = Image.new("RGB", (space.image_width, space.image_height), (0, 0, 0))
    for display, img in shots:
        b = display.bounds
        x0, y0 = space.from_global(b.x, b.y)
        x1, y1 = space.from_global(b.x + b.width, b.y + b.height)
        left, top = round(x0), round(y0)
        size = (max(1, round(x1) - left), max(1, round(y1) - top))
        canvas.paste(downscale(img, size), (left, top))
    return canvas


def crop_for_zoom(
    full: Image.Image, space: ImageSpace, x: int, y: int, width: int, height: int
) -> Image.Image:
    """Crop a screenshot-space rectangle from the full-resolution capture."""
    fx = full.width / space.image_width
    fy = full.height / space.image_height
    box = (
        max(0, round(x * fx)),
        max(0, round(y * fy)),
        min(full.width, round((x + width) * fx)),
        min(full.height, round((y + height) * fy)),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        raise ValueError("Zoom rectangle is empty or outside the screenshot.")
    region = full.crop(box)
    return downscale(region, fit_size(*region.size))


def encode_jpeg(img: Image.Image, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
