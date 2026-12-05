"""Where input goes: the receiver of an action, the target check, and raising a window first.

A click on a window that is not active only activates it on macOS, so a press there first
brings the window to the front. Nothing here talks to the OS directly: all of it goes
through the backend.
"""

from __future__ import annotations

import time
from collections.abc import Sequence

from .backend import AppWindow, Backend, BackendError, WindowInfo, is_helper
from .control import Control

RAISE_WAIT_S = 1.0  # longest wait for a raised window to become active
POLL_S = 0.05
SHEET_CENTRE_TOLERANCE = 2.0  # points: a sheet is centred on its window
SHEET_TOP_MAX = 250.0  # points: a sheet hangs below its window's title bar and toolbar


class WrongTarget(Exception):
    """The input would reach something other than the target; nothing was sent."""


def describe(r: AppWindow | None) -> str:
    if r is None:
        return "an unknown app"
    if r.window is None:
        return f"{r.app} (no window)"
    return f'{r.app} "{r.window.title}"' if r.window.title else r.app


def arrow(r: AppWindow | None) -> str:
    return f" → {describe(r)}" if r is not None else ""


def front_receiver(backend: Backend) -> AppWindow | None:
    return backend.front_window()


def pointer_receiver(backend: Backend, gx: float, gy: float) -> AppWindow | None:
    """The window under the point; over the menu bar (or no app window), the app in front."""
    w = backend.window_at(gx, gy)
    if w is None:
        return front_receiver(backend)
    return AppWindow(w.pid, w.app, w)


def _sheet_of(w: WindowInfo, tw: WindowInfo) -> bool:
    """Shaped like a sheet of tw: centred on it, its top edge a little below tw's top. A sheet
    may have a title ("Save") and may be wider or taller than a small window, so neither the
    title nor lying inside the window decides it."""
    centre, target_centre = w.bounds.x + w.bounds.width / 2, tw.bounds.x + tw.bounds.width / 2
    return (abs(centre - target_centre) <= SHEET_CENTRE_TOLERANCE
            and 0 <= w.bounds.y - tw.bounds.y <= SHEET_TOP_MAX)


def _popup_of(w: WindowInfo, tw: WindowInfo, windows: Sequence[WindowInfo]) -> bool:
    """An untitled ordinary window over tw with no titled window of the app between them
    (windows: front to back), such as Chrome's address bar suggestions, a tab's hover card or
    a link's tooltip; an untitled sheet of another window over tw is not. Only while titles
    can be read (tw has one): without Screen Recording permission every title is empty."""
    if w.title or not tw.title or not w.bounds.overlaps(tw.bounds):
        return False
    ids = [o.id for o in windows]
    if w.id not in ids or tw.id not in ids or ids.index(w.id) > ids.index(tw.id):
        return False
    between = windows[ids.index(w.id) + 1:ids.index(tw.id)]
    return not any(o.pid == tw.pid and o.layer == 0 and o.title for o in between)


def part_of(w: WindowInfo, tw: WindowInfo, windows: Sequence[WindowInfo]) -> bool:
    """w is tw itself, one of its app's menus and pop-ups (above ordinary windows, or untitled
    right over it), its sheet or a tiny helper window over it (an autocorrect bubble); never
    the app's desktop (below them) or another window of the app. windows: the on-screen
    windows, front to back, that w and tw are among."""
    if w.id == tw.id:
        return True
    if w.pid != tw.pid:
        return False
    if w.layer != 0:
        return w.layer > 0
    return (_sheet_of(w, tw) or (is_helper(w) and w.bounds.overlaps(tw.bounds))
            or _popup_of(w, tw, windows))


def check_target(backend: Backend, target: str, r: AppWindow | None) -> None:
    """target: an app name (any case) or a window id from list_windows. A window takes its own
    menus, pop-ups and sheets."""
    if target.isdigit():
        windows = backend.list_windows()
        tw = next((w for w in windows if w.id == target), None)
        if tw is None:
            raise WrongTarget(f"window {target} is not on screen (call list_windows)")
        w = r.window if r is not None else None
        if w is not None and part_of(w, tw, windows):
            return
    elif r is not None and r.app.casefold() == target.casefold():
        return
    raise WrongTarget(f'it would go to {describe(r)}, not to the target "{target}"')


def _active(backend: Backend, window_id: str) -> bool:
    """The window is the active one, or a part of it (a sheet, a pop-up) is on top of it."""
    front = backend.front_window()
    if front is None or front.window is None:
        return False
    if front.window.id == window_id:
        return True
    windows = backend.list_windows()
    tw = next((w for w in windows if w.id == window_id), None)
    return tw is not None and part_of(front.window, tw, windows)


def wait_active(backend: Backend, control: Control, window_id: str) -> bool:
    """Wait up to RAISE_WAIT_S for the window to become the active one; whether it did."""
    deadline = time.monotonic() + RAISE_WAIT_S
    while not _active(backend, window_id):
        if time.monotonic() >= deadline:
            return False
        control.sleep(POLL_S)  # wakes and raises at once on stop or cancel
    return True


def covers(backend: Backend, r: AppWindow | None, gx: float, gy: float) -> bool:
    """Bringing r's ordinary window to the front would cover the point: it lies in the window's
    frame, under another ordinary window (or the desktop). Menus, panels and the Dock stay on
    top of it anyway."""
    w = r.window if r is not None else None
    if w is None or w.layer != 0 or not w.bounds.contains(gx, gy):
        return False
    other = backend.window_at(gx, gy)
    return other is not None and other.id != w.id and other.layer <= 0


def bring_forward(
    backend: Backend, control: Control, r: AppWindow | None, modifiers: tuple[str, ...]
) -> str:
    """Raise the ordinary window about to be pressed unless it is active; a note, or "".

    Never fails the press: if raising fails or takes too long, the note says so. A cmd-click
    presses a window without activating it, so it raises nothing.
    """
    w = r.window if r is not None else None
    if (w is None or w.layer != 0 or is_helper(w) or "cmd" in modifiers
            or _active(backend, w.id)):
        return ""
    try:
        backend.focus_window(w.id)
    except BackendError as exc:
        return f"could not bring it to the front first: {exc}"
    if not wait_active(backend, control, w.id):
        return "it did not come to the front within 1 s; the click may only have activated it"
    return "brought it to the front first"


def summarize_sequence(count: int, receivers: list[tuple[int, str]], notes: list[str]) -> str:
    """First line of a run_sequence result: where its input went, then the notes."""
    runs: list[tuple[int, int, str]] = []
    for step, who in receivers:
        if runs and runs[-1][2] == who:
            runs[-1] = (runs[-1][0], step, who)
        else:
            runs.append((step, step, who))
    text = f"Sequence done ({count} steps)"
    if len(runs) == 1:
        text += f" → {runs[0][2]}"
    elif runs:
        text += "; input went to " + ", ".join(
            f"step {a} → {who}" if a == b else f"steps {a}–{b} → {who}" for a, b, who in runs)
    if notes:
        text += "; " + "; ".join(notes)
    return text + "."
