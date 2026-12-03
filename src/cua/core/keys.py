"""Canonical key names shared by all platforms, and combo parsing."""

from __future__ import annotations

import difflib
import string
from dataclasses import dataclass

MODIFIERS: tuple[str, ...] = ("cmd", "ctrl", "alt", "shift", "fn")

KEY_NAMES: frozenset[str] = frozenset(
    list(string.ascii_lowercase)
    + list(string.digits)
    + [f"f{i}" for i in range(1, 25)]
    + [f"numpad{i}" for i in range(10)]
    + """enter esc tab space backspace delete insert home end pageup pagedown up down left
    right capslock minus equal leftbracket rightbracket backslash semicolon quote comma
    period slash grave printscreen menu""".split()
)

ALIASES: dict[str, str] = {
    "command": "cmd", "win": "cmd", "super": "cmd", "meta": "cmd", "windows": "cmd",
    "control": "ctrl", "option": "alt", "opt": "alt",
    "return": "enter", "escape": "esc", "del": "delete", "pgup": "pageup", "pgdn": "pagedown",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "-": "minus", "=": "equal", "[": "leftbracket", "]": "rightbracket", "\\": "backslash",
    ";": "semicolon", "'": "quote", ",": "comma", ".": "period", "/": "slash", "`": "grave",
}  # fmt: skip

_UNSHIFTED = {
    " ": "space", "\n": "enter", "\t": "tab", "-": "minus", "=": "equal", "[": "leftbracket",
    "]": "rightbracket", "\\": "backslash", ";": "semicolon", "'": "quote", ",": "comma",
    ".": "period", "/": "slash", "`": "grave",
}  # fmt: skip
_SHIFTED = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9",
    ")": "0", "_": "minus", "+": "equal", "{": "leftbracket", "}": "rightbracket",
    "|": "backslash", ":": "semicolon", '"': "quote", "<": "comma", ">": "period",
    "?": "slash", "~": "grave",
}  # fmt: skip


class KeyNameError(ValueError):
    """Unknown key name or malformed combo."""


@dataclass(frozen=True)
class Combo:
    modifiers: tuple[str, ...]
    key: str | None


def _canonical(token: str) -> str:
    name = ALIASES.get(token, token)
    if name in MODIFIERS or name in KEY_NAMES:
        return name
    choices = sorted(KEY_NAMES | set(MODIFIERS) | set(ALIASES))
    close = difflib.get_close_matches(token, choices, n=3)
    hint = f" Did you mean: {', '.join(close)}?" if close else ""
    raise KeyNameError(f"Unknown key '{token}'.{hint}")


def parse_combo(text: str) -> Combo:
    """Parse 'cmd+shift+4' style combos; at most one non-modifier key."""
    raw = text.strip().lower()
    if not raw:
        raise KeyNameError("Empty key combo.")
    tokens = [t.strip() for t in raw.split("+")]
    if raw.endswith("++"):  # 'ctrl++' means ctrl and the '+'/'=' key
        tokens = tokens[:-2] + ["="]
    mods: set[str] = set()
    key: str | None = None
    for token in tokens:
        if not token:
            raise KeyNameError(f"Malformed combo '{text}'.")
        name = _canonical(token)
        if name in MODIFIERS:
            mods.add(name)
        elif key is None:
            key = name
        else:
            raise KeyNameError(f"Combo '{text}' has more than one non-modifier key.")
    return Combo(tuple(m for m in MODIFIERS if m in mods), key)


def char_to_key(ch: str) -> tuple[str, bool]:
    """Key name and whether shift is needed to type `ch` on a US layout."""
    if ch in string.ascii_lowercase or ch in string.digits:
        return ch, False
    if ch in string.ascii_uppercase:
        return ch.lower(), True
    if ch in _UNSHIFTED:
        return _UNSHIFTED[ch], False
    if ch in _SHIFTED:
        return _SHIFTED[ch], True
    raise KeyNameError(
        f"Character {ch!r} has no key on the US layout; use mode='unicode' to type it."
    )
