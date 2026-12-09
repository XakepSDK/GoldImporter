"""Reads and imports studio models of a real Half-Life installation.

Skipped unless GOLDSRC_DIR names the installation's Half-Life folder (the one holding
valve/ and cstrike/). Nothing from the installation is copied: the files are read where
they are.
"""

import glob
import os

import numpy as np
import pytest

from goldimporter import mdl

GOLDSRC_DIR = os.environ.get("GOLDSRC_DIR", "")

pytestmark = [
    pytest.mark.original,
    pytest.mark.skipif(not os.path.isdir(GOLDSRC_DIR), reason="set GOLDSRC_DIR to a Half-Life folder"),
]

# Model, its least number of triangles (body 0), and whether it stands upright.
MODELS = [
    ("valve/models/scientist.mdl", 600, True),
    ("valve/models/barney.mdl", 600, True),
    ("valve/models/filecabinet.mdl", 10, True),
    ("cstrike/models/w_ak47.mdl", 100, False),
    ("cstrike/models/player/gign/gign.mdl", 500, True),
]


def _path(relative):
    path = os.path.join(GOLDSRC_DIR, *relative.split("/"))
    if not os.path.isfile(path):
        pytest.skip(f"{relative} is not in {GOLDSRC_DIR}")
    return path


def test_every_model_reads():
    paths = glob.glob(os.path.join(GOLDSRC_DIR, "*", "models", "**", "*.mdl"), recursive=True)
    read = 0
    for path in paths:
        with open(path, "rb") as file:
            head = file.read(8)
        # Sequence group files (<name>01.mdl) and models of other versions are refused.
        if head[:4] != b"IDST" or int.from_bytes(head[4:], "little") != 10:
            with pytest.raises(mdl.MdlError):
                mdl.read_mdl(path)
            continue
        model = mdl.read_mdl(path)
        if model.bodyparts:
            assert model.textures, f"{path}: no textures"
            model.bone_matrices(0)
        read += 1
    assert read > 100


@pytest.mark.parametrize("relative, triangles, upright", MODELS, ids=[m.split("/")[-1] for m, _, _ in MODELS])
def test_import(blender, relative, triangles, upright):
    from goldimporter import models

    library = models.ModelLibrary(models.ModelOptions(scale=1.0))
    obj = models.new_object(library, _path(relative))
    mesh = obj.data
    assert len(mesh.polygons) >= triangles
    assert mesh.materials and not any(m.get("goldimporter_missing") for m in mesh.materials)
    co = np.zeros(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    size = co.max(axis=0) - co.min(axis=0)
    if upright:
        assert size[2] > size[0] and size[2] > size[1]
        # Characters and props stand on their origin (players' origin is at their middle),
        # and are about a man's height at most.
        assert -45 < co[:, 2].min() < 5 and size[2] < 100
    else:
        assert size[2] < size[0] or size[2] < size[1]


@pytest.mark.parametrize("relative", ["valve/models/scientist.mdl", "valve/models/barney.mdl"])
def test_characters_face_plus_x(relative):
    """The face texture's triangles look along +X in the first frame of sequence 0."""
    studio = mdl.read_mdl(_path(relative))
    matrices = studio.bone_matrices(0)
    facing = np.zeros(3)
    for model in studio.models_for_body(0):
        points = mdl.posed_vertices(model, matrices)
        for mesh in model.meshes:
            texture = studio.texture_for(mesh.skin_ref)
            if "face" not in texture.name.lower():
                continue
            p = points[mesh.triangles["vertex"]]
            facing += np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]).sum(axis=0)
    assert facing[0] > 0 and abs(facing[0]) > abs(facing[1])


def test_c1a0_furniture(blender):
    from goldimporter import importer

    path = _path("valve/maps/c1a0.bsp")
    result = importer.import_bsp(blender.context, path, importer.ImportOptions())
    assert result.missing_models == []
    assert result.models >= 1
    cabinet = next(o for o in blender.data.collections["c1a0_models"].objects if o["classname"] == "monster_furniture")
    assert cabinet.data.get("goldimporter_mdl") == "filecabinet.mdl"
    assert tuple(cabinet.rotation_euler)[2] == pytest.approx(np.pi)
