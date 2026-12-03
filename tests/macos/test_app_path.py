"""Finding applications by name on this Mac (no input, nothing launched)."""

from cua.macos.windows import _app_path


def test_a_bare_bundle_name_is_found_like_the_app_name():
    assert _app_path("Safari").endswith("Safari.app")
    assert _app_path("Safari.app") == _app_path("Safari")


def test_an_unknown_bundle_name_is_none():
    assert _app_path("NoSuchApp-cua-12345.app") is None
