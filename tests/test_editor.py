"""The Hammer-style tools: entity keys, sync on move, filters, find, targets, add entity."""

import os
from math import radians

import pytest

pytestmark = [
    pytest.mark.usefixtures("blender"),
]

SCALE = 0.03125


def _bpy():
    import bpy

    return bpy


def _import(game, **options):
    bpy = _bpy()
    options.setdefault("import_point_entities", True)
    options.setdefault("import_brush_entities", True)
    assert bpy.ops.goldimporter.bsp(filepath=game.map_path, **options) == {"FINISHED"}
    return bpy


def _entity(classname):
    return next(o for o in _bpy().context.scene.objects if o.get("classname") == classname)


def _update():
    _bpy().context.view_layer.update()


def test_world_carries_worldspawn_keys(game):
    _import(game)
    world = _bpy().data.objects["test_model_0"]
    assert world["classname"] == "worldspawn"
    assert "wad" in world


def test_class_list_is_filled_after_import(game):
    bpy = _import(game)
    names = {item.name: item.count for item in bpy.context.scene.goldsrc.classes}
    assert names["info_player_start"] == 1
    assert names["light"] == 1
    assert "worldspawn" in names


def test_moving_an_entity_updates_origin_and_angles(game):
    bpy = _import(game)
    start = _entity("info_player_start")
    start.location = (64 * SCALE, -32 * SCALE, 8 * SCALE)
    start.rotation_euler = (0.0, 0.0, radians(90))
    _update()
    assert start["origin"] == "64 -32 8"
    pitch, yaw, roll = (float(v) for v in start["angles"].split())
    assert (pitch, yaw, roll) == pytest.approx((0, 90, 0))
    assert bpy.context.scene.goldsrc.sync_keys


def test_no_sync_when_turned_off(game):
    bpy = _import(game)
    bpy.context.scene.goldsrc.sync_keys = False
    start = _entity("info_player_start")
    before = start["origin"]
    start.location.x += 1.0
    _update()
    assert start["origin"] == before


def test_turning_a_spot_light_writes_its_pitch(game):
    _import(game)
    spot = _entity("light_spot")
    # Point it straight along +X, level.
    spot.rotation_mode = "QUATERNION"
    from mathutils import Vector

    spot.rotation_quaternion = Vector((1.0, 0.0, 0.0)).to_track_quat("-Z", "Y")
    _update()
    assert float(spot["pitch"]) == pytest.approx(0, abs=1e-3)
    assert float(spot["angles"].split()[1]) == pytest.approx(0, abs=1e-3)


def test_apply_keys_moves_and_turns(game):
    bpy = _import(game)
    start = _entity("info_player_start")
    bpy.context.scene.goldsrc.sync_keys = False
    start["origin"] = "10 20 30"
    start["angles"] = "0 180 0"
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    start.select_set(True)
    assert bpy.ops.goldsrc.apply_keys() == {"FINISHED"}
    assert tuple(start.location) == pytest.approx((10 * SCALE, 20 * SCALE, 30 * SCALE))
    assert start.rotation_euler.z == pytest.approx(radians(180))


def test_apply_keys_on_a_light_sets_colour_and_direction(game):
    bpy = _import(game)
    spot = _entity("light_spot")
    bpy.context.scene.goldsrc.sync_keys = False
    spot["_light"] = "255 0 0 100"
    spot["pitch"] = "-90"
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    spot.select_set(True)
    bpy.ops.goldsrc.apply_keys()
    from mathutils import Vector

    assert tuple(spot.data.color) == pytest.approx((1, 0, 0))
    down = spot.rotation_quaternion @ Vector((0, 0, -1))
    assert tuple(down) == pytest.approx((0, 0, -1), abs=1e-6)


def test_add_and_remove_key(game):
    bpy = _import(game)
    start = _entity("info_player_start")
    bpy.context.view_layer.objects.active = start
    props = bpy.context.scene.goldsrc
    props.new_key, props.new_value = "targetname", "spawn1"
    assert bpy.ops.goldsrc.add_key() == {"FINISHED"}
    assert start["targetname"] == "spawn1"
    assert bpy.ops.goldsrc.remove_key(key="targetname") == {"FINISHED"}
    assert "targetname" not in start
    # The class can't be removed.
    assert bpy.ops.goldsrc.remove_key(key="classname") == {"CANCELLED"}


def test_select_class(game):
    bpy = _import(game)
    assert bpy.ops.goldsrc.select_class(classname="light") == {"FINISHED"}
    assert [o["classname"] for o in bpy.context.selected_objects] == ["light"]


def test_find_entities_by_key_value(game):
    bpy = _import(game)
    assert bpy.ops.goldsrc.find_entities(key="targetname", value="door1", exact=True) == {"FINISHED"}
    selected = bpy.context.selected_objects
    assert len(selected) == 1 and selected[0]["targetname"] == "door1"
    bpy.ops.goldsrc.find_entities(classname="light")
    assert {o["classname"] for o in bpy.context.selected_objects} == {"light", "light_spot", "light_environment"}


def test_select_targets_and_callers(game):
    bpy = _import(game)
    start = _entity("info_player_start")
    door = next(o for o in bpy.context.scene.objects if o.get("targetname") == "door1")
    start["target"] = "door1"
    bpy.context.view_layer.objects.active = start
    bpy.ops.goldsrc.select_targets()
    assert bpy.context.selected_objects == [door]
    bpy.context.view_layer.objects.active = door
    bpy.ops.goldsrc.select_targets(callers=True)
    assert bpy.context.selected_objects == [start]


def test_class_visibility_hides_and_shows(game):
    bpy = _import(game)
    item = next(i for i in bpy.context.scene.goldsrc.classes if i.name == "light")
    item.visible = False
    assert _entity("light").hide_get()
    bpy.ops.goldsrc.show_all()
    assert not _entity("light").hide_get()


def test_hide_tool_brushes(game, tmp_path):
    import goldsrc_fixture as fx

    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(extra_textures=[fx.Texture("aaatrigger", 16, 16)]))
    bpy = _import(game)
    bpy.ops.goldsrc.hide_tool_brushes()
    # The test map has no brush drawn only with tool textures: nothing visible is hidden.
    assert not bpy.data.objects["test_model_0"].hide_get()


def test_uses_only_tool_textures():
    bpy = _bpy()
    from goldimporter import editor

    mesh = bpy.data.meshes.new("trigger")
    mesh.materials.append(bpy.data.materials.new("map/AAATRIGGER"))
    obj = bpy.data.objects.new("trigger", mesh)
    assert editor.uses_only_tool_textures(obj)
    mesh.materials.append(bpy.data.materials.new("map/wall"))
    assert not editor.uses_only_tool_textures(obj)


def test_add_entity_at_the_cursor(game):
    bpy = _import(game)
    bpy.context.scene.cursor.location = (1.0, 2.0, 3.0)
    assert bpy.ops.goldsrc.add_entity(classname="info_target") == {"FINISHED"}
    obj = bpy.context.active_object
    assert obj["classname"] == "info_target"
    assert obj["origin"] == "32 64 96"
    assert obj.name in bpy.data.collections["test_entities"].objects


def test_add_light_entity(game):
    bpy = _import(game)
    bpy.ops.goldsrc.add_entity(classname="light_spot")
    obj = bpy.context.active_object
    assert obj.type == "LIGHT" and obj.data.type == "SPOT"
    from mathutils import Vector

    assert tuple(obj.rotation_quaternion @ Vector((0, 0, -1))) == pytest.approx((0, 0, -1), abs=1e-6)


def test_add_entity_without_a_map_uses_the_scene():
    bpy = _bpy()
    assert bpy.ops.goldsrc.add_entity(classname="info_null") == {"FINISHED"}
    assert bpy.context.active_object.name in bpy.context.scene.collection.objects


def test_target_links_include_multi_manager():
    bpy = _bpy()
    from goldimporter import editor

    def entity(name, **keys):
        obj = bpy.data.objects.new(name, None)
        for k, v in keys.items():
            obj[k] = v
        return obj

    manager = entity("mm", classname="multi_manager", targetname="mm", door="0", lamp="1.5")
    door = entity("door", classname="func_door", targetname="door")
    lamp = entity("lamp", classname="light", targetname="lamp")
    button = entity("button", classname="func_button", target="mm")
    links = editor.target_links([manager, door, lamp, button])
    assert (button, manager) in links
    assert (manager, door) in links and (manager, lamp) in links


# --------------------------------------------------------------------------- review findings


def _all_keys():
    return {
        obj.name: {k: str(obj[k]) for k in obj.keys()}
        for obj in _bpy().context.scene.objects
        if "classname" in obj.keys()
    }


def test_import_and_updates_leave_keys_alone(game):
    import goldsrc_fixture as fx

    _import(game)
    before = _all_keys()
    for obj in _bpy().context.scene.objects:
        obj.update_tag(refresh={"OBJECT"})
    _update()
    assert _all_keys() == before
    # And they are the map's own values.
    start = _entity("info_player_start")
    entity = next(e for e in fx.make_entities(fx.WAD_PATH_KEY) if e["classname"] == "info_player_start")
    assert {k: str(start[k]) for k in entity} == entity


def test_typed_origin_is_not_reverted(game):
    _import(game)
    start = _entity("info_player_start")
    start["origin"] = "0 0 0"
    start.update_tag(refresh={"OBJECT"})
    _update()
    assert start["origin"] == "0 0 0"


def test_angle_up_survives_apply_keys(game):
    bpy = _import(game)
    start = _entity("info_player_start")
    if "angles" in start:
        del start["angles"]
    start["angle"] = "-1"
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    start.select_set(True)
    bpy.ops.goldsrc.apply_keys()
    _update()
    assert start["angle"] == "-1"
    # Turned by hand to straight down, it becomes -2.
    start.rotation_euler = (0.0, radians(90), 0.0)
    _update()
    assert start["angle"] == "-2"


def test_yaw_is_kept_in_0_to_360(game):
    _import(game)
    start = _entity("info_player_start")
    start.rotation_euler = (0.0, 0.0, radians(270))
    _update()
    assert start["angles"].split()[1] == "270"


def test_hiding_with_an_excluded_collection(game):
    bpy = _import(game)
    layer_collection = bpy.context.view_layer.layer_collection.children["test"].children["test_lights"]
    layer_collection.exclude = True
    item = next(i for i in bpy.context.scene.goldsrc.classes if i.name == "light")
    item.visible = False  # must not raise for objects outside the view layer
    assert bpy.ops.goldsrc.hide_tool_brushes() == {"FINISHED"}
    assert bpy.ops.goldsrc.show_all() == {"FINISHED"}


def test_odd_key_names(game):
    bpy = _import(game)
    start = _entity("info_player_start")
    bpy.context.view_layer.objects.active = start
    props = bpy.context.scene.goldsrc
    props.new_key, props.new_value = 'say "hi"', "1"
    assert bpy.ops.goldsrc.add_key() == {"FINISHED"}
    key = 'say "hi"'
    assert start.path_resolve(f'["{bpy.utils.escape_identifier(key)}"]') == "1"
    props.new_key = "k" * 64
    assert bpy.ops.goldsrc.add_key() == {"CANCELLED"}


def test_set_entity_keys_refuses_overlong_keys():
    from goldimporter.entities import finite_int, set_entity_keys

    obj = _bpy().data.objects.new("e", None)
    refused = set_entity_keys(obj, {"classname": "info_null", "k" * 64: "x", "": "y"})
    assert obj["classname"] == "info_null"
    assert refused == ["k" * 64, ""]
    assert finite_int("nan") == 0 and finite_int("inf", 3) == 3 and finite_int("2.7") == 2


def test_stitched_map_keys_stay_in_map_space(game):
    import goldsrc_fixture as fx

    bpy = _bpy()
    first = os.path.join(game.maps, "first.bsp")
    second = os.path.join(game.maps, "second.bsp")
    with open(first, "wb") as file:
        file.write(fx.changelevel_map((100, 40, 0)))
    with open(second, "wb") as file:
        file.write(fx.changelevel_map((0, 0, 8), other_map="first"))
    bpy.ops.goldimporter.bsp(filepath=first, import_point_entities=True)
    bpy.ops.goldimporter.bsp(filepath=second, import_point_entities=True)
    landmark = next(
        o for o in bpy.data.collections["second"].all_objects if o.get("classname") == "info_landmark"
    )
    landmark.location.x += 1.0  # one unit at SCALE 1/32 is 32 map units
    _update()
    assert landmark["origin"] == "32 0 8"
