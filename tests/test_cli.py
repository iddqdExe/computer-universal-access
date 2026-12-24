import io
import json
import sys

import pytest

import cua.cli as cli
import cua.core.handback as handback
from cua.fake import FakeBackend


def marked(tmp_path, monkeypatch, restore_pid=None):
    directory = tmp_path / "hb"
    directory.mkdir()
    (directory / "s1.json").write_text(json.dumps({"host_pid": 1000, "restore_pid": restore_pid}))
    monkeypatch.setattr(handback, "default_dir", lambda: directory)
    return directory


def hook(name):
    return io.StringIO(json.dumps({"session_id": "s1", "hook_event_name": name}))


def test_a_new_prompt_ends_the_mark_without_building_a_backend(tmp_path, monkeypatch, capsys):
    directory = marked(tmp_path, monkeypatch, restore_pid=77)
    built = []
    monkeypatch.setattr(cli, "make_backend", lambda: built.append(1) or FakeBackend())
    cli.hand_back_main(hook("UserPromptSubmit"))
    assert not (directory / "s1.json").exists() and built == []
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("error", [SystemExit(1), RuntimeError("no Accessibility access")])
def test_hand_back_stays_silent_when_the_backend_cannot_be_built(
        tmp_path, monkeypatch, capsys, error):
    marked(tmp_path, monkeypatch)

    def broken():
        raise error

    monkeypatch.setattr(cli, "make_backend", broken)
    cli.hand_back_main(hook("Stop"))  # no exception
    out = capsys.readouterr()
    assert out.out == "" and "hand-back" in out.err


def test_make_backend_on_windows_builds_win_backend(monkeypatch):
    import cua.win

    class Stub:
        pass

    monkeypatch.delenv("CUA_BACKEND", raising=False)
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(cua.win, "WinBackend", Stub)
    assert isinstance(cli.make_backend(), Stub)


def test_make_backend_on_windows_exits_when_the_backend_cannot_load(monkeypatch, capsys):
    monkeypatch.delenv("CUA_BACKEND", raising=False)
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "cua.win", None)  # import raises ImportError
    with pytest.raises(SystemExit) as exited:
        cli.make_backend()
    assert exited.value.code == 1
    assert "Windows backend is not available" in capsys.readouterr().err


def agy_marked(tmp_path, monkeypatch, session="antigravity", restore_pid=None):
    directory = tmp_path / "hb"
    directory.mkdir(exist_ok=True)
    (directory / f"{session}.json").write_text(
        json.dumps({"host_pid": 1000, "restore_pid": restore_pid}))
    monkeypatch.setattr(handback, "default_dir", lambda: directory)
    monkeypatch.delenv("CUA_SESSION_ID", raising=False)
    return directory


def test_antigravity_pre_invocation_zero_emits_empty_json_without_backend(
        tmp_path, monkeypatch, capsys):
    directory = agy_marked(tmp_path, monkeypatch, restore_pid=77)
    built = []
    monkeypatch.setattr(cli, "make_backend", lambda: built.append(1) or FakeBackend())
    payload = io.StringIO(json.dumps({"hookEventName": "PreInvocation", "invocationNum": 0}))
    cli.hand_back_main(payload, antigravity=True)
    assert not (directory / "antigravity.json").exists() and built == []
    assert json.loads(capsys.readouterr().out) == {}


def test_antigravity_pre_invocation_followup_keeps_marker_without_backend(
        tmp_path, monkeypatch, capsys):
    directory = agy_marked(tmp_path, monkeypatch, restore_pid=77)
    built = []
    monkeypatch.setattr(cli, "make_backend", lambda: built.append(1) or FakeBackend())
    payload = io.StringIO(json.dumps({"hookEventName": "PreInvocation", "invocationNum": 2}))
    cli.hand_back_main(payload, antigravity=True)
    assert (directory / "antigravity.json").exists() and built == []
    assert json.loads(capsys.readouterr().out) == {}


def test_antigravity_pre_tool_use_and_stop_emit_protojson_decisions(
        tmp_path, monkeypatch, capsys):
    agy_marked(tmp_path, monkeypatch)
    fake = FakeBackend()
    fake.front = 77
    monkeypatch.setattr(cli, "make_backend", lambda: fake)

    cli.hand_back_main(io.StringIO(json.dumps({"hookEventName": "PreToolUse"})), antigravity=True)
    assert json.loads(capsys.readouterr().out) == {"decision": "allow"}
    assert fake.front == 1000

    fake.front = 88
    cli.hand_back_main(io.StringIO(json.dumps({"hookEventName": "Stop"})), antigravity=True)
    assert json.loads(capsys.readouterr().out) == {"decision": "stop"}
    assert fake.front == 1000


@pytest.mark.parametrize("raw_stdin", ["", "{broken-json"])
def test_antigravity_malformed_stdin_still_emits_valid_json(raw_stdin, capsys):
    cli.hand_back_main(io.StringIO(raw_stdin), antigravity=True)
    out = capsys.readouterr()
    assert json.loads(out.out) == {}


def test_antigravity_backend_failure_still_emits_required_decision(tmp_path, monkeypatch, capsys):
    agy_marked(tmp_path, monkeypatch)

    def broken():
        raise SystemExit(1)

    monkeypatch.setattr(cli, "make_backend", broken)
    cli.hand_back_main(io.StringIO(json.dumps({"hookEventName": "PreToolUse"})), antigravity=True)
    out = capsys.readouterr()
    assert json.loads(out.out) == {"decision": "allow"}
    assert "hand-back" in out.err


def test_antigravity_invalid_session_env_does_nothing_and_emits_valid_json(
        tmp_path, monkeypatch, capsys):
    directory = agy_marked(tmp_path, monkeypatch)
    monkeypatch.setenv("CUA_SESSION_ID", "../escape")
    cli.hand_back_main(io.StringIO(json.dumps({"hookEventName": "Stop"})), antigravity=True)
    assert json.loads(capsys.readouterr().out) == {"decision": "stop"}
    assert (directory / "antigravity.json").exists()


def test_a_cyrillic_prompt_is_read_whatever_the_code_page_of_stdin(tmp_path, monkeypatch, capsys):
    agy_marked(tmp_path, monkeypatch)
    fake = FakeBackend()
    fake.front = 77
    monkeypatch.setattr(cli, "make_backend", lambda: fake)
    event = {"hookEventName": "Stop", "lastUserInput": "Исправь"}
    payload = io.BytesIO(json.dumps(event, ensure_ascii=False).encode("utf-8"))
    # stdin as a Russian Windows opens it: cp1251 has no character for a byte of "И"
    cli.hand_back_main(io.TextIOWrapper(payload, encoding="cp1251"), antigravity=True)
    assert json.loads(capsys.readouterr().out) == {"decision": "stop"}
    assert fake.front == 1000


def test_antigravity_comes_forward_after_a_turn_left_to_a_subagent(tmp_path, monkeypatch, capsys):
    directory = tmp_path / "hb"
    fake = FakeBackend()
    monkeypatch.setattr(handback, "default_dir", lambda: directory)
    monkeypatch.setattr(cli, "make_backend", lambda: fake)
    monkeypatch.delenv("CUA_SESSION_ID", raising=False)

    def hook(name, chat="chat", **fields):
        cli.hand_back_main(io.StringIO(json.dumps({
            "hookEventName": name, "conversationId": chat, "rootConversationId": "chat",
            "lastUserInput": "Проверь окно", **fields})), antigravity=True)

    hook("PreInvocation", invocationNum=0)
    hook("Stop", fullyIdle=False)  # the agent waits for its subagent
    handback.HandBack(fake, "antigravity", directory).mark_acted()  # which works in an app
    fake.front = 77
    hook("Stop", chat="sub", fullyIdle=True)
    assert fake.front == 77  # the agent goes on
    hook("PreInvocation", invocationNum=0)
    hook("Stop", fullyIdle=True)
    assert fake.front == 1000
