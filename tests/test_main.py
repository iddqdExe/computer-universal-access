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


def test_sigterm_leaves_the_sleep_hold_to_the_os(monkeypatch, tmp_path):
    """os._exit ends the hold with the process; taking its lock in the handler could deadlock."""
    monkeypatch.setenv("CUA_LOG_DIR", str(tmp_path))
    backend = MacLikeFake()
    monkeypatch.setattr(entry, "_make_backend", lambda: backend)
    monkeypatch.setattr(entry, "InstanceLock", StubLock)
    handlers: list = []
    monkeypatch.setattr(entry, "watch_sigterm", handlers.append)
    monkeypatch.setattr(entry, "sys", SimpleNamespace(platform="darwin"))  # watched off Windows

    class Exited(BaseException):
        pass

    holds_at_exit: list[list[bool]] = []

    def exit_now(code):
        holds_at_exit.append(list(backend.awake))
        raise Exited

    monkeypatch.setattr(entry.os, "_exit", exit_now)

    def appkit(server, rt, settings):
        rt.awake.touch()
        handlers[0]()  # SIGTERM arrives

    monkeypatch.setattr(entry, "_run_with_appkit", appkit)
    with pytest.raises(Exited):
        entry.main()
    assert holds_at_exit == [[True]]


def test_main_does_not_watch_sigterm_on_windows(monkeypatch, started):
    """Windows never sends SIGTERM; the server ends when stdin closes."""
    watched: list = []
    monkeypatch.setattr(entry, "watch_sigterm", watched.append)
    monkeypatch.setattr(entry, "sys", SimpleNamespace(platform="win32"))
    started(controls=False)
    assert watched == []


def test_main_releases_what_a_dead_server_left_held_on_windows(monkeypatch, started, tmp_path):
    class WinLikeFake(MacLikeFake):
        platform = "win32"
        recovered: list = []

        def recover_held(self, tempdir):
            self.recovered.append(tempdir)
            return ["shift"]

    monkeypatch.setattr(entry, "_make_backend", WinLikeFake)
    monkeypatch.setattr(entry.tempfile, "gettempdir", lambda: str(tmp_path))
    started(controls=False)
    assert WinLikeFake.recovered == [tmp_path]


def test_a_failing_recovery_does_not_stop_the_server(monkeypatch, started):
    class WinLikeFake(MacLikeFake):
        platform = "win32"

        def recover_held(self, tempdir):
            raise OSError("denied")

    monkeypatch.setattr(entry, "_make_backend", WinLikeFake)
    assert started(controls=False) == ["stdio"]


def test_main_does_not_recover_on_the_mac(started):
    assert not hasattr(MacLikeFake, "recover_held")
    assert started(controls=False) == ["stdio"]
