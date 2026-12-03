"""The platform backend interface every OS implementation provides.

Coordinates are global logical desktop coordinates (see geometry.py).
Scroll sign convention: dy > 0 scrolls up, dx > 0 scrolls left (wheel semantics).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from PIL import Image

from .geometry import Display, Rect

MouseButton = Literal["left", "right", "middle"]
ScrollUnit = Literal["lines", "pixels"]
ScrollPhase = Literal[
    "none", "began", "changed", "ended", "momentum_begin", "momentum", "momentum_end"
]
GestureKind = Literal["pinch", "rotate", "smart_zoom", "swipe"]
GesturePhase = Literal["begin", "change", "end"]
SystemGesture = Literal[
    "mission_control", "app_expose", "show_desktop", "next_space", "previous_space"
]


class BackendError(Exception):
    """An OS-level operation failed; the message is shown to the agent."""


class Unsupported(BackendError):
    """The operation is not available on this OS or OS version."""


@dataclass(frozen=True)
class WindowInfo:
    id: str
    app: str
    pid: int
    title: str
    bounds: Rect


@dataclass(frozen=True)
class UIElement:
    id: str
    role: str
    name: str
    value: str
    enabled: bool
    focused: bool
    bounds: Rect
    hidden: bool = False  # centre lies outside its window or a scroll area it is in


class Backend(Protocol):
    platform: str

    def displays(self) -> list[Display]: ...
    def capture(self, display: Display) -> Image.Image: ...
    def cursor(self) -> tuple[float, float]: ...
    def mouse_move(self, gx: float, gy: float, drag_button: MouseButton | None = None) -> None: ...
    def mouse_button(
        self, button: MouseButton, down: bool, gx: float, gy: float, click_count: int = 1
    ) -> None: ...
    def mouse_move_relative(self, dx: int, dy: int) -> None: ...
    def key(self, name: str, down: bool) -> None: ...
    def type_unicode(self, text: str) -> None: ...
    def scroll(
        self, gx: float, gy: float, dx: float, dy: float, unit: ScrollUnit, phase: ScrollPhase
    ) -> None: ...
    def gesture(
        self,
        kind: GestureKind,
        gx: float,
        gy: float,
        phase: GesturePhase,
        value: float,
        fingers: int = 2,
        direction: str | None = None,
    ) -> None: ...
    def system_gesture_combo(self, name: str) -> str | None: ...
    def list_windows(self) -> list[WindowInfo]: ...
    def focus_window(self, window_id: str) -> None: ...
    def launch_app(self, name: str) -> None: ...
    def clipboard_get(self) -> str: ...
    def clipboard_set(self, text: str) -> None: ...
    def ui_tree(
        self, scope: Literal["window", "app"], interactive_only: bool, max_elements: int
    ) -> list[UIElement]: ...
    def ui_press(self, element_id: str) -> None: ...
    def ui_focus(self, element_id: str) -> None: ...
    def permissions(self) -> dict[str, bool]: ...
    def open_permission_settings(self, name: str) -> None: ...
    def setup_hints(self) -> list[str]: ...
    # No idle sleep of system or display; on also wakes a display that sleeps. Called from
    # any thread, repeatedly with the same value.
    def keep_awake(self, on: bool) -> None: ...
    # Pid of the app in front now (asked at this moment, also without an AppKit loop).
    def front_app_pid(self) -> int | None: ...
    def activate_app(self, pid: int) -> None: ...  # BackendError if no such app runs
    # The app Claude Code runs in: the outermost regular GUI app above this process.
    def host_app_pid(self) -> int | None: ...
