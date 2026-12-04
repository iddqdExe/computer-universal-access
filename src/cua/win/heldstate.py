"""The keys and buttons this server holds, kept in a file so that the next one can let go of
them if this one dies holding them (a killed process cannot release anything)."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

STATE_NAME = "cua-held.json"


def default_path() -> Path:
    return Path(tempfile.gettempdir()) / STATE_NAME


def write(path: Path, pid: int, keys: set[str], buttons: set[str]) -> None:
    """Record what pid holds, atomically; nothing held removes the file."""
    if not keys and not buttons:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        return
    data = {"pid": pid, "keys": sorted(keys), "buttons": sorted(buttons)}
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


def recover(
    path: Path,
    alive: Callable[[int], bool],
    is_down: Callable[[str], bool],
    release_key: Callable[[str], None],
    release_button: Callable[[str], None],
) -> list[str]:
    """Release what a dead server left held and that is still down; returns what it released.

    The file of a server that still runs is left alone; a file that cannot be read is
    removed, and the file goes once its keys and buttons are released. Key names (modifiers)
    and button names (left, right, middle) never coincide, so is_down takes either."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pid = int(data["pid"])
        keys = [str(k) for k in data.get("keys", [])]
        buttons = [str(b) for b in data.get("buttons", [])]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        with contextlib.suppress(OSError):
            path.unlink()
        return []
    if alive(pid):
        return []
    released: list[str] = []
    for names, release in ((keys, release_key), (buttons, release_button)):
        for name in names:
            if is_down(name):
                release(name)
                released.append(name)
    with contextlib.suppress(OSError):
        path.unlink()
    return released
