"""Live: a prompt brings the host app forward, and the next call brings the app back."""

import json
import time

import pytest
from AppKit import NSRunningApplication

from cua.core.handback import HandBack, run_hook

from .conftest import call
from .helpers import focused_app_pid, pump

pytestmark = pytest.mark.live


def _wait_front(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if focused_app_pid() == pid:
            return True
        pump(0.05)
    return focused_app_pid() == pid


def test_a_prompt_brings_the_host_forward_and_the_next_call_returns_the_app(
    runtime, target, tmp_path
):
    finder = NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.finder")[0]
    host = finder.processIdentifier()
    markers = tmp_path / "hb"
    markers.mkdir()
    (markers / "live.json").write_text(json.dumps({"host_pid": host, "restore_pid": None}))
    runtime.handback = HandBack(runtime.backend, "live", markers)
    run_hook({"session_id": "live", "hook_event_name": "PermissionRequest"}, runtime.backend,
             markers)
    assert _wait_front(host, 2.0), "the host did not come forward"
    r = call(runtime, "screenshot", {"display": 1})
    assert not r.is_error, r.content[0].text
    assert _wait_front(target.proc.pid, 2.0), "the app was not brought back"
