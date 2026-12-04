"""Command line: `cua-mcp` serves MCP over stdio; `cua-mcp hand-back` runs a Claude Code hook.

The hook runs on every turn of every session, so its path imports nothing heavy (no MCP SDK)
and builds a backend only for a session that has a hand-back marker.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, TextIO


def log(message: str) -> None:
    print(f"cua: {message}", file=sys.stderr, flush=True)


def make_backend() -> Any:
    if os.environ.get("CUA_BACKEND") == "fake":
        from .fake import FakeBackend

        return FakeBackend()
    if sys.platform == "darwin":
        try:
            from .macos import MacBackend
        except ImportError as exc:
            log(f"macOS backend is not available: {exc}")
            sys.exit(1)
        return MacBackend()
    if sys.platform == "win32":
        try:
            from .win import WinBackend
        except ImportError as exc:
            log(f"Windows backend is not available: {exc}")
            sys.exit(1)
        return WinBackend()
    log(f"platform {sys.platform} is not supported yet")
    sys.exit(1)


def hand_back_main(stdin: TextIO | None = None) -> None:
    """A Claude Code hook: never writes to stdout (it would be read as a decision), never fails."""
    from .core.handback import applies, default_dir, run_hook, turn_started

    try:
        event = json.loads((stdin or sys.stdin).read() or "null")
        directory = default_dir()
        if turn_started(event, directory):
            return
        if applies(event, directory):
            run_hook(event, make_backend(), directory)
    except BaseException as exc:  # SystemExit from make_backend included
        log(f"hand-back: {exc!r}")


def main() -> None:
    if sys.argv[1:2] == ["hand-back"]:
        hand_back_main()
        return
    from .main import main as serve

    serve()
