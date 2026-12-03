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
