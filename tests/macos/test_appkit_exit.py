"""When the MCP server ends on the AppKit path, the loop returns so main() can clean up."""

import subprocess
import sys
import textwrap

SERVER_ENDS = textwrap.dedent("""
    from types import SimpleNamespace

    import cua.macos.ui as ui
    from cua import main as entry

    class StubUI:  # no status item or hotkey
        def __init__(self, *args):
            pass

        def on_state(self, *args):
            pass

        def start(self):
            pass

    ui.MacUI = StubUI
    rt = SimpleNamespace(
        control=SimpleNamespace(), backend=None,
        held=SimpleNamespace(release_all=lambda: []),
        awake=SimpleNamespace(release=lambda: None),
    )

    async def stdin_closed():
        pass

    entry._run_with_appkit(SimpleNamespace(run_stdio_async=stdin_closed), rt, None)
    print("loop returned", flush=True)
""")


def test_the_appkit_loop_returns_when_the_server_ends():
    p = subprocess.run([sys.executable, "-c", SERVER_ENDS], capture_output=True, text=True,
                       timeout=15)
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == ["loop returned"], p.stderr
