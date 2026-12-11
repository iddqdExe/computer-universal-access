"""Brings the host IDE / terminal app to the front when the agent needs the user.

Claude Code and Antigravity lifecycle hooks run `cua-mcp hand-back`. It acts only for a session
whose controlling server has acted on this computer since the user's last prompt: that server
leaves a marker file named after the session, and the user's next prompt removes it. After the
host came forward, the server's next tool call (an agent still at work) brings back the app that
was in front before.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .backend import Backend

MAX_AGE_S = 24 * 3600  # a marker left by a session that died is ignored after this
RESTORE_WAIT_S = 1.0
_POLL_S = 0.05
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,128}")
# The turn ended or the user is about to be asked: the host comes forward.
HAND_BACK = frozenset({"Stop", "PermissionRequest", "PreToolUse"})
NEW_PROMPT = "UserPromptSubmit"  # a new turn: what the last one did no longer counts
DEFAULT_ANTIGRAVITY_SESSION = "antigravity"


def is_antigravity_event(event: Any) -> bool:
    return isinstance(event, dict) and isinstance(event.get("hookEventName"), str)


def antigravity_response(event: Any) -> dict[str, str]:
    name = event.get("hookEventName") if isinstance(event, dict) else None
    if name == "PreToolUse":
        return {"decision": "allow"}
    if name == "Stop":
        return {"decision": "stop"}
    return {}


def antigravity_session(env: Mapping[str, str] = os.environ) -> str | None:
    sid = env.get("CUA_SESSION_ID") or DEFAULT_ANTIGRAVITY_SESSION
    return sid if valid_session(sid) else None


def default_dir() -> Path:
    return Path(tempfile.gettempdir()) / "cua-handback"


def valid_session(session_id: object) -> bool:
    return isinstance(session_id, str) and _SESSION.fullmatch(session_id) is not None


@dataclass
class Marker:
    host_pid: int  # the app Claude Code runs in
    restore_pid: int | None = None  # the app to bring back after a prompt


def _read(path: Path) -> Marker | None:
    try:
        if time.time() - path.stat().st_mtime > MAX_AGE_S:
            path.unlink(missing_ok=True)
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        host, restore = data["host_pid"], data.get("restore_pid")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(host, int) or not (restore is None or isinstance(restore, int)):
        return None
    return Marker(host, restore)


def _write(path: Path, marker: Marker) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(asdict(marker)), encoding="utf-8")
    os.replace(tmp, path)  # a hook never reads half a file


class HandBack:
    """The server's side: marks the session when it acts, brings the app back after a prompt."""

    def __init__(self, backend: Backend, session_id: str, directory: Path) -> None:
        self._backend = backend
        self._path = directory / f"{session_id}.json"
        self._host: int | None = None
        self._host_known = False

    def _host_pid(self) -> int | None:
        if not self._host_known:
            try:
                self._host = self._backend.host_app_pid()
            except Exception as exc:
                print(f"cua: could not find the host app window: {exc!r}",
                      file=sys.stderr)
            self._host_known = True
        return self._host

    def mark_acted(self) -> None:
        try:
            if self._path.exists():
                os.utime(self._path)  # still this turn's marker: keep it fresh
                return
            host = self._host_pid()
            if host is not None:
                _write(self._path, Marker(host))
        except OSError as exc:
            print(f"cua: could not mark the session: {exc!r}", file=sys.stderr)

    def restore(self) -> None:
        marker = _read(self._path)
        if marker is None or marker.restore_pid is None:
            return
        try:
            if self._backend.front_app_pid() == marker.host_pid:  # else the user moved on
                self._backend.activate_app(marker.restore_pid)
                deadline = time.monotonic() + RESTORE_WAIT_S
                while (self._backend.front_app_pid() != marker.restore_pid
                       and time.monotonic() < deadline):
                    time.sleep(_POLL_S)
        except Exception as exc:  # bringing the app back is a courtesy: never fail the tool
            print(f"cua: could not bring the app back: {exc!r}", file=sys.stderr)
        finally:
            marker.restore_pid = None
            try:
                _write(self._path, marker)
            except OSError as exc:
                print(f"cua: could not update the session marker: {exc!r}", file=sys.stderr)


def _event_target(event: Any, session_id: str | None) -> tuple[str | None, str | None, bool]:
    """(session_id, event_name, is_antigravity) for a hook payload."""
    if not isinstance(event, dict):
        return None, None, False
    if is_antigravity_event(event):
        sid = session_id if valid_session(session_id) else None
        return sid, event.get("hookEventName"), True
    sid = event.get("session_id")
    return (sid if valid_session(sid) else None), event.get("hook_event_name"), False


def _should_hand_back(event: dict[str, Any], event_name: str | None, is_agy: bool) -> bool:
    if event_name not in HAND_BACK:
        return False
    if is_agy and event_name == "Stop" and bool(event.get("continuationActive")):
        return False
    return True


def applies(event: Any, directory: Path, *, session_id: str | None = None) -> bool:
    """Whether a hook event concerns a session with a marker (cheap: no backend needed)."""
    sid, name, is_agy = _event_target(event, session_id)
    if sid is None:
        return False
    if is_agy and not _should_hand_back(event, name, True):
        return False
    return (directory / f"{sid}.json").exists()


def turn_started(event: Any, directory: Path, *, session_id: str | None = None) -> bool:
    """For the user's new prompt: remove the session's marker (no backend needed)."""
    sid, name, is_agy = _event_target(event, session_id)
    if sid is None:
        return False
    if is_agy:
        inv = event.get("invocationNum")
        if name != "PreInvocation" or isinstance(inv, bool) or inv not in (0, None):
            return False
    elif name != NEW_PROMPT:
        return False
    (directory / f"{sid}.json").unlink(missing_ok=True)
    return True


def run_hook(
    event: Any, backend: Backend, directory: Path, *, session_id: str | None = None
) -> None:
    """The hook's side: one Claude Code or Antigravity hook event for the session."""
    sid, name, is_agy = _event_target(event, session_id)
    if sid is None or not _should_hand_back(event, name, is_agy):
        return
    path = directory / f"{sid}.json"
    marker = _read(path)
    if marker is None:
        return
    front = backend.front_app_pid()
    if front is not None and front != marker.host_pid:
        marker.restore_pid = front  # kept until the user's next prompt removes the marker
        _write(path, marker)
    backend.activate_app(marker.host_pid)
