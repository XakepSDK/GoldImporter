"""Imports maps of a real Half-Life installation.

Skipped unless GOLDSRC_DIR names the installation's Half-Life folder (the one holding
valve/ and cstrike/), for example: GOLDSRC_DIR=/path/to/Half-Life pytest -m original
Nothing from the installation is copied: the maps and WADs are read where they are.
"""

import os
import time

import pytest

from goldimporter import bsp, lightmap

GOLDSRC_DIR = os.environ.get("GOLDSRC_DIR", "")

pytestmark = [
    pytest.mark.original,
    pytest.mark.skipif(not os.path.isdir(GOLDSRC_DIR), reason="set GOLDSRC_DIR to a Half-Life folder"),
    pytest.mark.filterwarnings("ignore:'Material.use_nodes' is expected to be removed:DeprecationWarning"),
]

# Map, and the least number of lights it holds.
MAPS = [
    ("cstrike/maps/de_dust2.bsp", 5),
    ("valve/maps/c1a0.bsp", 10),
    ("valve/maps/crossfire.bsp", 5),
]


def _path(relative):
    path = os.path.join(GOLDSRC_DIR, *relative.split("/"))
    if not os.path.isfile(path):
        pytest.skip(f"{relative} is not in {GOLDSRC_DIR}")
    return path


def _lit_faces(parsed, faces):
    return {
        i
        for i in faces
        if parsed.faces[i].light_offset >= 0
        and parsed.faces[i].styles[0] != 255
        and parsed.faces[i].num_edges >= 3
        and not parsed.texinfos[parsed.faces[i].texinfo].flags & lightmap.TEX_SPECIAL
    }


@pytest.mark.parametrize("relative", [m for m, _ in MAPS])
def test_every_lit_face_is_in_the_atlas(relative):
    parsed = bsp.read_bsp(_path(relative))
    atlas = lightmap.build_atlas(parsed, parsed.lighting)
    lit = _lit_faces(parsed, range(len(parsed.faces)))
    assert len(lit) > 1000
    assert set(atlas.faces) == lit
    assert atlas.width <= 8192 and atlas.height <= 8192
    used = 0
    for lm in atlas.faces.values():
        assert 0 < lm.x and lm.x + lm.width < atlas.width and 0 < lm.y and lm.y + lm.height < atlas.height
        used += (lm.width + 2) * (lm.height + 2)
    assert used <= atlas.width * atlas.height


@pytest.mark.parametrize("brush_entities", [False, True], ids=["default", "brush-entities"])
@pytest.mark.parametrize("relative, min_lights", MAPS, ids=[m.split("/")[-1] for m, _ in MAPS])
def test_import(blender, relative, min_lights, brush_entities):
    from goldimporter import importer

    path = _path(relative)
    parsed = bsp.read_bsp(path)
    brush_models = {
        int(e["model"][1:]) for e in parsed.entities if e.get("model", "").startswith("*") and e["model"][1:].isdigit()
    }

    start = time.perf_counter()
    result = importer.import_bsp(blender.context, path, importer.ImportOptions(import_brush_entities=brush_entities))
    elapsed = time.perf_counter() - start

    assert elapsed < 10, f"import took {elapsed:.1f} s"
    assert result.missing_textures == []
    assert result.missing_wads == []
    assert result.lights >= min_lights
    meshes = [o for o in result.collection.all_objects if o.type == "MESH"]
    assert len(meshes) == result.objects
    if brush_entities:
        assert result.objects >= len(brush_models)
    else:
        # The world, plus models no entity uses and the trigger_changelevels kept for stitching.
        assert 1 <= result.objects <= 1 + len(parsed.models) - len(brush_models) + 10
    world = blender.data.objects[f"{result.map_name}_model_0"]
    assert len(world.data.polygons) > 1000
    assert {layer.name for layer in world.data.uv_layers} == {"UVMap", "Lightmap"}
    assert not any(m.get("goldimporter_missing") for m in world.data.materials if m)
    assert blender.data.images[f"{result.map_name}_lightmap"].packed_file is not None
