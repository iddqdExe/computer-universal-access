"""A tiny AppKit app run as a separate process for cross-process tests.

It shows one window with a button, prints "ready" once on screen and
"pressed" on every press of the button.
"""

from __future__ import annotations

import objc
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyRegular,
    NSBackingStoreBuffered,
    NSButton,
    NSMakeRect,
    NSObject,
    NSScreen,
    NSWindow,
    NSWindowStyleMaskTitled,
)

TITLE = "cua-target-app"
BUTTON_TITLE = "Target Button"


class _Target(NSObject):
    def init(self):
        return objc.super(_Target, self).init()

    def pressed_(self, sender):
        print("pressed", flush=True)


def main() -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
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
    window.makeKeyAndOrderFront_(None)
    app.finishLaunching()
    print("ready", flush=True)
    app.run()


if __name__ == "__main__":
    main()
