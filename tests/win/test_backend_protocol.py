"""WinBackend has everything the Backend protocol names (without creating one: that needs
Windows)."""

import inspect

from cua.core.backend import Backend
from cua.win import WinBackend

METHODS = sorted(n for n, v in vars(Backend).items() if callable(v) and not n.startswith("_"))


def _has(obj, name: str) -> bool:
    try:
        inspect.getattr_static(obj, name)
    except AttributeError:
        return False
    return True


def test_the_win_backend_has_every_backend_method():
    # mouse_move etc. are bound in __init__; their names are in this list too
    bound_in_init = {"mouse_move", "mouse_button", "mouse_move_relative", "key", "type_unicode",
                     "scroll", "keep_awake"}
    missing = [n for n in METHODS if n not in bound_in_init and not _has(WinBackend, n)]
    assert missing == []
    assert _has(WinBackend, "platform")
    assert _has(WinBackend, "record_audio")  # not in the protocol: Windows only
    init = inspect.getsource(WinBackend.__init__)
    assert [n for n in bound_in_init if f"self.{n} =" not in init] == []
