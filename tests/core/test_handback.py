import json
import os
import time

import pytest

from cua.core.backend import BackendError
from cua.core.handback import HandBack, applies, run_hook
from cua.fake import FakeBackend


@pytest.fixture
def fake():
    return FakeBackend()


def write(directory, session, host_pid, restore_pid=None):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{session}.json").write_text(
        json.dumps({"host_pid": host_pid, "restore_pid": restore_pid}))


def read(directory, session):
    return json.loads((directory / f"{session}.json").read_text())


def test_an_action_marks_the_session_with_its_host(fake, tmp_path):
    HandBack(fake, "s1", tmp_path).mark_acted()
    assert read(tmp_path, "s1") == {"host_pid": 1000, "restore_pid": None}


def test_no_host_app_means_no_mark(fake, tmp_path):
    fake.host = None
    HandBack(fake, "s1", tmp_path).mark_acted()
    assert not (tmp_path / "s1.json").exists()


def test_marking_again_keeps_what_a_prompt_remembered(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000, restore_pid=77)
    HandBack(fake, "s1", tmp_path).mark_acted()
    assert read(tmp_path, "s1")["restore_pid"] == 77


def test_stop_brings_the_host_forward_and_ends_the_mark(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000)
    fake.front = 77
    run_hook({"session_id": "s1", "hook_event_name": "Stop"}, fake, tmp_path)
    assert fake.front == 1000 and not (tmp_path / "s1.json").exists()


@pytest.mark.parametrize("event", ["PermissionRequest", "PreToolUse"])
def test_a_prompt_remembers_the_app_in_front_and_brings_the_host_forward(fake, tmp_path, event):
    write(tmp_path, "s1", host_pid=1000)
    fake.front = 77
    run_hook({"session_id": "s1", "hook_event_name": event}, fake, tmp_path)
    assert fake.front == 1000 and read(tmp_path, "s1")["restore_pid"] == 77


def test_a_prompt_while_the_host_is_already_in_front_keeps_what_was_remembered(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000, restore_pid=77)
    fake.front = 1000
    run_hook({"session_id": "s1", "hook_event_name": "PreToolUse"}, fake, tmp_path)
    assert read(tmp_path, "s1")["restore_pid"] == 77


@pytest.mark.parametrize("event", [
    {"session_id": "other", "hook_event_name": "Stop"},  # no marker for it
    {"session_id": "../s1", "hook_event_name": "Stop"},  # not a session id
    {"hook_event_name": "Stop"},
    {"session_id": "s1", "hook_event_name": "SessionStart"},
    {"session_id": 5, "hook_event_name": "Stop"},
])
def test_hooks_that_do_not_apply_do_nothing(fake, tmp_path, event):
    write(tmp_path, "s1", host_pid=1000)
    fake.front = 77
    run_hook(event, fake, tmp_path)
    assert fake.front == 77 and (tmp_path / "s1.json").exists()


def test_a_marker_older_than_a_day_is_ignored_and_removed(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000)
    fake.front = 77
    old = time.time() - 25 * 3600
    os.utime(tmp_path / "s1.json", (old, old))
    run_hook({"session_id": "s1", "hook_event_name": "Stop"}, fake, tmp_path)
    assert fake.front == 77 and not (tmp_path / "s1.json").exists()


def test_a_broken_marker_does_nothing(fake, tmp_path):
    tmp_path.joinpath("s1.json").write_text("{not json")
    fake.front = 77
    run_hook({"session_id": "s1", "hook_event_name": "Stop"}, fake, tmp_path)
    HandBack(fake, "s1", tmp_path).restore()
    assert fake.front == 77


def test_restore_brings_the_remembered_app_back_once(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000, restore_pid=77)
    fake.front = 1000
    hb = HandBack(fake, "s1", tmp_path)
    hb.restore()
    hb.restore()
    assert [c for c in fake.calls if c[0] == "activate_app"] == [("activate_app", 77)]
    assert read(tmp_path, "s1")["restore_pid"] is None


def test_restore_leaves_the_front_alone_when_the_user_switched_elsewhere(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000, restore_pid=77)
    fake.front = 55
    HandBack(fake, "s1", tmp_path).restore()
    assert fake.front == 55 and read(tmp_path, "s1")["restore_pid"] is None


def test_restore_survives_an_app_that_has_quit(fake, tmp_path, monkeypatch):
    write(tmp_path, "s1", host_pid=1000, restore_pid=77)
    fake.front = 1000

    def gone(pid):
        raise BackendError("No running app with pid 77.")

    monkeypatch.setattr(fake, "activate_app", gone)
    HandBack(fake, "s1", tmp_path).restore()  # no exception
    assert read(tmp_path, "s1")["restore_pid"] is None


def test_restore_without_a_marker_does_nothing(fake, tmp_path):
    fake.front = 1000
    HandBack(fake, "s1", tmp_path).restore()
    assert not [c for c in fake.calls if c[0] == "activate_app"]


def test_a_hook_applies_only_to_a_session_with_a_marker(tmp_path):
    write(tmp_path, "s1", host_pid=1000)
    assert applies({"session_id": "s1", "hook_event_name": "Stop"}, tmp_path)
    for event in ({"session_id": "s2"}, {"session_id": "../s1"}, {}, [1], None):
        assert not applies(event, tmp_path)
