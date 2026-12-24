"""Local action log. Typed text, clipboard contents and what ui_tree and list_windows read
off the screen are never written, only their size."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

SCREEN_READERS = frozenset({"ui_tree", "list_windows"})
_IMAGE_SIZE = re.compile(r"image \d+x\d+")


def _mask(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: f"<text: {len(v)} chars>" if k == "text" and isinstance(v, str) else _mask(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_mask(v) for v in value]
    return value


class ActionLog:
    def __init__(self, log_dir: Path) -> None:
        log_dir.mkdir(parents=True, exist_ok=True)
        self._logger = logging.getLogger(f"cua.actions.{log_dir}")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        if not self._logger.handlers:
            handler = RotatingFileHandler(
                log_dir / "actions.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
            )
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            self._logger.addHandler(handler)

    def record(self, tool: str, params: dict, result: str) -> None:
        if tool == "clipboard_get":
            result = f"<clipboard: {len(result)} chars>"
        elif tool in SCREEN_READERS:  # names, titles and field values of other apps
            result = f"<{tool}: {len(result.splitlines())} lines>"
        elif tool == "screenshot" and params.get("window") is not None:
            size = _IMAGE_SIZE.search(result)  # the caption quotes window titles
            result = f"<window screenshot: {size.group(0)}>" if size else "<window screenshot>"
        elif tool == "record_audio" and not result.startswith("ERROR"):
            result = f"<audio: {params.get('duration_s', 5.0)}s {params.get('source', 'system')}>"
        self._logger.info("%s %s -> %s", tool, _mask(params), result[:200])
        for h in self._logger.handlers:
            h.flush()
