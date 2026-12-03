import io
import json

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
