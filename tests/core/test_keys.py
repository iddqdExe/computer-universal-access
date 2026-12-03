import pytest

from cua.core.keys import KEY_NAMES, Combo, KeyNameError, char_to_key, parse_combo


def test_parse_combo():
    assert parse_combo("Cmd+Shift+4") == Combo(("cmd", "shift"), "4")
    assert parse_combo("shift+ctrl+alt+esc") == Combo(("ctrl", "alt", "shift"), "esc")
    assert parse_combo("option+left") == Combo(("alt",), "left")
    assert parse_combo("win+d") == Combo(("cmd",), "d")
    assert parse_combo("shift") == Combo(("shift",), None)
    assert parse_combo("F5") == Combo((), "f5")
    assert parse_combo("ctrl+-") == Combo(("ctrl",), "minus")


def test_parse_combo_errors():
    with pytest.raises(KeyNameError, match="enter"):
        parse_combo("ctrl+entr")
    with pytest.raises(KeyNameError):
        parse_combo("a+b")
    with pytest.raises(KeyNameError):
        parse_combo("")


def test_char_to_key():
    assert char_to_key("A") == ("a", True)
    assert char_to_key("!") == ("1", True)
    assert char_to_key("/") == ("slash", False)
    assert char_to_key(" ") == ("space", False)
    assert char_to_key("\n") == ("enter", False)
    with pytest.raises(KeyNameError):
        char_to_key("ж")


def test_key_names_cover_function_and_numpad():
    assert {"f1", "f24", "numpad0", "numpad9", "pagedown", "grave"} <= KEY_NAMES
