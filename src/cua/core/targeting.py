"""Where input goes: the receiver of an action, the target check, and raising a window first.

A click on a window that is not active only activates it on macOS, so a press there first
brings the window to the front. Nothing here talks to the OS directly: all of it goes
through the backend.
"""

from __future__ import annotations

import time

from .backend import AppWindow, Backend, BackendError
from .control import Control
from .geometry import Rect

RAISE_WAIT_S = 1.0  # longest wait for a raised window to become active
POLL_S = 0.05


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


def _inside(inner: Rect, outer: Rect) -> bool:
    return (outer.x <= inner.x and outer.y <= inner.y
            and inner.x + inner.width <= outer.x + outer.width
            and inner.y + inner.height <= outer.y + outer.height)


def check_target(backend: Backend, target: str, r: AppWindow | None) -> None:
    """target: an app name (any case) or a window id from list_windows. A window takes its own
    menus and pop-ups (same app, another layer) and sheets (same app, inside the window)."""
    if target.isdigit():
        tw = next((w for w in backend.list_windows() if w.id == target), None)
        if tw is None:
            raise WrongTarget(f"window {target} is not on screen (call list_windows)")
        w = r.window if r is not None else None
        if w is not None and (w.id == tw.id or (w.pid == tw.pid and (
                w.layer != 0 or _inside(w.bounds, tw.bounds)))):
            return
    elif r is not None and r.app.casefold() == target.casefold():
        return
    raise WrongTarget(f'it would go to {describe(r)}, not to the target "{target}"')


def _active(backend: Backend, window_id: str) -> bool:
    front = backend.front_window()
    return front is not None and front.window is not None and front.window.id == window_id


def bring_forward(
    backend: Backend, control: Control, r: AppWindow | None, modifiers: tuple[str, ...]
) -> str:
    """Raise the ordinary window about to be pressed unless it is active; a note, or "".

    Never fails the press: if raising fails or takes too long, the note says so. A cmd-click
    presses a window without activating it, so it raises nothing.
    """
    w = r.window if r is not None else None
    if w is None or w.layer != 0 or "cmd" in modifiers or _active(backend, w.id):
        return ""
    try:
        backend.focus_window(w.id)
    except BackendError as exc:
        return f"could not bring it to the front first: {exc}"
    deadline = time.monotonic() + RAISE_WAIT_S
    while not _active(backend, w.id):
        if time.monotonic() >= deadline:
            return "it did not come to the front within 1 s; the click may only have activated it"
        control.sleep(POLL_S)  # wakes and raises at once on stop or cancel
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
