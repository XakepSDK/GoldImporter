"""Decals, the sky box and sprites, imported from the synthetic test map into Blender."""

import os
from math import radians

import goldsrc_fixture as fx
import numpy as np
import pytest

pytestmark = [
    pytest.mark.usefixtures("blender"),
]

SCALE = 0.03125
DECAL = fx.decal_texture("{splat", 16, 8, tint=(200, 30, 10))
# One flat colour per sky image; ft is white above its middle and black below.
SKY_COLOURS = {
    "ft": (250, 250, 250),
    "bk": (0, 200, 0),
    "lf": (0, 0, 200),
    "rt": (200, 200, 0),
    "up": (200, 0, 0),
    "dn": (0, 200, 200),
}
SPRITE_PALETTE = [(i, i, i) for i in range(255)] + [(255, 0, 255)]


def _bpy():
    import bpy

    return bpy


def _import(game, **options):
    from goldimporter import importer

    return importer.import_bsp(_bpy().context, game.map_path, importer.ImportOptions(**options))


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as file:
        file.write(data)


def _sky_colour(side, x, y):
    if side == "ft" and y >= 8:
        return (0, 0, 0)
    return SKY_COLOURS[side]


def _game(game, extra_entities=(), skyname="test", files=("decals", "sky", "sprites")):
    """The test map with more entities, and the decals.wad, sky images and sprites it uses."""
    entities = fx.make_entities()
    if skyname:
        entities[0]["skyname"] = skyname
    entities += list(extra_entities)
    _write(game.map_path, fx.make_map(entities=entities))
    valve = os.path.join(game.root, "valve")
    mod = os.path.dirname(game.maps)
    if "decals" in files:
        _write(os.path.join(valve, "decals.wad"), fx.build_wad([DECAL]))
    if "sky" in files:
        for side in SKY_COLOURS:
            _write(
                os.path.join(mod, "gfx", "env", f"Test{side}.tga"),
                fx.tga(16, 16, lambda x, y, side=side: _sky_colour(side, x, y)),
            )
    if "sprites" in files:
        indices = bytes(255 if x == 0 else 10 * x + y for y in range(8) for x in range(16))
        for name, kind, texture_format in [
            ("glow.spr", 2, 1),  # parallel, additive
            ("grass.spr", 1, 3),  # facing upright, alpha test
            ("sign.spr", 3, 2),  # oriented, index alpha
        ]:
            _write(
                os.path.join(mod, "sprites", name),
                fx.build_spr(16, 8, indices, SPRITE_PALETTE, sprite_type=kind, texture_format=texture_format),
            )
    return game


def _infodecal(origin, texture="{SPLAT"):
    return {"classname": "infodecal", "origin": origin, "texture": texture}


def _nodes(material, kind):
    return [node for node in material.node_tree.nodes if node.type == kind]


# --------------------------------------------------------------------------- decals


def test_decal_on_the_floor(game):
    _game(game, [_infodecal("10 20 1")])
    result = _import(game)
    bpy = _bpy()
    assert result.decals == 1 and result.missing_files == []
    decals = bpy.data.objects["test_decals"]
    assert decals.name in result.collection.objects
    assert decals.visible_shadow is False
    mesh = decals.data
    assert len(mesh.polygons) == 1
    assert {layer.name for layer in mesh.uv_layers} == {"UVMap", "Lightmap"}
    xs = [v.co.x / SCALE for v in mesh.vertices]
    zs = [v.co.z / SCALE for v in mesh.vertices]
    assert (min(xs), max(xs)) == pytest.approx((2, 18))
    assert zs == pytest.approx([0.25] * 4)
    assert tuple(mesh.polygons[0].normal) == pytest.approx((0, 0, 1))

    material = mesh.materials[0]
    assert material.name == "test/decal/{SPLAT"
    assert material.surface_render_method == "BLENDED"
    images = {node.image.name for node in _nodes(material, "TEX_IMAGE")}
    assert images == {"{SPLAT (decal)", "test_lightmap"}
    image = bpy.data.images["{SPLAT (decal)"]
    assert image.packed_file is not None and image["goldimporter_source"] == "decals.wad"
    pixels = np.array(image.pixels[:]).reshape(8, 16, 4)
    np.testing.assert_allclose(pixels[7, 3], [200 / 255, 30 / 255, 10 / 255, 48 / 255], atol=1 / 255)
    # Lit by the floor's lightmap.
    emission = _nodes(material, "EMISSION")[0]
    assert emission.inputs["Strength"].default_value == pytest.approx(2.0)


def test_decal_lightmap_uvs_are_the_floors(game):
    _game(game, [_infodecal("10 20 1")])
    _import(game)
    bpy = _bpy()
    world = bpy.data.objects["test_model_0"].data
    decal = bpy.data.objects["test_decals"].data
    floor = next(p for p in world.polygons if p.normal.z > 0.5)
    # The floor's lightmap UVs are an affine map of x and y; the decal's must follow it.
    loops = list(floor.loop_indices)[:3]
    xy = np.array([[*world.vertices[world.loops[k].vertex_index].co[:2], 1] for k in loops])
    uv = np.array([world.uv_layers["Lightmap"].data[k].uv[:] for k in loops])
    affine = np.linalg.solve(xy, uv)
    for loop in decal.loops:
        x, y, _z = decal.vertices[loop.vertex_index].co
        expected = np.array([x, y, 1]) @ affine
        assert tuple(decal.uv_layers["Lightmap"].data[loop.index].uv) == pytest.approx(tuple(expected), abs=1e-5)


def test_decal_with_material_shading(game):
    _game(game, [_infodecal("10 20 1")])
    _import(game, shading="MATERIAL")
    decal = _bpy().data.objects["test_decals"].data
    assert {layer.name for layer in decal.uv_layers} == {"UVMap"}
    shader = _nodes(decal.materials[0], "BSDF_PRINCIPLED")[0]
    assert shader.inputs["Base Color"].is_linked and shader.inputs["Alpha"].is_linked


def test_decal_on_a_brush_entity_needs_the_entity(game):
    ox, oy, oz = fx.DOOR_ORIGIN
    _game(game, [_infodecal(f"{ox:g} {oy:g} {oz + 8:g}")])
    assert _import(game).decals == 0
    bpy = _bpy()
    assert "test_decals" not in bpy.data.objects
    bpy.data.collections.remove(bpy.data.collections["test"])
    assert _import(game, import_brush_entities=True).decals == 1


def test_missing_decal_texture(game):
    _game(game, [_infodecal("10 20 1", "{nothere"), _infodecal("0 0 1", "{nothere")])
    result = _import(game)
    assert result.decals == 0
    assert result.missing_files == ["{nothere"]


def test_no_decals_without_the_option(game):
    _game(game, [_infodecal("10 20 1")])
    result = _import(game, import_decals=False, import_point_entities=True)
    bpy = _bpy()
    assert result.decals == 0 and "test_decals" not in bpy.data.objects
    # Without decals, the infodecal is an empty like other point entities.
    assert "infodecal" in bpy.data.objects


# --------------------------------------------------------------------------- sky


def _sky_pixel(image, direction):
    """The panorama's pixel looking along ``direction``, as Blender maps it."""
    x, y, z = direction / np.linalg.norm(direction)
    width, height = image.size
    u = 0.5 - np.arctan2(y, x) / (2 * np.pi)
    v = 0.5 + np.arcsin(z) / np.pi
    pixels = np.array(image.pixels[:]).reshape(height, width, 4)
    return pixels[min(int(v * height), height - 1), min(int(u * width), width - 1), :3]


def test_sky_becomes_the_world(game):
    _game(game)
    result = _import(game)
    bpy = _bpy()
    world = bpy.context.scene.world
    assert world.name == "sky_test" and result.missing_files == []
    texture = next(node for node in world.node_tree.nodes if node.type == "TEX_ENVIRONMENT")
    image = texture.image
    assert image.name == "sky_test" and image.packed_file is not None
    assert tuple(image.size) == (2048, 1024)
    for direction, side in [((1, 0, 0.2), "ft"), ((-1, 0, 0), "bk"), ((0, -1, 0), "lf"), ((0, 1, 0), "rt")]:
        expected = np.array(SKY_COLOURS[side]) / 255
        np.testing.assert_allclose(_sky_pixel(image, np.array(direction, float)), expected, atol=2 / 255)
    np.testing.assert_allclose(
        _sky_pixel(image, np.array([0.1, 0.2, 1])), np.array(SKY_COLOURS["up"]) / 255, atol=2 / 255
    )
    np.testing.assert_allclose(
        _sky_pixel(image, np.array([0.1, 0.2, -1])), np.array(SKY_COLOURS["dn"]) / 255, atol=2 / 255
    )
    # ft's top half is white, its bottom half black: the image is the right way up.
    np.testing.assert_allclose(_sky_pixel(image, np.array([1, 0, -0.2])), (0, 0, 0), atol=2 / 255)


def test_sky_faces_show_the_sky(game):
    _game(game)
    _import(game)
    mesh = _bpy().data.objects["test_model_0"].data
    assert len(mesh.polygons) == fx.WORLD_FACES
    ceiling = next(p for p in mesh.polygons if p.normal.z < -0.5)
    material = mesh.materials[ceiling.material_index]
    assert material.name == "test/sky" and material["goldimporter_sky"]
    assert _nodes(material, "TEX_ENVIRONMENT")[0].image.name == "sky_test"
    assert _nodes(material, "LIGHT_PATH")


def test_sky_faces_left_out_without_the_option(game):
    _game(game)
    _import(game, sky_faces=False)
    bpy = _bpy()
    assert len(bpy.data.objects["test_model_0"].data.polygons) == fx.WORLD_FACES - 1
    assert bpy.context.scene.world.name == "sky_test"


def test_no_sky_without_the_option(game):
    _game(game)
    _import(game, import_sky=False)
    bpy = _bpy()
    assert bpy.context.scene.world is None
    assert len(bpy.data.objects["test_model_0"].data.polygons) == fx.WORLD_FACES - 1
    assert not [i for i in bpy.data.images if i.name.startswith("sky_")]


def test_missing_sky_images(game):
    _game(game, skyname="nosuchsky")
    result = _import(game)
    assert result.missing_files == ["gfx/env/nosuchsky*"]
    assert len(_bpy().data.objects["test_model_0"].data.polygons) == fx.WORLD_FACES - 1


def _render(camera_location, rotation, path):
    bpy = _bpy()
    scene = bpy.context.scene
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    camera.data.lens = 50
    scene.collection.objects.link(camera)
    camera.location = camera_location
    camera.rotation_euler = rotation
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.render.resolution_x = scene.render.resolution_y = 8
    scene.view_settings.view_transform = "Standard"
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(path)
    pixels = np.array(image.pixels[:]).reshape(8, 8, 4)
    return pixels[2:6, 2:6, :3].mean(axis=(0, 1))


def test_rendered_sky(game, tmp_path):
    _game(game)
    _import(game)
    # From outside the room, looking along +X, 20 degrees up: ft's white half.
    colour = _render((0, 0, 1000 * SCALE), (radians(110), 0, radians(-90)), str(tmp_path / "ft.png"))
    np.testing.assert_allclose(colour, np.array(SKY_COLOURS["ft"]) / 255, atol=3 / 255)
    # From inside the room, looking up through the sky ceiling: up's colour.
    colour = _render((0, 0, 64 * SCALE), (radians(180), 0, 0), str(tmp_path / "up.png"))
    np.testing.assert_allclose(colour, np.array(SKY_COLOURS["up"]) / 255, atol=3 / 255)


# --------------------------------------------------------------------------- sprites


def _sprite(model, origin="0 0 64", **keys):
    return {"classname": "env_sprite", "origin": origin, "model": model, **keys}


def _evaluated_normal(obj):
    bpy = _bpy()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        normal = evaluated.matrix_world.to_3x3() @ mesh.polygons[0].normal
        size = np.ptp(np.array([list(v.co) for v in mesh.vertices]), axis=0)
        return np.array(normal.normalized()), size
    finally:
        evaluated.to_mesh_clear()


def _add_camera(location, rotation=(0, 0, 0)):
    bpy = _bpy()
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    bpy.context.scene.collection.objects.link(camera)
    camera.location = location
    camera.rotation_euler = rotation
    bpy.context.scene.camera = camera
    # In the viewport (as these tests evaluate) sprites face the 3D view: put it there too.
    view = bpy.data.objects.get("GoldSrc View")
    if view is not None:
        view.location = location
        view.rotation_euler = rotation
    return camera


def test_sprites_face_the_3d_view_in_the_viewport(game):
    _game(game, [_sprite("sprites/glow.spr", rendermode="5")])
    _import(game)
    bpy = _bpy()
    sprite = bpy.data.objects["env_sprite"]
    _add_camera((10, 3, 2), (radians(90), 0, radians(90)))
    # The view moves above the sprite, looking down; the camera stays.
    view = bpy.data.objects["GoldSrc View"]
    view.location = (0, 0, 10)
    view.rotation_euler = (0, 0, 0)
    normal, _size = _evaluated_normal(sprite)
    assert tuple(normal) == pytest.approx((0, 0, 1), abs=1e-5)


def test_additive_sprite_faces_the_camera(game):
    _game(game, [_sprite("sprites/glow.spr", rendermode="5", renderamt="128", rendercolor="255 0 0", scale="2")])
    result = _import(game)
    bpy = _bpy()
    assert result.sprites == 1 and result.missing_files == []
    sprite = bpy.data.objects["env_sprite"]
    assert sprite.name in bpy.data.collections["test_sprites"].objects
    assert tuple(sprite.location) == pytest.approx((0, 0, 64 * SCALE))
    assert sprite.visible_shadow is False
    assert sprite["rendermode"] == "5"
    material = sprite.data.materials[0]
    assert _nodes(material, "ADD_SHADER")
    assert _nodes(material, "EMISSION")[0].inputs["Strength"].default_value == pytest.approx(128 / 255)
    tint = _nodes(material, "MIX")[0].inputs[7].default_value
    assert tuple(tint) == pytest.approx((1, 0, 0, 1))
    # The camera looks along -X; a parallel sprite then faces +X, back at it.
    _add_camera((10, 3, 2), (radians(90), 0, radians(90)))
    normal, size = _evaluated_normal(sprite)
    assert tuple(normal) == pytest.approx((1, 0, 0), abs=1e-5)
    assert sorted(size) == pytest.approx(sorted((0, 16 * 2 * SCALE, 8 * 2 * SCALE)), abs=1e-6)


def test_upright_sprite_turns_about_z_towards_the_camera(game):
    _game(game, [_sprite("sprites/grass.spr")])
    _import(game)
    bpy = _bpy()
    sprite = bpy.data.objects["env_sprite"]
    _add_camera((sprite.location.x + 3, sprite.location.y + 3, sprite.location.z + 5))
    normal, _size = _evaluated_normal(sprite)
    h = 0.5**0.5
    assert tuple(normal) == pytest.approx((h, h, 0), abs=1e-5)
    # Alpha-tested, as its texture format says (rendermode 0).
    material = sprite.data.materials[0]
    assert material.surface_render_method == "DITHERED"
    assert _nodes(material, "MATH")[0].operation == "GREATER_THAN"
    image = _nodes(material, "TEX_IMAGE")[0].image
    pixels = np.array(image.pixels[:]).reshape(8, 16, 4)
    assert (pixels[:, 0, 3] == 0).all() and (pixels[:, 1:, 3] == 1).all()


def test_oriented_sprite_keeps_its_angles(game):
    _game(game, [_sprite("sprites/sign.spr", angles="0 90 0", rendermode="2", renderamt="100")])
    _import(game)
    bpy = _bpy()
    sprite = bpy.data.objects["env_sprite"]
    assert not sprite.modifiers
    assert tuple(sprite.rotation_euler) == pytest.approx((0, 0, radians(90)))
    bpy.context.view_layer.update()
    normal, _size = _evaluated_normal(sprite)
    # Seen by a viewer looking along the entity's forward axis (+Y): it faces -Y.
    assert tuple(normal) == pytest.approx((0, -1, 0), abs=1e-6)
    material = sprite.data.materials[0]
    assert material.surface_render_method == "BLENDED"
    multiply = next(node for node in _nodes(material, "MATH") if node.operation == "MULTIPLY")
    assert multiply.inputs[1].default_value == pytest.approx(100 / 255)


def test_named_sprites_wait_for_a_trigger_unless_started_on(game):
    _game(
        game,
        [
            _sprite("sprites/glow.spr", targetname="off"),
            _sprite("sprites/glow.spr", targetname="on", spawnflags="1"),
        ],
    )
    _import(game)
    bpy = _bpy()
    assert bpy.data.objects["off"].hide_render and bpy.data.objects["off"].hide_viewport
    assert not bpy.data.objects["on"].hide_render


def test_env_glow(game):
    glow = {"classname": "env_glow", "origin": "0 0 32", "model": "sprites/glow.spr", "rendermode": "3"}
    _game(game, [glow])
    assert _import(game).sprites == 1
    assert _nodes(_bpy().data.objects["env_glow"].data.materials[0], "ADD_SHADER")


def test_missing_sprite(game):
    _game(game, [_sprite("sprites/nothere.spr"), _sprite("sprites/nothere.spr")])
    result = _import(game)
    assert result.sprites == 0
    assert result.missing_files == ["sprites/nothere.spr"]


def test_no_sprites_without_the_option(game):
    _game(game, [_sprite("sprites/glow.spr")])
    result = _import(game, import_sprites=False, import_point_entities=True)
    bpy = _bpy()
    assert result.sprites == 0 and "test_sprites" not in bpy.data.collections
    assert bpy.data.objects["env_sprite"].type == "MESH"  # a box, as an entity without a sprite


# --------------------------------------------------------------------------- the operator


def test_operator_options(game):
    bpy = _bpy()
    _game(game, [_infodecal("10 20 1"), _sprite("sprites/glow.spr")])
    assert bpy.ops.goldimporter.bsp(filepath=game.map_path) == {"FINISHED"}
    assert "test_decals" in bpy.data.objects and "env_sprite" in bpy.data.objects
    assert bpy.context.scene.world.name == "sky_test"


def test_operator_options_off(game):
    bpy = _bpy()
    _game(game, [_infodecal("10 20 1"), _sprite("sprites/glow.spr")])
    result = bpy.ops.goldimporter.bsp(
        filepath=game.map_path, import_decals=False, import_sky=False, import_sprites=False,
        import_point_entities=False,
    )
    assert result == {"FINISHED"}
    assert "test_decals" not in bpy.data.objects and "env_sprite" not in bpy.data.objects
    assert bpy.context.scene.world is None


def test_operator_reports_missing_files(game, capfd):
    _game(game, [_sprite("sprites/nothere.spr")])
    assert _bpy().ops.goldimporter.bsp(filepath=game.map_path) == {"FINISHED"}
    out = capfd.readouterr()
    assert "test: files not found: sprites/nothere.spr" in out.out + out.err


def test_entity_colour_keys_in_order():
    from goldimporter.scenery import entity_colour

    assert entity_colour({}) == (1.0, 1.0, 1.0)
    assert entity_colour({"rendercolor": "0 0 0", "_light": "255 128 0 200"}) == pytest.approx((1, 128 / 255, 0))
    # Three numbers at most 1 are read as 0-1.
    assert entity_colour({"color": "1 0.5 0"}) == pytest.approx((1, 0.5, 0))
