import inspect

import pytest

from cua.core.backend import Backend
from cua.macos import MacBackend

METHODS = sorted(n for n, v in vars(Backend).items() if callable(v) and not n.startswith("_"))


def _has(obj, name: str) -> bool:
    try:
        inspect.getattr_static(obj, name)
    except AttributeError:
        return False
    return True


def test_the_mac_backend_has_every_backend_method():
    backend = MacBackend()
    assert [n for n in [*METHODS, "platform"] if not _has(backend, n)] == []


def test_a_misspelt_method_is_an_attribute_error_not_unsupported():
    with pytest.raises(AttributeError):
        MacBackend().list_window  # noqa: B018


def test_the_mac_backend_blocks_nothing_and_activates_on_no_click():
    backend = MacBackend()
    assert backend.click_activates is False
    assert backend.may_block_input is False
    assert backend.input_blocked(None) is None
