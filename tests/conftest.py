import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))

import goldsrc_fixture  # noqa: E402


@pytest.fixture
def game(tmp_path) -> goldsrc_fixture.Game:
    """The standard test map in <tmp>/game/mod/maps/test.bsp, its WAD in <tmp>/game/valve."""
    return goldsrc_fixture.make_game(str(tmp_path))


@pytest.fixture
def blender():
    """An empty Blender scene with the add-on registered."""
    import bpy

    import goldimporter

    bpy.ops.wm.read_factory_settings(use_empty=True)
    goldimporter.register()
    try:
        yield bpy
    finally:
        goldimporter.unregister()
