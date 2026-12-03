import time

import pytest
from AppKit import NSScreen

from cua.macos import capture
from cua.macos.displays import list_displays
from cua.macos.permissions import permissions, setup_hints

pytestmark = pytest.mark.live


def test_permissions_granted():
    assert permissions() == {"accessibility": True, "screen_recording": True}, setup_hints()


def test_displays_match_nsscreen():
    ds = list_displays()
    assert len(ds) == len(NSScreen.screens())
    assert ds[0].is_primary and ds[0].index == 1 and (ds[0].bounds.x, ds[0].bounds.y) == (0, 0)
    assert all(d.scale >= 1 for d in ds)


def test_capture_every_display_full_size_and_fast():
    for d in list_displays():
        t0 = time.monotonic()
        img = capture.capture(d)
        elapsed = time.monotonic() - t0
        assert img.size == d.pixel_size and img.mode == "RGB"
        assert elapsed < 1.0, f"display {d.index} took {elapsed:.2f}s"


def test_real_server_over_stdio_takes_screenshot(tmp_path):
    import json
    import os
    import subprocess

    from tests.test_main_smoke import SCRIPT, _initialize, read_responses, reader, send

    env = {**os.environ, "CUA_LOG_DIR": str(tmp_path), "TMPDIR": str(tmp_path)}
    env.pop("CUA_BACKEND", None)
    p = subprocess.Popen([str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env)
    try:
        q = reader(p)
        _initialize(p, q)
        send(p, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "screenshot", "arguments": {"display": 1}}})
        res = json.loads(read_responses(q, count=1, timeout=20)[0])["result"]
        assert not res.get("isError"), res
        assert res["content"][1]["mimeType"] == "image/jpeg"
        p.stdin.close()
        assert p.wait(timeout=5) == 0
    finally:
        if p.poll() is None:
            p.kill()
