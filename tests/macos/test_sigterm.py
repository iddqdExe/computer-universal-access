"""SIGTERM must work while the main thread idles in the AppKit loop (no input is posted)."""

import signal
import subprocess
import sys
import textwrap
import time

IDLE_APPKIT_LOOP = textwrap.dedent("""
    import os, sys
    from AppKit import NSApplication, NSApplicationActivationPolicyProhibited
    from PyObjCTools import AppHelper
    from cua.main import watch_sigterm

    def on_term():
        print("released", flush=True)
        os._exit(0)

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyProhibited)
    watch_sigterm(on_term)
    print("ready", flush=True)
    AppHelper.runEventLoop(installInterrupt=True)
""")


def test_sigterm_is_handled_while_the_appkit_loop_idles():
    p = subprocess.Popen([sys.executable, "-c", IDLE_APPKIT_LOOP], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "ready", p.stderr.read()
        time.sleep(2.0)  # no timers pending: nothing else wakes the main thread
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=3) == 0
        assert p.stdout.readline().strip() == "released"
    finally:
        if p.poll() is None:
            p.kill()
