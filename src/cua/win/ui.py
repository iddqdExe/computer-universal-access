"""Tray icon, the "Claude is in control" frame and the stop hotkey on Windows.

Everything here runs on the cua-ui thread, in its own message loop: a hidden window takes the
hotkey (RegisterHotKey), the tray icon's clicks, TaskbarCreated and WM_DISPLAYCHANGE, and a
layered window per monitor shows the frame. Other threads only post to the hidden window:
on_state queues the state and posts WM_STATE, stop posts WM_STOP. The rules for showing the frame
are MacUI's. The frame is left out of screenshots (WDA_EXCLUDEFROMCAPTURE); where Windows cannot
leave it out it is not shown, since a frame in the agent's screenshots would mislead the agent.

The UI thread never enters COM: the setup check (UI Automation is one of its probes) and the
message box that shows it run on a thread of their own.
"""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import traceback
from contextlib import ExitStack
from ctypes import byref, sizeof
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from ..config import Settings
from ..core.control import Control, State
from ..core.geometry import Display, Rect
from ..core.indicator import (
    MENU_CHECK,
    MENU_RESUME,
    MENU_STOP,
    STATUS_TEXT,
    hotkey_label,
    overlay_label,
)
from ..core.keys import Combo, parse_combo
from . import api
from .displays import DEFAULT_DPI, MDT_EFFECTIVE_DPI
from .keymap import KEYS

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x0008, 0x4000
_MODIFIERS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "shift": MOD_SHIFT, "cmd": MOD_WIN}

HIDE_DELAY_MS = 1500  # as MacUI's HIDE_DELAY_S
BORDER_WIDTH = 4  # pixels at 100 %
ORANGE = (0xFF, 0x8A, 0x00)
_LABEL_ALPHA = 235  # the Mac's 0.92
_FONTS = ("segoeuib.ttf", "arialbd.ttf")  # Segoe UI Bold, else Arial Bold: both come with Windows
START_TIMEOUT_S = 2.0
STOP_TIMEOUT_S = 2.0
CHECK_TITLE = "computer-universal-access"
# The frame's label when the stop hotkey is not registered: the tray icon's menu stops, if the
# icon is there (overlay_label names the hotkey).
TRAY_STOP_LABEL = "● Claude управляет · меню значка в трее — остановить"
CONTROL_LABEL = "● Claude управляет"

WM_NULL, WM_DESTROY, WM_CLOSE, WM_CONTEXTMENU = 0x0000, 0x0002, 0x0010, 0x007B
WM_DISPLAYCHANGE, WM_TIMER, WM_HOTKEY = 0x007E, 0x0113, 0x0312
WM_APP = 0x8000
WM_STATE = WM_APP + 1  # a state waits in the queue
WM_TRAY = WM_APP + 2  # the tray icon's callback message
WM_STOP = WM_APP + 3  # stop(): release everything and end the loop
NIN_SELECT = 0x0400  # a click on the tray icon (NOTIFYICON_VERSION_4)
HOTKEY_ID = HIDE_TIMER = TRAY_ID = 1
ID_STOP, ID_RESUME, ID_CHECK = 1, 2, 3  # menu commands; 0 is no command

_WS_POPUP = 0x80000000
_WS_EX_TOPMOST, _WS_EX_TRANSPARENT, _WS_EX_TOOLWINDOW = 0x00000008, 0x00000020, 0x00000080
_WS_EX_LAYERED, _WS_EX_NOACTIVATE = 0x00080000, 0x08000000
# clicks go through, never activated, on top, not in the taskbar or Alt+Tab
_FRAME_EX_STYLE = (_WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_TOPMOST | _WS_EX_TOOLWINDOW
                   | _WS_EX_NOACTIVATE)
_HWND_TOPMOST = -1
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE, _SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0010, 0x0040
_SW_HIDE = 0
WDA_EXCLUDEFROMCAPTURE = 0x11
_ULW_ALPHA, _AC_SRC_OVER, _AC_SRC_ALPHA = 0x2, 0x0, 0x1
_BI_RGB, _DIB_RGB_COLORS = 0, 0
_NIM_ADD, _NIM_MODIFY, _NIM_DELETE, _NIM_SETVERSION = 0, 1, 2, 4
_NIF_MESSAGE, _NIF_ICON, _NIF_TIP, _NIF_SHOWTIP = 0x01, 0x02, 0x04, 0x80
_NOTIFYICON_VERSION_4 = 4
_MF_STRING, _MF_GRAYED, _MF_SEPARATOR = 0x0000, 0x0001, 0x0800
_TPM_RIGHTBUTTON, _TPM_NONOTIFY, _TPM_RETURNCMD = 0x0002, 0x0080, 0x0100
_MB_OK, _MB_ICONWARNING, _MB_ICONINFORMATION = 0x0, 0x30, 0x40
_MB_SETFOREGROUND, _MB_TOPMOST = 0x10000, 0x40000
_MSGFLT_ALLOW = 1
_MONITOR_DEFAULTTONEAREST = 2
_SM_CXSMICON = 49

MenuItem = tuple[int, str, bool] | None  # (command, text, enabled); None: a separator


def hotkey_spec(combo: Combo) -> tuple[int, int]:
    """RegisterHotKey's modifiers and virtual key for a combo; MOD_NOREPEAT: held down, it
    fires once. ValueError for a combo Windows cannot register."""
    if "fn" in combo.modifiers:
        raise ValueError("fn is handled by the keyboard itself and Windows never sees it")
    if combo.key is None:
        raise ValueError("a hotkey needs a key besides its modifiers")
    modifiers = MOD_NOREPEAT
    for name in combo.modifiers:
        modifiers |= _MODIFIERS[name]
    return modifiers, KEYS[combo.key][0]


def overlay_image(width: int, height: int, label: str, dpi_scale: float) -> Image.Image:
    """The frame for a monitor of width x height pixels whose Windows scale is dpi_scale (1.5 at
    150 %): an orange border and, at the top on the right, the label on an orange plate, as on
    the Mac; transparent everywhere else."""
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def px(points: float) -> int:
        return max(1, round(points * dpi_scale))

    draw.rectangle((0, 0, width - 1, height - 1), outline=(*ORANGE, 255), width=px(BORDER_WIDTH))
    font = _font(px(13))
    left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
    plate_width, plate_height = right - left + px(20), bottom - top + px(8)
    x, y = width - plate_width - px(16), px(8)
    draw.rounded_rectangle((x, y, x + plate_width - 1, y + plate_height - 1), radius=px(6),
                           fill=(*ORANGE, _LABEL_ALPHA))
    draw.text((x + px(10) - left, y + px(4) - top), label, font=font, fill=(255, 255, 255, 255))
    return image


@lru_cache(maxsize=4)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in _FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def icon_image(state: State, size: int) -> Image.Image:
    """The tray icon for a state, as the Mac's menu bar shows ◌ ● ■: an orange ring, disc or
    square; drawn four times larger and scaled down, for smooth edges."""
    big = size * 4
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    fill = (*ORANGE, 255)
    if state == "stopped":
        inset = big * 3 // 16
        draw.rectangle((inset, inset, big - inset - 1, big - inset - 1), fill=fill)
    else:
        inset = big // 8
        box = (inset, inset, big - inset - 1, big - inset - 1)
        if state == "active":
            draw.ellipse(box, fill=fill)
        else:
            draw.ellipse(box, outline=fill, width=big // 8)
    return image.resize((size, size), Image.Resampling.BOX)  # each pixel: the mean of 4 x 4


def frame_label(hotkey: str, hotkey_ok: bool, tray_ok: bool) -> str:
    """The frame's label: the stop hotkey only while it is registered (another app may hold it),
    else the tray icon's menu while the icon is there."""
    if hotkey_ok:
        return overlay_label(hotkey)
    return TRAY_STOP_LABEL if tray_ok else CONTROL_LABEL


def menu_items(state: State, label: str) -> list[MenuItem]:
    """The tray menu, as the Mac's: the state (not a command), then Stop with the hotkey, Resume
    (only when stopped) and the setup check."""
    return [
        (0, STATUS_TEXT[state], False),
        None,
        (ID_STOP, f"{MENU_STOP} ({label})", True),
        (ID_RESUME, MENU_RESUME, state == "stopped"),
        (ID_CHECK, MENU_CHECK, True),
    ]


def check_text(permissions: dict[str, bool], hints: list[str]) -> str:
    """The setup check for its message box: each check passed or failed, then what to do."""
    checks = "\n".join(f"{'✓' if ok else '✗'} {name}" for name, ok in permissions.items())
    return "\n\n".join([checks, *hints])


@dataclass
class _Frame:
    hwnd: int
    bounds: Rect
    scale: float


class WinUI:
    def __init__(self, control: Control, settings: Settings, backend: Any) -> None:
        self.control = control
        self.settings = settings
        self.backend = backend
        self.hotkey_ok = False  # registered
        self.tray_ok = False  # the icon is in the tray
        self._label = settings.hotkey
        self._spec: tuple[int, int] | None = None
        self._hotkey_error = ""
        try:
            combo = parse_combo(settings.hotkey)
            self._label = hotkey_label(combo, "win32")
            self._spec = hotkey_spec(combo)
        except ValueError as exc:  # reported when the UI thread would register it
            self._hotkey_error = str(exc)
        self._pending: queue.SimpleQueue[tuple[State, int | None]] = queue.SimpleQueue()
        self._hwnd: int | None = None  # the hidden window, while other threads may post to it
        self._window: int | None = None  # the hidden window, until it is destroyed
        self._class = f"cua-indicator-{id(self)}"
        self._atom = 0
        self._instance: int | None = None
        self._callback: Any = None  # the WNDPROC: must outlive every window of the class
        self._taskbar_created = 0
        self._icons: dict[str, int] = {}
        self._tray_state: State = control.state
        self._frames: dict[str, _Frame] = {}  # Display.id -> its frame
        self._unframed: set[str] = set()  # displays whose frame Windows cannot leave out
        self._warned_unframed = False
        self._showing: tuple[int | None] | None = None  # (display,) while frames are shown
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stopping = threading.Event()
        self._checker: threading.Thread | None = None

    # --- lifecycle (any thread) -----------------------------------------------------------

    def start(self) -> None:
        """Start the UI thread; wait until its icon and hotkey are up (or START_TIMEOUT_S)."""
        self._thread = threading.Thread(target=self._run, name="cua-ui", daemon=True)
        self._thread.start()
        if not self._ready.wait(START_TIMEOUT_S):
            _log("the tray icon and the stop hotkey are slow to start")

    def stop(self) -> None:
        """Have the UI thread remove the icon, the hotkey and the frames, and wait for it."""
        self._stopping.set()
        hwnd = self._hwnd
        if hwnd:
            api.user32.PostMessageW(hwnd, WM_STOP, 0, 0)
        if self._thread is not None:
            self._thread.join(STOP_TIMEOUT_S)
            if self._thread.is_alive():
                _log("the tray icon and the stop hotkey did not stop in time")

    def on_state(self, state: State, display: int | None) -> None:
        """From any thread; the UI thread shows it."""
        self._pending.put((state, display))
        hwnd = self._hwnd
        if hwnd:  # else the UI thread reads the queue once its window is there
            api.user32.PostMessageW(hwnd, WM_STATE, 0, 0)

    # --- test hooks -----------------------------------------------------------------------

    def overlay_window(self, display: int) -> int | None:
        ids = [d.id for d in self.backend.displays() if d.index == display]
        frame = self._frames.get(ids[0]) if ids else None
        return frame.hwnd if frame is not None else None

    def overlay_visible(self, display: int) -> bool:
        hwnd = self.overlay_window(display)
        return bool(hwnd and api.user32.IsWindowVisible(hwnd))

    # --- the UI thread --------------------------------------------------------------------

    def _run(self) -> None:
        try:
            try:
                self._open()
            finally:
                self._ready.set()
            if not self._stopping.is_set():
                self._loop()
        except Exception:
            _log_exception("the tray icon and the stop hotkey")
            self.backend.hotkey_ok = False  # whatever was registered goes with the window
        finally:
            self._close()

    def _open(self) -> None:
        user32 = api.user32
        self._instance = api.kernel32.GetModuleHandleW(None)
        self._callback = api.WNDPROC(self._wndproc)
        wc = api.WNDCLASSEXW(cbSize=sizeof(api.WNDCLASSEXW), lpfnWndProc=self._callback,
                             hInstance=self._instance, lpszClassName=self._class)
        self._atom = api.check(user32.RegisterClassExW(byref(wc)), "RegisterClassExW")
        # top level, not message-only: those hear no broadcast (TaskbarCreated, WM_DISPLAYCHANGE)
        self._window = api.check(user32.CreateWindowExW(
            _WS_EX_TOOLWINDOW, self._class, "cua-indicator", _WS_POPUP, 0, 0, 0, 0, None, None,
            self._instance, None), "CreateWindowExW")
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        for message in (self._taskbar_created, WM_TRAY):  # Explorer may run below our level
            if message:
                user32.ChangeWindowMessageFilterEx(self._window, message, _MSGFLT_ALLOW, None)
        self._hwnd = self._window
        self._register_hotkey()
        size = user32.GetSystemMetrics(_SM_CXSMICON) or 16
        for state in STATUS_TEXT:
            self._icons[state] = _make_icon(icon_image(state, size))
        self._add_tray()
        self._apply(self.control.state, None)
        user32.PostMessageW(self._hwnd, WM_STATE, 0, 0)  # states queued before the window

    def _loop(self) -> None:
        user32 = api.user32
        msg = api.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def _release(self) -> None:
        """Remove the hotkey, the icon and the frames; other threads post no more. Again: no-op."""
        user32 = api.user32
        hwnd, self._hwnd = self._hwnd, None
        if hwnd:
            user32.KillTimer(hwnd, HIDE_TIMER)
            if self.hotkey_ok:
                user32.UnregisterHotKey(hwnd, HOTKEY_ID)
                self.hotkey_ok = False
            # stopped, the UI has no hotkey for check_setup to list; gone otherwise, it is lost
            self.backend.hotkey_ok = None if self._stopping.is_set() else False
            if self.tray_ok:
                self._notify(_NIM_DELETE, hwnd)
                self.tray_ok = False
        for frame in self._frames.values():
            user32.DestroyWindow(frame.hwnd)
        self._frames.clear()
        self._showing = None
        for icon in self._icons.values():
            user32.DestroyIcon(icon)
        self._icons.clear()

    def _close(self) -> None:
        """_release, then the hidden window and the class: the thread's last act."""
        user32 = api.user32
        self._release()
        window, self._window = self._window, None
        if window and user32.IsWindow(window):
            user32.DestroyWindow(window)
        if self._atom:
            user32.UnregisterClassW(self._class, self._instance)
            self._atom = 0

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        """Every window of the class; frames get Windows' defaults. A failure is logged, and the
        loop goes on."""
        try:
            if hwnd and hwnd == self._hwnd:
                result = self._handle(msg, wparam, lparam)
                if result is not None:
                    return result
            return api.user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception:
            _log_exception(f"window message {msg:#06x}")
            return 0

    def _handle(self, msg: int, wparam: int, lparam: int) -> int | None:
        """The hidden window's messages; None leaves one to Windows."""
        user32 = api.user32
        if msg == WM_STATE:
            self._apply_pending()
        elif msg == WM_HOTKEY:
            if wparam == HOTKEY_ID:
                self.control.stop("hotkey")
        elif msg == WM_TIMER:
            if wparam == HIDE_TIMER:
                user32.KillTimer(self._hwnd, HIDE_TIMER)
                self._hide_all()
        elif msg == WM_TRAY:
            if (lparam & 0xFFFF) in (WM_CONTEXTMENU, NIN_SELECT):  # a right or left click
                self._menu(_signed16(wparam), _signed16(wparam >> 16))
        elif self._taskbar_created and msg == self._taskbar_created:
            self._add_tray()  # Explorer restarted, and the icon went with it
        elif msg == WM_DISPLAYCHANGE:
            self._rebuild_frames()
        elif msg == WM_STOP:
            user32.DestroyWindow(self._hwnd)
        elif msg == WM_CLOSE:
            pass  # only stop() ends the indicator: the hotkey works while the server runs
        elif msg == WM_DESTROY:
            try:
                self._release()
            finally:
                user32.PostQuitMessage(0)
        else:
            return None
        return 0

    # --- state ----------------------------------------------------------------------------

    def _apply_pending(self) -> None:
        while True:
            try:
                state, display = self._pending.get_nowait()
            except queue.Empty:
                return
            try:
                self._apply(state, display)
            except Exception:
                _log_exception(f"showing the state {state}")

    def _apply(self, state: State, display: int | None) -> None:
        """MacUI._apply: the icon shows the state; the frame shows while active, hides
        HIDE_DELAY_MS after idle (no flicker between quick actions) and at once when stopped."""
        user32 = api.user32
        self._set_tray(state)
        user32.KillTimer(self._hwnd, HIDE_TIMER)
        if state == "active":
            self._show(display)
        elif state == "idle":
            user32.SetTimer(self._hwnd, HIDE_TIMER, HIDE_DELAY_MS, None)
        else:
            self._hide_all()

    # --- hotkey ---------------------------------------------------------------------------

    def _register_hotkey(self) -> None:
        if self._spec is None:
            ok = False
            _log(f"the stop hotkey {self._label} cannot be used on Windows "
                 f"({self._hotkey_error}); set CUA_HOTKEY")
        else:
            ok = bool(api.user32.RegisterHotKey(self._hwnd, HOTKEY_ID, *self._spec))
            if not ok:
                _log(f"the stop hotkey {self._label} is taken by another app; set CUA_HOTKEY")
        self.hotkey_ok = ok
        self.backend.hotkey_ok = ok  # check_setup lists it

    # --- tray icon and menu ---------------------------------------------------------------

    def _notify(self, message: int, hwnd: int) -> bool:
        data = api.NOTIFYICONDATAW(cbSize=sizeof(api.NOTIFYICONDATAW), hWnd=hwnd, uID=TRAY_ID)
        if message in (_NIM_ADD, _NIM_MODIFY):
            data.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP | _NIF_SHOWTIP
            data.uCallbackMessage = WM_TRAY
            data.hIcon = self._icons[self._tray_state]
            data.szTip = STATUS_TEXT[self._tray_state]
        elif message == _NIM_SETVERSION:
            data.uVersion = _NOTIFYICON_VERSION_4
        return bool(api.shell32.Shell_NotifyIconW(message, byref(data)))

    def _add_tray(self) -> None:
        assert self._hwnd is not None
        self._notify(_NIM_DELETE, self._hwnd)  # one left from before Explorer restarted
        self.tray_ok = self._notify(_NIM_ADD, self._hwnd)
        if self.tray_ok:  # clicks arrive as WM_CONTEXTMENU and NIN_SELECT
            self._notify(_NIM_SETVERSION, self._hwnd)

    def _set_tray(self, state: State) -> None:
        self._tray_state = state
        if self.tray_ok and self._hwnd:
            self._notify(_NIM_MODIFY, self._hwnd)

    def _menu(self, x: int, y: int) -> None:
        user32 = api.user32
        hwnd = self._hwnd
        menu = api.check(user32.CreatePopupMenu(), "CreatePopupMenu")
        try:
            for item in menu_items(self.control.state, self._label):
                if item is None:
                    user32.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
                else:
                    command, text, enabled = item
                    flags = _MF_STRING if enabled else _MF_STRING | _MF_GRAYED
                    user32.AppendMenuW(menu, flags, command, text)
            user32.SetForegroundWindow(hwnd)  # else a click elsewhere leaves the menu open
            command = user32.TrackPopupMenu(
                menu, _TPM_RIGHTBUTTON | _TPM_NONOTIFY | _TPM_RETURNCMD, x, y, 0, hwnd, None)
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)  # lets the menu close properly
        finally:
            user32.DestroyMenu(menu)
        self._command(command)

    def _command(self, command: int) -> None:
        if command == ID_STOP:
            self.control.stop("menu")
        elif command == ID_RESUME:
            self.control.resume()
        elif command == ID_CHECK:
            if self._checker is None or not self._checker.is_alive():  # one box at a time
                self._checker = threading.Thread(target=self._show_check, name="cua-check",
                                                 daemon=True)
                self._checker.start()

    def _show_check(self) -> None:
        """Run the setup check and show it in a message box, which waits for the user."""
        try:
            permissions = self.backend.permissions()
            text = check_text(permissions, self.backend.setup_hints())
            icon = _MB_ICONINFORMATION if all(permissions.values()) else _MB_ICONWARNING
            api.user32.MessageBoxW(None, text, CHECK_TITLE,
                                   _MB_OK | icon | _MB_SETFOREGROUND | _MB_TOPMOST)
        except Exception:
            _log_exception("the setup check")

    # --- frames ---------------------------------------------------------------------------

    def _show(self, display: int | None) -> None:
        """Frame the display with this index, or every display (None); hide the others."""
        user32 = api.user32
        self._showing = (display,)
        targets = {d.id: d for d in self.backend.displays()
                   if display is None or d.index == display}
        for display_id, frame in self._frames.items():
            if display_id not in targets:
                user32.ShowWindow(frame.hwnd, _SW_HIDE)
        for display_id, d in targets.items():
            if display_id in self._unframed:
                continue
            scale = _scale_of(d.bounds)
            frame = self._frames.get(display_id)
            if frame is None or (frame.bounds, frame.scale) != (d.bounds, scale):
                if frame is not None:
                    del self._frames[display_id]
                    user32.DestroyWindow(frame.hwnd)
                frame = self._make_frame(d, scale)
                if frame is None:
                    continue
                self._frames[display_id] = frame
            user32.SetWindowPos(frame.hwnd, _HWND_TOPMOST, 0, 0, 0, 0,
                                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_SHOWWINDOW)

    def _hide_all(self) -> None:
        self._showing = None
        for frame in self._frames.values():
            api.user32.ShowWindow(frame.hwnd, _SW_HIDE)

    def _rebuild_frames(self) -> None:
        """The monitors changed: drop every frame, and frame again what was framed."""
        showing = self._showing
        for frame in self._frames.values():
            api.user32.DestroyWindow(frame.hwnd)
        self._frames.clear()
        self._unframed.clear()
        if showing is not None:
            self._show(showing[0])

    def _make_frame(self, d: Display, scale: float) -> _Frame | None:
        """A hidden frame window over the display; None if Windows cannot leave it out of
        screenshots."""
        user32 = api.user32
        x, y = round(d.bounds.x), round(d.bounds.y)
        width, height = d.pixel_size
        hwnd = api.check(user32.CreateWindowExW(
            _FRAME_EX_STYLE, self._class, "cua-frame", _WS_POPUP, x, y, width, height, None,
            None, self._instance, None), "CreateWindowExW")
        try:
            if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
                reason = api.error("SetWindowDisplayAffinity")
                user32.DestroyWindow(hwnd)
                self._unframed.add(d.id)
                if not self._warned_unframed:
                    self._warned_unframed = True
                    _log(f"the frame is not shown: Windows cannot leave it out of screenshots "
                         f"({reason})")
                return None
            label = frame_label(self._label, self.hotkey_ok, self.tray_ok)
            _paint(hwnd, x, y, overlay_image(width, height, label, scale))
        except BaseException:
            user32.DestroyWindow(hwnd)
            raise
        return _Frame(hwnd, d.bounds, scale)


def _scale_of(bounds: Rect) -> float:
    """The Windows scale of the monitor at bounds (1.5 at 150 %); 1.0 if Windows does not say."""
    x, y = round(bounds.x), round(bounds.y)
    rect = api.RECT(x, y, x + round(bounds.width), y + round(bounds.height))
    monitor = api.user32.MonitorFromRect(byref(rect), _MONITOR_DEFAULTTONEAREST)
    dpi, dpi_y = api.UINT(), api.UINT()
    if not monitor or api.shcore.GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, byref(dpi),
                                                  byref(dpi_y)):
        return 1.0
    return dpi.value / DEFAULT_DPI


def _header(width: int, height: int) -> api.BITMAPINFOHEADER:
    """A top-down 32 bpp DIB."""
    return api.BITMAPINFOHEADER(biSize=sizeof(api.BITMAPINFOHEADER), biWidth=width,
                                biHeight=-height, biPlanes=1, biBitCount=32,
                                biCompression=_BI_RGB)


def _paint(hwnd: int, x: int, y: int, image: Image.Image) -> None:
    """Make image (RGBA) the layered window's content, its top left at (x, y)."""
    user32, gdi32 = api.user32, api.gdi32
    width, height = image.size
    with ExitStack() as release:  # the window keeps a copy; every DC and bitmap goes
        screen = api.checked(user32.GetDC, None)
        release.callback(user32.ReleaseDC, None, screen)
        memory = api.checked(gdi32.CreateCompatibleDC, screen)
        release.callback(gdi32.DeleteDC, memory)
        bits = api.LPVOID()
        bitmap = api.checked(gdi32.CreateDIBSection, screen, byref(_header(width, height)),
                             _DIB_RGB_COLORS, byref(bits), None, 0)
        release.callback(gdi32.DeleteObject, bitmap)
        # UpdateLayeredWindow takes premultiplied alpha
        ctypes.memmove(bits.value, image.tobytes("raw", "BGRa"), width * height * 4)
        previous = api.checked(gdi32.SelectObject, memory, bitmap)
        release.callback(gdi32.SelectObject, memory, previous)  # before the bitmap is deleted
        blend = api.BLENDFUNCTION(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
        api.checked(user32.UpdateLayeredWindow, hwnd, screen, byref(api.POINT(x, y)),
                    byref(api.SIZE(width, height)), memory, byref(api.POINT(0, 0)), 0,
                    byref(blend), _ULW_ALPHA)


def _make_icon(image: Image.Image) -> int:
    """An HICON of image (RGBA, whose alpha the icon takes); DestroyIcon it."""
    user32, gdi32 = api.user32, api.gdi32
    width, height = image.size
    with ExitStack() as release:  # the icon keeps copies of both bitmaps
        bits = api.LPVOID()
        color = api.checked(gdi32.CreateDIBSection, None, byref(_header(width, height)),
                            _DIB_RGB_COLORS, byref(bits), None, 0)
        release.callback(gdi32.DeleteObject, color)
        ctypes.memmove(bits.value, image.tobytes("raw", "BGRA"), width * height * 4)
        zeros = ctypes.create_string_buffer((width + 15) // 16 * 2 * height)  # rows of words
        mask = api.checked(gdi32.CreateBitmap, width, height, 1, 1, zeros)
        release.callback(gdi32.DeleteObject, mask)
        info = api.ICONINFO(fIcon=1, hbmMask=mask, hbmColor=color)
        return api.checked(user32.CreateIconIndirect, byref(info))


def _signed16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def _log(message: str) -> None:
    print(f"cua: {message}", file=sys.stderr, flush=True)  # stdout is the MCP channel


def _log_exception(what: str) -> None:
    _log(f"{what} failed:\n{traceback.format_exc().rstrip()}")
