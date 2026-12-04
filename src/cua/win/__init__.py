"""Windows backend assembled from the per-area modules."""

from __future__ import annotations

from . import dpi


class WinBackend:
    platform = "win32"
    click_activates = True

    def __init__(self) -> None:
        dpi.enable()  # before any other call, so that every coordinate is a physical pixel
