"""cua.win.checks and WinBackend.permissions / setup_hints (runs anywhere)."""

from cua.win import WinBackend, checks


def boom():
    raise OSError("no")


def test_failed_probe_is_false_and_hinted():
    result = checks.permissions({"input_desktop": boom, "per_monitor_dpi": lambda: True})
    assert result == {"input_desktop": False, "per_monitor_dpi": True}
    hints = checks.setup_hints({name for name, ok in result.items() if not ok})
    assert len(hints) == 1 and "desktop" in hints[0]


def test_every_check_has_an_actionable_hint():
    for name in ("per_monitor_dpi", "input_desktop", "screen_capture", "ui_automation",
                 "stop_hotkey"):
        (hint,) = checks.setup_hints({name})
        assert hint.endswith(".") and len(hint) > 40


def make_backend(monkeypatch, **probes):
    backend = WinBackend.__new__(WinBackend)
    monkeypatch.setattr(WinBackend, "_probes", lambda self: {
        "per_monitor_dpi": lambda: True, "input_desktop": lambda: True,
        "screen_capture": lambda: True, "ui_automation": lambda: True, **probes})
    return backend


def test_backend_permissions_have_the_four_probes_and_no_hotkey_by_default(monkeypatch):
    backend = make_backend(monkeypatch)
    assert backend.hotkey_ok is None
    assert backend.permissions() == {
        "per_monitor_dpi": True, "input_desktop": True, "screen_capture": True,
        "ui_automation": True}


def test_hotkey_status_is_passed_through_and_hinted_when_false(monkeypatch):
    backend = make_backend(monkeypatch)
    backend.hotkey_ok = True
    assert backend.permissions()["stop_hotkey"] is True
    assert backend.setup_hints() == []
    backend.hotkey_ok = False
    assert backend.permissions()["stop_hotkey"] is False
    (hint,) = backend.setup_hints()
    assert "hotkey" in hint


def test_setup_hints_follow_the_last_check(monkeypatch):
    backend = make_backend(monkeypatch, screen_capture=boom)
    assert backend.permissions()["screen_capture"] is False
    (hint,) = backend.setup_hints()
    assert "captured" in hint
    assert backend.open_permission_settings("screen_capture") is False
