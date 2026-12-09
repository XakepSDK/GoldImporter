"""Building studio models in Blender: meshes, materials, the map importer's hook and the operator."""

import os
from math import pi, radians

import goldsrc_fixture as gfx
import mdl_fixture as fx
import numpy as np
import pytest

pytestmark = [
    pytest.mark.usefixtures("blender"),
]

SCALE = 0.03125


def _bpy():
    import bpy

    return bpy


def _write(folder, name, data):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "wb") as file:
        file.write(data)
    return path


@pytest.fixture
def crate_path(tmp_path):
    return _write(str(tmp_path), "crate.mdl", fx.crate_model())


def _library(**options):
    from goldimporter import models

    return models.ModelLibrary(models.ModelOptions(**options))


def _positions(mesh):
    co = np.zeros(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


def _uvs(mesh):
    uv = np.zeros(len(mesh.loops) * 2, dtype=np.float32)
    mesh.uv_layers["UVMap"].data.foreach_get("uv", uv)
    return uv.reshape(-1, 2)


# --------------------------------------------------------------------------- meshes


def test_mesh_holds_every_body_part(crate_path):
    mesh = _library().mesh(crate_path)
    assert mesh.name == "crate"
    assert len(mesh.vertices) == 8 + 4
    assert len(mesh.polygons) == 10 + 2
    assert all(len(p.vertices) == 3 for p in mesh.polygons)


def test_positions_in_the_first_frame(crate_path):
    mesh = _library().mesh(crate_path)
    points = _positions(mesh) / SCALE
    # The box (bone 0 at z 8) from z 0 to 16; the lid on bone 1 at z 16, not turned
    # in the first frame of "idle": its vertex (8, -8) stays there.
    assert points[:8, 2].min() == pytest.approx(0) and points[:8, 2].max() == pytest.approx(16)
    assert points[8 + 1] == pytest.approx((8, -8, 16), abs=1e-4)


def test_reference_pose(crate_path):
    mesh = _library(pose="REFERENCE").mesh(crate_path)
    # Bone 1 is turned a quarter turn in the reference pose: (8, -8) goes to (8, 8).
    assert (_positions(mesh) / SCALE)[8 + 1] == pytest.approx((8, 8, 16), abs=1e-4)


def test_a_sequence_the_model_lacks_leaves_the_reference_pose(crate_path):
    mesh = _library(sequence=5).mesh(crate_path)
    assert (_positions(mesh) / SCALE)[8 + 1] == pytest.approx((8, 8, 16), abs=1e-4)


def test_an_entitys_sequence_the_model_lacks_falls_back_to_the_first(crate_path):
    # As editors show a map's models: an invalid sequence key shows sequence 0.
    mesh = _library().mesh(crate_path, sequence=5)
    assert (_positions(mesh) / SCALE)[8 + 1] == pytest.approx((8, -8, 16), abs=1e-4)
    assert mesh == _library().mesh(crate_path)


def test_operator_sequence_option(crate_path):
    bpy = _bpy()
    assert bpy.ops.goldimporter.mdl(filepath=crate_path, sequence=3) == {"FINISHED"}
    points = _positions(bpy.context.view_layer.objects.active.data) / SCALE
    assert points[8 + 1] == pytest.approx((8, 8, 16), abs=1e-4)


def test_scale(crate_path):
    mesh = _library(scale=1.0).mesh(crate_path)
    assert _positions(mesh)[:, 2].max() == pytest.approx(16)


def test_faces_point_outwards(crate_path):
    mesh = _library().mesh(crate_path)
    centre = np.array((0.0, 0.0, 8.0)) * SCALE
    for polygon in mesh.polygons[:10]:
        assert np.dot(np.array(polygon.normal), np.array(polygon.center) - centre) > 0
    assert tuple(mesh.polygons[10].normal) == pytest.approx((0, 0, 1))


def test_uvs_in_texels(crate_path):
    mesh = _library().mesh(crate_path)
    uvs = _uvs(mesh)
    # The first triangle's corners: (s, t) = (8, 8), (0, 0), (0, 8) on the 16x8 "wood".
    assert uvs[:3].reshape(-1).tolist() == pytest.approx([0.5, 0.0, 0.0, 1.0, 0.0, 0.0])


def test_smooth_with_the_stored_normals(crate_path):
    mesh = _library().mesh(crate_path)
    assert all(p.use_smooth for p in mesh.polygons)
    normals = [tuple(loop.normal) for loop in mesh.loops]
    # The bottom fan uses the stored normal (0, 0, -1) on every corner.
    assert normals[24] == pytest.approx((0, 0, -1), abs=1e-3)
    # A side corner uses its corner normal, pointing out diagonally.
    expected = np.array((1.0, -1.0, 0.0)) / np.sqrt(2)
    assert normals[0] == pytest.approx(tuple(expected), abs=1e-3)


def test_degenerate_triangles_are_dropped(tmp_path):
    model = fx.crate_lid()
    # A strip repeating a vertex makes degenerate triangles, which strippers use to join strips.
    model.meshes[0].commands.append(fx.Command([(0, 0, 0, 0), (0, 0, 0, 0), (1, 0, 8, 0), (2, 0, 8, 8)]))
    path = _write(str(tmp_path), "lid.mdl", fx.build_mdl(fx.crate_bones(), [fx.BodyPart("lid", 1, [model])]))
    mesh = _library().mesh(path)
    assert len(mesh.polygons) == 2 + 1


def test_body_choice(crate_path):
    library = _library()
    open_lid = library.mesh(crate_path, body=1)
    assert open_lid.name == "crate_body0-1"
    assert len(open_lid.polygons) == 10
    assert library.mesh(crate_path, body=2) == library.mesh(crate_path, body=0)


def test_meshes_are_shared(crate_path):
    from goldimporter import models

    library = _library()
    first = models.new_object(library, crate_path)
    second = models.new_object(library, crate_path)
    assert first.data == second.data
    assert len(_bpy().data.meshes) == 1
    # Another import with the same options reuses the mesh too.
    assert _library().mesh(crate_path) == first.data
    assert _library(scale=1.0).mesh(crate_path) != first.data


# --------------------------------------------------------------------------- materials


def test_materials(crate_path):
    mesh = _library().mesh(crate_path)
    assert [m.name for m in mesh.materials] == ["crate/wood", "crate/{grate"]
    wood = mesh.materials[0]
    texture = next(n for n in wood.node_tree.nodes if n.type == "TEX_IMAGE")
    assert texture.interpolation == "Closest"
    assert texture.image.size[:] == (16, 8)
    assert texture.image.packed_file is not None
    bsdf = wood.node_tree.nodes["Principled BSDF"]
    assert bsdf.inputs["Base Color"].links[0].from_node == texture
    assert not bsdf.inputs["Alpha"].links
    # The lid's faces use the second slot.
    assert [p.material_index for p in mesh.polygons] == [0] * 10 + [1] * 2


def test_masked_material(crate_path):
    grate = _library().mesh(crate_path).materials[1]
    bsdf = grate.node_tree.nodes["Principled BSDF"]
    assert bsdf.inputs["Alpha"].links
    if hasattr(grate, "surface_render_method"):
        assert grate.surface_render_method == "DITHERED"
    assert grate["goldimporter_masked"]
    image = next(n for n in grate.node_tree.nodes if n.type == "TEX_IMAGE").image
    pixels = np.zeros(8 * 8 * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    # Index 255 (every second pixel) is see-through.
    assert pixels.reshape(-1, 4)[:, 3].tolist() == [0.0, 1.0] * 32


def test_skin_family(crate_path):
    mesh = _library().mesh(crate_path, skin=1)
    assert mesh.name == "crate_skin1"
    assert [m.name for m in mesh.materials] == ["crate/metal", "crate/{grate"]
    # The UVs follow the texture of the family: metal is 8x4.
    assert _uvs(mesh)[0].tolist() == pytest.approx([1.0, -1.0])
    # A family the model does not have falls back to the first.
    assert _library().mesh(crate_path, skin=5).name == "crate"


def test_materials_are_shared_between_meshes(crate_path):
    library = _library()
    first = library.mesh(crate_path)
    second = library.mesh(crate_path, skin=1)
    assert first.materials[1] == second.materials[1]
    assert len([i for i in _bpy().data.images if i.get("goldimporter_key")]) == 3


def test_external_textures(tmp_path):
    folder = str(tmp_path)
    path = _write(folder, "crate.mdl", fx.crate_model(with_textures=False))
    _write(folder, "crateT.mdl", fx.crate_textures())
    mesh = _library().mesh(path)
    assert [m.name for m in mesh.materials] == ["crate/wood", "crate/{grate"]


def test_missing_textures_are_magenta(tmp_path):
    path = _write(str(tmp_path), "crate.mdl", fx.crate_model(with_textures=False))
    mesh = _library().mesh(path)
    assert all(m.get("goldimporter_missing") for m in mesh.materials)
    assert tuple(mesh.materials[0].diffuse_color) == pytest.approx((1, 0, 1, 1))


def test_no_materials(crate_path):
    mesh = _library(create_materials=False).mesh(crate_path)
    assert len(mesh.materials) == 2 and not any(mesh.materials)
    assert len(_bpy().data.materials) == 0


# --------------------------------------------------------------------------- the map importer


def _map_with_models(game):
    """Model files in the map's mod folder and in valve, and entities using them."""
    models_folder = os.path.join(os.path.dirname(game.maps), "models")
    _write(models_folder, "crate.mdl", fx.crate_model())
    # Found in valve, in another case than the entity writes.
    _write(os.path.join(game.root, "valve", "Models", "Props"), "Barrel.MDL", fx.crate_model(name="barrel.mdl"))
    entities = gfx.make_entities() + [
        {"classname": "env_model", "model": "models/crate.mdl", "origin": "32 0 0", "angles": "0 90 0"},
        {"classname": "monster_furniture", "model": "models/crate.mdl", "origin": "-32 0 0", "body": "1", "skin": "1"},
        {"classname": "cycler", "model": "models\\crate.mdl", "origin": "0 32 0", "angle": "180"},
        {"classname": "item_generic", "model": "models/props/barrel.mdl", "origin": "0 -32 8", "angles": "10 0 0"},
        {"classname": "env_model", "model": "models/nothere.mdl", "origin": "0 0 0"},
        {"classname": "env_sprite", "model": "sprites/glow.spr", "origin": "0 0 0"},
        {"classname": "env_model", "model": "models/crate.mdl"},  # no origin: skipped
    ]
    with open(game.map_path, "wb") as file:
        file.write(gfx.make_map(entities=entities))


def _import(game, **options):
    from goldimporter import importer

    return importer.import_bsp(_bpy().context, game.map_path, importer.ImportOptions(**options))


def test_map_models(game):
    _map_with_models(game)
    result = _import(game)
    bpy = _bpy()
    collection = bpy.data.collections["test_models"]
    assert collection in list(result.collection.children)
    assert result.models == 4
    by_class = {o["classname"]: o for o in collection.objects}
    assert sorted(by_class) == ["cycler", "env_model", "item_generic", "monster_furniture"]
    env = by_class["env_model"]
    assert tuple(env.location) == pytest.approx((32 * SCALE, 0, 0))
    # Models face +X at yaw 0, as Blender objects do: yaw 90 turns them to +Y.
    assert tuple(env.rotation_euler) == pytest.approx((0, 0, pi / 2))
    assert tuple(by_class["cycler"].rotation_euler) == pytest.approx((0, 0, pi))
    assert tuple(by_class["item_generic"].rotation_euler) == pytest.approx((0, radians(10), 0))
    assert env["model"] == "models/crate.mdl"
    # The same file and choice share one mesh; another body and skin is another mesh.
    assert by_class["cycler"].data == env.data
    assert by_class["monster_furniture"].data.name == "crate_body0-1_skin1"
    assert by_class["item_generic"].data.get("goldimporter_mdl") == "Barrel.MDL"
    assert result.missing_models == ["models/nothere.mdl"]


def test_map_models_move_with_stitching(game):
    _map_with_models(game)
    result = _import(game)
    # Collections of the map hold the models, so stitching moves them with the map.
    assert set(result.collection.all_objects) >= set(_bpy().data.collections["test_models"].objects)


def test_map_models_can_be_turned_off(game):
    _map_with_models(game)
    result = _import(game, import_models=False)
    assert result.models == 0
    assert "test_models" not in _bpy().data.collections
    assert not any(m.get("goldimporter_mdl_key") for m in _bpy().data.meshes)


def test_map_without_models(game):
    result = _import(game)
    assert result.models == 0 and result.missing_models == []
    assert "test_models" not in _bpy().data.collections


def test_unreadable_model_is_reported(game):
    _map_with_models(game)
    _write(os.path.join(os.path.dirname(game.maps), "models"), "crate.mdl", b"IDST broken")
    result = _import(game)
    assert result.models == 1  # the barrel
    assert "models/nothere.mdl" in result.missing_models
    assert any("crate.mdl" in m and "too short" in m for m in result.missing_models)


def test_operator_reports_missing_models(game, capfd):
    _map_with_models(game)
    assert _bpy().ops.goldimporter.bsp(filepath=game.map_path) == {"FINISHED"}
    assert "1 models not found or unreadable: models/nothere.mdl" in capfd.readouterr().out


def test_find_model_refuses_paths_out_of_the_game(tmp_path):
    from goldimporter import models

    assert models.find_model("../secret.mdl", [str(tmp_path)]) is None
    assert models.find_model("", [str(tmp_path)]) is None


# --------------------------------------------------------------------------- the operator


def test_operator(crate_path):
    bpy = _bpy()
    assert bpy.ops.goldimporter.mdl(filepath=crate_path, skin=1) == {"FINISHED"}
    obj = bpy.context.view_layer.objects.active
    assert obj.name == "crate" and obj.data.name == "crate_skin1"
    assert obj.select_get()


def test_operator_several_files(tmp_path, crate_path):
    bpy = _bpy()
    _write(str(tmp_path), "other.mdl", fx.crate_model(name="other.mdl"))
    assert bpy.ops.goldimporter.mdl(directory=str(tmp_path), files=[{"name": "crate.mdl"}, {"name": "other.mdl"}]) == {
        "FINISHED"
    }
    assert sorted(o.name for o in bpy.data.objects) == ["crate", "other"]


def test_operator_refuses_other_files(tmp_path):
    path = _write(str(tmp_path), "bad.mdl", b"IDSQ" + bytes(300))
    with pytest.raises(RuntimeError, match="sequence group"):
        _bpy().ops.goldimporter.mdl(filepath=path)


def test_operator_refuses_nothing():
    with pytest.raises(RuntimeError, match="Select a .mdl model file"):
        _bpy().ops.goldimporter.mdl()


def test_menu_entry():
    from goldimporter import mdl_operator

    assert mdl_operator.menu_func in _bpy().types.TOPBAR_MT_file_import._dyn_ui_initialize()
