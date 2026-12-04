"""The Windows key table (runs on the Mac and on Windows)."""

from cua.core.keys import KEY_NAMES, MODIFIERS
from cua.win.keymap import BY_VIRTUAL_KEY, KEYS, MODIFIER_NAMES


def test_keymap_covers_every_key_name():
    assert set(KEY_NAMES) - {"fn"} <= set(KEYS)
    assert set(MODIFIERS) - {"fn"} <= set(KEYS)
    assert set(MODIFIERS) - {"fn"} == MODIFIER_NAMES
    assert "fn" not in KEYS  # Windows never sees it: the keyboard handles it itself


def test_extended_keys():
    extended = "up down left right insert delete home end pageup pagedown".split()
    assert [k for k in extended if KEYS[k][2] is not True] == []
    assert [k for k in ("a", "enter", "numpad5") if KEYS[k][2] is not False] == []


def test_cmd_is_left_windows_key():
    assert KEYS["cmd"][0] == 0x5B


def test_every_key_has_its_own_scan_code():
    codes = [(scan, extended) for _, scan, extended in KEYS.values()]
    assert len(set(codes)) == len(codes)
    assert all(0 < scan < 0x80 for scan, _ in codes)


def test_numpad_digits_and_only_they_go_by_virtual_key():
    assert BY_VIRTUAL_KEY == {f"numpad{d}" for d in range(10)} and BY_VIRTUAL_KEY <= set(KEYS)
