from pathlib import Path

from cua.config import load_settings
from cua.core.actionlog import ActionLog


def test_defaults(tmp_path):
    s = load_settings({"CUA_LOG_DIR": str(tmp_path)})
    assert (s.hotkey, s.idle_release_s, s.settle_ms) == ("ctrl+alt+esc", 30.0, 250)
    assert s.awake_min == 10.0
    assert s.log_dir == tmp_path


def test_env_overrides():
    s = load_settings({"CUA_HOTKEY": "ctrl+shift+f12", "CUA_IDLE_RELEASE_S": "5",
                       "CUA_SETTLE_MS": "0", "CUA_AWAKE_MIN": "0", "HOME": "/Users/x"})
    assert (s.hotkey, s.idle_release_s, s.settle_ms) == ("ctrl+shift+f12", 5.0, 0)
    assert s.awake_min == 0.0
    assert s.log_dir.name in ("computer-universal-access", "logs")


def test_log_masks_text_and_clipboard(tmp_path):
    log = ActionLog(tmp_path)
    log.record("run_sequence", {"steps": [{"action": "type", "text": "secret-pass"}]}, "ok")
    log.record("type_text", {"text": "hunter2", "mode": "unicode"}, "ok")
    log.record("clipboard_get", {}, "token-123")
    log.record("clipboard_set", {"text": "abc"}, "ok")
    log.record("click", {"x": 10, "y": 20}, "ok")
    body = (Path(tmp_path) / "actions.log").read_text(encoding="utf-8")
    for secret in ("secret-pass", "hunter2", "token-123", "abc"):
        assert secret not in body
    assert "<text: 11 chars>" in body and "<text: 7 chars>" in body
    assert "<clipboard: 9 chars>" in body and "'x': 10" in body


def test_log_masks_ui_tree_and_window_lists(tmp_path):
    log = ActionLog(tmp_path)
    log.record("ui_tree", {"scope": "window"},
               'e1 AXTextField "Card" value="4111 1111" (1, 2, 3, 4)\n'
               'e2 AXButton "Pay" (5, 6, 7, 8)')
    log.record("list_windows", {}, 'w1 Mail "Re: salary review" display 1 (0, 0, 800, 600)')
    body = (Path(tmp_path) / "actions.log").read_text(encoding="utf-8")
    for secret in ("4111", "Card", "salary"):
        assert secret not in body
    assert "<ui_tree: 2 lines>" in body and "<list_windows: 1 lines>" in body


def test_log_masks_window_titles_in_window_screenshot_captions(tmp_path):
    log = ActionLog(tmp_path)
    log.record("screenshot", {"window": "w7", "detail": "normal"},
               'window "Medical results" of Notes on display 1, image 617x463; '
               'partly covered by Mail "Re: salary review"')
    body = (Path(tmp_path) / "actions.log").read_text(encoding="utf-8")
    assert "Medical" not in body and "salary" not in body
    assert "<window screenshot: image 617x463>" in body


def test_log_tells_a_failed_recording_from_a_good_one(tmp_path):
    log = ActionLog(tmp_path)
    log.record("record_audio", {"duration_s": 2.0, "source": "mic"},
               'Recorded 2.0s (mic: "Headset", 48000 Hz, mono, silent) -> C:/Temp/a.wav')
    log.record("record_audio", {"duration_s": 2.0, "source": "mic"}, "ERROR: Could not open it")
    good, failed = (Path(tmp_path) / "actions.log").read_text(encoding="utf-8").splitlines()
    assert good.endswith("-> <audio: 2.0s mic>")
    assert failed.endswith("-> ERROR: Could not open it")


def test_cua_session_id_names_the_session_of_other_clients_than_claude_code():
    assert load_settings({"CUA_SESSION_ID": "antigravity"}).session_id == "antigravity"
    # Claude Code in a terminal that Antigravity's agent opened inherits the variable
    assert load_settings({"CUA_SESSION_ID": "antigravity",
                          "CLAUDE_CODE_SESSION_ID": "abc-1"}).session_id == "abc-1"
    assert load_settings({"CLAUDE_CODE_SESSION_ID": "abc-1"}).session_id == "abc-1"
    assert load_settings({"CUA_SESSION_ID": ""}).session_id is None
    assert load_settings({}).session_id is None
