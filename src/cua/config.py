"""Settings from environment variables."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    hotkey: str
    idle_release_s: float
    settle_ms: int
    log_dir: Path
    awake_min: float = 10.0  # keep awake this long after a call; 0: off
    session_id: str | None = None  # the agent session that started this server
    handback_dir: Path | None = None  # hand-back markers; None: the default temp folder


def _default_log_dir(env: Mapping[str, str]) -> Path:
    if sys.platform == "win32":
        base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "computer-universal-access" / "logs"
    home = env.get("HOME") or str(Path.home())
    return Path(home) / "Library" / "Logs" / "computer-universal-access"


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    log_dir = env.get("CUA_LOG_DIR")
    return Settings(
        hotkey=env.get("CUA_HOTKEY", "ctrl+alt+esc"),
        idle_release_s=float(env.get("CUA_IDLE_RELEASE_S", "30")),
        settle_ms=int(env.get("CUA_SETTLE_MS", "250")),
        log_dir=Path(log_dir) if log_dir else _default_log_dir(env),
        awake_min=float(env.get("CUA_AWAKE_MIN", "10")),
        # Claude Code's own first: what another agent opened inherits CUA_SESSION_ID
        session_id=env.get("CLAUDE_CODE_SESSION_ID") or env.get("CUA_SESSION_ID") or None,
    )
