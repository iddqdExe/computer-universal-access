import os
import subprocess

import pytest
from AppKit import NSApplicationActivationPolicyRegular, NSRunningApplication

from cua.core.backend import BackendError
from cua.macos import apps


def _ancestors(pid: int) -> list[int]:
    chain = []
    while pid > 1:
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True,
                             text=True).stdout.strip()
        if not out:
            break
        pid = int(out)
        chain.append(pid)
    return chain


def _is_regular(pid: int) -> bool:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return app is not None and app.activationPolicy() == NSApplicationActivationPolicyRegular


def test_host_app_is_the_outermost_regular_app_among_the_ancestors():
    host = apps.host_app_pid()
    if host is None:
        pytest.skip("no GUI app above this process (headless run)")
    chain = _ancestors(os.getpid())
    assert host in chain
    above = chain[chain.index(host) + 1:]
    assert _is_regular(host) and not any(_is_regular(p) for p in above)


def test_activating_a_missing_app_is_a_backend_error():
    with pytest.raises(BackendError, match="No running app"):
        apps.activate_app(999_999)


def test_front_app_is_a_running_app():
    pid = apps.front_app_pid()
    assert pid is None or NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
