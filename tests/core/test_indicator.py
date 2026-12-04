from cua.core.indicator import STATUS_TEXT, SYMBOLS, hotkey_label, overlay_label
from cua.core.keys import parse_combo


def test_hotkey_label_windows():
    assert hotkey_label(parse_combo("ctrl+alt+esc"), "win32") == "Ctrl+Alt+Esc"
    assert hotkey_label(parse_combo("cmd+shift+f12"), "win32") == "Shift+Win+F12"
    assert hotkey_label(parse_combo("ctrl+enter"), "win32") == "Ctrl+Enter"
    assert hotkey_label(parse_combo("ctrl+a"), "win32") == "Ctrl+A"


def test_hotkey_label_mac_unchanged():
    assert hotkey_label(parse_combo("ctrl+alt+esc"), "darwin") == "⌃⌥⎋"
    assert hotkey_label(parse_combo("cmd+shift+a"), "darwin") == "⇧⌘A"


def test_shared_strings():
    assert STATUS_TEXT["active"] == "Claude управляет"
    assert set(SYMBOLS) == set(STATUS_TEXT) == {"idle", "active", "stopped"}
    assert overlay_label("Ctrl+Alt+Esc") == "● Claude управляет · Ctrl+Alt+Esc — остановить"
