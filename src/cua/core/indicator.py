"""Strings the "Claude is in control" indicators share; no OS imports, so any OS can use them."""

from __future__ import annotations

from .keys import Combo

SYMBOLS: dict[str, str] = {"idle": "◌", "active": "●", "stopped": "■"}
STATUS_TEXT: dict[str, str] = {
    "idle": "Ожидание", "active": "Claude управляет", "stopped": "Остановлено",
}
MENU_STOP = "Остановить"
MENU_RESUME = "Продолжить"
MENU_CHECK = "Проверить права…"

_MODIFIER_SYMBOLS = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘", "fn": "fn "}
_KEY_SYMBOLS = {"esc": "⎋", "enter": "↩", "tab": "⇥", "space": "␣", "backspace": "⌫"}
_WIN_MODIFIERS = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win"}


def hotkey_label(combo: Combo, platform: str) -> str:
    """ctrl+alt+esc -> ⌃⌥⎋ on macOS (menu order), Ctrl+Alt+Esc on Windows."""
    key = combo.key or ""
    if platform == "win32":
        mods = [_WIN_MODIFIERS[m] for m in ("ctrl", "alt", "shift", "cmd") if m in combo.modifiers]
        name = key.upper() if len(key) == 1 else key.capitalize() if key else ""
        if len(key) > 1 and key[0] == "f" and key[1:].isdigit():
            name = key.upper()
        return "+".join([*mods, name] if name else mods)
    mods_s = "".join(_MODIFIER_SYMBOLS[m] for m in ("fn", "ctrl", "alt", "shift", "cmd")
                     if m in combo.modifiers)
    return mods_s + _KEY_SYMBOLS.get(key, key.upper())


def overlay_label(hotkey: str) -> str:
    return f"● Claude управляет · {hotkey} — остановить"
