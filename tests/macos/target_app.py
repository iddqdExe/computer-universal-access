"""A tiny AppKit app run as a separate process for cross-process tests.

It shows one window with a button, prints "ready" once on screen and
"pressed" on every press of the button. With --windows N it shows N windows titled
"<title> 1".."<title> N" in a cascade, whose buttons print "pressed 1".."pressed N";
--title names them and --dx moves the first window right of the screen centre.
A second button fades the window from white to dark grey over ANIMATION_S, printing
"animating" and "animated". A plain area right of the buttons prints "clicked" ("clicked k")
on a mouse down; like a Finder list it takes no first click in an inactive window. A third
one turns it dark grey at once, but only DELAY_S after the press, printing "scheduled"
and "changed". Its menu bar has two menus, "Alpha" and "Beta", for menu-tracking tests.
With --popup the window also has a pop-up button of POPUP_ITEMS items, whose menu reaches
far below the window; choosing an item prints "chose <item>".
"""

from __future__ import annotations

import argparse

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
    NSPopUpButton,
    NSScreen,
    NSTimer,
    NSView,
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
PAD = (310, 80, 80, 40)  # x, y (from the bottom), width, height in the 400x200 content
POPUP_ITEMS = [f"Item {k}" for k in range(1, 21)]


class _Target(NSObject):
    def init(self):
        self = objc.super(_Target, self).init()
        if self is None:
            return None
        self.window = None
        self.ticks = 0
        self.label = "pressed"
        return self

    def pressed_(self, sender):
        print(self.label, flush=True)

    def chose_(self, sender):
        print(f"chose {sender.titleOfSelectedItem()}", flush=True)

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


class _Pad(NSView):
    """Takes no first mouse (the NSView default): a click while inactive only activates."""

    def mouseDown_(self, event):
        print(self.label, flush=True)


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


def _button(window, title, target, action, y) -> None:
    button = NSButton.alloc().initWithFrame_(NSMakeRect(100, y, 200, 40))
    button.setTitle_(title)
    button.setTarget_(target)
    button.setAction_(action)
    window.contentView().addSubview_(button)


def _popup(window, target) -> None:
    popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(310, 140, 80, 26), False)
    popup.addItemsWithTitles_(POPUP_ITEMS)
    popup.setTarget_(target)
    popup.setAction_("chose:")
    window.contentView().addSubview_(popup)


def _window(title: str, x: float, y: float, label: str, popup: bool = False):
    w, h = 400, 200
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, y, w, h), NSWindowStyleMaskTitled, NSBackingStoreBuffered, False,
    )
    window.setTitle_(title)
    target = _Target.alloc().init()
    target.label = label
    _button(window, BUTTON_TITLE, target, "pressed:", 80)
    window.setBackgroundColor_(NSColor.whiteColor())
    target.window = window
    _button(window, ANIMATE_TITLE, target, "animate:", 30)
    _button(window, DELAY_TITLE, target, "later:", 130)
    pad = _Pad.alloc().initWithFrame_(NSMakeRect(PAD[0], PAD[1], PAD[2], PAD[3]))
    pad.label = label.replace("pressed", "clicked")
    window.contentView().addSubview_(pad)
    if popup:
        _popup(window, target)
    window.makeKeyAndOrderFront_(None)
    return window, target


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", default=TITLE)
    parser.add_argument("--windows", type=int, default=1)
    parser.add_argument("--dx", type=float, default=0.0)
    parser.add_argument("--popup", action="store_true")
    args = parser.parse_args()
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    app.setMainMenu_(_main_menu())
    frame = NSScreen.mainScreen().frame()
    x = frame.origin.x + (frame.size.width - 400) / 2 + args.dx
    y = frame.origin.y + (frame.size.height - 200) / 2
    keep = []  # the windows' targets must outlive this function
    for k in range(1, args.windows + 1):
        single = args.windows == 1
        keep.append(_window(args.title if single else f"{args.title} {k}",
                            x + 40 * (k - 1), y - 40 * (k - 1),
                            "pressed" if single else f"pressed {k}", args.popup))
    app.finishLaunching()
    print("ready", flush=True)
    app.run()


if __name__ == "__main__":
    main()
