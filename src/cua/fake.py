"""In-memory backend used by tests and the stdio smoke test (CUA_BACKEND=fake)."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from PIL import Image

from .core.backend import (
    AppWindow,
    AudioClip,
    AudioSource,
    BackendError,
    GestureKind,
    GesturePhase,
    MouseButton,
    ScrollPhase,
    ScrollUnit,
    UIElement,
    WindowInfo,
    is_helper,
)
from .core.geometry import Display, Rect, assign_indexes

FAKE_HOST_PID = 1000  # the app Claude Code runs in, as the fake reports it

SYSTEM_GESTURES = {
    "mission_control": "ctrl+up",
    "app_expose": "ctrl+down",
    "next_space": "ctrl+right",
    "previous_space": "ctrl+left",
    "show_desktop": "fn+f11",
}


class FakeBackend:
    platform = "fake"
    click_activates = False
    may_block_input = False  # a test sets True to try input_blocked on moves

    def __init__(self, displays: list[Display] | None = None) -> None:
        default = [Display(0, "1", "Fake Display", Rect(0, 0, 1728, 1117), 2.0, True)]
        self._displays = assign_indexes(displays or default)
        self.calls: list[tuple] = []
        self.on_key: Callable[[str, bool], None] | None = None
        self.windows: list[WindowInfo] = []
        self.elements: list[UIElement] = []
        self.clipboard = ""
        self.awake: list[bool] = []  # keep_awake calls
        self.front: int | None = None  # pid of the app in front
        self.focus_takes_effect = True  # focus_window brings a known window forward
        self.host: int | None = FAKE_HOST_PID
        self.blocked: dict[int, str] = {}  # pid -> why input to it is refused
        self.granted = {"accessibility": True, "screen_recording": True}
        self._cursor = (0.0, 0.0)
        self._trace = os.environ.get("CUA_FAKE_TRACE")

    def set_displays(self, displays: list[Display]) -> None:
        self._displays = assign_indexes(displays)

    def _record(self, *call: object) -> None:
        self.calls.append(call)
        self._write_trace(*call)

    def _write_trace(self, *call: object) -> None:
        if self._trace:
            with open(self._trace, "a", encoding="utf-8") as f:
                f.write(" ".join(map(str, call)) + "\n")

    def displays(self) -> list[Display]:
        return list(self._displays)

    def capture(self, display: Display) -> Image.Image:
        return Image.new("RGB", display.pixel_size, (40, 40, 40))

    def cursor(self) -> tuple[float, float]:
        return self._cursor

    def mouse_move(self, gx: float, gy: float, drag_button: MouseButton | None = None) -> None:
        self._cursor = (gx, gy)
        self._record("mouse_move", gx, gy, drag_button)

    def mouse_button(
        self, button: MouseButton, down: bool, gx: float, gy: float, click_count: int = 1
    ) -> None:
        self._cursor = (gx, gy)
        self._record("mouse_button", button, down, gx, gy, click_count)

    def mouse_move_relative(self, dx: int, dy: int) -> None:
        self._cursor = (self._cursor[0] + dx, self._cursor[1] + dy)
        self._record("mouse_move_relative", dx, dy)

    def key(self, name: str, down: bool) -> None:
        self._record("key", name, down)
        if self.on_key:
            self.on_key(name, down)

    def type_unicode(self, text: str) -> None:
        self._record("type_unicode", text)

    def scroll(
        self, gx: float, gy: float, dx: float, dy: float, unit: ScrollUnit, phase: ScrollPhase
    ) -> None:
        self._record("scroll", gx, gy, dx, dy, unit, phase)

    def gesture(
        self,
        kind: GestureKind,
        gx: float,
        gy: float,
        phase: GesturePhase,
        value: float,
        fingers: int = 2,
        direction: str | None = None,
    ) -> None:
        self._record("gesture", kind, gx, gy, phase, value, fingers, direction)

    def system_gesture_combo(self, name: str) -> str | None:
        return SYSTEM_GESTURES.get(name)

    def list_windows(self) -> list[WindowInfo]:
        return [w for w in self.windows if w.layer == 0]

    def window_at(self, gx: float, gy: float) -> WindowInfo | None:
        return next((w for w in self.windows if w.bounds.contains(gx, gy)), None)

    def front_window(self) -> AppWindow | None:
        if self.front is None:
            return None
        ordinary = [w for w in self.list_windows() if not is_helper(w)]
        top = ordinary[0] if ordinary and ordinary[0].pid == self.front else None
        name = top.app if top else next(
            (w.app for w in self.windows if w.pid == self.front), f"App {self.front}")
        return AppWindow(self.front, name, top)

    def focus_window(self, window_id: str) -> None:
        self._record("focus_window", window_id)
        w = next((w for w in self.windows if w.id == window_id), None)
        if w is not None and self.focus_takes_effect:
            self.windows.remove(w)
            self.windows.insert(0, w)
            self.front = w.pid

    def input_blocked(self, r: AppWindow | None) -> str | None:
        return self.blocked.get(r.pid) if r is not None else None

    def launch_app(self, name: str) -> None:
        self._record("launch_app", name)

    def clipboard_get(self) -> str:
        return self.clipboard

    def clipboard_set(self, text: str) -> None:
        self.clipboard = text
        self._record("clipboard_set", len(text))

    def ui_tree(
        self, scope: Literal["window", "app"], interactive_only: bool, max_elements: int
    ) -> list[UIElement]:
        return self.elements[:max_elements]

    def ui_press(self, element_id: str) -> None:
        if not any(e.id == element_id for e in self.elements):
            raise BackendError("Unknown element id; call ui_tree again.")
        self._record("ui_press", element_id)

    def ui_focus(self, element_id: str) -> None:
        self._record("ui_focus", element_id)

    def keep_awake(self, on: bool) -> None:
        self.awake.append(on)
        self._write_trace("keep_awake", on)

    def front_app_pid(self) -> int | None:
        return self.front

    def activate_app(self, pid: int) -> None:
        self.front = pid
        self._record("activate_app", pid)

    def host_app_pid(self) -> int | None:
        return self.host

    def permissions(self) -> dict[str, bool]:
        return dict(self.granted)

    def open_permission_settings(self, name: str) -> bool:
        self._record("open_permission_settings", name)
        return True

    def setup_hints(self) -> list[str]:
        return ["Fake backend: nothing to set up."]

    def record_audio(
        self,
        duration_s: float = 5.0,
        source: AudioSource = "system",
        device: str | None = None,
        *,
        check: Callable[[], None] | None = None,
    ) -> AudioClip:
        if check is not None:
            check()
        self._record("record_audio", duration_s, source, device)
        name = device or ("Fake Loopback" if source == "system" else "Fake Mic")
        path = Path(tempfile.gettempdir()) / "cua-audio-fake.wav"
        return AudioClip(path=path, device=name, duration_s=duration_s,
                         sample_rate=48000, channels=2, peak=0.42, silent=False)
