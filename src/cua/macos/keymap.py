"""macOS virtual key codes (kVK_*, US ANSI positions) for canonical key names."""

from __future__ import annotations

import Quartz

KEYCODES: dict[str, int] = {
    "a": 0x00, "s": 0x01, "d": 0x02, "f": 0x03, "h": 0x04, "g": 0x05, "z": 0x06, "x": 0x07,
    "c": 0x08, "v": 0x09, "b": 0x0B, "q": 0x0C, "w": 0x0D, "e": 0x0E, "r": 0x0F, "y": 0x10,
    "t": 0x11, "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "6": 0x16, "5": 0x17, "equal": 0x18,
    "9": 0x19, "7": 0x1A, "minus": 0x1B, "8": 0x1C, "0": 0x1D, "rightbracket": 0x1E, "o": 0x1F,
    "u": 0x20, "leftbracket": 0x21, "i": 0x22, "p": 0x23, "enter": 0x24, "l": 0x25, "j": 0x26,
    "quote": 0x27, "k": 0x28, "semicolon": 0x29, "backslash": 0x2A, "comma": 0x2B,
    "slash": 0x2C, "n": 0x2D, "m": 0x2E, "period": 0x2F, "tab": 0x30, "space": 0x31,
    "grave": 0x32, "backspace": 0x33, "esc": 0x35, "cmd": 0x37, "shift": 0x38,
    "capslock": 0x39, "alt": 0x3A, "ctrl": 0x3B, "fn": 0x3F,
    "f1": 0x7A, "f2": 0x78, "f3": 0x63, "f4": 0x76, "f5": 0x60, "f6": 0x61, "f7": 0x62,
    "f8": 0x64, "f9": 0x65, "f10": 0x6D, "f11": 0x67, "f12": 0x6F, "f13": 0x69, "f14": 0x6B,
    "f15": 0x71, "f16": 0x6A, "f17": 0x40, "f18": 0x4F, "f19": 0x50, "f20": 0x5A,
    "insert": 0x72, "home": 0x73, "pageup": 0x74, "delete": 0x75, "end": 0x77,
    "pagedown": 0x79, "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E, "menu": 0x6E,
    "numpad0": 0x52, "numpad1": 0x53, "numpad2": 0x54, "numpad3": 0x55, "numpad4": 0x56,
    "numpad5": 0x57, "numpad6": 0x58, "numpad7": 0x59, "numpad8": 0x5B, "numpad9": 0x5C,
}  # fmt: skip

MODIFIER_FLAGS: dict[str, int] = {
    "cmd": Quartz.kCGEventFlagMaskCommand,
    "shift": Quartz.kCGEventFlagMaskShift,
    "alt": Quartz.kCGEventFlagMaskAlternate,
    "ctrl": Quartz.kCGEventFlagMaskControl,
    "fn": Quartz.kCGEventFlagMaskSecondaryFn,
}

_FN = Quartz.kCGEventFlagMaskSecondaryFn
_ARROW = _FN | Quartz.kCGEventFlagMaskNumericPad

# Real keyboards report these flags with the key; some apps and system shortcuts
# (Mission Control, Spaces) only react when they are present.
KEY_FLAGS: dict[str, int] = {
    **{k: _ARROW for k in ("left", "right", "up", "down")},
    **{f"f{i}": _FN for i in range(1, 21)},
    **{k: _FN for k in ("home", "end", "pageup", "pagedown", "delete", "insert")},
    **{f"numpad{i}": Quartz.kCGEventFlagMaskNumericPad for i in range(10)},
}
