import sys

import pytest

if sys.platform != "win32":
    pytest.skip("Windows-only tests", allow_module_level=True)

from .helpers import target  # noqa: E402, F401  (a fixture)


@pytest.fixture
def backend():
    from cua.win import WinBackend

    return WinBackend()
