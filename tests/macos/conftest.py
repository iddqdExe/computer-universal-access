import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS-only tests", allow_module_level=True)


@pytest.fixture
def runtime(tmp_path):
    from cua.config import Settings
    from cua.macos import MacBackend
    from cua.server import build_server

    server, rt = build_server(MacBackend(), Settings("ctrl+alt+esc", 30.0, 0, tmp_path))
    rt.server = server
    yield rt
    rt.held.release_all()
    rt.awake.release()


@pytest.fixture
def target(runtime):
    """A separate-process app with one button, brought to the front."""
    from .helpers import TargetApp

    app = TargetApp()
    try:
        app.bring_to_front(runtime.backend)
        yield app
    finally:
        app.close()


def call(runtime, tool, args):
    import anyio
    from mcp.client import Client

    async def go():
        async with Client(runtime.server) as c:
            return await c.call_tool(tool, args)

    return anyio.run(go)


def take_screenshot_space(runtime, index):
    r = call(runtime, "screenshot", {"display": index})
    assert not r.is_error, r.content[0].text
    return runtime.last_space[index]


def call_click(runtime, x, y, index):
    r = call(runtime, "click", {"x": x, "y": y, "display": index, "screenshot": False})
    assert not r.is_error, r.content[0].text
