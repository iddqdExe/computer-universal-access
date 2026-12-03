from types import SimpleNamespace

import pytest

import cua.main as entry
from cua.fake import FakeBackend


class MacLikeFake(FakeBackend):
    platform = "darwin"


class StubLock:
    granted = True

    def __init__(self, path):
        pass

    def acquire(self) -> bool:
        return self.granted

    def release(self) -> None:
        pass


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Runs main() with a mac-like fake backend; returns which loop it started."""
    monkeypatch.setenv("CUA_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(entry, "_make_backend", MacLikeFake)
    monkeypatch.setattr(entry, "InstanceLock", StubLock)
    monkeypatch.setattr(entry, "watch_sigterm", lambda on_term: None)
    loops: list[str] = []
    monkeypatch.setattr(entry, "_run_with_appkit", lambda *a: loops.append("appkit"))
    real_build = entry.build_server

    def build(*args, **kwargs):
        _, rt = real_build(*args, **kwargs)
        return SimpleNamespace(run=lambda: loops.append("stdio")), rt

    monkeypatch.setattr(entry, "build_server", build)

    def run(controls: bool) -> list[str]:
        monkeypatch.setattr(StubLock, "granted", controls)
        entry.main()
        return loops

    return run


def test_the_controlling_server_shows_the_status_item_and_hotkey(started):
    assert started(controls=True) == ["appkit"]


def test_a_view_only_server_shows_no_status_item(started):
    assert started(controls=False) == ["stdio"]
