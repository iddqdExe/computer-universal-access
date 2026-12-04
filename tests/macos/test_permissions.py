import subprocess

from cua.macos import permissions


def test_opening_settings_keeps_the_child_off_the_protocol_stream(monkeypatch):
    """stdout of this process carries MCP; a child must not inherit it."""
    seen: dict = {}
    monkeypatch.setattr(permissions.subprocess, "run",
                        lambda args, **kwargs: seen.update(kwargs, args=args))
    permissions.open_permission_settings("accessibility")
    assert seen["args"][0] == "open"
    assert seen["stdout"] is subprocess.DEVNULL and seen["stderr"] is subprocess.DEVNULL


def test_a_permission_without_a_settings_page_opens_nothing(monkeypatch):
    ran: list = []
    monkeypatch.setattr(permissions.subprocess, "run", lambda *a, **k: ran.append(a))
    assert permissions.open_permission_settings("no_such_permission") is False
    assert ran == []


def test_opening_a_settings_page_reports_it(monkeypatch):
    monkeypatch.setattr(permissions.subprocess, "run", lambda *a, **k: None)
    assert permissions.open_permission_settings("accessibility") is True
