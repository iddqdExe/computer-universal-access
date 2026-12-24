"""Command line: `cua-mcp` serves MCP over stdio; `cua-mcp hand-back` runs a Claude Code hook;
`cua-mcp selftest` checks the Windows backend end to end and writes a report folder.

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


def hand_back_main(stdin: TextIO | None = None, *, antigravity: bool = False) -> None:
    """Runs a Claude Code or Antigravity lifecycle hook; never fails."""
    from .core.handback import (
        antigravity_response,
        antigravity_session,
        applies,
        default_dir,
        is_antigravity_event,
        note_waiting,
        run_hook,
        turn_started,
    )

    event: Any = None
    is_agy = antigravity
    try:
        stream = stdin or sys.stdin
        # The bytes: hooks send UTF-8, but Windows opens stdin in the system's code page.
        event = json.loads(getattr(stream, "buffer", stream).read() or "null")
        if is_antigravity_event(event):
            is_agy = True
        sid = antigravity_session() if is_agy else None
        directory = default_dir()
        note_waiting(event, directory)
        if not turn_started(event, directory, session_id=sid) and applies(
            event, directory, session_id=sid
        ):
            run_hook(event, make_backend(), directory, session_id=sid)
    except BaseException as exc:  # SystemExit from make_backend included
        log(f"hand-back: {exc!r}")
    finally:
        if is_agy:
            print(json.dumps(antigravity_response(event)), flush=True)


def selftest_main(argv: list[str]) -> int:
    import argparse
    from datetime import datetime
    from pathlib import Path

    parser = argparse.ArgumentParser(
        prog="cua-mcp selftest",
        description="Check the Windows backend end to end and write a report folder to send "
                    "back. It moves the mouse and types into a test window of its own.")
    parser.add_argument("--yes", action="store_true",
                        help="start without asking; skip the check that needs a person (CI)")
    parser.add_argument("--out", type=Path,
                        help="the report folder (default: cua-selftest-<date>-<time> here)")
    parser.add_argument("--full-screens", action="store_true",
                        help="also save a screenshot of every monitor (they show everything "
                             "on screen)")
    args = parser.parse_args(argv)
    out = args.out or Path(f"cua-selftest-{datetime.now():%Y%m%d-%H%M%S}")
    from .win import selftest

    return selftest.run(out, args.yes, args.full_screens)


def main() -> None:
    if sys.argv[1:2] == ["hand-back"]:
        hand_back_main(antigravity="--antigravity" in sys.argv[2:])
        return
    if sys.argv[1:2] == ["selftest"]:
        sys.exit(selftest_main(sys.argv[2:]))
    from .main import main as serve

    serve()
