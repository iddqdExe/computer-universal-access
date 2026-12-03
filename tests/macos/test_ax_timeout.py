"""An app that stops answering must not hang ui_tree."""

import subprocess
import sys
import textwrap
import time

import pytest
from ApplicationServices import (
    AXIsProcessTrusted,
    AXUIElementCopyAttributeValue,
    AXUIElementCreateApplication,
    kAXRoleAttribute,
)

from cua.core.backend import BackendError
from cua.macos import ax

pytestmark = pytest.mark.skipif(not AXIsProcessTrusted(), reason="needs Accessibility")

APP = textwrap.dedent("""
    import sys, threading, time
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper

    NSApplication.sharedApplication().setActivationPolicy_(
        NSApplicationActivationPolicyAccessory)

    def hang():
        print("hung", flush=True)
        time.sleep(60)

    def hang_on_request():
        sys.stdin.readline()
        AppHelper.callAfter(hang)

    threading.Thread(target=hang_on_request, daemon=True).start()
    AppHelper.callAfter(lambda: print("ready", flush=True))
    AppHelper.runEventLoop()
""")


@pytest.fixture
def hung_app():
    """An AppKit app whose main thread is stuck, so it answers no Accessibility request."""
    p = subprocess.Popen([sys.executable, "-c", APP], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        assert p.stdout.readline().strip() == "ready"
        app = AXUIElementCreateApplication(p.pid)
        assert AXUIElementCopyAttributeValue(app, kAXRoleAttribute, None) == (0, "AXApplication")
        p.stdin.write("hang\n")
        p.stdin.flush()
        assert p.stdout.readline().strip() == "hung"
        yield p
    finally:
        p.kill()
        p.wait(5)


@pytest.mark.parametrize("scope", ["window", "app"])
def test_ui_tree_says_when_the_front_app_does_not_answer(hung_app, monkeypatch, scope):
    monkeypatch.setattr(ax, "_front_app", lambda: (hung_app.pid, "Stuck"))
    tree = ax.AXTree()
    start = time.monotonic()
    with pytest.raises(BackendError, match="Stuck is not answering"):
        tree.tree(scope, True, 300)
    assert time.monotonic() - start < 2.5


def test_a_walk_gives_up_once_the_app_has_kept_it_waiting_3_s(hung_app, monkeypatch):
    monkeypatch.setattr(ax, "_front_app", lambda: (hung_app.pid, "Stuck"))
    tree = ax.AXTree()
    stuck = AXUIElementCreateApplication(hung_app.pid)
    monkeypatch.setattr(tree, "_roots", lambda pid, name, scope: [stuck] * 4)
    start = time.monotonic()
    with pytest.raises(BackendError, match="Stuck is not answering"):
        tree.tree("app", False, 300)
    assert time.monotonic() - start < 4.0


def test_two_unanswered_requests_end_a_walk_even_when_each_ends_a_hair_early(monkeypatch):
    asked: list[object] = []

    def unanswered(element):
        asked.append(element)
        time.sleep(ax.AX_TIMEOUT_S - 0.01)
        return None

    monkeypatch.setattr(ax, "_attributes", unanswered)
    monkeypatch.setattr(ax, "_front_app", lambda: (1, "Stuck"))
    tree = ax.AXTree()
    monkeypatch.setattr(tree, "_roots", lambda pid, name, scope: [object()] * 4)
    with pytest.raises(BackendError, match="Stuck is not answering"):
        tree.tree("app", False, 300)
    assert len(asked) == 2
