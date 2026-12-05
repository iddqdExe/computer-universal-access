"""Displays, screenshot image spaces and coordinate conversion.

Global coordinates are the OS's own logical desktop coordinates: points on macOS,
physical pixels of the virtual desktop on Windows. Every screenshot the agent sees
has an ImageSpace that maps its pixels to global coordinates.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, replace
from typing import Literal

MAX_LONG_SIDE = 1568
MAX_PIXELS = 1_150_000


class CoordinateError(ValueError):
    """A point the agent gave cannot be mapped to a place on a display."""


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height

    def intersection(self, other: Rect) -> Rect:
        """The overlap; zero width or height when the rects do not overlap."""
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.x + self.width, other.x + other.width)
        bottom = min(self.y + self.height, other.y + other.height)
        return Rect(left, top, max(0.0, right - left), max(0.0, bottom - top))

    def overlaps(self, other: Rect) -> bool:
        o = self.intersection(other)
        return o.width > 0 and o.height > 0

    def union(self, other: Rect) -> Rect:
        left = min(self.x, other.x)
        top = min(self.y, other.y)
        right = max(self.x + self.width, other.x + other.width)
        bottom = max(self.y + self.height, other.y + other.height)
        return Rect(left, top, right - left, bottom - top)


@dataclass(frozen=True)
class Display:
    index: int
    id: str
    name: str
    bounds: Rect
    scale: float
    is_primary: bool
    notch: Rect | None = None  # camera housing in the menu bar (global coordinates)

    @property
    def pixel_size(self) -> tuple[int, int]:
        return round(self.bounds.width * self.scale), round(self.bounds.height * self.scale)


def assign_indexes(displays: list[Display]) -> list[Display]:
    """Primary display is 1, the rest follow by their top-left corner (x, then y)."""
    primary = [d for d in displays if d.is_primary]
    others = sorted(
        (d for d in displays if not d.is_primary), key=lambda d: (d.bounds.x, d.bounds.y)
    )
    return [replace(d, index=i) for i, d in enumerate(primary + others, start=1)]


def fit_size(
    width: int, height: int, max_long: int = MAX_LONG_SIDE, max_pixels: int = MAX_PIXELS
) -> tuple[int, int]:
    """Largest size with the same aspect ratio that fits both limits; never upscales."""
    s = min(1.0, max_long / max(width, height), math.sqrt(max_pixels / (width * height)))
    return max(1, math.floor(width * s)), max(1, math.floor(height * s))


def layout_fingerprint(displays: list[Display]) -> str:
    parts = sorted(
        f"{d.id}:{d.bounds.x},{d.bounds.y},{d.bounds.width},{d.bounds.height}@{d.scale}"
        for d in displays
    )
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class ImageSpace:
    target: int | Literal["all", "frame"]  # "frame": a window or a region of the screens
    region: Rect
    image_width: int
    image_height: int
    fingerprint: str

    def to_global(self, x: float, y: float) -> tuple[float, float]:
        return (
            self.region.x + x * self.region.width / self.image_width,
            self.region.y + y * self.region.height / self.image_height,
        )

    def from_global(self, gx: float, gy: float) -> tuple[float, float]:
        return (
            (gx - self.region.x) * self.image_width / self.region.width,
            (gy - self.region.y) * self.image_height / self.region.height,
        )


def _scaled(size: tuple[int, int], scale: float) -> tuple[int, int]:
    return max(1, math.floor(size[0] * scale)), max(1, math.floor(size[1] * scale))


def space_for_display(d: Display, fingerprint: str, scale: float = 1.0) -> ImageSpace:
    """scale: a smaller overview image (0.25..1.0 of the usual size)."""
    w, h = _scaled(fit_size(*d.pixel_size), scale)
    return ImageSpace(d.index, d.bounds, w, h, fingerprint)


def space_for_all(displays: list[Display], fingerprint: str, scale: float = 1.0) -> ImageSpace:
    region = displays[0].bounds
    for d in displays[1:]:
        region = region.union(d.bounds)
    density = max(d.scale for d in displays)
    w, h = _scaled(fit_size(round(region.width * density), round(region.height * density)),
                   scale)
    return ImageSpace("all", region, w, h, fingerprint)


def _overlap_area(a: Rect, b: Rect) -> float:
    o = a.intersection(b)
    return o.width * o.height


def home_display(region: Rect, displays: list[Display]) -> Display:
    """The display under the region's centre, else the one it overlaps most."""
    cx, cy = region.x + region.width / 2, region.y + region.height / 2
    for d in displays:
        if d.bounds.contains(cx, cy):
            return d
    best = max(displays, key=lambda d: _overlap_area(region, d.bounds), default=None)
    if best is None or _overlap_area(region, best.bounds) <= 0:
        raise CoordinateError(
            f"The area ({region.x:g}, {region.y:g}, {region.width:g}, {region.height:g}) "
            "is not on any display."
        )
    return best


def space_for_frame(
    region: Rect, displays: list[Display], fingerprint: str, detail: Literal["normal", "high"],
    scale: float = 1.0,
) -> ImageSpace:
    """Image space of a window or region, clipped to the screens it overlaps.

    normal keeps the pixel density of its display's screenshot (cost grows with area);
    high uses native pixels. Both stay within fit_size's limits. scale shrinks normal.
    """
    if region.width <= 0 or region.height <= 0:
        raise CoordinateError("A window or region needs a positive width and height.")
    touched = [d for d in displays if region.overlaps(d.bounds)]
    if not touched:
        home_display(region, [])  # raises the "not on any display" error
    box = touched[0].bounds
    for d in touched[1:]:
        box = box.union(d.bounds)
    clipped = region.intersection(box)
    home = home_display(clipped, touched)
    if detail == "high":
        density = max(d.scale for d in touched)
    else:
        density = space_for_display(home, fingerprint).image_width / home.bounds.width * scale
    w, h = fit_size(max(1, round(clipped.width * density)),
                    max(1, round(clipped.height * density)))
    return ImageSpace("frame", clipped, w, h, fingerprint)


def resolve_point(
    space: ImageSpace, x: float, y: float, displays: list[Display]
) -> tuple[float, float]:
    """Map image pixels to global coordinates, refusing points off the image or off-screen."""
    if not (0 <= x < space.image_width and 0 <= y < space.image_height):
        raise CoordinateError(
            f"Point ({x}, {y}) is outside the image: x must be in 0..{space.image_width - 1}, "
            f"y in 0..{space.image_height - 1}."
        )
    gx, gy = space.to_global(x, y)
    if not any(d.bounds.contains(gx, gy) for d in displays):
        raise CoordinateError(
            f"Point ({x}, {y}) is not on any display (it falls in a gap between monitors)."
        )
    return gx, gy
