"""Bringing an app or a window forward when the usual calls are missing or miss."""

from types import SimpleNamespace

from cua.macos import apps, windows


def fake_app(calls):
    return SimpleNamespace(activateWithOptions_=lambda o: calls.append(("activate", o)))


def test_activate_app_falls_back_when_the_carbon_calls_are_gone(monkeypatch):
    calls: list = []
    monkeypatch.setattr(apps, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: fake_app(calls)))
    monkeypatch.setattr(apps, "ApplicationServices", SimpleNamespace())
    monkeypatch.setattr(apps, "AXUIElementCreateApplication", lambda pid: ("ax", pid))
    monkeypatch.setattr(apps, "AXUIElementSetAttributeValue",
                        lambda el, attr, v: calls.append(("ax", el, attr, v)))
    apps.activate_app(123)
    assert calls == [("activate", 0), ("ax", ("ax", 123), apps.kAXFrontmostAttribute, True)]


def test_activate_app_uses_the_front_window_only_call_when_it_is_there(monkeypatch):
    calls: list = []
    monkeypatch.setattr(apps, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: fake_app(calls)))
    monkeypatch.setattr(apps, "ApplicationServices", SimpleNamespace(
        GetProcessForPID=lambda pid, _: (0, ("psn", pid)),
        SetFrontProcessWithOptions=lambda psn, opt: calls.append(("front", psn, opt)) or 0,
        kSetFrontProcessFrontWindowOnly=1))
    apps.activate_app(123)
    assert calls == [("front", ("psn", 123), 1)]


def test_focus_window_still_brings_the_app_forward_when_accessibility_misses(monkeypatch):
    info = {"kCGWindowOwnerName": "Game", "kCGWindowOwnerPID": 321, "kCGWindowName": "Level",
            "kCGWindowLayer": 0, "kCGWindowAlpha": 1.0, "kCGWindowNumber": 77,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 800, "Height": 600}}
    activated: list = []
    monkeypatch.setattr(windows.Quartz, "CGWindowListCopyWindowInfo", lambda opt, wid: [info])
    monkeypatch.setattr(windows, "NSRunningApplication", SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: object()))
    monkeypatch.setattr(windows, "_find_ax_window", lambda pid, title, x, y: None)
    monkeypatch.setattr(windows.apps, "activate_app", activated.append)
    windows.focus_window("77")
    assert activated == [321]
