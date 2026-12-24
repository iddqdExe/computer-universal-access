import json
import os
import time

import pytest

from cua.core.backend import BackendError
from cua.core.handback import (
    HandBack,
    antigravity_response,
    antigravity_session,
    applies,
    is_antigravity_event,
    note_waiting,
    run_hook,
    turn_started,
)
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


@pytest.mark.parametrize("before", [1000, None])  # None: the app had no window yet
def test_each_new_mark_looks_for_the_host_again(fake, tmp_path, before):
    fake.host = before
    server = HandBack(fake, "s1", tmp_path)
    server.mark_acted()
    (tmp_path / "s1.json").unlink(missing_ok=True)  # the user's next prompt
    fake.host = 2000  # the app was restarted, and the server outlived its window
    server.mark_acted()
    assert read(tmp_path, "s1")["host_pid"] == 2000


def test_marking_again_keeps_what_a_prompt_remembered(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000, restore_pid=77)
    HandBack(fake, "s1", tmp_path).mark_acted()
    assert read(tmp_path, "s1")["restore_pid"] == 77


@pytest.mark.parametrize("event", ["Stop", "PermissionRequest", "PreToolUse"])
def test_stop_and_prompts_remember_the_app_in_front_and_bring_the_host_forward(
        fake, tmp_path, event):
    write(tmp_path, "s1", host_pid=1000)
    fake.front = 77
    run_hook({"session_id": "s1", "hook_event_name": event}, fake, tmp_path)
    assert fake.front == 1000 and read(tmp_path, "s1")["restore_pid"] == 77


def test_an_agent_still_at_work_after_stop_gets_its_app_back(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000)
    fake.front = 77
    run_hook({"session_id": "s1", "hook_event_name": "Stop"}, fake, tmp_path)
    HandBack(fake, "s1", tmp_path).restore()  # a background agent's next computer call
    assert fake.front == 77


def test_a_new_prompt_from_the_user_ends_the_mark(fake, tmp_path):
    write(tmp_path, "s1", host_pid=1000, restore_pid=77)
    assert turn_started({"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, tmp_path)
    fake.front = 1000
    HandBack(fake, "s1", tmp_path).restore()
    assert not (tmp_path / "s1.json").exists()
    assert not [c for c in fake.calls if c[0] == "activate_app"]


@pytest.mark.parametrize("event", [
    {"session_id": "s1", "hook_event_name": "Stop"},
    {"session_id": "../s1", "hook_event_name": "UserPromptSubmit"},
    {"hook_event_name": "UserPromptSubmit"},
    [1],
    None,
])
def test_other_events_do_not_end_the_mark(tmp_path, event):
    write(tmp_path, "s1", host_pid=1000)
    assert not turn_started(event, tmp_path)
    assert (tmp_path / "s1.json").exists()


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


def test_antigravity_detection_and_response_shapes():
    assert is_antigravity_event({"hookEventName": "PreInvocation", "invocationNum": 0})
    assert not is_antigravity_event({"hook_event_name": "Stop", "session_id": "s1"})
    assert not is_antigravity_event("bad")
    assert antigravity_response({"hookEventName": "PreInvocation"}) == {}
    assert antigravity_response({"hookEventName": "PreToolUse"}) == {"decision": "allow"}
    assert antigravity_response({"hookEventName": "Stop"}) == {"decision": "stop"}
    assert antigravity_response(None) == {}


def test_antigravity_session_validates_env():
    assert antigravity_session({}) == "antigravity"
    assert antigravity_session({"CUA_SESSION_ID": "custom_1"}) == "custom_1"
    assert antigravity_session({"CUA_SESSION_ID": "../escape"}) is None


def test_antigravity_pre_invocation_zero_clears_marker_but_followups_keep_it(tmp_path):
    write(tmp_path, "antigravity", host_pid=1000, restore_pid=77)
    followup = {"hookEventName": "PreInvocation", "invocationNum": 1}
    assert not turn_started(followup, tmp_path, session_id="antigravity")
    assert read(tmp_path, "antigravity")["restore_pid"] == 77

    first = {"hookEventName": "PreInvocation", "invocationNum": 0}
    assert turn_started(first, tmp_path, session_id="antigravity")
    assert not (tmp_path / "antigravity.json").exists()


def test_antigravity_pre_invocation_omitted_zero_clears_marker_and_bool_false_is_ignored(tmp_path):
    write(tmp_path, "antigravity", host_pid=1000, restore_pid=77)
    bad_bool = {"hookEventName": "PreInvocation", "invocationNum": False}
    assert not turn_started(bad_bool, tmp_path, session_id="antigravity")
    assert (tmp_path / "antigravity.json").exists()

    proto3_omitted = {"hookEventName": "PreInvocation"}
    assert turn_started(proto3_omitted, tmp_path, session_id="antigravity")
    assert not (tmp_path / "antigravity.json").exists()


def agy(name, **fields):
    return {"hookEventName": name, "conversationId": "chat", "rootConversationId": "chat",
            "lastUserInput": "check the window", **fields}


def test_work_left_in_the_background_wakes_a_chat_within_the_same_turn(tmp_path):
    write(tmp_path, "antigravity", host_pid=1000, restore_pid=77)
    note_waiting(agy("Stop", fullyIdle=False), tmp_path)
    assert not any(b"check" in p.read_bytes() for p in tmp_path.iterdir())  # no prompt on disk
    woken = agy("PreInvocation", invocationNum=0)
    assert not turn_started(woken, tmp_path, session_id="antigravity")
    assert read(tmp_path, "antigravity")["restore_pid"] == 77
    # the work ended: the same words again are the user's
    assert turn_started(woken, tmp_path, session_id="antigravity")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("stop", "prompt"), [
    ({"fullyIdle": True}, {}),
    ({}, {}),  # an older version does not say
    ({"fullyIdle": False}, {"lastUserInput": "now the other one"}),  # typed while it goes on
    ({"fullyIdle": False, "lastUserInput": None}, {"lastUserInput": None}),
])
def test_a_new_prompt_ends_the_mark_whatever_the_last_turn_left(tmp_path, stop, prompt):
    write(tmp_path, "antigravity", host_pid=1000)
    note_waiting(agy("Stop", **stop), tmp_path)
    assert turn_started(agy("PreInvocation", **prompt), tmp_path, session_id="antigravity")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("event", [
    {"hookEventName": "PreToolUse", "toolCall": {"name": "ask_question"}},
    {"hookEventName": "Stop", "terminationReason": "NO_TOOL_CALL", "continuationActive": False},
    # an earlier Stop hook made the agent go on: this is the end of what it went on with
    {"hookEventName": "Stop", "executionNum": 1, "continuationActive": True},
    {"hookEventName": "Stop", "conversationId": "chat", "rootConversationId": "chat"},
    # a subagent's question is for the user all the same
    {"hookEventName": "PreToolUse", "conversationId": "sub", "rootConversationId": "chat"},
])
def test_antigravity_pre_tool_use_and_stop_bring_host_forward(fake, tmp_path, event):
    write(tmp_path, "antigravity", host_pid=1000)
    fake.front = 77
    assert applies(event, tmp_path, session_id="antigravity")
    run_hook(event, fake, tmp_path, session_id="antigravity")
    assert fake.front == 1000 and read(tmp_path, "antigravity")["restore_pid"] == 77


@pytest.mark.parametrize("name", ["PreInvocation", "Stop"])
def test_the_turn_of_an_antigravity_subagent_is_not_the_chats(fake, tmp_path, name):
    write(tmp_path, "antigravity", host_pid=1000)
    fake.front = 77
    event = {"hookEventName": name, "conversationId": "sub", "rootConversationId": "chat"}
    assert not turn_started(event, tmp_path, session_id="antigravity")
    assert not applies(event, tmp_path, session_id="antigravity")
    run_hook(event, fake, tmp_path, session_id="antigravity")
    assert fake.front == 77 and read(tmp_path, "antigravity")["restore_pid"] is None
