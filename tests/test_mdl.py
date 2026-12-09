"""Reading synthetic studio models (no Blender needed)."""

import os
import struct
from math import pi

import mdl_fixture as fx
import numpy as np
import pytest

from goldimporter import mdl


def _write(tmp_path, name, data):
    path = os.path.join(str(tmp_path), name)
    with open(path, "wb") as file:
        file.write(data)
    return path


@pytest.fixture
def crate(tmp_path):
    return mdl.read_mdl(_write(tmp_path, "crate.mdl", fx.crate_model()))


def test_header_and_bones(crate):
    assert crate.name == "crate.mdl"
    assert [b.name for b in crate.bones] == ["root", "lid"]
    assert [b.parent for b in crate.bones] == [-1, 0]
    assert crate.bones[0].position == (0.0, 0.0, 8.0)
    assert crate.bones[1].rotation == pytest.approx((0.0, 0.0, pi / 2))


def test_bodyparts_and_models(crate):
    assert [p.name for p in crate.bodyparts] == ["body", "lid"]
    assert [m.name for m in crate.bodyparts[1].models] == ["lid_closed", "lid_open"]
    body = crate.bodyparts[0].models[0]
    assert body.vertices.shape == (8, 3)
    assert body.normals.shape == (5, 3)
    assert list(body.vertex_bones) == [0] * 8
    assert list(crate.bodyparts[1].models[0].vertex_bones) == [1] * 4
    assert crate.bodyparts[1].models[1].meshes == []


def test_strips_and_fans(crate):
    mesh = crate.bodyparts[0].models[0].meshes[0]
    assert (mesh.strips, mesh.fans) == (2, 1)
    # Two strips of six triverts (four triangles each) and a fan of four (two triangles).
    assert mesh.triangles.shape == (10, 3)
    # Corners counter-clockwise: the first strip triangle (0, 4, 1) becomes (1, 4, 0),
    # the second (4, 1, 5) is read as (1, 4, 5) and becomes (5, 4, 1).
    assert mesh.triangles["vertex"][:2].tolist() == [[1, 4, 0], [5, 4, 1]]
    # The fan 0 1 2 3: triangles (0, 1, 2) and (0, 2, 3), reversed.
    assert mesh.triangles["vertex"][8:].tolist() == [[2, 1, 0], [3, 2, 0]]
    assert mesh.triangles["s"][0].tolist() == [8, 0, 0]
    assert mesh.triangles["t"][0].tolist() == [8, 0, 8]


def test_triangles_face_outwards(crate):
    matrices = crate.bone_matrices()
    body = crate.bodyparts[0].models[0]
    points = mdl.posed_vertices(body, matrices)
    tris = points[body.meshes[0].triangles["vertex"]]
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    centres = tris.mean(axis=1) - (0.0, 0.0, 8.0)
    assert ((normals * centres).sum(axis=1) > 0).all()


def test_body_choice(crate):
    assert [m.name for m in crate.models_for_body(0)] == ["crate_body", "lid_closed"]
    assert [m.name for m in crate.models_for_body(1)] == ["crate_body", "lid_open"]
    assert [m.name for m in crate.models_for_body(2)] == ["crate_body", "lid_closed"]


def test_body_choice_uses_the_base():
    part = mdl.BodyPart("heads", 3, [None, None, None, None])
    assert [part.model_index(body) for body in (0, 2, 3, 5, 6, 9, 12)] == [0, 0, 1, 1, 2, 3, 0]


def test_bone_transforms(crate):
    matrices = crate.bone_matrices()
    assert matrices[0][:3, 3] == pytest.approx((0, 0, 8))
    assert matrices[1][:3, 3] == pytest.approx((0, 0, 16))
    # The lid's bone is turned a quarter turn about Z: its +X is the model's +Y.
    assert matrices[1][:3, 0] == pytest.approx((0, 1, 0), abs=1e-6)
    lid = crate.bodyparts[1].models[0]
    points = mdl.posed_vertices(lid, matrices)
    assert points[1] == pytest.approx((8, 8, 16), abs=1e-5)  # (8, -8) in the bone, turned
    assert mdl.posed_normals(lid, matrices)[0] == pytest.approx((0, 0, 1), abs=1e-6)


def test_rotation_order_is_x_then_y_then_z():
    # A quarter turn about X then about Z takes +Y to +Z (X first), not to -X (Z first).
    matrix = mdl.rotation_matrix((pi / 2, 0.0, pi / 2))
    assert matrix @ np.array([0.0, 1.0, 0.0]) == pytest.approx((0, 0, 1), abs=1e-9)
    assert matrix @ np.array([1.0, 0.0, 0.0]) == pytest.approx((0, 1, 0), abs=1e-6)


def test_chained_bones():
    bones = [
        mdl.Bone("a", -1, (1.0, 0.0, 0.0), (0.0, 0.0, pi / 2)),
        mdl.Bone("b", 0, (2.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
        mdl.Bone("c", 1, (0.0, 0.0, 3.0), (0.0, pi / 2, 0.0)),
    ]
    matrices = mdl.bone_matrices(bones)
    assert matrices[1][:3, 3] == pytest.approx((1, 2, 0))
    assert matrices[2][:3, 3] == pytest.approx((1, 2, 3))
    # c's +X: about Y by a quarter turn gives -Z, then a's turn about Z leaves it.
    assert matrices[2][:3, 0] == pytest.approx((0, 0, -1), abs=1e-9)


def test_textures(crate):
    assert [t.name for t in crate.textures] == ["wood", "{grate", "metal"]
    wood, grate, metal = crate.textures
    assert (wood.width, wood.height) == (16, 8)
    assert not wood.masked and grate.masked
    assert len(wood.indices) == 16 * 8 and len(wood.palette) == 768
    rgba = wood.rgba().reshape(8, 16, 4)
    # Blender's rows are bottom-up: its last row is the file's first.
    index = fx.WOOD.pixels()[3]
    assert rgba[7, 3, :3] == pytest.approx(np.array(fx.WOOD.palette[index]) / 255.0)
    assert (rgba[..., 3] == 1.0).all()


def test_masked_texture_index_255_is_transparent(crate):
    rgba = crate.textures[1].rgba().reshape(8, 8, 4)
    assert rgba[7, 0].tolist() == [0.0, 0.0, 0.0, 0.0]
    assert rgba[7, 1, 3] == 1.0


def test_texture_flags():
    chrome = mdl.Texture("chrome", 3, 1, 1, b"\0", bytes(768))
    assert chrome.chrome and not chrome.masked


def test_skins(crate):
    assert crate.skins.tolist() == [[0, 1], [2, 1]]
    assert crate.texture_for(0, 0).name == "wood"
    assert crate.texture_for(0, 1).name == "metal"
    assert crate.texture_for(1, 1).name == "{grate"
    # An unknown family falls back to the first.
    assert crate.texture_for(0, 7).name == "wood"


def test_external_textures(tmp_path):
    path = _write(tmp_path, "crate.mdl", fx.crate_model(with_textures=False))
    _write(tmp_path, "crateT.mdl", fx.crate_textures())
    model = mdl.read_mdl(path)
    assert [t.name for t in model.textures] == ["wood", "{grate", "metal"]
    assert model.skins.tolist() == [[0, 1], [2, 1]]
    assert os.path.basename(model.texture_path) == "crateT.mdl"
    assert mdl.read_mdl(path, external_textures=False).textures == []


def test_missing_external_textures(tmp_path):
    model = mdl.read_mdl(_write(tmp_path, "crate.mdl", fx.crate_model(with_textures=False)))
    assert model.textures == [] and model.texture_path is None
    assert model.texture_for(0) is None


@pytest.mark.parametrize(
    "data, message",
    [
        (b"IDST", "too short"),
        (fx.build_mdl(magic=b"IDPO"), "not a GoldSrc model"),
        (fx.build_mdl(magic=b"IDSQ"), "sequence group"),
        (fx.build_mdl(version=48), "Source engine"),
        (fx.build_mdl(version=6), "version 6"),
    ],
    ids=["short", "magic", "sequence-group", "source", "version"],
)
def test_refuses_other_files(tmp_path, data, message):
    with pytest.raises(mdl.MdlError, match=message):
        mdl.read_mdl(_write(tmp_path, "bad.mdl", data))


def test_refuses_a_truncated_file(tmp_path):
    data = fx.crate_model()
    with pytest.raises(mdl.MdlError, match="outside the file"):
        mdl.read_mdl(_write(tmp_path, "cut.mdl", data[: len(data) // 2]))


def test_refuses_a_vertex_index_out_of_range(tmp_path):
    model = fx.crate_lid()
    model.meshes[0].commands[0].triverts[1] = (9, 0, 0, 0)
    data = fx.build_mdl(fx.crate_bones(), [fx.BodyPart("lid", 1, [model])])
    with pytest.raises(mdl.MdlError, match="missing vertex"):
        mdl.read_mdl(_write(tmp_path, "bad.mdl", data))


def test_refuses_an_endless_command_list(tmp_path):
    data = bytearray(fx.crate_model())
    # Find the lid's command list (the fan of four) and remove the 0 that ends it.
    fan = struct.pack("<h", -4) + struct.pack("<4h", 0, 0, 0, 0)
    at = data.index(fan) + 2 + 4 * 8
    assert struct.unpack_from("<h", data, at)[0] == 0
    struct.pack_into("<h", data, at, 3)
    with pytest.raises(mdl.MdlError):
        mdl.read_mdl(_write(tmp_path, "bad.mdl", bytes(data)))


# --------------------------------------------------------------------------- sequences


def test_sequences(crate):
    assert [(s.name, s.frames, s.group) for s in crate.sequences] == [("idle", 3, 0)]


def test_first_frame_of_a_sequence(crate):
    pose = crate.pose(0, 0)
    assert pose[0][0] == pytest.approx((0, 0, 8))
    # The lid's rotation is its default (a quarter turn) plus -1000 times pi / 2000.
    assert pose[1][1] == pytest.approx((0, 0, 0), abs=1e-6)
    assert crate.pose(0, 2)[0][0] == pytest.approx((0, 0, 16))
    assert crate.pose(0, 2)[1][1] == pytest.approx((0, 0, pi / 2), abs=1e-6)
    matrices = crate.bone_matrices(0)
    assert matrices[1][:3, 0] == pytest.approx((1, 0, 0), abs=1e-6)
    # Without a sequence, the reference pose.
    assert crate.bone_matrices()[1][:3, 0] == pytest.approx((0, 1, 0), abs=1e-6)


def test_frames_past_the_end_hold_the_last(crate):
    assert crate.pose(0, 99) == crate.pose(0, 2)


@pytest.mark.parametrize("run", [1, 2, 3, 255])
def test_animation_runs(tmp_path, run):
    values = [5, 5, 7, 9, 9, 9, 2]
    sequence = fx.Sequence("walk", len(values), {(0, 0): values}, run=run)
    data = fx.build_mdl([fx.Bone("root", -1, (1.0, 0.0, 0.0), scale=(0.5,) * 6)], sequences=[sequence])
    model = mdl.read_mdl(_write(tmp_path, "walk.mdl", data))
    assert [model.pose(0, f)[0][0][0] for f in range(len(values))] == [1.0 + v * 0.5 for v in values]


def test_encoded_runs_hold_their_last_value():
    assert fx.encode_channel([4, 6, 6, 6]) == bytes([2, 4]) + struct.pack("<2h", 4, 6)


def test_no_pose_without_the_sequence(tmp_path):
    data = fx.build_mdl(fx.crate_bones(), sequences=[fx.Sequence("far", 3, {(0, 0): [1, 2, 3]}, group=1)])
    model = mdl.read_mdl(_write(tmp_path, "far.mdl", data))
    assert model.pose(0) is None
    assert model.pose(5) is None
    assert model.bone_matrices(0) == pytest.approx(model.bone_matrices())
