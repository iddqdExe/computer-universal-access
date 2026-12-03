"""Live tests for the status item, the "Claude is in control" frame and the stop hotkey.

Never post Esc to whatever app is in front: in the Claude desktop app Esc interrupts
the running turn. The global hotkey path is tested with a combo no app reacts to,
sent to our own separate-process target app.
"""

import dataclasses
import os

import pytest

from cua.macos import capture

from .helpers import (
    TestWindow,
    all_display_indexes,
    display,
    focused_app_pid,
    front_pid,
    near,
    post_combo,
    pump,
)

pytestmark = pytest.mark.live

ORANGE = (0xFF, 0x8A, 0x00)
HARMLESS_HOTKEY = "ctrl+alt+shift+f19"


@pytest.fixture
def make_ui(runtime):
    from cua.macos.ui import MacUI

    started = []

    def start(hotkey: str = "ctrl+alt+esc"):
        settings = dataclasses.replace(runtime.settings, hotkey=hotkey)
        ui = MacUI(runtime.control, settings, runtime.backend)
        runtime.control.on_change = ui.on_state
        ui.start()
        pump(0.2)
        started.append(ui)
        runtime.ui = ui
        return runtime

    yield start
    runtime.control.resume()
    for ui in started:
        ui.stop()
    pump(0.2)


@pytest.fixture
def ui_runtime(make_ui):
    return make_ui()


def _orange_share(img) -> float:
    strip = img.crop((0, img.height // 2 - 50, 8, img.height // 2 + 50))
    colors = strip.getcolors(1_000_000)
    return sum(n for n, rgb in colors if near(rgb, ORANGE)) / sum(n for n, _ in colors)


def test_overlay_visible_but_not_captured(ui_runtime):
    with ui_runtime.control.acting(1):
        pump(0.3)
        assert ui_runtime.ui.overlay_visible(1)
        assert ui_runtime.ui.status_symbol() == "●"
        img = capture.capture(display(1))
    assert _orange_share(img) < 0.5


def test_overlay_hides_shortly_after_the_last_action(ui_runtime):
    with ui_runtime.control.acting(1):
        pump(0.3)
    pump(0.5)
    assert ui_runtime.ui.overlay_visible(1)  # no flicker between quick actions
    assert ui_runtime.ui.status_symbol() == "◌"
    pump(1.5)
    assert not ui_runtime.ui.overlay_visible(1)


def test_action_without_a_display_frames_every_display(ui_runtime):
    with ui_runtime.control.acting(None):
        pump(0.3)
        assert all(ui_runtime.ui.overlay_visible(i) for i in all_display_indexes())


def test_hotkey_pressed_in_another_app_stops_and_menu_resumes(make_ui, target):
    rt = make_ui(HARMLESS_HOTKEY)
    assert not rt.ui.resume_enabled()
    assert front_pid() == target.proc.pid  # the global monitor has to catch it
    post_combo(rt.backend, HARMLESS_HOTKEY)
    pump(0.5)
    assert rt.control.state == "stopped"
    assert rt.ui.status_symbol() == "■"
    assert rt.ui.resume_enabled()
    rt.ui.menuResume_(None)
    pump(0.2)
    assert rt.control.state == "idle"
    assert rt.ui.status_symbol() == "◌"


def test_default_hotkey_in_our_own_app_stops(ui_runtime):
    win = TestWindow(display(1))
    try:
        win.activate()
        if front_pid() != os.getpid() or focused_app_pid() != os.getpid():
            pytest.fail("test app is not in front; not sending ctrl+alt+esc to another app")
        post_combo(ui_runtime.backend, "ctrl+alt+esc")
        pump(0.5)
        assert ui_runtime.control.state == "stopped"
    finally:
        win.close()


def test_menu_stop_stops(ui_runtime):
    ui_runtime.ui.menuStop_(None)
    pump(0.2)
    assert ui_runtime.control.state == "stopped"
    assert not ui_runtime.ui.overlay_visible(1)
