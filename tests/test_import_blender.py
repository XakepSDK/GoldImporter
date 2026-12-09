"""Importing the synthetic test map into Blender, through the operator and the importer."""

import os
import struct
from math import pi, radians

import goldsrc_fixture as fx
import numpy as np
import pytest

pytestmark = [
    pytest.mark.usefixtures("blender"),
]

SCALE = 0.03125


def _bpy():
    import bpy

    return bpy


def _import(game_or_path, **options):
    """Imports through the importer, as the operator does, and returns its result."""
    bpy = _bpy()
    from goldimporter import importer

    path = game_or_path if isinstance(game_or_path, str) else game_or_path.map_path
    return importer.import_bsp(bpy.context, path, importer.ImportOptions(**options))


def _op(**kwargs):
    return _bpy().ops.goldimporter.bsp(**kwargs)


def _mesh(name):
    return _bpy().data.objects[name].data


# --------------------------------------------------------------------------- the operator


def test_operator_with_directory_and_files(game):
    assert _op(directory=game.maps, files=[{"name": "test.bsp"}]) == {"FINISHED"}
    assert "test_model_0" in _bpy().data.objects


def test_operator_with_only_filepath(game):
    assert _op(filepath=game.map_path) == {"FINISHED"}
    assert "test_model_0" in _bpy().data.objects


def test_operator_with_filepath_and_an_empty_file_name(game):
    # What the file browser passes when nothing is selected in the list (the bug report).
    assert _op(filepath=game.map_path, directory=game.maps, files=[{"name": ""}]) == {"FINISHED"}
    assert "test_model_0" in _bpy().data.objects


@pytest.mark.parametrize(
    "kwargs",
    [
        {"filepath": "<maps>", "directory": "<maps>", "files": [{"name": ""}]},
        {"filepath": "<maps>"},
        {"filepath": "<maps>" + os.sep},
        {},
    ],
    ids=["folder-with-empty-name", "folder-filepath", "folder-with-slash", "nothing"],
)
def test_operator_refuses_a_folder_cleanly(game, kwargs):
    kwargs = {k: (v.replace("<maps>", game.maps) if isinstance(v, str) else v) for k, v in kwargs.items()}
    with pytest.raises(RuntimeError, match="Select a .bsp map file to import") as error:
        _op(**kwargs)
    assert "IsADirectory" not in str(error.value) and "Errno" not in str(error.value)
    assert len(_bpy().data.objects) == 0


def test_operator_refuses_a_folder_named_in_files(game):
    with pytest.raises(RuntimeError, match="not a file") as error:
        _op(directory=os.path.dirname(game.maps), files=[{"name": "maps"}])
    assert "Errno" not in str(error.value)


def test_operator_refuses_a_non_bsp_file(game, tmp_path):
    path = tmp_path / "quake.bsp"
    path.write_bytes((29).to_bytes(4, "little") + bytes(200))
    with pytest.raises(RuntimeError, match=r"quake.bsp: Quake 1 \(BSP v29\) maps are not supported"):
        _op(filepath=str(path))


def test_operator_imports_several_maps(game):
    second = os.path.join(game.maps, "second.bsp")
    with open(game.map_path, "rb") as source, open(second, "wb") as target:
        target.write(source.read())
    assert _op(directory=game.maps, files=[{"name": "test.bsp"}, {"name": "second.bsp"}]) == {"FINISHED"}
    assert {"test", "second"} <= set(_bpy().data.collections.keys())


def test_importing_the_same_map_twice_is_refused(game):
    _op(filepath=game.map_path)
    count = len(_bpy().data.objects)
    with pytest.raises(RuntimeError, match="a collection named 'test' already exists"):
        _op(filepath=game.map_path)
    assert len(_bpy().data.objects) == count

    from goldimporter import importer

    with pytest.raises(importer.ImportError_, match="already exists"):
        _import(game)


# --------------------------------------------------------------------------- geometry


def test_collections_and_object_names(game):
    result = _import(game)
    bpy = _bpy()
    root = bpy.data.collections["test"]
    assert result.collection == root
    assert bpy.context.scene.collection.children["test"] == root
    assert [o.name for o in root.objects] == ["test_model_0"]
    assert sorted(c.name for c in root.children) == ["test_lights"]
    assert sorted(o.name for o in root.children["test_lights"].objects) == [
        "light",
        "light_environment",
        "light_spot",
    ]
    # Without import_point_entities no empties are made; landmarks are kept for stitching.
    assert result.entities == 0
    assert set(root["goldimporter_landmarks"].keys()) == {"lm1"}
    assert (result.objects, result.lights) == (1, 3)


def test_world_mesh_skips_sky(game):
    _import(game)
    mesh = _mesh("test_model_0")
    assert len(mesh.polygons) == fx.WORLD_FACES - 1
    assert len(mesh.vertices) == 12
    zs = [v.co.z for v in mesh.vertices]
    assert max(zs) == pytest.approx(128 * SCALE) and min(zs) == 0


def test_faces_point_into_the_room(game):
    _import(game)
    mesh = _mesh("test_model_0")
    normals = {tuple(round(c, 5) for c in p.normal) for p in mesh.polygons}
    # The floor faces up, every wall faces the room's centre, the fence faces +x.
    assert normals == {(0, 0, 1), (0, -1, 0), (0, 1, 0), (-1, 0, 0), (1, 0, 0)}
    floor = next(p for p in mesh.polygons if p.center.z == 0 and p.normal.z > 0.5)
    assert tuple(floor.normal) == pytest.approx((0, 0, 1))


def test_brush_entities_skipped_by_default(game):
    _import(game)
    assert "test_model_1" not in _bpy().data.objects


def test_brush_entity_location_is_its_origin(game):
    result = _import(game, import_brush_entities=True)
    assert result.objects == 2
    door = _bpy().data.objects["test_model_1"]
    assert tuple(door.location) == pytest.approx(tuple(c * SCALE for c in fx.DOOR_ORIGIN))
    assert len(door.data.polygons) == fx.DOOR_FACES
    # The geometry stays around the object's origin.
    for vertex in door.data.vertices:
        assert max(abs(c) for c in vertex.co) == pytest.approx(8 * SCALE)
    assert door["classname"] == "func_door" and door["targetname"] == "door1" and door["model"] == "*1"


def test_scale_option(game):
    _import(game, scale=1.0, import_brush_entities=True)
    bpy = _bpy()
    assert max(v.co.x for v in _mesh("test_model_0").vertices) == pytest.approx(128)
    assert tuple(bpy.data.objects["test_model_1"].location) == pytest.approx(fx.DOOR_ORIGIN)


def _uv_map(mesh, layer, polygon):
    """The affine map (x, y, z) -> uv of one polygon, from three of its loops."""
    data = mesh.uv_layers[layer].data
    loops = list(polygon.loop_indices)[:3]
    points = np.array([list(mesh.vertices[mesh.loops[k].vertex_index].co) for k in loops])
    uvs = np.array([list(data[k].uv) for k in loops])
    origin, a, b = points
    basis = np.array([a - origin, b - origin]).T

    def uv_at(point):
        coefficients, *_ = np.linalg.lstsq(basis, np.asarray(point) - origin, rcond=None)
        return uvs[0] + coefficients[0] * (uvs[1] - uvs[0]) + coefficients[1] * (uvs[2] - uvs[0])

    return uv_at


def _floor(mesh):
    return next(p for p in mesh.polygons if p.normal.z > 0.5)


def _sample(image, u, v):
    """Nearest-texel sample with wrapping, as the materials do (interpolation Closest)."""
    width, height = image.size
    pixels = np.array(image.pixels[:], dtype=np.float32).reshape(height, width, 4)
    return pixels[int(np.floor(v * height)) % height, int(np.floor(u * width)) % width]


def test_texture_uvs_show_the_texel_the_engine_draws(game):
    _import(game)
    bpy = _bpy()
    mesh = _mesh("test_model_0")
    floor = _floor(mesh)
    uv_at = _uv_map(mesh, "UVMap", floor)
    for loop in floor.loop_indices:
        co = mesh.vertices[mesh.loops[loop].vertex_index].co / SCALE
        # s = x, t = -y for the floor; the UV is (s / width, -t / height).
        assert tuple(mesh.uv_layers["UVMap"].data[loop].uv) == pytest.approx((co.x / 32, co.y / 32))
    image = bpy.data.images["FloorEmb"]
    for s, t in [(0, 0), (5, 0), (0, 9), (13, 30), (-7, 4), (100, -20)]:
        # The texel s, t of the texture, at s + 0.5, t + 0.5 in texture space: x = s, y = -t.
        x, y = (s + 0.5) * SCALE, -(t + 0.5) * SCALE
        index = fx.FLOOR.indices[(t % 32) * 32 + s % 32]
        expected = [c / 255 for c in fx.FLOOR.palette[index]] + [1.0]
        np.testing.assert_allclose(_sample(image, *uv_at((x, y, 0))), expected, atol=1e-6)


def test_lightmap_uvs_show_the_stored_luxels(game):
    _import(game)
    bpy = _bpy()
    mesh = _mesh("test_model_0")
    assert mesh.uv_layers.active.name == "UVMap"
    floor = _floor(mesh)
    uv_at = _uv_map(mesh, "Lightmap", floor)
    lightmap = bpy.data.images["test_lightmap"]
    assert lightmap.packed_file is not None
    min_s, min_t, width, height = fx.luxel_grid(fx.room_model().polys[fx.FACE_FLOOR])
    for i, j in [(0, 0), (16, 0), (0, 16), (7, 9), (16, 16)]:
        s, t = (min_s + i) * 16, (min_t + j) * 16
        expected = np.array(fx.luxel_value(fx.FACE_FLOOR, i, j)) / 255
        np.testing.assert_allclose(_sample(lightmap, *uv_at((s * SCALE, -t * SCALE, 0)))[:3], expected, atol=1e-6)


def test_lightmap_layer_only_for_lightmap_shading(game):
    _import(game)
    assert {layer.name for layer in _mesh("test_model_0").uv_layers} == {"UVMap", "Lightmap"}


def test_no_lightmap_layer_for_material_shading(game):
    _import(game, shading="MATERIAL")
    bpy = _bpy()
    assert {layer.name for layer in _mesh("test_model_0").uv_layers} == {"UVMap"}
    assert "test_lightmap" not in bpy.data.images


def test_no_materials(game):
    _import(game, create_materials=False)
    bpy = _bpy()
    mesh = _mesh("test_model_0")
    assert {layer.name for layer in mesh.uv_layers} == {"UVMap"}
    assert len(bpy.data.materials) == 0 and len(bpy.data.images) == 0
    assert len(mesh.polygons) == fx.WORLD_FACES - 1


# --------------------------------------------------------------------------- materials


def test_materials_and_packed_images(game):
    result = _import(game)
    bpy = _bpy()
    assert result.missing_textures == [] and result.missing_wads == []
    mesh = _mesh("test_model_0")
    assert sorted(m.name for m in mesh.materials) == ["test/FloorEmb", "test/WadWall", "test/{fence"]
    for name, origin in [("FloorEmb", "bsp"), ("WadWall", "test.wad"), ("{fence", "bsp")]:
        image = bpy.data.images[name]
        assert image.packed_file is not None
        assert image["goldimporter_source"] == origin
    assert tuple(bpy.data.images["WadWall"].size) == (16, 16)
    # Each polygon uses the material of its texture.
    floor = _floor(mesh)
    assert mesh.materials[floor.material_index].name == "test/FloorEmb"
    walls = [p for p in mesh.polygons if abs(p.normal.y) > 0.5]
    assert {mesh.materials[p.material_index].name for p in walls} == {"test/WadWall"}


def _image_nodes(material):
    return {node.image.name for node in material.node_tree.nodes if node.type == "TEX_IMAGE"}


def test_lightmap_material_nodes(game):
    _import(game)
    material = _bpy().data.materials["test/FloorEmb"]
    assert _image_nodes(material) == {"FloorEmb", "test_lightmap"}
    uv = next(node for node in material.node_tree.nodes if node.type == "UVMAP")
    assert uv.uv_map == "Lightmap"
    shader = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    assert shader.inputs["Emission Strength"].default_value == pytest.approx(2.0)
    assert shader.inputs["Emission Color"].is_linked


def test_material_shading_nodes(game):
    _import(game, shading="MATERIAL")
    bpy = _bpy()
    material = bpy.data.materials["test/FloorEmb"]
    assert _image_nodes(material) == {"FloorEmb"}
    shader = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    assert shader.inputs["Base Color"].links[0].from_node.image.name == "FloorEmb"


def test_alpha_tested_material(game):
    _import(game)
    bpy = _bpy()
    fence = bpy.data.materials["test/{fence"]
    shader = next(node for node in fence.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    # On the world the see-through pixels show their colour, as editors and the game draw
    # them; only entities in the colour, texture or solid render mode cut them out.
    assert not shader.inputs["Alpha"].is_linked
    assert fence["goldimporter_masked"]
    pixels = np.array(bpy.data.images["{fence"].pixels[:]).reshape(-1, 4)
    assert (pixels[:, 3] == 0).sum() == fx.FENCE_INDICES.count(255)
    assert not bpy.data.materials["test/FloorEmb"].node_tree.nodes["Principled BSDF"].inputs["Alpha"].is_linked


def test_missing_textures_are_magenta(game):
    os.remove(game.wad_path)
    nowhere = fx.Texture("nosuchtex", 16, 16)
    tool = fx.Texture("aaatrigger", 16, 16)
    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(extra_textures=[nowhere, tool]))
    result = _import(game)
    # Sky and compiler tool textures are never reported.
    assert result.missing_textures == ["WadWall", "nosuchtex"]
    assert result.missing_wads == ["test.wad"]
    material = _bpy().data.materials["test/WadWall"]
    assert material["goldimporter_missing"]
    assert tuple(material.diffuse_color) == pytest.approx((1, 0, 1, 1))
    assert _image_nodes(material) == {"test_lightmap"}
    assert "goldimporter_missing" not in _bpy().data.materials["test/FloorEmb"]


def test_operator_warns_about_missing_textures(game, capfd):
    os.remove(game.wad_path)
    assert _op(filepath=game.map_path) == {"FINISHED"}
    out = capfd.readouterr()
    text = out.out + out.err
    assert "test: WAD files not found: test.wad" in text
    assert "test: 1 textures not found (magenta): WadWall" in text


def test_brightness_adjust(game):
    _import(game, brightness_adjust=0.25)
    pixels = np.array(_bpy().data.images["FloorEmb"].pixels[:]).reshape(32, 32, 4)
    index = fx.FLOOR.indices[0]
    expected = [min(c / 255 + 0.25, 1.0) for c in fx.FLOOR.palette[index]]
    np.testing.assert_allclose(pixels[31, 0, :3], expected, atol=1 / 255)  # 8-bit image


# --------------------------------------------------------------------------- lights and entities


def test_point_light(game):
    _import(game)
    light = _bpy().data.objects["light"]
    assert light.data.type == "POINT"
    assert tuple(light.data.color) == pytest.approx((1.0, 128 / 255, 64 / 255))
    assert light.data.energy == pytest.approx(300)
    assert tuple(light.location) == pytest.approx((0, 0, 100 * SCALE))
    assert light["_light"] == "255 128 64 300"


def test_light_power(game):
    _import(game, light_power=0.5)
    assert _bpy().data.objects["light"].data.energy == pytest.approx(150)


def _direction(obj):
    """Where a spot or sun light shines: its local -Z axis."""
    from mathutils import Vector

    return obj.matrix_world.to_quaternion() @ Vector((0, 0, -1))


def test_spot_light_points_straight_down(game):
    _import(game)
    bpy = _bpy()
    bpy.context.view_layer.update()
    spot = bpy.data.objects["light_spot"]
    assert spot.data.type == "SPOT"
    assert tuple(_direction(spot)) == pytest.approx((0, 0, -1), abs=1e-6)
    assert spot.data.spot_size == pytest.approx(radians(90))  # _cone2 45 is the half angle
    assert spot.data.spot_blend == pytest.approx(1 - 30 / 45)
    assert spot.data.energy == pytest.approx(200)
    assert tuple(spot.data.color) == pytest.approx((1, 1, 1))


def test_sun_light(game):
    _import(game)
    bpy = _bpy()
    bpy.context.view_layer.update()
    sun = bpy.data.objects["light_environment"]
    assert sun.data.type == "SUN"
    assert sun.data.energy == pytest.approx(100 / 50)
    assert tuple(sun.data.color) == pytest.approx((1, 1, 192 / 255))
    # "pitch" -45 (downwards) and yaw 90 (+y).
    h = 0.5**0.5
    assert tuple(_direction(sun)) == pytest.approx((0, h, -h), abs=1e-6)


def test_no_lights(game):
    result = _import(game, import_lights=False)
    assert result.lights == 0
    assert len(_bpy().data.lights) == 0
    assert "test_lights" not in _bpy().data.collections


def test_point_entities(game):
    result = _import(game, import_point_entities=True)
    bpy = _bpy()
    entities = bpy.data.collections["test_entities"]
    assert sorted(o.name for o in entities.objects) == ["info_landmark", "info_player_start"]
    assert result.entities == 2
    start = bpy.data.objects["info_player_start"]
    # Without entity definitions: Hammer's default 16-unit purple box.
    assert start.type == "MESH" and len(start.data.vertices) == 8
    assert start.data.vertices[0].co.x == pytest.approx(-8 * SCALE)
    assert tuple(start.rotation_euler) == pytest.approx((0, 0, pi / 2))
    assert tuple(start.location) == pytest.approx((-64 * SCALE, -64 * SCALE, 36 * SCALE))
    assert start["angles"] == "0 90 0"
    # Lights and brush entities are elsewhere; every point entity here is a box.
    assert all(o.type == "MESH" for o in entities.objects)


def test_angle_key(game):
    entities = [
        {"classname": "worldspawn", "wad": fx.WAD_PATH_KEY},
        {"classname": "info_target", "targetname": "yaw", "origin": "0 0 0", "angle": "45"},
        {"classname": "info_target", "targetname": "up", "origin": "0 0 0", "angle": "-1"},
        {"classname": "info_target", "targetname": "down", "origin": "0 0 0", "angle": "-2"},
        {"classname": "info_target", "targetname": "tilted", "origin": "0 0 0", "angles": "30 0 10"},
    ]
    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(entities=entities))
    _import(game, import_point_entities=True)
    objects = {o["targetname"]: o for o in _bpy().data.collections["test_entities"].objects}
    assert tuple(objects["yaw"].rotation_euler) == pytest.approx((0, 0, radians(45)))
    assert tuple(objects["up"].rotation_euler) == pytest.approx((0, -pi / 2, 0))
    assert tuple(objects["down"].rotation_euler) == pytest.approx((0, pi / 2, 0))
    assert tuple(objects["tilted"].rotation_euler) == pytest.approx((radians(10), radians(30), 0))


def test_no_entities_without_stitching(game):
    result = _import(game, stitch_changelevel=False)
    assert result.entities == 0
    assert "test_entities" not in _bpy().data.collections


# --------------------------------------------------------------------------- level changes


def _write_map(folder, name, data):
    path = os.path.join(folder, f"{name}.bsp")
    with open(path, "wb") as file:
        file.write(data)
    return path


def test_stitch_changelevel(game):
    bpy = _bpy()
    first = _write_map(game.maps, "first", fx.changelevel_map((100, 40, 0)))
    second = _write_map(game.maps, "second", fx.changelevel_map((0, 0, 8), other_map="first"))
    _import(first)
    result = _import(second)
    assert result.objects == 1  # the trigger_changelevel is a brush entity, not imported
    offset = np.array((100, 40, -8)) * SCALE
    assert tuple(bpy.data.objects["second_model_0"].location) == pytest.approx(tuple(offset))
    first_landmarks = bpy.data.collections["first"]["goldimporter_landmarks"]
    second_landmarks = bpy.data.collections["second"]["goldimporter_landmarks"]
    for name in second_landmarks.keys():
        assert tuple(second_landmarks[name]) == pytest.approx(tuple(first_landmarks[name]))
    # The first map stays where it is.
    assert tuple(bpy.data.objects["first_model_0"].location) == pytest.approx((0, 0, 0))


def test_no_stitch_when_disabled(game):
    bpy = _bpy()
    first = _write_map(game.maps, "first", fx.changelevel_map((100, 40, 0)))
    second = _write_map(game.maps, "second", fx.changelevel_map((0, 0, 8), other_map="first"))
    _import(first, stitch_changelevel=False)
    result = _import(second, stitch_changelevel=False)
    assert result.objects == 1
    assert tuple(bpy.data.objects["second_model_0"].location) == pytest.approx((0, 0, 0))


def test_no_stitch_without_the_other_map(game):
    second = _write_map(game.maps, "second", fx.changelevel_map((0, 0, 8), other_map="first"))
    _import(second)
    assert tuple(_bpy().data.objects["second_model_0"].location) == pytest.approx((0, 0, 0))


# --------------------------------------------------------------------------- several maps


def _floor_colour_of_material(material, width):
    image = next(
        node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image.size[0] == width
    )
    return np.array(image.pixels[:]).reshape(-1, 4)[-width, :3]  # the miptex's top-left texel


def test_two_maps_embedding_different_textures_with_the_same_name(game):
    other = fx.Texture("FloorEmb", 32, 32, fx.pattern(32, 32), fx.make_palette(128))
    bsp_data = fx.build_bsp(
        fx.make_entities(), [other, fx.Texture("WadWall", 16, 16), fx.FENCE, fx.SKY], [fx.room_model()]
    )
    second = _write_map(game.maps, "second", bsp_data)
    _import(game)
    _import(second)
    bpy = _bpy()
    expected = np.array(other.palette[other.indices[0]]) / 255
    np.testing.assert_allclose(
        _floor_colour_of_material(bpy.data.materials["second/FloorEmb"], 32), expected, atol=1 / 255
    )


def test_second_map_reports_its_missing_textures_too(game):
    os.remove(game.wad_path)
    second = _write_map(game.maps, "second", fx.make_map())
    first_result = _import(game, shading="MATERIAL")
    second_result = _import(second, shading="MATERIAL")
    assert first_result.missing_textures == ["WadWall"]
    assert second_result.missing_textures == ["WadWall"]


def test_reimport_after_removing_the_collection_uses_the_new_lightmap(game):
    _import(game)
    bpy = _bpy()
    bpy.data.collections.remove(bpy.data.collections["test"])
    # The map is recompiled: the same geometry with darker lighting.
    data = bytearray(fx.make_map())
    offset, length = struct.unpack_from("<ii", data, 4 + 8 * fx.LUMP_LIGHTING)
    data[offset : offset + length] = bytes(length)
    with open(game.map_path, "wb") as file:
        file.write(bytes(data))
    result = _import(game)
    # The old materials still exist; the new import must not use them.
    mesh = result.collection.objects[0].data
    material = next(m for m in mesh.materials if m.name.startswith("test/FloorEmb"))
    lightmap = next(
        node.image
        for node in material.node_tree.nodes
        if node.type == "TEX_IMAGE" and node.image.name.startswith("test_lightmap")
    )
    pixels = np.array(lightmap.pixels[:]).reshape(-1, 4)
    assert pixels[:, :3].max() == pytest.approx(188 / 255)  # the block for unlit faces
    assert np.count_nonzero(pixels[:, :3].sum(axis=1)) == 4  # nothing else is lit
