"""dpi.enable over a fake user32 (runs on the Mac and on Windows)."""

from cua.win import dpi

PMV2 = 0x22  # a context handle as GetThreadDpiAwarenessContext returns it, not the -4 constant
SYSTEM_AWARE = 0x11


def fake_user32(fake_dll, set_ok: bool, thread_context: int):
    calls = []
    fake_dll(
        "user32",
        SetProcessDpiAwarenessContext=lambda context: calls.append(context) or int(set_ok),
        GetThreadDpiAwarenessContext=lambda: thread_context,
        AreDpiAwarenessContextsEqual=lambda a, b: int(
            {a, b} <= {PMV2, dpi.PER_MONITOR_AWARE_V2}),
    )
    return calls


def test_enable_turns_on_per_monitor_v2(fake_dll):
    calls = fake_user32(fake_dll, set_ok=True, thread_context=SYSTEM_AWARE)
    assert dpi.enable() is True
    assert calls == [dpi.PER_MONITOR_AWARE_V2]


def test_enable_is_true_when_per_monitor_v2_was_already_set(fake_dll):
    fake_user32(fake_dll, set_ok=False, thread_context=PMV2)  # refused: set before
    assert dpi.enable() is True


def test_enable_is_false_when_another_awareness_was_already_set(fake_dll):
    fake_user32(fake_dll, set_ok=False, thread_context=SYSTEM_AWARE)  # e.g. by a manifest
    assert dpi.enable() is False
    assert dpi.is_per_monitor_v2() is False
