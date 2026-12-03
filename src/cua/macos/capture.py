"""Screen capture through ScreenCaptureKit; this process's own windows are excluded."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Any

import Quartz
import ScreenCaptureKit as SCK
from PIL import Image

from ..core.backend import BackendError
from ..core.geometry import Display

TIMEOUT_MESSAGE = "Screen capture timed out; check Screen Recording permission (run check_setup)."


def _request_shareable_content(handler: Callable[..., None]) -> None:
    SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(  # noqa: E501
        False, True, handler
    )


def _request_image(flt: Any, cfg: Any, handler: Callable[..., None]) -> None:
    SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        flt, cfg, handler
    )


def _wait(start: Callable[[Callable[..., None]], None], timeout_s: float) -> tuple:
    done = threading.Event()
    box: dict[str, tuple] = {}

    def handler(*args: Any) -> None:
        box["args"] = args
        done.set()

    start(handler)
    if not done.wait(timeout_s):
        raise BackendError(TIMEOUT_MESSAGE)
    return box["args"]


def _to_pil(cg_image: Any) -> Image.Image:
    width = Quartz.CGImageGetWidth(cg_image)
    height = Quartz.CGImageGetHeight(cg_image)
    stride = Quartz.CGImageGetBytesPerRow(cg_image)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg_image))
    img = Image.frombuffer("RGBA", (width, height), bytes(data), "raw", "BGRA", stride, 1)
    return img.convert("RGB")


def capture(display: Display, timeout_s: float = 5.0) -> Image.Image:
    content, error = _wait(_request_shareable_content, timeout_s)
    if error is not None or content is None:
        raise BackendError(
            f"Screen capture is not allowed ({error}); grant Screen Recording (run check_setup)."
        )
    target = next((d for d in content.displays() if str(d.displayID()) == display.id), None)
    if target is None:
        raise BackendError(
            f"Display {display.index} is no longer connected; take a new screenshot."
        )
    own_pid = os.getpid()
    own_windows = [
        w for w in content.windows()
        if w.owningApplication() is not None and w.owningApplication().processID() == own_pid
    ]
    flt = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(target, own_windows)
    cfg = SCK.SCStreamConfiguration.alloc().init()
    width, height = display.pixel_size
    cfg.setWidth_(width)
    cfg.setHeight_(height)
    cfg.setShowsCursor_(True)
    image, error = _wait(lambda h: _request_image(flt, cfg, h), timeout_s)
    if error is not None or image is None:
        raise BackendError(f"Screen capture failed ({error}); run check_setup.")
    return _to_pil(image)
