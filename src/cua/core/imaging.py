"""Screenshot scaling, multi-display and frame composites, and encoding."""

from __future__ import annotations

import io

from PIL import Image, ImageChops

from .geometry import Display, ImageSpace

STILL_THUMB_WIDTH = 216  # compare ~16 px blocks of a Retina laptop screen
STILL_LEVEL = 8  # grey-level change that marks a block as changed
STILL_SHARE = 0.001  # this share of changed blocks still counts as still: a caret, a clock tick


def downscale(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    img = img.convert("RGB")
    if img.size == size:
        return img
    return img.resize(size, Image.Resampling.LANCZOS)


def screen_still(a: Image.Image, b: Image.Image) -> bool:
    """True if two captures of one display differ only by tiny changes."""
    if a.size != b.size:
        return False
    factor = max(1, a.width // STILL_THUMB_WIDTH)
    ta, tb = a.reduce(factor).convert("L"), b.reduce(factor).convert("L")
    changed = sum(ImageChops.difference(ta, tb).histogram()[STILL_LEVEL + 1:])
    return changed <= STILL_SHARE * ta.width * ta.height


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


def encode_jpeg(img: Image.Image, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
