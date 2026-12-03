"""Menu bar status item, the "Claude is in control" frame and the stop hotkey.

Everything here runs on the main thread (the AppKit event loop); on_state may be
called from any thread and hops to the main thread with AppHelper.callAfter.
"""

from __future__ import annotations

from typing import Any

import objc
from AppKit import (
    NSApplication,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSEvent,
    NSEventMaskKeyDown,
    NSEventModifierFlagCommand,
    NSEventModifierFlagControl,
    NSEventModifierFlagFunction,
    NSEventModifierFlagOption,
    NSEventModifierFlagShift,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSObject,
    NSScreen,
    NSScreenSaverWindowLevel,
    NSStatusBar,
    NSString,
    NSVariableStatusItemLength,
    NSView,
    NSWindow,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
)
from PyObjCTools import AppHelper

from ..config import Settings
from ..core.control import Control, State
from ..core.keys import Combo, parse_combo
from .keymap import KEYCODES

SYMBOLS: dict[str, str] = {"idle": "◌", "active": "●", "stopped": "■"}
STATUS_TEXT: dict[str, str] = {
    "idle": "Ожидание", "active": "Claude управляет", "stopped": "Остановлено",
}
HIDE_DELAY_S = 1.5
BORDER_WIDTH = 4.0
_ORANGE = (1.0, 0x8A / 255, 0.0)

_NS_MODIFIERS: dict[str, int] = {
    "cmd": NSEventModifierFlagCommand,
    "ctrl": NSEventModifierFlagControl,
    "alt": NSEventModifierFlagOption,
    "shift": NSEventModifierFlagShift,
    "fn": NSEventModifierFlagFunction,
}
_MODIFIER_SYMBOLS = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘", "fn": "fn "}
_KEY_SYMBOLS = {"esc": "⎋", "enter": "↩", "tab": "⇥", "space": "␣", "backspace": "⌫"}


def hotkey_label(combo: Combo) -> str:
    """ctrl+alt+esc -> ⌃⌥⎋ (modifiers in the order macOS menus show them)."""
    mods = "".join(_MODIFIER_SYMBOLS[m] for m in ("fn", "ctrl", "alt", "shift", "cmd")
                   if m in combo.modifiers)
    key = combo.key or ""
    return mods + _KEY_SYMBOLS.get(key, key.upper())


def _orange(alpha: float = 1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(*_ORANGE, alpha)


class _OverlayView(NSView):
    """Orange frame around the screen with a label under the menu bar on the right."""

    def initWithFrame_label_top_(self, frame, label, top_inset):
        self = objc.super(_OverlayView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.label = label
        self.top_inset = top_inset
        return self

    def drawRect_(self, rect):
        bounds = self.bounds()
        _orange().setStroke()
        inset = BORDER_WIDTH / 2
        path = NSBezierPath.bezierPathWithRect_(NSMakeRect(
            inset, inset, bounds.size.width - BORDER_WIDTH, bounds.size.height - BORDER_WIDTH))
        path.setLineWidth_(BORDER_WIDTH)
        path.stroke()

        attrs = {
            NSFontAttributeName: NSFont.boldSystemFontOfSize_(13),
            NSForegroundColorAttributeName: NSColor.whiteColor(),
        }
        text = NSString.stringWithString_(self.label)
        size = text.sizeWithAttributes_(attrs)
        w, h = size.width + 20, size.height + 8
        x = bounds.size.width - w - 16
        y = bounds.size.height - self.top_inset - h - 8
        _orange(0.92).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x, y, w, h), 6, 6).fill()
        text.drawAtPoint_withAttributes_((x + 10, y + 4), attrs)


class _MenuTarget(NSObject):
    def initWithUI_(self, ui):
        self = objc.super(_MenuTarget, self).init()
        if self is None:
            return None
        self.ui = ui
        return self

    def menuStop_(self, sender):
        self.ui.menuStop_(sender)

    def menuResume_(self, sender):
        self.ui.menuResume_(sender)

    def menuCheck_(self, sender):
        self.ui.menuCheck_(sender)


class MacUI:
    def __init__(self, control: Control, settings: Settings, backend: Any) -> None:
        self.control = control
        self.settings = settings
        self.backend = backend
        self._combo = parse_combo(settings.hotkey)
        self._label = hotkey_label(self._combo)
        self._overlays: dict[str, Any] = {}  # Display.id -> overlay window
        self._hide_generation = 0
        self._monitors: list[Any] = []
        self._item: Any = None
        self._target: Any = None
        self._state_item: Any = None
        self._resume_item: Any = None

    # --- lifecycle (main thread) --------------------------------------------------

    def start(self) -> None:
        NSApplication.sharedApplication()
        self._target = _MenuTarget.alloc().initWithUI_(self)
        self._item = NSStatusBar.systemStatusBar().statusItemWithLength_(
            NSVariableStatusItemLength)
        self._item.setMenu_(self._build_menu())
        self._apply(self.control.state, None)
        self._install_hotkey()

    def stop(self) -> None:
        for monitor in self._monitors:
            NSEvent.removeMonitor_(monitor)
        self._monitors.clear()
        for window in self._overlays.values():
            window.orderOut_(None)
            window.close()
        self._overlays.clear()
        if self._item is not None:
            NSStatusBar.systemStatusBar().removeStatusItem_(self._item)
            self._item = None

    def _build_menu(self):
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        self._state_item = menu.addItemWithTitle_action_keyEquivalent_("", None, "")
        self._state_item.setEnabled_(False)
        menu.addItem_(NSMenuItem.separatorItem())
        for title, action in (
            (f"Остановить ({self._label})", "menuStop:"),
            ("Продолжить", "menuResume:"),
            ("Проверить права…", "menuCheck:"),
        ):
            item = menu.addItemWithTitle_action_keyEquivalent_(title, action, "")
            item.setTarget_(self._target)
            if action == "menuResume:":
                self._resume_item = item
        return menu

    # --- state --------------------------------------------------------------------

    def on_state(self, state: State, display: int | None) -> None:
        AppHelper.callAfter(self._apply, state, display)

    def _apply(self, state: State, display: int | None) -> None:
        if self._item is None:
            return
        self._item.button().setTitle_(SYMBOLS[state])
        self._state_item.setTitle_(STATUS_TEXT[state])
        self._resume_item.setEnabled_(state == "stopped")
        self._hide_generation += 1
        if state == "active":
            self._show(display)
        elif state == "idle":
            AppHelper.callLater(HIDE_DELAY_S, self._hide_if_still, self._hide_generation)
        else:
            self._hide_all()

    def _hide_if_still(self, generation: int) -> None:
        if generation == self._hide_generation:
            self._hide_all()

    def _hide_all(self) -> None:
        for window in self._overlays.values():
            window.orderOut_(None)

    # --- overlay ------------------------------------------------------------------

    def _screens(self) -> dict[str, Any]:
        """NSScreens by Display.id (the CGDirectDisplayID as a string)."""
        return {str(int(s.deviceDescription()["NSScreenNumber"])): s for s in NSScreen.screens()}

    def _show(self, display: int | None) -> None:
        screens = self._screens()
        targets = {d.id for d in self.backend.displays() if display is None or d.index == display}
        for display_id, window in self._overlays.items():
            if display_id not in targets:
                window.orderOut_(None)
        for display_id in targets:
            screen = screens.get(display_id)
            if screen is None:
                continue
            window = self._overlays.get(display_id)
            if window is None or window.frame() != screen.frame():
                if window is not None:
                    window.close()
                window = self._overlays[display_id] = self._make_overlay(screen)
            window.orderFrontRegardless()

    def _make_overlay(self, screen):
        frame = screen.frame()
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
        window.setFrame_display_(frame, False)
        window.setReleasedWhenClosed_(False)
        window.setOpaque_(False)
        window.setBackgroundColor_(NSColor.clearColor())
        window.setHasShadow_(False)
        window.setIgnoresMouseEvents_(True)
        window.setLevel_(NSScreenSaverWindowLevel)
        window.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorStationary
        )
        visible = screen.visibleFrame()
        top_inset = (frame.origin.y + frame.size.height) - (visible.origin.y + visible.size.height)
        view = _OverlayView.alloc().initWithFrame_label_top_(
            NSMakeRect(0, 0, frame.size.width, frame.size.height),
            f"● Claude управляет · {self._label} — остановить",
            top_inset,
        )
        window.setContentView_(view)
        return window

    # --- hotkey -------------------------------------------------------------------

    def _matches(self, event) -> bool:
        if event.keyCode() != KEYCODES.get(self._combo.key or ""):
            return False
        relevant = (NSEventModifierFlagCommand | NSEventModifierFlagControl
                    | NSEventModifierFlagOption | NSEventModifierFlagShift)
        if "fn" in self._combo.modifiers:
            relevant |= NSEventModifierFlagFunction
        wanted = 0
        for m in self._combo.modifiers:
            wanted |= _NS_MODIFIERS[m]
        return (event.modifierFlags() & relevant) == wanted

    def _install_hotkey(self) -> None:
        def global_handler(event) -> None:
            if self._matches(event):
                self.control.stop("hotkey")

        def local_handler(event):
            if self._matches(event):
                self.control.stop("hotkey")
                return None  # swallow it inside our own app
            return event

        self._monitors.append(
            NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
                NSEventMaskKeyDown, global_handler))
        self._monitors.append(
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                NSEventMaskKeyDown, local_handler))

    # --- menu actions and test hooks -------------------------------------------------

    def menuStop_(self, sender) -> None:
        self.control.stop("menu")

    def menuResume_(self, sender) -> None:
        self.control.resume()

    def menuCheck_(self, sender) -> None:
        for name, granted in self.backend.permissions().items():
            if not granted:
                self.backend.open_permission_settings(name)

    def overlay_visible(self, display: int) -> bool:
        ids = [d.id for d in self.backend.displays() if d.index == display]
        window = self._overlays.get(ids[0]) if ids else None
        return bool(window is not None and window.isVisible())

    def status_symbol(self) -> str:
        return "" if self._item is None else str(self._item.button().title())

    def resume_enabled(self) -> bool:
        return bool(self._resume_item is not None and self._resume_item.isEnabled())
