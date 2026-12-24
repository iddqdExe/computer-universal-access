"""MCP tool surface: a thin layer over core actions and the platform backend."""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

import anyio
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .config import Settings
from .core.actionlog import ActionLog
from .core.actions import Actions
from .core.awake import KeepAwake
from .core.backend import AppWindow, Backend, BackendError, UIElement, Unsupported, WindowInfo
from .core.control import CallScope, Control, Interrupted, Stopped
from .core.geometry import (
    CoordinateError,
    Display,
    ImageSpace,
    Rect,
    home_display,
    layout_fingerprint,
    resolve_point,
    space_for_all,
    space_for_display,
    space_for_frame,
)
from .core.handback import HandBack, default_dir, valid_session
from .core.held import HeldRegistry
from .core.imaging import (
    composite,
    downscale,
    encode_jpeg,
    encode_png,
    screen_still,
)
from .core.keys import KeyNameError, parse_combo
from .core.sequence import MAX_SEQUENCE_MS, parse_steps
from .core.sequence import run_sequence as execute_sequence
from .core.targeting import (
    WrongTarget,
    arrow,
    bring_forward,
    check_target,
    covers,
    describe,
    front_receiver,
    pointer_receiver,
    summarize_sequence,
    wait_active,
)

Target = int | Literal["all"]
SpaceKey = int | Literal["all", "frame"]  # "frame": the last window or region screenshot
Detail = Literal["normal", "high"]
Ms = Annotated[int, Field(ge=0, le=MAX_SEQUENCE_MS)]  # one call may take a minute at most
Button = Literal["left", "right", "middle"]
InputTarget = str | int | None  # an app name or a window id from list_windows
TARGET_DOC = ("target: an app name or window id from list_windows; if the input would go "
              "elsewhere, nothing is sent.")
Direction = Literal["up", "down", "left", "right"]
POINTER_STEPS = frozenset({"click", "mouse_down", "scroll"})  # checked under the point
KEY_STEPS = frozenset({"key", "key_down", "type", "move_relative"})  # checked in front

OBSERVER_MESSAGE = (
    "Another agent session controls this computer; only viewing tools work here."
)
VIEWING_MODE = ("mode: viewing (takes control at its first action, unless another session "
                "controls this computer)")
LAYOUT_CHANGED = "Display layout changed since the last screenshot; take a new screenshot."
OUT_OF_VIEW = "out of view (scroll to it)"
# macOS pushes the cursor out from under the notch, so a press there lands beside it.
NOTCH_MESSAGE = "is under the camera notch in the menu bar; nothing there can be clicked"
NO_DISPLAY_MESSAGE = ("No display is active: it may be asleep or the screen locked. Ask the user "
                      "to wake or unlock it, then retry.")
STILL_WAIT_S = 1.5  # longest an action screenshot waits for animations to end
STILL_SPAN_S = 0.3  # the screen must stay unchanged this long: a change may start late
MAX_PNG_BYTES = 2_000_000  # larger detail="high" images go out as a fine JPEG instead
STILL_GAP_S = 0.05  # pause between those captures, so fast captures do not spin a core

_MAC_INSTRUCTIONS = """\
Controls this computer like a person: sees every display, moves the mouse, types, scrolls,
performs trackpad gestures and reads accessibility trees.
Coordinates: x/y are pixels of the screenshot you refer to. Take a screenshot of a display
first; actions default to your last screenshot. display="all" is an overview of every monitor
in one image; its coordinates work too, but per-display screenshots are sharper.
screenshot can also show one window (window: an id from list_windows or an app name) or a
region [x, y, width, height] in pixels of a display (or "all") screenshot,
never of a window or region image; detail="high" gives full sharpness for small text.
After a window or region screenshot, actions without display take that image's pixels; for
coordinates from a display screenshot, ui_tree, list_windows or cursor_position, pass display=N.
Action tools return a fresh screenshot of the whole display unless screenshot=false, so the
next actions take display pixels again.
Action results name the app and window that got the input, e.g. → Finder "Documents".
A click on a window that is not active brings it to the front first (not with cmd), so the
click is not lost.
click, drag, mouse_down, scroll, type_text, key and run_sequence take an optional target (an
app name or a window id from list_windows): if the input would go elsewhere, nothing is sent
and the error says what is in front.
Menus: while a menu is open, hovering another menu title switches to it,
and clicking the title of the open menu closes it.
Nothing can be clicked under a camera notch in the menu bar (list_displays shows where).
While you act, an orange frame and a menu bar icon show the user you are in control; both are
left out of screenshots on purpose.
The user can stop you with a hotkey; then tools fail with "Stopped by the user": ask the user
before calling resume. Never type passwords or secrets."""

_WINDOWS_INSTRUCTIONS = """\
Controls this computer like a person: sees every display, moves the mouse, types, scrolls,
performs touchpad gestures and reads accessibility trees.
Coordinates: x/y are pixels of the screenshot you refer to. Take a screenshot of a display
first; actions default to your last screenshot. display="all" is an overview of every monitor
in one image; its coordinates work too, but per-display screenshots are sharper.
screenshot can also show one window (window: an id from list_windows or an app name) or a
region [x, y, width, height] in pixels of a display (or "all") screenshot,
never of a window or region image; detail="high" gives full sharpness for small text.
After a window or region screenshot, actions without display take that image's pixels; for
coordinates from a display screenshot, ui_tree, list_windows or cursor_position, pass display=N.
Action tools return a fresh screenshot of the whole display unless screenshot=false, so the
next actions take display pixels again.
Action results name the app and window that got the input, e.g. → Explorer "Documents".
A click on a window that is not active also activates it, so the click is not lost.
click, drag, mouse_down, scroll, type_text, key and run_sequence take an optional target (an
app name or a window id from list_windows): if the input would go elsewhere, nothing is sent
and the error says what is in front.
Where an app name differs from its program's file, list_windows shows the exe name in brackets
("Блокнот (notepad)"); a target and screenshot's window take it too: target="notepad".
Menus: while a menu is open, hovering another menu title switches to it,
and clicking the title of the open menu closes it.
While you act, an orange frame shows the user you are in control and is left out of screenshots;
the tray icon may be visible.
The user can stop you with a hotkey; then tools fail with "Stopped by the user": ask the user
before calling resume. Never type passwords or secrets.
cmd is the Windows key (use ctrl+c to copy, alt+tab to switch apps); fn does not exist.
gesture: pinch works as ctrl+wheel zoom; mission_control = Task View, show_desktop,
next_space/previous_space = virtual desktops; rotate, swipe, smart_zoom are not available.
Windows blocks input to apps that run as administrator, the lock screen and UAC prompts:
such actions fail with "Not done"."""


def instructions(platform: str) -> str:
    """The server instructions for a backend platform; anything but Windows gets the Mac text."""
    return _WINDOWS_INSTRUCTIONS if platform == "win32" else _MAC_INSTRUCTIONS


INSTRUCTIONS = instructions("darwin")


def _both_or_neither(x: float | None, y: float | None) -> None:
    if (x is None) != (y is None):
        raise ToolError("Pass both x and y, or neither to act at the cursor.")


def _within_a_minute(total_ms: int) -> None:
    if total_ms > MAX_SEQUENCE_MS:
        raise ToolError(f"That would take {total_ms} ms; one call may take {MAX_SEQUENCE_MS} ms.")


def _n(v: float) -> int | float:
    return int(v) if float(v).is_integer() else round(v, 1)


def _notch_text(d: Display, fingerprint: str) -> str:
    if d.notch is None:
        return ""
    space = space_for_display(d, fingerprint)
    x0, _ = space.from_global(d.notch.x, d.notch.y)
    x1, _ = space.from_global(d.notch.x + d.notch.width, d.notch.y)
    return f", camera notch in the menu bar at x {round(x0)}-{round(x1)} of its screenshots"


def _containing(displays: list[Display], gx: float, gy: float) -> Display | None:
    return next((d for d in displays if d.bounds.contains(gx, gy)), None)


def _under_notch(displays: list[Display], gx: float, gy: float) -> bool:
    d = _containing(displays, gx, gy)
    return d is not None and d.notch is not None and d.notch.contains(gx, gy)


def _app_name(w: WindowInfo) -> str:
    """The app's name, and its exe name in brackets where that differs ("Блокнот (notepad)"):
    a target takes either. The Mac knows no exe name."""
    if w.exe and w.exe.casefold() != w.app.casefold():
        return f"{w.app} ({w.exe})"
    return w.app


def _covered_note(win: WindowInfo, above: list[WindowInfo], displays: list[Display]) -> str:
    """Which windows above cover the on-screen part of `win`, and whether all of it."""
    visible = [win.bounds.intersection(d.bounds) for d in displays
               if win.bounds.overlaps(d.bounds)]
    over = [o for o in above if any(o.bounds.overlaps(v) for v in visible)]
    if not over:
        return ""
    samples = [(v.x + v.width * (i + 0.5) / 16, v.y + v.height * (j + 0.5) / 16)
               for v in visible for i in range(16) for j in range(16)]
    full = all(any(o.bounds.contains(x, y) for o in over) for x, y in samples)
    names = ", ".join(f'{o.app} "{o.title}"' for o in over)
    return f"; {'covered' if full else 'partly covered'} by {names}"


@dataclass
class Runtime:
    backend: Backend
    settings: Settings
    held: HeldRegistry
    control: Control
    actions: Actions
    log: ActionLog
    observer: bool
    awake: KeepAwake
    last_space: dict[SpaceKey, ImageSpace] = field(default_factory=dict)
    last_target: SpaceKey | None = None
    frame_home: int | None = None  # display of the last window or region screenshot
    frame_base: Target | None = None  # screenshot a region of it was taken in (window: home)
    elements: dict[str, UIElement] = field(default_factory=dict)
    action_lock: threading.Lock = field(default_factory=threading.Lock)
    handback: HandBack | None = None  # brings the Claude window forward (controlling only)
    # Takes control at the first action (whether it now controls); None: decided at start.
    take_control: Callable[[], bool] | None = None
    on_control: Callable[[], None] | None = None  # runs once control is taken
    claim_lock: threading.Lock = field(default_factory=threading.Lock)

    # --- displays and coordinates --------------------------------------------

    def _display(self, displays: list[Display], index: int) -> Display:
        for d in displays:
            if d.index == index:
                return d
        raise ToolError(f"No display {index}; available: 1..{len(displays)}.")

    def default_target(self) -> Target:
        """What a screenshot without display shows: the display of the last screenshot."""
        if self.last_target == "frame":
            return self.frame_home or 1
        return self.last_target if self.last_target is not None else 1

    def overlay_display(self) -> int | None:
        """Display to mark while acting without a point: the one of the last screenshot."""
        if self.last_target == "frame":
            return self.frame_home
        return self.last_target if isinstance(self.last_target, int) else None

    def active_displays(self) -> list[Display]:
        ds = self.backend.displays()
        if not ds:  # macOS lists no display while it sleeps
            raise ToolError(NO_DISPLAY_MESSAGE)
        return ds

    def space(self, display: SpaceKey | None) -> tuple[ImageSpace, list[Display]]:
        ds = self.active_displays()
        fp = layout_fingerprint(ds)
        target = display if display is not None else (self.last_target or 1)
        cached = self.last_space.get(target)
        if cached is not None:
            if cached.fingerprint != fp:
                raise ToolError(LAYOUT_CHANGED)
            return cached, ds
        if target == "all":
            return space_for_all(ds, fp), ds
        return space_for_display(self._display(ds, target), fp), ds

    def point(
        self, x: float, y: float, display: SpaceKey | None, press: bool = False
    ) -> tuple[float, float, SpaceKey, int]:
        """Global point, the space target used, and the display index it lands on.
        press: the point will be clicked, so it must not be under a camera notch."""
        space, ds = self.space(display)
        gx, gy = resolve_point(space, x, y, ds)
        if press and _under_notch(ds, gx, gy):
            raise ToolError(f"Point ({x:g}, {y:g}) {NOTCH_MESSAGE}")
        on = _containing(ds, gx, gy)
        return gx, gy, space.target, on.index if on else 1

    def cursor_point(self, press: bool = False) -> tuple[float, float, int]:
        gx, gy = self.backend.cursor()
        ds = self.backend.displays()
        if press and _under_notch(ds, gx, gy):
            raise ToolError(f"The cursor {NOTCH_MESSAGE}; move it first.")
        on = _containing(ds, gx, gy)
        return gx, gy, on.index if on else 1

    def screen_rect(self, rect: Rect, displays: list[Display], fp: str) -> str:
        on = _containing(displays, rect.x + rect.width / 2, rect.y + rect.height / 2)
        if on is None:
            return "off-screen"
        space = space_for_display(on, fp)
        x0, y0 = space.from_global(rect.x, rect.y)
        x1, y1 = space.from_global(rect.x + rect.width, rect.y + rect.height)
        return f"display {on.index} ({round(x0)},{round(y0)},{round(x1 - x0)},{round(y1 - y0)})"

    # --- screenshots ----------------------------------------------------------

    def frames(self, target: Target) -> list[tuple[Display, Any]]:
        """Fresh captures of the displays a screenshot of `target` shows."""
        ds = self.active_displays()
        chosen = ds if target == "all" else [self._display(ds, target)]
        return [(d, self.backend.capture(d)) for d in chosen]

    def settled_frames(self, target: Target) -> list[tuple[Display, Any]]:
        """Capture until the screen has not changed for STILL_SPAN_S, however fast captures
        are, so animations are over and a change that starts a moment late (a window
        opening) is caught; give up after STILL_WAIT_S and use the latest frame."""
        deadline = time.monotonic() + STILL_WAIT_S
        since = time.monotonic()
        still_from = self.frames(target)  # the first frame of the current still stretch
        frames = still_from
        while time.monotonic() < deadline:
            try:
                self.control.sleep(STILL_GAP_S)  # ends early on the stop hotkey or a cancel
            except (Stopped, Interrupted):
                break  # the action is done: answer with what was captured
            now = time.monotonic()
            frames = self.frames(target)
            same = [d for d, _ in frames] == [d for d, _ in still_from] and all(
                screen_still(a, b) for (_, a), (_, b) in zip(still_from, frames, strict=True))
            if not same:
                still_from, since = frames, now
            elif now - since >= STILL_SPAN_S:  # this frame was taken that long after it
                break
        return frames

    def shot(
        self, display: Target | None, frames: list[tuple[Display, Any]] | None = None
    ) -> list[Any]:
        ds = self.active_displays()
        fp = layout_fingerprint(ds)
        target: Target = display if display is not None else self.default_target()
        note = ""
        if display is None and isinstance(target, int) and all(d.index != target for d in ds):
            note, target = f"; display {target} is no longer connected", 1
        wanted = ds if target == "all" else [self._display(ds, target)]
        if frames is None or [d for d, _ in frames] != wanted:
            frames = self.frames(target)
        if target == "all":
            space = space_for_all(ds, fp)
            img = composite(frames, space)
            label = f"all {len(ds)} displays"
        else:
            d, raw = frames[0]
            space = space_for_display(d, fp)
            img = downscale(raw, (space.image_width, space.image_height))
            label = f'display {d.index} "{d.name}"'
        self.last_space[target] = space
        self.last_target = target
        text = (f"{label}, image {space.image_width}x{space.image_height}, "
                f"{self._cursor(space)}{note}")
        return [text, Image(data=encode_jpeg(img), format="jpeg")]

    def shot_frame(
        self, region: Rect, detail: Detail,
        describe: Callable[[int, ImageSpace], tuple[str, str]], base: Target | None = None,
    ) -> list[Any]:
        """Screenshot a window or region (global points). describe(home display, space) gives
        the caption's label and note; base: the screenshot a region was given in."""
        ds = self.active_displays()
        fp = layout_fingerprint(ds)
        space = space_for_frame(region, ds, fp, detail)
        home = home_display(space.region, ds).index
        touched = [d for d in ds if space.region.overlaps(d.bounds)]
        img = composite([(d, self.backend.capture(d)) for d in touched], space)
        self.last_space["frame"] = space
        self.last_target = "frame"
        self.frame_home = home
        self.frame_base = home if base is None else base
        label, note = describe(home, space)
        text = (f"{label}, image {space.image_width}x{space.image_height}, "
                f"{self._cursor(space)}{note}; actions without display use this image's pixels")
        if detail == "high":  # sharp text matters more than size here
            png = encode_png(img)
            if len(png) <= MAX_PNG_BYTES:
                return [text, Image(data=png, format="png")]
            return [text, Image(data=encode_jpeg(img, quality=92), format="jpeg")]
        return [text, Image(data=encode_jpeg(img), format="jpeg")]

    def _cursor(self, space: ImageSpace) -> str:
        gx, gy = self.backend.cursor()
        if not space.region.contains(gx, gy):
            return "cursor off this image"
        cx, cy = space.from_global(gx, gy)
        return f"cursor at ({round(cx)}, {round(cy)})"

    def done(
        self, message: str, target: SpaceKey | None, screenshot: bool, landed: int | None = None
    ) -> Any:
        """landed: the display the action's point is on, for a screenshot after a frame."""
        if not screenshot:
            return message
        time.sleep(self.settings.settle_ms / 1000)
        if target == "frame":  # after an action the screenshot shows the whole display
            target = landed or self.frame_home or 1
        resolved: Target = target if target is not None else self.default_target()
        if isinstance(resolved, int) and resolved > len(self.backend.displays()):
            resolved = 1  # that display was unplugged
        try:
            return [message, *self.shot(resolved, self.settled_frames(resolved))]
        except BackendError as exc:  # the action itself already happened: never report it failed
            return [message, f"screenshot failed: {exc}"]

    # --- tool call plumbing ---------------------------------------------------

    def _take_control(self) -> bool:
        """For a server that takes control at its first action: take it now, if no other
        server holds it; whether this server controls the computer."""
        with self.claim_lock:
            if not self.observer:
                return True
            if self.take_control is None or not self.take_control():
                return False
            if self.on_control is not None:
                self.on_control()
            self.observer = False
            return True

    def call(
        self, name: str, fn: Callable[..., Any], kwargs: dict, action: bool,
        scope: CallScope | None = None,
    ) -> Any:
        self.held.touch()
        self.awake.touch()  # the computer stays awake while the agent works
        result: Any = None
        try:
            with self.control.call_scope(scope or CallScope()), self.held.busy():
                # After a prompt: the app the agent worked in comes back, unless the user
                # stopped the agent with the hotkey (then nothing on screen may change).
                if self.handback and self.control.state != "stopped":
                    self.handback.restore()
                if action:
                    if self.observer and not self._take_control():
                        raise ToolError(OBSERVER_MESSAGE)
                    if self.handback:
                        self.handback.mark_acted()
                    with self.action_lock:
                        result = fn(**kwargs)
                else:
                    result = fn(**kwargs)
            return result
        except ToolError as exc:
            result = f"ERROR: {exc}"
            raise
        except (Stopped, Interrupted, BackendError, CoordinateError, KeyNameError,
                ValueError, OSError) as exc:
            result = f"ERROR: {exc}"
            raise ToolError(str(exc)) from exc
        finally:
            self.awake.touch()  # the hold counts from the end of the call
            summary = result if isinstance(result, str) else (
                result[0] if isinstance(result, list) and result else "ok"
            )
            self.log.record(name, kwargs, str(summary))


def build_server(
    backend: Backend, settings: Settings, *, observer: bool = False,
    take_control: Callable[[], bool] | None = None,
) -> tuple[MCPServer, Runtime]:
    """observer: another server controls the computer, so actions fail. take_control: the
    server controls nothing at start and calls it at its first action (and at each one after
    a refusal) to take control; see ControlClaim."""
    held = HeldRegistry(settings.idle_release_s)
    control = Control(held)
    bind_control = getattr(backend, "bind_control", None)
    if bind_control is not None:  # Windows: the stop hotkey and a cancel end a ui_tree walk
        bind_control(control)
    rt = Runtime(
        backend=backend,
        settings=settings,
        held=held,
        control=control,
        actions=Actions(backend, held, control),
        log=ActionLog(settings.log_dir),
        observer=observer or take_control is not None,
        awake=KeepAwake(backend.keep_awake, settings.awake_min * 60),
        take_control=take_control,
    )

    def start_handback() -> None:
        if valid_session(settings.session_id):
            rt.handback = HandBack(backend, settings.session_id,
                                   settings.handback_dir or default_dir())

    if rt.observer:
        rt.on_control = start_handback  # a viewer brings nothing back
    else:
        start_handback()
    server = MCPServer("computer", instructions=instructions(backend.platform))
    act = rt.actions

    def noted(note: str) -> str:
        return f" ({note})" if note else ""

    def guard(target: InputTarget, r: AppWindow | None) -> None:
        """Refuse input that cannot be delivered or would not reach the target; release
        whatever is held."""
        reason = backend.input_blocked(r)
        if reason is not None:
            held.release_all()
            raise ToolError(f"Not done: {reason}. Nothing was sent; held keys and buttons were "
                            "released.")
        if target is None:
            return
        try:
            check_target(backend, str(target), r)
        except WrongTarget as exc:
            held.release_all()
            raise ToolError(f"Not done: {exc}. Nothing was sent; held keys and buttons were "
                            "released.") from None

    def doc(fn: Callable[..., Any]) -> Callable[..., Any]:
        fn.__doc__ = f"{fn.__doc__}\n{TARGET_DOC}"
        return fn

    def tool(action: bool) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def register(fn: Callable[..., Any]) -> Callable[..., Any]:
            @functools.wraps(fn)
            async def wrapper(**kwargs: Any) -> Any:
                scope = CallScope()
                try:
                    return await anyio.to_thread.run_sync(
                        functools.partial(rt.call, fn.__name__, fn, kwargs, action, scope),
                        abandon_on_cancel=True,
                    )
                except anyio.get_cancelled_exc_class():
                    # The client cancelled the call or closed stdin: stop the worker now.
                    control.cancel(scope)
                    raise

            server.tool(description=fn.__doc__, structured_output=False)(wrapper)
            return fn

        return register

    # --- viewing --------------------------------------------------------------

    @tool(action=False)
    def check_setup() -> str:
        """Check OS permissions and setup; opens the settings page for anything missing, where the
        OS has one."""
        lines = []
        permissions = backend.permissions()
        for name, ok in permissions.items():
            lines.append(f"{name}: {'granted' if ok else 'missing'}")
            if not ok:
                if backend.open_permission_settings(name):
                    lines.append(f"  opened the settings page for {name}")
        if not all(permissions.values()):
            lines += backend.setup_hints()
        if not rt.observer:
            lines.append("mode: controlling")
        elif rt.take_control is not None:
            lines.append(VIEWING_MODE)
        else:
            lines.append("mode: observer (another session controls this computer)")
        lines.append(f"state: {control.state}; stop hotkey: {settings.hotkey}")
        return "\n".join(lines)

    @tool(action=False)
    def list_displays() -> str:
        """List displays: index (primary = 1), name, pixel size, layout origin, scale."""
        lines = []
        ds = backend.displays()
        fp = layout_fingerprint(ds)
        for d in ds:
            pw, ph = d.pixel_size
            b = d.bounds
            lines.append(
                f'{d.index}: "{d.name}" {pw}x{ph}px, origin ({_n(b.x)},{_n(b.y)}), '
                f"{_n(b.width)}x{_n(b.height)} logical, scale {d.scale:g}"
                + (", primary" if d.is_primary else "")
                + _notch_text(d, fp)
            )
        return "\n".join(lines)

    @tool(action=False)
    def screenshot(
        display: Target | None = None, window: str | int | None = None,
        region: Annotated[list[float], Field(min_length=4, max_length=4)] | None = None,
        detail: Detail = "normal",
    ) -> list[Any]:
        """Screenshot a display (default: the one of your last screenshot, else 1), "all"
        displays, one window (an id from list_windows or an app name) or a region
        [x, y, width, height] in pixels of a display screenshot. detail="high" shows a window
        or region at full sharpness. You can click in the pixels of any of these."""
        if window is not None:
            if display is not None or region is not None:
                raise ToolError("Pass window alone, without display or region.")
            return window_shot(str(window), detail)
        if region is not None:
            return region_shot(display, region, detail)
        return rt.shot(display)

    def window_shot(window: str, detail: Detail) -> list[Any]:
        windows = backend.list_windows()  # front to back
        i = next((i for i, w in enumerate(windows) if w.id == window), None)
        if i is None:
            name = window.casefold()
            i = next((i for i, w in enumerate(windows)
                      if w.app.casefold() == name or (w.exe and w.exe.casefold() == name)),
                     None)
        if i is None:
            raise ToolError(f'No window "{window}"; call list_windows for ids and app names.')
        w = windows[i]
        note = _covered_note(w, windows[:i], backend.displays())
        return rt.shot_frame(
            w.bounds, detail,
            lambda home, space: (f'window "{w.title}" of {w.app} on display {home}', note))

    def region_shot(display: Target | None, region: list[float], detail: Detail) -> list[Any]:
        if len(region) != 4 or region[2] <= 0 or region[3] <= 0:
            raise ToolError("region must be [x, y, width, height] with a positive width and "
                            "height.")
        if display is None:  # the base the last region came from, else the last display
            display = rt.frame_base if rt.last_target == "frame" else rt.default_target()
        base, _ = rt.space(display)
        x, y, w, h = region
        x0, y0 = max(0.0, x), max(0.0, y)
        x1, y1 = min(float(base.image_width), x + w), min(float(base.image_height), y + h)
        if x1 <= x0 or y1 <= y0:
            raise ToolError(f"region is outside the screenshot; it must overlap "
                            f"{base.image_width}x{base.image_height}.")
        gx0, gy0 = base.to_global(x0, y0)
        gx1, gy1 = base.to_global(x1, y1)

        def describe(home: int, space: ImageSpace) -> tuple[str, str]:
            r = space.region  # what was captured: clipped to the image and the screens
            sx0, sy0 = base.from_global(r.x, r.y)
            sx1, sy1 = base.from_global(r.x + r.width, r.y + r.height)
            shown = (sx0, sy0, sx1 - sx0, sy1 - sy0)
            where = (f"all displays on display {home}" if base.target == "all"
                     else f"display {base.target}")
            label = "region ({},{},{},{}) of ".format(*(round(v) for v in shown)) + where
            clipped = any(abs(a - b) > 0.5 for a, b in zip(shown, region, strict=True))
            return label, "; clipped to what is on screen" if clipped else ""

        return rt.shot_frame(Rect(gx0, gy0, gx1 - gx0, gy1 - gy0), detail, describe,
                             base=base.target if base.target != "frame" else None)

    @tool(action=False)
    def cursor_position() -> str:
        """Where the mouse cursor is, in screenshot coordinates of its display."""
        gx, gy = backend.cursor()
        ds = backend.displays()
        on = _containing(ds, gx, gy)
        if on is None:
            return f"cursor at global ({_n(gx)}, {_n(gy)}), not on any display"
        space = space_for_display(on, layout_fingerprint(ds))
        x, y = space.from_global(gx, gy)
        return f"display {on.index}: ({round(x)}, {round(y)})"

    @tool(action=False)
    def list_windows() -> str:
        """List visible windows with ids and their place in screenshot coordinates."""
        ds = backend.displays()
        fp = layout_fingerprint(ds)
        rows = [f'{w.id} {_app_name(w)} — "{w.title}" {rt.screen_rect(w.bounds, ds, fp)}'
                for w in backend.list_windows()]
        return "\n".join(rows) or "No windows."

    @tool(action=False)
    def clipboard_get() -> str:
        """Read the clipboard text."""
        return backend.clipboard_get()

    recorder = getattr(backend, "record_audio", None)
    if recorder is not None:  # the macOS backend cannot record

        @tool(action=True)  # on Windows the tray icon and the stop hotkey come with control
        def record_audio(
            duration_s: Annotated[float, Field(ge=0.5, le=60.0)] = 5.0,
            source: Literal["system", "mic"] = "system",
            device: str | None = None,
        ) -> str:
            """Record system audio (what is playing on this computer) or the microphone to a
            temporary .wav file. The microphone hears the room and system audio hears calls:
            record only what the user asked for or agreed to. To listen, open the file with your
            file reader if that reads audio; otherwise you know only the level in the answer.
            Only what plays during the call is heard, and your other actions wait until it ends:
            the sound of your own click is over by then. Pauses in system audio are left out.
            device: part of a device's name; the default device if omitted."""
            with control.acting(rt.overlay_display()):
                clip = recorder(duration_s, source, device, check=control.check)
            asked, got = f"{duration_s:.1f}s", f"{clip.duration_s:.1f}s"
            length = got if got == asked else f"{got} of {asked}"
            ch = "mono" if clip.channels == 1 else f"{clip.channels}ch"
            level = "silent" if clip.silent else f"peak {clip.peak:.0%}"
            return (
                f'Recorded {length} ({source}: "{clip.device}", '
                f"{clip.sample_rate} Hz, {ch}, {level}) -> {clip.path}"
            )

    @tool(action=False)
    def ui_tree(
        scope: Literal["window", "app"] = "window",
        interactive_only: bool = True,
        max_elements: int = 300,
    ) -> str:
        """List UI elements of the frontmost app (accessibility tree) with ids and places."""
        elements = backend.ui_tree(scope, interactive_only, max_elements)
        rt.elements = {e.id: e for e in elements}
        ds = backend.displays()
        fp = layout_fingerprint(ds)
        rows = []
        for e in elements:
            row = f'{e.id} {e.role} "{e.name}"'
            row += f' value="{e.value}"' if e.value else ""
            row += "" if e.enabled else " disabled"
            row += " focused" if e.focused else ""
            place = OUT_OF_VIEW if e.hidden else rt.screen_rect(e.bounds, ds, fp)
            rows.append(f"{row} {place}")
        listed = "\n".join(rows) or "No elements."
        note = getattr(elements, "note", "")  # an ElementList that is incomplete says why
        return f"{listed}\n{note}" if note else listed

    @tool(action=False)
    def wait(ms: int, screenshot: bool = True) -> Any:
        """Wait up to 60000 ms (for something to load), then optionally screenshot."""
        if not 0 <= ms <= 60_000:
            raise ToolError("ms must be in 0..60000.")
        control.sleep_until(time.perf_counter() + ms / 1000)
        return rt.done(f"Waited {ms} ms.", None, screenshot)

    @tool(action=False)
    def resume() -> str:
        """Resume after the user stopped you. Call only after the user agreed in chat."""
        control.resume()
        return "Resumed."

    # --- mouse ----------------------------------------------------------------

    @tool(action=True)
    def mouse_move(
        x: float, y: float, display: Target | None = None, duration_ms: Ms = 0,
        screenshot: bool = True,
    ) -> Any:
        """Move the mouse to a point of a screenshot (optionally smoothly over duration_ms)."""
        gx, gy, target, on = rt.point(x, y, display)
        with control.acting(on):
            r = pointer_receiver(backend, gx, gy)
            guard(None, r)
            act.move(gx, gy, duration_ms)
        return rt.done(f"Moved{arrow(r)}.", target, screenshot, on)

    @tool(action=True)
    @doc
    def click(
        x: float | None = None, y: float | None = None, display: Target | None = None,
        button: Button = "left", count: Annotated[int, Field(ge=1, le=3)] = 1,
        modifiers: list[str] | None = None, target: InputTarget = None,
        screenshot: bool = True,
    ) -> Any:
        """Click at a point (or at the cursor). count=2 double-click; modifiers e.g. ["cmd"] on a
        Mac, ["ctrl"] on Windows."""
        mods = parse_combo("+".join(modifiers)).modifiers if modifiers else ()
        _both_or_neither(x, y)
        if x is None or y is None:
            gx, gy, on = rt.cursor_point(press=True)
            space_key: SpaceKey | None = rt.last_target
        else:
            gx, gy, space_key, on = rt.point(x, y, display, press=True)
        with control.acting(on):
            r = pointer_receiver(backend, gx, gy)
            guard(target, r)
            note = bring_forward(backend, control, r, mods)
            act.click(gx, gy, button, count, mods)
        return rt.done(f"Clicked{arrow(r)}{noted(note)}.", space_key, screenshot, on)

    @tool(action=True)
    @doc
    def drag(
        x1: float, y1: float, x2: float, y2: float, display: Target | None = None,
        button: Button = "left", duration_ms: Ms = 300, target: InputTarget = None,
        screenshot: bool = True,
    ) -> Any:
        """Press at (x1, y1), move to (x2, y2) and release."""
        gx1, gy1, space_key, on = rt.point(x1, y1, display, press=True)
        gx2, gy2, _, dropped = rt.point(x2, y2, space_key)  # a drop there is fine: no menu
        with control.acting(on):
            r = pointer_receiver(backend, gx1, gy1)
            guard(target, r)  # only the press: a drop on another app is fine
            if covers(backend, r, gx2, gy2):
                note = ("left it in the background: bringing it to the front would cover the "
                        "drop point")
            else:
                note = bring_forward(backend, control, r, ())
            act.drag((gx1, gy1), (gx2, gy2), button, duration_ms)
        return rt.done(f"Dragged{arrow(r)}{noted(note)}.", space_key, screenshot, dropped)

    @tool(action=True)
    @doc
    def mouse_down(button: Button = "left", target: InputTarget = None) -> str:
        """Press and hold a mouse button at the cursor (auto-released after 30 s idle)."""
        gx, gy, on = rt.cursor_point(press=True)
        with control.acting(on):
            r = pointer_receiver(backend, gx, gy)
            guard(target, r)
            act.mouse_down(button)
        return f"{button} button down{arrow(r)}."

    @tool(action=True)
    def mouse_up(button: Button = "left") -> str:
        """Release a held mouse button."""
        gx, gy, on = rt.cursor_point()
        with control.acting(on):
            r = pointer_receiver(backend, gx, gy)
            act.mouse_up(button)
        return f"{button} button up{arrow(r)}."

    @tool(action=True)
    def mouse_move_relative(dx: int, dy: int) -> str:
        """Move the mouse by a relative amount in device units (camera control in games)."""
        _, _, on = rt.cursor_point()
        with control.acting(on):
            r = front_receiver(backend)
            guard(None, r)
            backend.mouse_move_relative(dx, dy)
        return f"Moved{arrow(r)}."

    @tool(action=True)
    @doc
    def scroll(
        x: float, y: float, direction: Direction, amount: float = 3,
        unit: Literal["lines", "pixels"] = "lines", momentum: bool = False,
        display: Target | None = None, target: InputTarget = None, screenshot: bool = True,
    ) -> Any:
        """Scroll at a point: lines (mouse wheel) or pixels (trackpad-like, optional momentum)."""
        gx, gy, space_key, on = rt.point(x, y, display)
        with control.acting(on):
            r = pointer_receiver(backend, gx, gy)
            guard(target, r)
            act.scroll(gx, gy, direction, amount, unit, momentum)
        return rt.done(f"Scrolled{arrow(r)}.", space_key, screenshot, on)

    # --- keyboard -------------------------------------------------------------

    @tool(action=True)
    @doc
    def type_text(
        text: str, mode: Literal["unicode", "keys"] = "unicode",
        interval_ms: Annotated[int, Field(ge=0, le=1000)] = 0, target: InputTarget = None,
        screenshot: bool = True,
    ) -> Any:
        """Type text. unicode works with any layout; keys presses US-layout keys (games).
        A newline presses Return, which may send or submit; for a line break inside a chat
        or form field press key("shift+enter") instead."""
        _within_a_minute(len(text) * interval_ms)
        with control.acting(rt.overlay_display()):
            r = front_receiver(backend)
            guard(target, r)
            act.type_text(text, mode, interval_ms)
        return rt.done(f"Typed {len(text)} characters{arrow(r)}.", None, screenshot)

    @tool(action=True)
    @doc
    def key(
        combo: str, repeat: Annotated[int, Field(ge=1, le=100)] = 1, hold_ms: Ms = 0,
        target: InputTarget = None, screenshot: bool = True,
    ) -> Any:
        """Press a key combo like "cmd+shift+4" on a Mac, "ctrl+shift+esc" on Windows, "ctrl+c",
        "enter", "f5"."""
        _within_a_minute(repeat * hold_ms)
        with control.acting(rt.overlay_display()):
            r = front_receiver(backend)
            guard(target, r)
            act.press_combo(parse_combo(combo), repeat, hold_ms)
        return rt.done(f"Pressed {combo}{arrow(r)}.", None, screenshot)

    @tool(action=True)
    def key_down(combo: str) -> str:
        """Hold keys down until key_up (auto-released after 30 s without tool calls)."""
        with control.acting(None):
            r = front_receiver(backend)
            guard(None, r)
            act.key_down(parse_combo(combo))
        return f"Holding {combo}{arrow(r)}."

    @tool(action=True)
    def key_up(combo: str) -> str:
        """Release keys held with key_down."""
        with control.acting(None):
            r = front_receiver(backend)
            act.key_up(parse_combo(combo))
        return f"Released {combo}{arrow(r)}."

    # --- gestures and sequences -----------------------------------------------

    @tool(action=True)
    def gesture(
        kind: Literal["pinch", "rotate", "smart_zoom", "swipe", "mission_control",
                      "app_expose", "show_desktop", "next_space", "previous_space"],
        x: float | None = None, y: float | None = None, display: Target | None = None,
        amount: float | None = None, direction: Direction | None = None, fingers: int = 2,
        duration_ms: Ms = 400, screenshot: bool = True,
    ) -> Any:
        """Trackpad gesture at a point (or the cursor). pinch amount: scale change (0.5 = zoom
        in 50%, negative = out); rotate amount: degrees; swipe needs direction. The rest are
        system gestures done with hotkeys. On Windows only pinch (as ctrl+wheel zoom) and the
        system gestures exist (mission_control = Task View, show_desktop, next_space and
        previous_space = virtual desktops); rotate, swipe and smart_zoom are Mac-only."""
        if kind not in ("pinch", "rotate", "smart_zoom", "swipe"):
            combo = backend.system_gesture_combo(kind)
            if combo is None:
                raise ToolError(f"{kind} is not available on this OS.")
            with control.acting(None):
                r = front_receiver(backend)
                guard(None, r)
                act.press_combo(parse_combo(combo))
            return rt.done(f"{kind} done{arrow(r)}.", None, screenshot)
        if kind in ("pinch", "rotate") and amount is None:
            raise ToolError(f"{kind} needs amount.")
        if kind == "swipe" and direction is None:
            raise ToolError("swipe needs direction.")
        _both_or_neither(x, y)
        if x is None or y is None:
            gx, gy, on = rt.cursor_point()
            target: SpaceKey | None = rt.last_target
        else:
            gx, gy, target, on = rt.point(x, y, display)
        with control.acting(on):
            r = pointer_receiver(backend, gx, gy)
            guard(None, r)
            act.gesture(kind, gx, gy, 1.0 if amount is None else amount, duration_ms, fingers,
                        direction)
        return rt.done(f"{kind} done{arrow(r)}.", target, screenshot, on)

    @tool(action=True)
    @doc
    def run_sequence(
        steps: list[dict], target: InputTarget = None, screenshot: bool = True
    ) -> Any:
        """Run timed steps locally in one call (max 60 s). Step actions: key, key_down,
        key_up, type, click, move, mouse_down, mouse_up, move_relative, scroll, wait,
        screenshot. Example: [{"action":"key","combo":"w","hold_ms":500},
        {"action":"wait","ms":100},{"action":"click","x":10,"y":20}]."""
        parsed = parse_steps(steps)
        points: dict[int, tuple[float, float]] = {}
        overlay: int | None = rt.overlay_display()
        for i, s in enumerate(parsed):
            if hasattr(s, "x"):
                gx, gy, _, on = rt.point(s.x, s.y, s.display, press=s.action == "click")
                points[i] = (gx, gy)
                overlay = overlay or on
        index = {id(s): i for i, s in enumerate(parsed)}
        receivers: list[tuple[int, str]] = []
        notes: list[str] = []

        def aim(s: Any, n: int, p: tuple[float, float] | None) -> None:
            """Check the step against the target, raise its window, note who gets it."""
            if s.action not in {*POINTER_STEPS, *KEY_STEPS, "move"}:
                return  # releases, waits: a drop on another app is fine
            if s.action == "move" and not backend.may_block_input:
                return  # a move may go anywhere, and nothing can refuse it here
            if s.action in KEY_STEPS:
                r = front_receiver(backend)
            else:
                r = pointer_receiver(backend, *(p if p is not None else backend.cursor()))
            reason = backend.input_blocked(r)
            if reason is not None:
                ran = ("No step ran" if n == 1 else "Step 1 ran" if n == 2
                       else f"Steps 1–{n - 1} ran")
                raise ToolError(f"Step {n} ({s.action}) was not run: {reason}. {ran}; held "
                                "keys and buttons were released.")
            if s.action == "move":
                return  # a move may go anywhere
            if target is not None:
                try:
                    check_target(backend, str(target), r)
                except WrongTarget as exc:
                    ran = ("No step ran" if n == 1 else "Step 1 ran" if n == 2
                           else f"Steps 1–{n - 1} ran")
                    raise ToolError(f"Step {n} ({s.action}) was not run: {exc}. {ran}; held "
                                    "keys and buttons were released.") from None
            if r is not None:
                receivers.append((n, describe(r)))
            if s.action == "click":
                note = bring_forward(backend, control, r, ())
                if note:
                    notes.append(f"step {n}: {note}")

        def perform(s: Any) -> Any:
            held.touch()
            i = index[id(s)]
            p = points.get(i)
            match s.action:
                case "key":
                    act.press_combo(parse_combo(s.combo), s.repeat, s.hold_ms)
                case "key_down":
                    act.key_down(parse_combo(s.combo))
                case "key_up":
                    act.key_up(parse_combo(s.combo))
                case "type":
                    act.type_text(s.text, s.mode)
                case "click":
                    act.click(p[0], p[1], s.button, s.count)
                case "move":
                    act.move(p[0], p[1], s.duration_ms)
                case "mouse_down":
                    if _under_notch(backend.displays(), *backend.cursor()):
                        raise ToolError(f"The cursor {NOTCH_MESSAGE}; mouse_down was not pressed.")
                    act.mouse_down(s.button)
                case "mouse_up":
                    act.mouse_up(s.button)
                case "move_relative":
                    backend.mouse_move_relative(s.dx, s.dy)
                case "scroll":
                    act.scroll(p[0], p[1], s.direction, s.amount, s.unit)
                case "screenshot":
                    return rt.shot(s.display)
            return None

        with control.acting(overlay):
            shots = execute_sequence(
                parsed, perform, control, control.sleep_until, time.perf_counter,
                prepare=lambda s: aim(s, index[id(s)] + 1, points.get(index[id(s)])))
        flat = [item for shot in shots for item in shot]
        summary = summarize_sequence(len(parsed), receivers, notes)
        result = rt.done(summary, None, screenshot)
        if isinstance(result, str):
            return [result, *flat] if flat else result
        return [result[0], *flat, *result[1:]]

    # --- windows, apps, clipboard, accessibility --------------------------------

    def window_display(window_id: str | None) -> int | None:
        """Index of the display showing a window (None: the frontmost window)."""
        windows = backend.list_windows()
        w = next((w for w in windows if window_id is None or w.id == window_id), None)
        if w is None:
            return None
        on = _containing(backend.displays(), w.bounds.x + w.bounds.width / 2,
                         w.bounds.y + w.bounds.height / 2)
        return on.index if on else None

    @tool(action=True)
    def focus_window(window_id: str | int, screenshot: bool = True) -> Any:
        """Bring a window (id from list_windows) to the front."""
        window_id = str(window_id)  # list_windows prints ids as bare numbers
        on = window_display(window_id)
        with control.acting(on):
            backend.focus_window(window_id)
            came = wait_active(backend, control, window_id)
        message = ("Focused." if came
                   else f"Window {window_id} did not come to the front within 1 s.")
        return rt.done(message, on, screenshot)

    @tool(action=True)
    def launch_app(name: str, screenshot: bool = True) -> Any:
        """Launch or activate an application by name or path; the screenshot shows the
        display of its front window."""
        with control.acting(None):
            backend.launch_app(name)
        return rt.done(f"Launched {name}.", window_display(None), screenshot)

    @tool(action=True)
    def clipboard_set(text: str) -> str:
        """Put text on the clipboard."""
        with control.acting(None):
            backend.clipboard_set(text)
        return f"Clipboard set ({len(text)} characters)."

    @tool(action=True)
    def click_element(element_id: str, screenshot: bool = True) -> Any:
        """Press a UI element by id from ui_tree (falls back to clicking its center)."""
        el = rt.elements.get(element_id)
        on = None
        if el is not None:
            c = _containing(backend.displays(), el.bounds.x + el.bounds.width / 2,
                            el.bounds.y + el.bounds.height / 2)
            on = c.index if c else None
        note = ""
        with control.acting(on):
            r = front_receiver(backend)
            try:
                backend.ui_press(element_id)
            except Unsupported:  # only then: a failed press may still have happened
                if el is None:
                    raise
                if el.hidden or on is None:
                    raise ToolError(
                        f"{element_id} cannot be pressed through Accessibility and is "
                        f"{OUT_OF_VIEW}; scroll it into view, call ui_tree again and retry."
                    ) from None
                cx, cy = el.bounds.x + el.bounds.width / 2, el.bounds.y + el.bounds.height / 2
                if _under_notch(backend.displays(), cx, cy):
                    raise ToolError(f"{element_id} cannot be pressed through Accessibility and "
                                    f"{NOTCH_MESSAGE}.") from None
                r = pointer_receiver(backend, cx, cy)
                note = bring_forward(backend, control, r, ())
                act.click(cx, cy)
        return rt.done(f"Pressed {element_id}{arrow(r)}{noted(note)}.", on, screenshot)

    @tool(action=True)
    def focus_element(element_id: str) -> str:
        """Give keyboard focus to a UI element by id from ui_tree."""
        with control.acting(None):
            backend.ui_focus(element_id)
        return f"Focused {element_id}."

    @tool(action=False)  # never queued behind a running action: it is the way out of one
    def release_all() -> str:
        """Release every held key, mouse button and gamepad."""
        if rt.observer:
            if rt.take_control is None:
                raise ToolError(OBSERVER_MESSAGE)
            return "Released: nothing was held"  # it has not controlled the computer
        released = held.release_all()
        return "Released: " + (", ".join(released) if released else "nothing was held")

    return server, rt
