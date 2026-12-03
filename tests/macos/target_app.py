"""A tiny AppKit app run as a separate process for cross-process tests.

It shows one window with a button, prints "ready" once on screen and
"pressed" on every press of the button. A second button fades the window from
white to dark grey over ANIMATION_S, printing "animating" and "animated". A third
one turns it dark grey at once, but only DELAY_S after the press, printing "scheduled"
and "changed". Its menu bar has two menus, "Alpha" and "Beta", for menu-tracking tests.
"""

from __future__ import annotations

import objc
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyRegular,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSObject,
    NSScreen,
    NSTimer,
    NSWindow,
    NSWindowStyleMaskTitled,
)

TITLE = "cua-target-app"
BUTTON_TITLE = "Target Button"
ANIMATE_TITLE = "Animate"
ANIMATION_STEPS = 16
ANIMATION_S = 0.8
DELAY_TITLE = "Later"
DELAY_S = 0.5  # like a window that opens a moment after a shortcut
MENUS = {"Alpha": ["One", "Two"], "Beta": ["Three", "Four"]}


class _Target(NSObject):
    def init(self):
        self = objc.super(_Target, self).init()
        if self is None:
            return None
        self.window = None
        self.ticks = 0
        return self

    def pressed_(self, sender):
        print("pressed", flush=True)

    def animate_(self, sender):
        print("animating", flush=True)
        self.ticks = 0
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            ANIMATION_S / ANIMATION_STEPS, self, "tick:", None, True)

    def later_(self, sender):
        print("scheduled", flush=True)
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            DELAY_S, self, "change:", None, False)

    def change_(self, timer):
        self.window.setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.2, 1.0))
        print("changed", flush=True)

    def tick_(self, timer):
        self.ticks += 1
        white = 1.0 - 0.8 * self.ticks / ANIMATION_STEPS
        self.window.setBackgroundColor_(NSColor.colorWithWhite_alpha_(white, 1.0))
        if self.ticks >= ANIMATION_STEPS:
            timer.invalidate()
            print("animated", flush=True)


def _main_menu():
    bar = NSMenu.alloc().init()
    for title, items in (("cua-target", []), *MENUS.items()):
        holder = NSMenuItem.alloc().init()
        menu = NSMenu.alloc().initWithTitle_(title)
        for name in items:
            menu.addItemWithTitle_action_keyEquivalent_(name, "noop:", "")
        holder.setSubmenu_(menu)
        bar.addItem_(holder)
    return bar


def main() -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    app.setMainMenu_(_main_menu())
    frame = NSScreen.mainScreen().frame()
    w, h = 400, 200
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(frame.origin.x + (frame.size.width - w) / 2,
                   frame.origin.y + (frame.size.height - h) / 2, w, h),
        NSWindowStyleMaskTitled, NSBackingStoreBuffered, False,
    )
    window.setTitle_(TITLE)
    target = _Target.alloc().init()
    button = NSButton.alloc().initWithFrame_(NSMakeRect(100, 80, 200, 40))
    button.setTitle_(BUTTON_TITLE)
    button.setTarget_(target)
    button.setAction_("pressed:")
    window.contentView().addSubview_(button)
    window.setBackgroundColor_(NSColor.whiteColor())
    target.window = window
    animate = NSButton.alloc().initWithFrame_(NSMakeRect(100, 30, 200, 40))
    animate.setTitle_(ANIMATE_TITLE)
    animate.setTarget_(target)
    animate.setAction_("animate:")
    window.contentView().addSubview_(animate)
    later = NSButton.alloc().initWithFrame_(NSMakeRect(100, 130, 200, 40))
    later.setTitle_(DELAY_TITLE)
    later.setTarget_(target)
    later.setAction_("later:")
    window.contentView().addSubview_(later)
    window.makeKeyAndOrderFront_(None)
    app.finishLaunching()
    print("ready", flush=True)
    app.run()


if __name__ == "__main__":
    main()
