"""The platform backend interface every OS implementation provides.

Coordinates are global logical desktop coordinates (see geometry.py).
Scroll sign convention: dy > 0 scrolls up, dx > 0 scrolls left (wheel semantics).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from PIL import Image

from .geometry import Display, Rect

MouseButton = Literal["left", "right", "middle"]
AudioSource = Literal["system", "mic"]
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
    layer: int = 0  # 0: an ordinary app window; menus, the Dock and the menu bar sit above
    owner: str | None = None  # id of the window this one is owned by (a dialog), if any
    exe: str = ""  # executable name without extension ("notepad"); empty where unknown
    # the OS shell's own bar or host window (taskbar, tray overflow, Alt+Tab host), never part
    # of an app's window
    shell: bool = False


HELPER_MAX_WIDTH = 120.0  # points
HELPER_MAX_HEIGHT = 60.0


def is_helper(w: WindowInfo) -> bool:
    """A tiny window such as TextEdit's autocorrect bubble: it sits over a document but never
    takes input, so it is never the active window and is never raised."""
    return w.bounds.width <= HELPER_MAX_WIDTH and w.bounds.height <= HELPER_MAX_HEIGHT


@dataclass(frozen=True)
class AppWindow:
    """An app and its window that gets input (None: the app has no active window)."""

    pid: int
    app: str
    window: WindowInfo | None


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


@dataclass(frozen=True)
class AudioClip:
    path: Path
    device: str
    duration_s: float
    sample_rate: int
    channels: int
    peak: float
    silent: bool


class ElementList(list[UIElement]):
    """ui_tree's elements, with a note for the agent when the list is incomplete (a walk
    that stopped at its time limit); a plain list has no note."""

    def __init__(self, elements: Iterable[UIElement] = (), note: str = "") -> None:
        super().__init__(elements)
        self.note = note


class Backend(Protocol):
    platform: str
    # A click on a window that is not active also activates it and reaches it (Windows); on
    # macOS such a click only activates, so the window is raised first.
    click_activates: bool
    # Whether input_blocked can ever refuse input (Windows); where it cannot, a run_sequence
    # move step looks up no window, so the sequence is not slowed.
    may_block_input: bool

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
    # The topmost window of any layer under the point, without own, Window Server and
    # transparent windows; None: nothing an app owns is there (the menu bar, for one).
    def window_at(self, gx: float, gy: float) -> WindowInfo | None: ...
    # The app in front and its active window; None: the system cannot say which app it is.
    def front_window(self) -> AppWindow | None: ...
    # Only this window comes forward: it becomes its app's main window, then the app is
    # activated without its other windows.
    def focus_window(self, window_id: str) -> None: ...
    # Why input to this receiver cannot be delivered (an elevated app), else None.
    def input_blocked(self, r: AppWindow | None) -> str | None: ...
    def launch_app(self, name: str) -> None: ...
    def clipboard_get(self) -> str: ...
    def clipboard_set(self, text: str) -> None: ...
    def ui_tree(
        self, scope: Literal["window", "app"], interactive_only: bool, max_elements: int
    ) -> list[UIElement]: ...
    def ui_press(self, element_id: str) -> None: ...
    def ui_focus(self, element_id: str) -> None: ...
    def permissions(self) -> dict[str, bool]: ...
    # True only when a settings page was opened for the permission.
    def open_permission_settings(self, name: str) -> bool: ...
    def setup_hints(self) -> list[str]: ...
    # No idle sleep of system or display; on also wakes a display that sleeps. Called from
    # any thread, repeatedly with the same value.
    def keep_awake(self, on: bool) -> None: ...
    # Pid of the app in front now (asked at this moment, also without an AppKit loop).
    def front_app_pid(self) -> int | None: ...
    # Front window only, as focus_window; BackendError if no such app runs.
    def activate_app(self, pid: int) -> None: ...
    # The app Claude Code runs in: the outermost regular GUI app above this process.
    def host_app_pid(self) -> int | None: ...
