import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS-only tests", allow_module_level=True)
