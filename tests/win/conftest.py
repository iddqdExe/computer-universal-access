import tempfile
import types

import pytest

from cua.win import api


@pytest.fixture
def fake_dll(monkeypatch):
    """Factory: fake_dll("user32", IsWindow=lambda hwnd: 1) makes api.user32 a stand-in with just
    these functions for the test, and returns it.

    It is set in vars(api): monkeypatch.setattr and hasattr go through api.__getattr__, which
    loads the real DLL (BackendError off Windows). Undo restores a DLL already loaded."""

    def install(name: str, **functions):
        if name not in api._PROTOTYPES:
            raise ValueError(f"{name!r} is not a DLL of cua.win.api")
        fake = types.SimpleNamespace(**functions)
        monkeypatch.setitem(vars(api), name, fake)
        return fake

    return install


@pytest.fixture(autouse=True)
def private_tempdir(monkeypatch, tmp_path):
    """Input records the keys it holds in the temp folder; no test writes to the real one."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
