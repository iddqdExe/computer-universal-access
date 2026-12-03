import time

import pytest

from cua.core.backend import BackendError
from cua.core.geometry import Display, Rect
from cua.macos import capture, permissions

MAIN_D = Display(1, "1", "Built-in", Rect(0, 0, 1728, 1117), 2.0, True)


def test_capture_times_out_without_callback(monkeypatch):
    monkeypatch.setattr(capture, "_request_shareable_content", lambda handler: None)
    t0 = time.monotonic()
    with pytest.raises(BackendError, match="check_setup"):
        capture.capture(MAIN_D, timeout_s=0.5)
    assert time.monotonic() - t0 < 1.5


def test_capture_reports_denied_access(monkeypatch):
    monkeypatch.setattr(capture, "_request_shareable_content",
                        lambda handler: handler(None, "TCC denied"))
    with pytest.raises(BackendError, match="Screen Recording"):
        capture.capture(MAIN_D, timeout_s=0.5)


def test_responsible_app_skips_python(monkeypatch):
    chain = ["/x/Python.app/Contents/MacOS/Python", "uv", "/bin/zsh",
             "/Users/u/Library/Application Support/Claude/claude-code/1/claude.app"
             "/Contents/MacOS/claude",
             "/Applications/Claude.app/Contents/Helpers/disclaimer",
             "/Applications/Claude.app/Contents/MacOS/Claude"]
    monkeypatch.setattr(permissions, "_process_chain", lambda: chain)
    assert permissions.responsible_app().endswith("claude-code/1/claude.app")
