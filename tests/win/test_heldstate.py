"""cua.win.heldstate and Input's recording of what it holds (runs anywhere)."""

import json
import os

import pytest

from cua.win import heldstate
from cua.win.input import Input

from .test_input_math import desk  # noqa: F401  (a fixture)


def state(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_write_records_the_pid_and_removes_the_file_when_nothing_is_held(tmp_path):
    path = tmp_path / heldstate.STATE_NAME
    heldstate.write(path, 7, {"shift", "ctrl"}, {"left"})
    assert state(path) == {"pid": 7, "keys": ["ctrl", "shift"], "buttons": ["left"]}
    assert [p.name for p in tmp_path.iterdir()] == [heldstate.STATE_NAME]  # no temp file left
    heldstate.write(path, 7, set(), set())
    assert not path.exists()
    heldstate.write(path, 7, set(), set())  # nothing to remove: fine


def make_file(tmp_path, content):
    path = tmp_path / heldstate.STATE_NAME
    path.write_text(content, encoding="utf-8")
    return path


def run_recover(path, alive, down):
    released = []
    result = heldstate.recover(
        path, lambda pid: alive, lambda name: name in down,
        lambda k: released.append(("key", k)), lambda b: released.append(("button", b)))
    return result, released


def test_recover_releases_keys_of_dead_server_only_if_down(tmp_path):
    path = make_file(tmp_path, json.dumps(
        {"pid": 4242, "keys": ["shift", "ctrl"], "buttons": ["left"]}))
    result, released = run_recover(path, alive=False, down={"shift", "left"})
    assert released == [("key", "shift"), ("button", "left")]
    assert result == ["shift", "left"]
    assert not path.exists()


def test_recover_leaves_a_live_servers_file(tmp_path):
    path = make_file(tmp_path, json.dumps({"pid": 4242, "keys": ["shift"], "buttons": []}))
    result, released = run_recover(path, alive=True, down={"shift"})
    assert (result, released) == ([], [])
    assert path.exists()


@pytest.mark.parametrize("content", ["{not json", "[]", '{"keys": []}', '{"pid": "x"}', ""])
def test_recover_ignores_a_broken_file(tmp_path, content):
    path = make_file(tmp_path, content)
    result, released = run_recover(path, alive=False, down={"shift"})
    assert (result, released) == ([], [])
    assert not path.exists()


def test_recover_without_a_file_does_nothing(tmp_path):
    assert run_recover(tmp_path / heldstate.STATE_NAME, False, set()) == ([], [])


def test_input_writes_only_when_the_held_set_changes(desk, tmp_path, monkeypatch):  # noqa: F811
    writes = []
    real = heldstate.write
    monkeypatch.setattr(heldstate, "write", lambda *a: (writes.append(a[1:]), real(*a)))
    path = tmp_path / heldstate.STATE_NAME
    i = Input()
    i.key("a", True)
    i.key("a", False)
    assert writes == []  # not a modifier
    i.key("ctrl", True)
    i.key("ctrl", True)  # repeat: the set stays
    i.mouse_button("left", True, 0, 0)
    assert state(path) == {"pid": os.getpid(), "keys": ["ctrl"], "buttons": ["left"]}
    assert len(writes) == 2
    i.mouse_button("left", False, 0, 0)
    i.key("ctrl", False)
    assert not path.exists()
    assert len(writes) == 4


def test_an_unwritable_folder_does_not_break_input(desk, monkeypatch, tmp_path):  # noqa: F811
    def broken(*args):
        raise PermissionError("read-only")

    monkeypatch.setattr(heldstate, "write", broken)
    i = Input()
    i.key("shift", True)
    i.key("shift", False)
    assert i.held_modifiers() == set()
