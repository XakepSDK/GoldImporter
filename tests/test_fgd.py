"""Entity definitions (FGD): the reader, and their use by the importer and the sidebar."""

import os

import goldsrc_fixture as fx
import mdl_fixture
import pytest

from goldimporter.fgd import FgdError, find_fgds, parse_fgd, read_fgd, tokenize

SCALE = 0.03125

FGD = """
// A small game definition, written for these tests.
@mapsize(-4096, 4096)

@BaseClass = Targetname [ targetname(target_source) : "Name" ]
@BaseClass = Angles [ angles(string) : "Pitch Yaw Roll (Y Z X)" : "0 0 0" ]
@BaseClass base(Targetname) size(-8 -8 -8, 8 8 8) color(255 0 0) = Glowing
[
    rendermode(choices) : "Render Mode" : 0 : "How it is drawn" =
    [
        0 : "Normal"
        5 : "Additive"
    ]
]

@SolidClass = worldspawn : "World entity" [ skyname(string) : "Sky" ]

@PointClass base(Glowing, Angles) studio("models/crate.mdl") = item_crate : "A crate" +
    " you can break"
[
    health(integer) : "Strength" : 20 : "Damage it takes"
    spawnflags(flags) =
    [
        1 : "Start Open" : 0
        4 : "Breakable" : 1
        8 : "Silent" : 1
    ]
]

@PointClass base(Targetname) size(16 16 72) iconsprite("sprites/x.spr") = info_player_start : "Player start" []

@PointClass base(Targetname) = info_target : "Target" []

@SolidClass base(Targetname) = func_wall : "Wall"
[
    rendermode(choices) : "Render Mode" : 2 = [ 2 : "Texture" ]
]
"""


# --------------------------------------------------------------------------- the reader


def test_classes_and_kinds():
    fgd = parse_fgd(FGD)
    assert {c.name for c in fgd.point_classes()} == {"item_crate", "info_player_start", "info_target"}
    assert fgd.get("FUNC_WALL").is_solid
    assert fgd.get("glowing").kind == "BaseClass"


def test_extra_strings_after_the_description():
    # Some editors' FGDs add a help link after the description, and help to choices.
    fgd = parse_fgd(
        '@PointClass size(-4 -4 -4, 4 4 4) = thing : "A thing" : "http://example.invalid/thing"\n'
        '[\n  health(integer) : "Health" : 10\n'
        '  spawnflags(flags) = [ 1 : "Dark" : 0 : "Starts dark" ]\n]\n'
    )
    thing = fgd.get("thing")
    assert thing.description == "A thing"
    assert set(thing.keys) == {"health", "spawnflags"}
    assert thing.keys["spawnflags"].choices[0].name == "Dark"


def test_sequence_and_angle_helpers():
    fgd = parse_fgd(
        '@BaseClass flags(Light, Angle) sequence(2) = Base []\n'
        '@PointClass base(Base) studio("models/x.mdl") = thing []\n'
        '@PointClass = other []\n'
    )
    assert fgd.get("thing").sequence == 2 and fgd.get("thing").has_direction
    assert fgd.get("other").sequence is None and not fgd.get("other").has_direction


def test_description_joined_with_plus():
    assert parse_fgd(FGD).get("item_crate").description == "A crate you can break"


def test_keys_come_from_bases_and_own_keys_win():
    fgd = parse_fgd(FGD)
    crate = fgd.get("item_crate")
    assert list(crate.keys) == ["targetname", "rendermode", "angles", "health", "spawnflags"]
    health = crate.keys["health"]
    assert (health.type, health.label, health.default, health.help) == ("integer", "Strength", "20", "Damage it takes")
    assert fgd.get("func_wall").keys["rendermode"].default == "2"


def test_choices_and_flags():
    crate = parse_fgd(FGD).get("item_crate")
    rendermode = crate.keys["rendermode"]
    assert [(c.value, c.name) for c in rendermode.choices] == [("0", "Normal"), ("5", "Additive")]
    assert rendermode.help == "How it is drawn"
    flags = crate.keys["spawnflags"]
    assert flags.type == "flags"
    assert [(c.value, c.default) for c in flags.choices] == [("1", False), ("4", True), ("8", True)]


def test_default_keys_sum_default_flags():
    crate = parse_fgd(FGD).get("item_crate")
    assert crate.default_keys() == {"rendermode": "0", "angles": "0 0 0", "health": "20", "spawnflags": "12"}


def test_helpers_and_their_inheritance():
    fgd = parse_fgd(FGD)
    crate = fgd.get("item_crate")
    assert crate.size == ((-8, -8, -8), (8, 8, 8))  # from the Glowing base
    assert crate.color == (255, 0, 0)
    assert crate.studio == "models/crate.mdl"
    start = fgd.get("info_player_start")
    assert start.size == ((-8, -8, -36), (8, 8, 36))  # a single size is centred
    assert start.iconsprite == "sprites/x.spr"


def test_unknown_base_is_ignored():
    fgd = parse_fgd('@PointClass base(Nowhere) = thing : "x" [ a(string) : "A" ]')
    assert list(fgd.get("thing").keys) == ["a"]


def test_recursive_bases_do_not_loop():
    fgd = parse_fgd("@BaseClass base(B) = A [ a(string) ]\n@BaseClass base(A) = B [ b(string) ]")
    assert set(fgd.get("a").keys) == {"a", "b"}


def test_tokens_keep_comments_out_and_count_lines():
    tokens = tokenize('// comment\n@PointClass = a : "x" // more\n[]')
    assert [t.text for t in tokens] == ["@PointClass", "=", "a", ":", "x", "[", "]"]
    assert tokens[0].line == 2


def test_errors_name_the_line():
    with pytest.raises(FgdError, match=r"<fgd>:2"):
        parse_fgd('\n@PointClass "oops" = a []')


def test_include_and_later_files_win(tmp_path):
    (tmp_path / "base.fgd").write_text('@PointClass = a : "from base" []\n@PointClass = b : "b" []')
    (tmp_path / "mod.fgd").write_text('@include "base.fgd"\n@PointClass = a : "from mod" []')
    fgd = read_fgd([str(tmp_path / "mod.fgd")])
    assert fgd.get("a").description == "from mod"
    assert fgd.get("b") is not None


def test_find_fgds(tmp_path):
    (tmp_path / "x.FGD").write_text("")
    (tmp_path / "y.txt").write_text("")
    assert find_fgds([str(tmp_path), str(tmp_path / "missing")]) == [str(tmp_path / "x.FGD")]


@pytest.mark.original
def test_the_counter_strike_fgd():
    root = os.environ.get("GOLDSRC_DIR")
    path = os.path.join(root or "", "cstrike", "halflife-cs.fgd")
    if not root or not os.path.isfile(path):
        pytest.skip("set GOLDSRC_DIR to a Half-Life folder with cstrike/halflife-cs.fgd")
    fgd = read_fgd([path])
    assert len(fgd.point_classes()) > 30
    armoury = fgd.get("armoury_entity")
    assert armoury.keys["item"].choices[4].name == "weapon_ak47"
    assert fgd.get("hostage_entity").keys["model"].default == "models/hostage.mdl"


# --------------------------------------------------------------------------- in Blender


@pytest.fixture
def fgd_game(game, blender):
    mod = os.path.dirname(game.maps)
    with open(os.path.join(mod, "test.fgd"), "w") as file:
        file.write(FGD)
    os.makedirs(os.path.join(mod, "models"), exist_ok=True)
    with open(os.path.join(mod, "models", "crate.mdl"), "wb") as file:
        file.write(mdl_fixture.crate_model())
    entities = fx.make_entities(fx.WAD_PATH_KEY) + [
        {"classname": "item_crate", "origin": "8 8 8", "health": "5"},
        {"classname": "info_target", "origin": "0 0 0", "targetname": "t1"},
    ]
    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(entities=entities))
    return game


def _import(bpy, game, **options):
    options.setdefault("import_point_entities", True)
    assert bpy.ops.goldimporter.bsp(filepath=game.map_path, **options) == {"FINISHED"}


def _entity(bpy, classname):
    return next(o for o in bpy.context.scene.objects if o.get("classname") == classname)


def test_import_finds_the_mods_fgd(fgd_game, blender):
    _import(blender, fgd_game)
    root = blender.data.collections["test"]
    assert root["goldimporter_fgd"].endswith("test.fgd")


def test_entity_without_model_key_shows_its_classes_model(fgd_game, blender):
    _import(blender, fgd_game)
    crate = _entity(blender, "item_crate")
    assert crate.type == "MESH"
    assert "model" not in crate  # the map's keys only
    assert len([o for o in blender.context.scene.objects if o.get("classname") == "item_crate"]) == 1


def test_point_entity_drawn_at_its_classes_size(fgd_game, blender):
    import bpy

    _import(bpy, fgd_game, import_models=False)
    start = _entity(bpy, "info_player_start")
    # No icon sprite file in the test game: a box of the class's size (16 16 72, centred).
    assert start.type == "MESH"
    xs, ys, zs = zip(*(tuple(v.co) for v in start.data.vertices), strict=True)
    assert (min(zs), max(zs)) == pytest.approx((-36 * SCALE, 36 * SCALE))
    assert (min(xs), max(xs)) == pytest.approx((-8 * SCALE, 8 * SCALE))
    # info_target names no colour: Hammer's purple.
    target = _entity(bpy, "info_target")
    assert tuple(target.color[:3]) == pytest.approx((220 / 255, 30 / 255, 220 / 255))
    assert target.material_slots[0].material.name.startswith("entity 220 30 220")


def test_add_entity_fills_in_defaults(fgd_game, blender):
    _import(blender, fgd_game)
    assert blender.ops.goldsrc.add_entity(classname="item_crate") == {"FINISHED"}
    obj = blender.context.active_object
    assert obj["health"] == "20" and obj["spawnflags"] == "12" and obj["rendermode"] == "0"
    assert tuple(obj.color[:3]) == pytest.approx((1, 0, 0))


def test_set_toggle_and_default_keys(fgd_game, blender):
    _import(blender, fgd_game)
    crate = _entity(blender, "item_crate")
    blender.context.view_layer.objects.active = crate
    assert blender.ops.goldsrc.set_key(key="rendermode", value="5", use_value=True) == {"FINISHED"}
    assert crate["rendermode"] == "5"
    assert blender.ops.goldsrc.set_key(key="spawnflags") == {"FINISHED"}  # the default flags
    assert crate["spawnflags"] == "12"
    blender.ops.goldsrc.toggle_flag(key="spawnflags", bit=1)
    assert crate["spawnflags"] == "13"
    blender.ops.goldsrc.toggle_flag(key="spawnflags", bit=4)
    assert crate["spawnflags"] == "9"


def test_key_help_description(fgd_game, blender):
    from goldimporter import editor

    _import(blender, fgd_game)
    blender.context.view_layer.objects.active = _entity(blender, "item_crate")
    props = type("P", (), {"key": "health"})()
    text = editor.GOLDSRC_OT_key_help.description(blender.context, props)
    assert "Strength" in text and "Damage it takes" in text


def test_preference_fgd_paths(game, blender, tmp_path):
    path = tmp_path / "extra.fgd"
    path.write_text('@PointClass = my_thing : "Mine" [ size(integer) : "Size" : 3 ]')
    prefs = blender.context.preferences.addons.get("goldimporter")
    if prefs is None:
        pytest.skip("the add-on is registered without preferences in this test run")
    prefs.preferences.fgd_paths = str(path)
    _import(blender, game)
    assert blender.ops.goldsrc.add_entity(classname="my_thing") == {"FINISHED"}
    assert blender.context.active_object["size"] == "3"


class _Stub:
    """Stands in for a UILayout: takes every call, so a panel's draw() can run headless."""

    def __getattr__(self, name):
        return self

    def __call__(self, *args, **kwargs):
        return self

    def __setattr__(self, name, value):
        pass

    def panel(self, *args, **kwargs):
        return self, self


@pytest.mark.parametrize("classname", ["item_crate", "info_target", "worldspawn", "light"])
def test_panels_draw_without_errors(fgd_game, blender, classname):
    from goldimporter import editor

    _import(blender, fgd_game)
    obj = _entity(blender, classname)
    blender.context.view_layer.objects.active = obj
    for panel in (editor.GOLDSRC_PT_entity, editor.GOLDSRC_PT_report, editor.GOLDSRC_PT_filters):
        holder = type("Holder", (), {"layout": _Stub()})()
        panel.draw(holder, blender.context)


# --------------------------------------------------------------------------- the editor look


def test_icon_sprite_from_the_fgd(fgd_game, blender):
    mod = os.path.dirname(fgd_game.maps)
    os.makedirs(os.path.join(mod, "sprites"), exist_ok=True)
    palette = [(i, i, i) for i in range(256)]
    with open(os.path.join(mod, "sprites", "x.spr"), "wb") as file:
        file.write(fx.build_spr(16, 16, bytes([1] * 256), palette))
    _import(blender, fgd_game)
    start = _entity(blender, "info_player_start")
    assert start.type == "MESH" and len(start.data.vertices) == 4  # the icon's quad
    assert start["classname"] == "info_player_start" and "model" not in start


def _door_map(game, **keys):
    entities = fx.make_entities(fx.WAD_PATH_KEY)
    door = next(e for e in entities if e["classname"] == "func_door")
    door.update(keys)
    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(entities=entities))


def _door_material(bpy):
    door = next(o for o in bpy.context.scene.objects if o.get("targetname") == "door1")
    return door, door.material_slots[0].material


def test_brush_entities_shown_by_default(game, blender):
    assert blender.ops.goldimporter.bsp(filepath=game.map_path) == {"FINISHED"}
    assert any(o.get("classname") == "func_door" for o in blender.context.scene.objects)


def test_render_mode_texture_is_see_through(game, blender):
    _door_map(game, rendermode="2", renderamt="102")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    door, material = _door_material(blender)
    assert door.material_slots[0].link == "OBJECT"
    assert material.surface_render_method == "BLENDED"
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert shader.inputs["Alpha"].default_value == pytest.approx(0.4)
    # The world keeps its opaque material.
    world = blender.data.objects["test_model_0"]
    assert all(s.material is None or s.material.surface_render_method != "BLENDED" for s in world.material_slots)


def test_render_amount_zero_stays_findable(game, blender):
    _door_map(game, rendermode="2", renderamt="0")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    _door, material = _door_material(blender)
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert shader.inputs["Alpha"].default_value == pytest.approx(0.2)


def test_render_mode_additive(game, blender):
    _door_map(game, rendermode="5", renderamt="255")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    _door, material = _door_material(blender)
    kinds = {n.type for n in material.node_tree.nodes}
    assert {"ADD_SHADER", "BSDF_TRANSPARENT"} <= kinds


def test_render_mode_colour_does_not_tint(game, blender):
    # Editors draw colour mode as texture mode: rendercolor does not tint brushes.
    _door_map(game, rendermode="1", renderamt="255", rendercolor="255 0 0")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    _door, material = _door_material(blender)
    assert material.surface_render_method == "BLENDED"
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert shader.inputs["Emission Color"].is_linked


def test_render_mode_glow_is_additive(game, blender):
    _door_map(game, rendermode="3", renderamt="128")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    _door, material = _door_material(blender)
    assert {"ADD_SHADER", "BSDF_TRANSPARENT"} <= {n.type for n in material.node_tree.nodes}


def _fence_door_map(game, **keys):
    entities = fx.make_entities(fx.WAD_PATH_KEY)
    door = next(e for e in entities if e["classname"] == "func_door")
    door.update(keys)
    bsp = fx.build_bsp(
        entities,
        [fx.FLOOR, fx.Texture(fx.WADWALL.name, 16, 16), fx.FENCE, fx.SKY],
        [fx.room_model(), fx.cube_model(texture=fx.TEX_FENCE)],
    )
    with open(game.map_path, "wb") as file:
        file.write(bsp)


def test_render_mode_solid_cuts_out_masked_textures(game, blender):
    _fence_door_map(game, rendermode="4", renderamt="255")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    _door, material = _door_material(blender)
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    assert material.surface_render_method == "DITHERED"
    assert shader.inputs["Alpha"].is_linked
    # The world's fence keeps its see-through pixels' colour, as in an editor.
    world = blender.data.materials["test/{fence"]
    assert not world.node_tree.nodes["Principled BSDF"].inputs["Alpha"].is_linked


def test_render_mode_solid_at_amount_zero_is_faint(game, blender):
    _fence_door_map(game, rendermode="4", renderamt="0")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    _door, material = _door_material(blender)
    assert material.surface_render_method == "BLENDED"
    multiply = next(n for n in material.node_tree.nodes if n.type == "MATH")
    assert multiply.inputs[1].default_value == pytest.approx(0.2)


def test_trigger_texture_is_half_see_through(game, blender):
    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(extra_textures=[fx.Texture("AAATRIGGER", 16, 16), fx.Texture("NULL", 16, 16)]))
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    trigger = blender.data.materials["test/AAATRIGGER"]
    assert trigger.surface_render_method == "BLENDED"
    shader = trigger.node_tree.nodes["Principled BSDF"]
    assert shader.inputs["Alpha"].default_value == pytest.approx(0.5)
    # Other tool textures are drawn opaque.
    assert blender.data.materials["test/NULL"].surface_render_method != "BLENDED"


def test_normal_render_mode_keeps_shared_materials(game, blender):
    _door_map(game, rendermode="0")
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    door, _material = _door_material(blender)
    assert door.material_slots[0].link == "DATA"


# --------------------------------------------------------------------------- an editor's look


EDITOR_FGD = FGD + """
@PointClass base(Targetname) flags(Angle) color(0 255 0) = info_arrow : "Faces somewhere" []
@PointClass iconsprite("sprites/packed.spr") = info_packed : "Icon from an archive" []
@PointClass iconsprite("sprites/packed.spr") = light : "Invisible light source" []
"""


def _pak(files: dict[str, bytes]) -> bytes:
    import struct

    body = b""
    entries = b""
    for name, data in files.items():
        entries += name.encode().ljust(56, b"\0") + struct.pack("<ii", 12 + len(body), len(data))
        body += data
    return b"PACK" + struct.pack("<ii", 12 + len(body), len(entries)) + body + entries


@pytest.fixture
def editor_game(fgd_game):
    """An editor's FGD, its sprites.pak in the folder above (as editors keep them)."""
    mod = os.path.dirname(fgd_game.maps)
    with open(os.path.join(mod, "test.fgd"), "w") as file:
        file.write(EDITOR_FGD)
    palette = [(i, i, i) for i in range(256)]
    spr = fx.build_spr(32, 16, bytes([200] * 512), palette, texture_format=3)
    with open(os.path.join(os.path.dirname(mod), "sprites.pak"), "wb") as file:
        file.write(_pak({"sprites/packed.spr": spr}))
    entities = fx.make_entities(fx.WAD_PATH_KEY) + [
        {"classname": "info_arrow", "origin": "0 0 0", "angles": "0 90 0"},
        {"classname": "info_packed", "origin": "16 0 0", "rendercolor": "255 0 0"},
        {"classname": "info_target", "origin": "32 0 0"},
    ]
    with open(fgd_game.map_path, "wb") as file:
        file.write(fx.make_map(entities=entities))
    return fgd_game


def test_angled_classes_get_a_direction_arrow(editor_game, blender):
    _import(blender, editor_game)
    arrow = _entity(blender, "info_arrow")
    assert len(arrow.material_slots) == 2
    assert arrow.material_slots[1].material.name.startswith("entity 255 255 255")
    xs = [v.co.x for v in arrow.data.vertices]
    # 1.25 times the 16-unit box from its centre.
    assert max(xs) == pytest.approx(20 * SCALE)
    # Boxes without the helper have no arrow.
    assert len(_entity(blender, "info_target").material_slots) == 1


def test_boxes_are_shaded_by_face_direction(editor_game, blender):
    _import(blender, editor_game)
    material = _entity(blender, "info_arrow").material_slots[0].material
    dot = next(n for n in material.node_tree.nodes if n.type == "VECT_MATH")
    assert tuple(dot.inputs[1].default_value) == pytest.approx(tuple(c / 14**0.5 for c in (1, 2, 3)))


def test_icon_from_an_editors_sprites_pak(editor_game, blender):
    _import(blender, editor_game)
    icon = _entity(blender, "info_packed")
    assert icon.type == "MESH" and len(icon.data.vertices) == 4
    xs = [v.co.x for v in icon.data.vertices]
    # 16 units across its longer side, whatever its pixels.
    assert max(xs) - min(xs) == pytest.approx(16 * SCALE)
    tint = next(n for n in icon.material_slots[0].material.node_tree.nodes if n.type == "MIX")
    assert tuple(tint.inputs[7].default_value)[:3] == pytest.approx((1, 0, 0))


def test_model_in_a_render_mode_is_see_through(fgd_game, blender):
    entities = fx.make_entities(fx.WAD_PATH_KEY) + [
        {"classname": "item_crate", "origin": "8 8 8", "rendermode": "2", "renderamt": "10"},
    ]
    with open(fgd_game.map_path, "wb") as file:
        file.write(fx.make_map(entities=entities))
    _import(blender, fgd_game)
    crate = _entity(blender, "item_crate")
    material = crate.material_slots[0].material
    assert crate.material_slots[0].link == "OBJECT"
    assert material.surface_render_method == "BLENDED"
    assert "goldimporter_mdl_key" not in material
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    alpha = shader.inputs["Alpha"]
    value = alpha.links[0].from_node.inputs[1].default_value if alpha.is_linked else alpha.default_value
    assert value == pytest.approx(51 / 255)


def test_editor_folder_gives_fgd_tool_textures_and_icons(fgd_game, blender, tmp_path):
    from goldimporter import importer

    editor = tmp_path / "jack"
    (editor / "halflife").mkdir(parents=True)
    (editor / "halflife" / "halflife.fgd").write_text(EDITOR_FGD)
    tool = fx.Texture("aaatrigger", 16, 16, fx.pattern(16, 16), fx.make_palette(4))
    (editor / "halflife" / "zhlt.wad").write_bytes(fx.build_wad([tool]))
    spr = fx.build_spr(16, 16, bytes([200] * 256), [(i, i, i) for i in range(256)], texture_format=3)
    (editor / "sprites.pak").write_bytes(_pak({"sprites/packed.spr": spr}))
    os.remove(os.path.join(os.path.dirname(fgd_game.maps), "test.fgd"))
    entities = fx.make_entities(fx.WAD_PATH_KEY) + [{"classname": "info_packed", "origin": "16 0 0"}]
    with open(fgd_game.map_path, "wb") as file:
        file.write(fx.make_map(extra_textures=[fx.Texture("AAATRIGGER", 16, 16)], entities=entities))
    options = importer.ImportOptions(import_point_entities=True, editor_folder=str(editor))
    result = importer.import_bsp(blender.context, fgd_game.map_path, options)
    assert [os.path.basename(p) for p in result.fgd_files] == ["halflife.fgd"]
    trigger = blender.data.materials["test/AAATRIGGER"]
    sources = {n.image.get("goldimporter_source") for n in trigger.node_tree.nodes if n.type == "TEX_IMAGE"}
    assert "zhlt.wad" in sources
    icon = _entity(blender, "info_packed")
    assert icon.type == "MESH" and len(icon.data.vertices) == 4


@pytest.mark.parametrize("folder", ["", "nowhere", "editor"])
def test_import_dialog_draws_without_errors(blender, tmp_path, folder):
    from types import SimpleNamespace

    import goldimporter

    if folder == "editor":
        (tmp_path / "zhlt.wad").write_bytes(b"")
    preferences = SimpleNamespace(editor_folder=str(tmp_path / folder) if folder else "", wadpath="", fgd_paths="")
    goldimporter.draw_game_data(_Stub(), preferences)
    operator = SimpleNamespace(
        layout=_Stub(),
        create_materials=True,
        shading="LIGHTMAP",
        import_lights=True,
        import_sky=True,
    )
    goldimporter.GOLDIMPORTER_OT_bsp.draw(operator, blender.context)


def test_lights_show_their_icon(editor_game, blender):
    _import(blender, editor_game)
    lights = [o for o in blender.context.scene.objects if o.type == "LIGHT" and o.get("classname") == "light"]
    assert lights
    for light in lights:
        icons = [c for c in light.children if c.type == "MESH"]
        assert len(icons) == 1
        icon = icons[0]
        # The light is the entity; the icon carries no keys and is not picked by clicks.
        assert "classname" not in icon and icon.hide_select
        assert icon.modifiers and icon.modifiers[0].type == "NODES"


def test_class_picker_lists_fgd_classes_with_descriptions(fgd_game, blender):
    from goldimporter import editor

    _import(blender, fgd_game)
    items = editor.class_items(blender.context)
    names = [i[0] for i in items]
    assert "item_crate" in names and "func_wall" not in names
    crate = next(i for i in items if i[0] == "item_crate")
    assert "A crate you can break" in crate[1]
    brushes = [i[0] for i in editor.class_items(blender.context, solid=True)]
    assert "func_wall" in brushes and "item_crate" not in brushes


def test_change_class_keeps_keys_and_restyles_the_box(fgd_game, blender):
    _import(blender, fgd_game, import_models=False)
    target = _entity(blender, "info_target")
    blender.context.view_layer.objects.active = target
    assert blender.ops.goldsrc.change_class(class_choice="item_crate") == {"FINISHED"}
    assert target["classname"] == "item_crate" and target["targetname"] == "t1"
    assert target["health"] == "20"  # the new class's defaults fill in what is missing
    assert tuple(target.color[:3]) == pytest.approx((1, 0, 0))
    assert target.name.startswith("item_crate")


def test_add_entity_from_the_picker_is_a_box(fgd_game, blender):
    _import(blender, fgd_game)
    assert blender.ops.goldsrc.add_entity(class_choice="info_player_start") == {"FINISHED"}
    obj = blender.context.active_object
    assert obj["classname"] == "info_player_start" and obj.type == "MESH"
    zs = [v.co.z for v in obj.data.vertices]
    assert max(zs) - min(zs) == pytest.approx(72 * SCALE)


def test_follow_view_without_a_window_does_nothing(blender):
    from goldimporter import editor

    assert editor.follow_view() > 0


def test_maps_panel_lists_and_imports(game, blender):
    from goldimporter import mapbrowser

    # Without a folder set, the folder of an imported map is used.
    blender.ops.goldimporter.bsp(filepath=game.map_path)
    with open(os.path.join(game.maps, "other.bsp"), "wb") as file:
        file.write(fx.make_map())
    assert mapbrowser.game_folder(blender.context) == game.root
    assert blender.ops.goldsrc.refresh_maps() == {"FINISHED"}
    state = blender.context.window_manager.goldsrc_maps
    assert [(m.mod, m.name) for m in state.maps] == [("mod", "other"), ("mod", "test")]
    holder = type("Holder", (), {"layout": _Stub()})()
    mapbrowser.GOLDSRC_PT_maps.draw(holder, blender.context)
    before = len([c for c in blender.data.collections if "goldimporter_map" in c])
    # The map already in the scene is refused; the other one comes in.
    assert blender.ops.goldsrc.import_map(path=state.maps[1].path) == {"CANCELLED"}
    state.index = 0
    assert blender.ops.goldsrc.import_map() == {"FINISHED"}
    assert len([c for c in blender.data.collections if "goldimporter_map" in c]) == before + 1
