"""cua.win.ui: the hotkey, the pictures, the menu and the window procedure's rules (runs anywhere;
the window procedure against a fake user32)."""

import threading

import pytest

from cua.config import load_settings
from cua.core.control import Control
from cua.core.geometry import Display, Rect
from cua.core.held import HeldRegistry
from cua.core.indicator import MENU_CHECK, MENU_RESUME, MENU_STOP, STATUS_TEXT
from cua.core.keys import parse_combo
from cua.win import ui

ORANGE = (0xFF, 0x8A, 0x00, 0xFF)
LABEL = "● Claude управляет · Ctrl+Alt+Esc — остановить"
HWND = 7


def test_hotkey_spec_ctrl_alt_esc():
    assert ui.hotkey_spec(parse_combo("ctrl+alt+esc")) == (
        ui.MOD_CONTROL | ui.MOD_ALT | ui.MOD_NOREPEAT, 0x1B)


def test_hotkey_spec_maps_win_and_shift():
    assert ui.hotkey_spec(parse_combo("cmd+shift+f12")) == (
        ui.MOD_WIN | ui.MOD_SHIFT | ui.MOD_NOREPEAT, 0x7B)


def test_hotkey_spec_rejects_fn():
    with pytest.raises(ValueError, match="fn"):
        ui.hotkey_spec(parse_combo("fn+f12"))
    with pytest.raises(ValueError, match="key"):
        ui.hotkey_spec(parse_combo("ctrl+alt"))  # modifiers alone


def test_overlay_image_border_and_transparency():
    width, height = 1600, 900
    img = ui.overlay_image(width, height, LABEL, 1.5)
    assert (img.mode, img.size) == ("RGBA", (width, height))
    assert img.getpixel((0, 0)) == ORANGE
    assert img.getpixel((width - 1, height - 1)) == ORANGE
    assert img.getpixel((width // 2, height // 2))[3] == 0
    y = height // 2  # 6 px of frame on each side at 150 %, nothing inside them
    assert [img.getpixel((x, y))[3] for x in (5, 6, width - 7, width - 6)] == [255, 0, 0, 255]
    x = width // 2
    assert [img.getpixel((x, y))[3] for y in (height - 7, height - 6)] == [0, 255]


def test_overlay_image_label_sits_on_the_right_at_the_top():
    width, height = 1600, 900
    img = ui.overlay_image(width, height, LABEL, 1.5)
    label = img.crop((8, 8, width - 8, height // 4)).getbbox()  # inside the frame
    assert label is not None
    left, top, right, _ = label
    assert left > width // 3 and top < 20 and width - 8 - right < 40
    assert img.getpixel((width // 4, 25))[3] == 0  # the label is no wider than it has to be


def test_overlay_image_frame_grows_with_the_scale():
    img = ui.overlay_image(1200, 800, LABEL, 1.0)
    assert [img.getpixel((x, 400))[3] for x in (3, 4)] == [255, 0]


def test_icon_image_per_state():
    images = {state: ui.icon_image(state, 32) for state in ("idle", "active", "stopped")}
    assert {(i.mode, i.size) for i in images.values()} == {("RGBA", (32, 32))}
    assert len({i.tobytes() for i in images.values()}) == 3
    centre = {state: i.getpixel((16, 16)) for state, i in images.items()}
    assert centre["idle"][3] == 0  # a ring
    assert centre["active"] == centre["stopped"] == ORANGE  # a disc and a square
    assert images["stopped"].getpixel((8, 8))[3] == 255  # a square's corner is filled
    assert images["active"].getpixel((5, 5))[3] < 64  # a disc's is not


def test_menu_items_offer_resume_only_when_stopped():
    assert ui.menu_items("active", "Ctrl+Alt+Esc") == [
        (0, STATUS_TEXT["active"], False),
        None,
        (ui.ID_STOP, f"{MENU_STOP} (Ctrl+Alt+Esc)", True),
        (ui.ID_RESUME, MENU_RESUME, False),
        (ui.ID_CHECK, MENU_CHECK, True),
    ]
    assert (ui.ID_RESUME, MENU_RESUME, True) in ui.menu_items("stopped", "Ctrl+Alt+Esc")
    assert ui.menu_items("idle", "X")[0] == (0, STATUS_TEXT["idle"], False)


def test_check_text_lists_each_check_then_the_hints():
    text = ui.check_text({"per_monitor_dpi": True, "stop_hotkey": False}, ["Close it.", "Ok."])
    assert text == "✓ per_monitor_dpi\n✗ stop_hotkey\n\nClose it.\n\nOk."
    assert ui.check_text({"per_monitor_dpi": True}, []) == "✓ per_monitor_dpi"


# --- WinUI's window procedure against a fake user32 -------------------------------------------


class StubBackend:
    """What WinUI asks of a backend outside the frame code."""

    hotkey_ok = None

    def __init__(self):
        self.checked_on: list[str] = []

    def permissions(self):
        self.checked_on.append(threading.current_thread().name)
        return {"input_desktop": True, "stop_hotkey": False}

    def setup_hints(self):
        return ["The hotkey is taken."]


class Rig:
    def __init__(self, fake_dll, monkeypatch, hotkey="ctrl+alt+esc", register_ok=1):
        self.calls: list[tuple] = []
        self.boxes: list[tuple[str, str, str]] = []
        self.register_ok = register_ok
        fake_dll("user32", PostMessageW=self._record("post"), SetTimer=self._record("set_timer"),
                 KillTimer=self._record("kill_timer"), RegisterHotKey=self._register,
                 DefWindowProcW=lambda hwnd, msg, wparam, lparam: 99,
                 MessageBoxW=self._box)
        self.control = Control(HeldRegistry())
        self.backend = StubBackend()
        settings = load_settings({"CUA_HOTKEY": hotkey})
        self.ui = ui.WinUI(self.control, settings, self.backend)
        self.control.on_change = self.ui.on_state
        self.ui._hwnd = HWND  # as if the UI thread had made its window
        self.shown: list = []
        monkeypatch.setattr(self.ui, "_show", lambda display: self.shown.append(("show", display)))
        monkeypatch.setattr(self.ui, "_hide_all", lambda: self.shown.append("hide"))
        monkeypatch.setattr(self.ui, "_set_tray", lambda state: self.shown.append(state))

    def _record(self, name):
        def call(*args):
            self.calls.append((name, *args))
            return 1

        return call

    def _register(self, *args):
        self.calls.append(("register", *args))
        return self.register_ok

    def _box(self, owner, text, title, flags):
        self.boxes.append((threading.current_thread().name, text, title))
        return 1

    def pump(self):
        """What the UI thread does with what was posted to its window."""
        posted, self.calls = [c for c in self.calls if c[0] == "post"], [
            c for c in self.calls if c[0] != "post"]
        for _, hwnd, msg, wparam, lparam in posted:
            assert ui.WinUI._wndproc(self.ui, hwnd, msg, wparam, lparam) == 0


@pytest.fixture
def rig(fake_dll, monkeypatch):
    return Rig(fake_dll, monkeypatch)


def test_a_state_from_any_thread_is_posted_to_the_window(rig):
    worker = threading.Thread(target=rig.ui.on_state, args=("active", 2))
    worker.start()
    worker.join()
    assert rig.calls == [("post", HWND, ui.WM_STATE, 0, 0)]
    assert rig.shown == []  # nothing changes until the UI thread reads it
    rig.pump()
    assert rig.shown == ["active", ("show", 2)]


def test_idle_hides_the_frame_after_the_delay_and_stopped_at_once(rig):
    rig.ui.on_state("active", None)
    rig.ui.on_state("idle", None)
    rig.pump()
    assert rig.shown == ["active", ("show", None), "idle"]  # not hidden yet
    assert ("set_timer", HWND, ui.HIDE_TIMER, ui.HIDE_DELAY_MS, None) in rig.calls
    rig.ui._wndproc(HWND, ui.WM_TIMER, ui.HIDE_TIMER, 0)
    assert rig.shown[-1] == "hide"
    assert rig.calls[-1] == ("kill_timer", HWND, ui.HIDE_TIMER)
    rig.shown.clear()
    rig.ui.on_state("stopped", None)
    rig.pump()
    assert rig.shown == ["stopped", "hide"]
    assert rig.calls[-1] == ("kill_timer", HWND, ui.HIDE_TIMER)  # no hide pending


def test_active_cancels_a_pending_hide(rig):
    rig.ui.on_state("idle", None)
    rig.ui.on_state("active", 1)
    rig.pump()
    assert rig.calls[-1] == ("kill_timer", HWND, ui.HIDE_TIMER)
    assert rig.shown[-1] == ("show", 1)


def test_hotkey_stops_and_shows_it(rig):
    rig.ui._wndproc(HWND, ui.WM_HOTKEY, ui.HOTKEY_ID, 0)
    assert rig.control.state == "stopped"
    rig.pump()
    assert rig.shown == ["stopped", "hide"]


def test_menu_commands_stop_resume_and_check_off_the_ui_thread(rig):
    rig.ui._command(ui.ID_STOP)
    assert rig.control.state == "stopped"
    rig.ui._command(ui.ID_RESUME)
    assert rig.control.state == "idle"
    rig.ui._command(ui.ID_CHECK)
    rig.ui._checker.join(5)
    assert rig.backend.checked_on == ["cua-check"]
    assert rig.boxes == [("cua-check", "✓ input_desktop\n✗ stop_hotkey\n\nThe hotkey is taken.",
                          ui.CHECK_TITLE)]


def test_messages_to_other_windows_go_to_windows(rig):
    assert rig.ui._wndproc(HWND + 1, ui.WM_HOTKEY, ui.HOTKEY_ID, 0) == 99
    assert rig.control.state == "idle"


def test_an_error_in_a_message_is_logged_and_the_next_one_still_handled(rig, monkeypatch,
                                                                        capsys):
    def boom(display):
        raise OSError("no monitor")

    monkeypatch.setattr(rig.ui, "_show", boom)
    rig.ui.on_state("active", 1)
    rig.pump()
    assert "OSError: no monitor" in capsys.readouterr().err
    rig.ui._wndproc(HWND, ui.WM_HOTKEY, ui.HOTKEY_ID, 0)
    assert rig.control.state == "stopped"


def test_hotkey_registration_is_passed_to_the_backend(rig, capsys):
    rig.ui._register_hotkey()
    assert rig.calls == [("register", HWND, ui.HOTKEY_ID,
                          ui.MOD_CONTROL | ui.MOD_ALT | ui.MOD_NOREPEAT, 0x1B)]
    assert rig.ui.hotkey_ok is True and rig.backend.hotkey_ok is True
    assert capsys.readouterr().err == ""


def test_a_taken_hotkey_is_reported(fake_dll, monkeypatch, capsys):
    rig = Rig(fake_dll, monkeypatch, register_ok=0)
    rig.ui._register_hotkey()
    assert rig.ui.hotkey_ok is False and rig.backend.hotkey_ok is False
    assert capsys.readouterr().err == (
        "cua: the stop hotkey Ctrl+Alt+Esc is taken by another app; set CUA_HOTKEY\n")


def test_a_hotkey_windows_cannot_register_is_reported(fake_dll, monkeypatch, capsys):
    rig = Rig(fake_dll, monkeypatch, hotkey="fn+f12")
    rig.ui._register_hotkey()
    assert rig.calls == []  # not tried
    assert rig.ui.hotkey_ok is False and rig.backend.hotkey_ok is False
    err = capsys.readouterr().err
    assert err.startswith("cua: the stop hotkey F12 cannot be used on Windows") and (
        err.endswith("; set CUA_HOTKEY\n"))


def test_stop_without_start_does_nothing(fake_dll):
    fake_dll("user32")  # no call may reach Windows
    ui.WinUI(Control(HeldRegistry()), load_settings({}), StubBackend()).stop()


def stopping_ui(fake_dll, stopped):
    """A WinUI holding the hotkey, as its thread has it, with stop() called or not."""
    released = []
    fake_dll("user32", KillTimer=lambda hwnd, timer: 1,
             UnregisterHotKey=lambda hwnd, hotkey: released.append((hwnd, hotkey)) or 1)
    backend = StubBackend()
    indicator = ui.WinUI(Control(HeldRegistry()), load_settings({}), backend)
    indicator._hwnd, indicator.hotkey_ok, backend.hotkey_ok = HWND, True, True
    if stopped:
        indicator._stopping.set()  # as stop() does before the window goes
    indicator._release()
    assert released == [(HWND, ui.HOTKEY_ID)]
    return indicator, backend


def test_a_stopped_ui_leaves_no_hotkey_for_check_setup_to_list(fake_dll):
    indicator, backend = stopping_ui(fake_dll, stopped=True)
    assert (indicator.hotkey_ok, backend.hotkey_ok) == (False, None)


def test_a_ui_gone_without_stop_reports_the_hotkey_lost(fake_dll):
    indicator, backend = stopping_ui(fake_dll, stopped=False)
    assert (indicator.hotkey_ok, backend.hotkey_ok) == (False, False)


def test_the_frame_names_the_stop_hotkey_only_when_it_is_registered(fake_dll, monkeypatch):
    """A hotkey another app holds would not stop anything: the frame names the tray icon's
    menu instead, or nothing when the icon is not there either."""
    fake_dll("user32", CreateWindowExW=lambda *args: 77,
             SetWindowDisplayAffinity=lambda hwnd, affinity: 1)
    labels = []
    monkeypatch.setattr(ui, "overlay_image",
                        lambda width, height, label, scale: labels.append(label))
    monkeypatch.setattr(ui, "_paint", lambda *args: None)
    indicator = ui.WinUI(Control(HeldRegistry()), load_settings({}), StubBackend())
    display = Display(1, "1", "Main", Rect(0, 0, 800, 600), 1.0, True)
    for registered, in_tray in ((True, True), (False, True), (False, False)):
        indicator.hotkey_ok, indicator.tray_ok = registered, in_tray
        indicator._make_frame(display, 1.0)
    assert labels == [LABEL, "● Claude управляет · меню значка в трее — остановить",
                      "● Claude управляет"]
