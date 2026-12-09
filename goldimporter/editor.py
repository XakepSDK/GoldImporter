# SPDX-License-Identifier: GPL-3.0-or-later
"""Hammer-style tools for imported maps, in the 3D view's sidebar (N) under "GoldSrc".

- Object Properties for entities: the class and every key, editable, with keys added
  and removed as in Hammer's SmartEdit-off table.
- Moving or turning an entity updates its "origin" and "angles" keys (can be turned off).
- Entity Report: every entity of the scene, filtered by class, name or key value.
- Filter Control: show or hide entities by class, like Hammer's visgroups, and hide
  tool brushes (triggers, clips) in one click.
- Find Entities, select by class, go to an entity's targets and to what targets it.
- Add Entity at the 3D cursor.
- Lines between entities and their targets in the viewport.

Changes stay in Blender: nothing is written back to the .bsp.
"""

from __future__ import annotations

from math import asin, atan2, cos, degrees, radians, sin

import bpy
from bpy.props import BoolProperty, CollectionProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup, UIList
from mathutils import Euler, Vector

DEFAULT_SCALE = 0.03125
INTERNAL_PREFIX = "goldimporter_"
TOOL_TEXTURES = ("aaatrigger", "clip", "origin", "null", "skip", "hint", "bevel")
LIGHT_CLASSES = {"light": "POINT", "light_spot": "SPOT", "light_environment": "SUN"}

# Common GoldSrc entity classes, offered when adding an entity (besides those in the scene).
COMMON_CLASSES = (
    "ambient_generic",
    "armoury_entity",
    "cycler",
    "cycler_sprite",
    "env_beam",
    "env_explosion",
    "env_fade",
    "env_glow",
    "env_message",
    "env_render",
    "env_shake",
    "env_sound",
    "env_spark",
    "env_sprite",
    "func_bomb_target",
    "func_breakable",
    "func_button",
    "func_buyzone",
    "func_door",
    "func_door_rotating",
    "func_illusionary",
    "func_ladder",
    "func_wall",
    "game_text",
    "hostage_entity",
    "info_bomb_target",
    "info_landmark",
    "info_null",
    "info_player_deathmatch",
    "info_player_start",
    "info_target",
    "infodecal",
    "light",
    "light_environment",
    "light_spot",
    "monster_furniture",
    "multi_manager",
    "path_corner",
    "player_weaponstrip",
    "trigger_changelevel",
    "trigger_hurt",
    "trigger_multiple",
    "trigger_once",
    "trigger_push",
    "trigger_relay",
)


# --------------------------------------------------------------------------- helpers


def is_entity(obj) -> bool:
    return obj is not None and "classname" in obj.keys()


def entity_keys(obj) -> list[str]:
    """The entity's keys in their order, without the importer's own bookkeeping."""
    return [k for k in obj.keys() if not k.startswith(INTERNAL_PREFIX) and k != "_RNA_UI"]


def entity_kind(obj) -> str:
    if obj.type == "LIGHT":
        return "light"
    model = str(obj.get("model", ""))
    if model.startswith("*") or obj.get("classname") == "worldspawn":
        return "brush"
    if model.lower().endswith(".mdl"):
        return "model"
    if model.lower().endswith(".spr"):
        return "sprite"
    return "point"


def collection_parents() -> dict:
    return {child: parent for parent in bpy.data.collections for child in parent.children}


def map_info(obj, parents: dict | None = None) -> tuple[float, Vector]:
    """The scale the object's map was imported at, and how far stitching moved the map."""
    if parents is None:
        parents = collection_parents()
    for collection in obj.users_collection:
        while collection is not None:
            if "goldimporter_scale" in collection:
                offset = Vector(collection.get("goldimporter_offset", (0.0, 0.0, 0.0)))
                return float(collection["goldimporter_scale"]) or DEFAULT_SCALE, offset
            collection = parents.get(collection)
    return DEFAULT_SCALE, Vector((0.0, 0.0, 0.0))


def map_scale(obj) -> float:
    return map_info(obj)[0]


def _number(value: float) -> str:
    text = f"{round(value, 3):.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _vec3(text: str) -> tuple[float, float, float] | None:
    try:
        values = [float(v) for v in str(text).split()]
    except ValueError:
        return None
    return tuple(values[:3]) if len(values) >= 3 else None


def keys_from_transform(obj, parents: dict | None = None) -> dict[str, str]:
    """The origin and angle keys that match where the object is now.

    Only keys the entity has are written, except "origin" for point entities, and
    "angles" when a point entity without angle keys has been turned.
    """
    keys: dict[str, str] = {}
    scale, offset = map_info(obj, parents)
    kind = entity_kind(obj)
    existing = obj.keys()
    position = obj.matrix_world.translation - offset
    if kind != "brush" or "origin" in existing:
        keys["origin"] = " ".join(_number(c / scale) for c in position)
    if kind in ("brush", "sprite"):
        return keys
    rotation = obj.matrix_world.to_quaternion()
    if kind == "light":
        if obj.data.type not in ("SPOT", "SUN"):
            return keys
        direction = rotation @ Vector((0.0, 0.0, -1.0))
        pitch = degrees(asin(max(-1.0, min(1.0, direction.z))))
        yaw = degrees(atan2(direction.y, direction.x)) % 360 if abs(direction.z) < 0.9999 else 0.0
        # Lights' "pitch" key is positive upwards; "angles" pitch is positive downwards.
        keys["pitch"] = _number(pitch)
        if "angles" in existing or "angle" not in existing:
            keys["angles"] = f"{_number(-pitch)} {_number(yaw)} 0"
        if "angle" in existing:
            keys["angle"] = _number(yaw)
        return keys
    roll, pitch, yaw = (degrees(a) for a in rotation.to_euler("XYZ"))
    yaw %= 360
    turned = any(abs(a) > 1e-4 for a in (roll, pitch, yaw % 360))
    if "angles" in existing or ("angle" not in existing and turned):
        keys["angles"] = f"{_number(pitch)} {_number(yaw)} {_number(roll)}"
    if "angle" in existing:
        if abs(pitch + 90) < 0.01:
            keys["angle"] = "-1"  # straight up
        elif abs(pitch - 90) < 0.01:
            keys["angle"] = "-2"  # straight down
        else:
            keys["angle"] = _number(yaw)
    return keys


def _same_value(key: str, old: str, new: str) -> bool:
    """True when a key's old and new values mean the same, within rounding (angles modulo 360)."""
    try:
        a = [float(v) for v in str(old).split()]
        b = [float(v) for v in new.split()]
    except ValueError:
        return False
    if len(a) != len(b):
        return False
    angular = key in ("angles", "angle", "pitch")
    for x, y in zip(a, b, strict=True):
        difference = abs(x - y)
        if angular and x not in (-1.0, -2.0):
            difference = min(difference % 360, 360 - difference % 360)
        if difference > 0.01:
            return False
    return True


def write_keys(obj, keys: dict[str, str]) -> None:
    for key, value in keys.items():
        if key not in obj.keys() or not _same_value(key, obj[key], value):
            obj[key] = value


def apply_keys(obj) -> None:
    """Move, turn and colour the object as its keys say (the reverse of keys_from_transform)."""
    scale, offset = map_info(obj)
    origin = _vec3(obj.get("origin", ""))
    if origin is not None:
        obj.location = Vector(origin) * scale + offset
    kind = entity_kind(obj)
    if kind == "brush":
        return
    angles = _vec3(obj.get("angles", "")) or (0.0, 0.0, 0.0)
    pitch, yaw, roll = angles
    if "angle" in obj.keys():
        try:
            angle = float(obj["angle"])
        except ValueError:
            angle = yaw
        if angle == -1:
            pitch, yaw = -90.0, 0.0
        elif angle == -2:
            pitch, yaw = 90.0, 0.0
        else:
            yaw = angle
    if kind == "light":
        _apply_light_keys(obj, pitch, yaw)
        return
    if obj.rotation_mode != "XYZ":
        obj.rotation_mode = "XYZ"
    obj.rotation_euler = Euler((radians(roll), radians(pitch), radians(yaw)), "XYZ")


def _apply_light_keys(obj, angles_pitch: float, yaw: float) -> None:
    values = []
    for part in str(obj.get("_light", "")).split():
        try:
            values.append(float(part))
        except ValueError:
            break
    if len(values) >= 3:
        obj.data.color = [min(max(c, 0.0), 255.0) / 255.0 for c in values[:3]]
    if obj.data.type in ("SPOT", "SUN"):
        try:
            pitch = float(obj["pitch"])
        except (KeyError, ValueError):
            pitch = -angles_pitch
        direction = Vector(
            (
                cos(radians(pitch)) * cos(radians(yaw)),
                cos(radians(pitch)) * sin(radians(yaw)),
                sin(radians(pitch)),
            )
        )
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = direction.to_track_quat("-Z", "Y")


def scene_entities(scene) -> list:
    return [obj for obj in scene.objects if is_entity(obj)]


def target_links(objects) -> list[tuple[object, object]]:
    """Pairs (entity, entity it targets) through target-like keys and targetname."""
    by_name: dict[str, list] = {}
    for obj in objects:
        name = obj.get("targetname")
        if name:
            by_name.setdefault(str(name), []).append(obj)
    links: list[tuple[object, object]] = []
    seen: set[tuple[int, int]] = set()

    def link(source, target):
        pair = (id(source), id(target))
        if source is not target and pair not in seen:
            seen.add(pair)
            links.append((source, target))

    for obj in objects:
        for key in ("target", "killtarget"):
            for other in by_name.get(str(obj.get(key, "")), ()):
                link(obj, other)
        # multi_manager: its keys (other than its own) name the entities it fires.
        if obj.get("classname") == "multi_manager":
            for key in entity_keys(obj):
                for other in by_name.get(key.split("#")[0], ()):
                    link(obj, other)
    return links


def entity_centre(obj) -> Vector:
    if obj.type == "MESH" and entity_kind(obj) == "brush" and obj.data.vertices:
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        return sum(corners, Vector()) / 8.0
    return obj.matrix_world.translation.copy()


def uses_only_tool_textures(obj) -> bool:
    if obj.type != "MESH" or not obj.data.materials:
        return False
    names = [m.name.rsplit("/", 1)[-1].split(".")[0].lower() for m in obj.data.materials if m]
    return bool(names) and all(name in TOOL_TEXTURES for name in names)


# --------------------------------------------------------------------------- sync on move


# Where each entity was when last seen, by session id: keys are written only when an
# entity really moved, not on every transform update (imports, undo, key edits).
_seen: dict[int, tuple] = {}


def _placement(obj) -> tuple:
    return tuple(round(v, 6) for row in obj.matrix_world for v in row)


def remember(objects) -> None:
    for obj in objects:
        _seen[obj.session_uid] = _placement(obj)


@bpy.app.handlers.persistent
def _on_depsgraph_update(scene, depsgraph):
    """Keep "origin" and "angles" in step when entities are moved or turned."""
    if not scene.goldsrc.sync_keys:
        return
    moved = []
    for update in depsgraph.updates:
        if not update.is_updated_transform or not isinstance(update.id, bpy.types.Object):
            continue
        obj = update.id.original
        if not is_entity(obj) or obj.get("classname") == "worldspawn":
            continue
        placement = _placement(obj)
        before = _seen.get(obj.session_uid)
        _seen[obj.session_uid] = placement
        if before is not None and before != placement:
            moved.append(obj)
    if moved:
        parents = collection_parents()
        for obj in moved:
            write_keys(obj, keys_from_transform(obj, parents))


@bpy.app.handlers.persistent
def _on_load(*_args):
    _seen.clear()
    for scene in bpy.data.scenes:
        remember(scene_entities(scene))


# --------------------------------------------------------------------------- data


def _class_visibility_changed(self, context):
    for obj in context.view_layer.objects:
        if obj.get("classname") == self.name:
            obj.hide_set(not self.visible)


class GOLDSRC_PG_class(PropertyGroup):
    name: StringProperty()
    count: IntProperty()
    visible: BoolProperty(default=True, update=_class_visibility_changed)


def _active_entity_changed(self, context):
    objects = [o for o in bpy.data.objects]
    if not 0 <= self.active_object_index < len(objects):
        return
    obj = objects[self.active_object_index]
    if obj.name not in context.view_layer.objects or not is_entity(obj):
        return
    for other in context.selected_objects:
        other.select_set(False)
    if obj.hide_get():
        obj.hide_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def _classname_search(self, context, edit_text):
    names = set(COMMON_CLASSES)
    names.update(str(obj["classname"]) for obj in scene_entities(context.scene))
    edit_text = edit_text.lower()
    return sorted(name for name in names if edit_text in name.lower())


class GOLDSRC_PG_scene(PropertyGroup):
    classes: CollectionProperty(type=GOLDSRC_PG_class)
    class_index: IntProperty()
    active_object_index: IntProperty(update=_active_entity_changed)
    sync_keys: BoolProperty(
        name="Update Keys on Move",
        description='Write "origin" and "angles" when an entity is moved or turned',
        default=True,
    )
    show_links: BoolProperty(
        name="Show Target Links",
        description="Draw a line from each entity to the entities it targets",
        default=False,
    )
    new_key: StringProperty(name="Key")
    new_value: StringProperty(name="Value")


# --------------------------------------------------------------------------- operators


class GOLDSRC_OT_add_key(Operator):
    bl_idname = "goldsrc.add_key"
    bl_label = "Add Key"
    bl_description = "Add a key to the active entity (or change its value)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        props = context.scene.goldsrc
        key = props.new_key.strip()
        if not is_entity(obj) or not key:
            self.report({"WARNING"}, "Give a key name, with an entity active")
            return {"CANCELLED"}
        if len(key.encode("utf-8")) > 63:
            self.report({"WARNING"}, "Key names can have at most 63 characters in Blender")
            return {"CANCELLED"}
        obj[key] = props.new_value
        props.new_key = ""
        props.new_value = ""
        return {"FINISHED"}


class GOLDSRC_OT_remove_key(Operator):
    bl_idname = "goldsrc.remove_key"
    bl_label = "Remove Key"
    bl_description = "Remove this key from the active entity"
    bl_options = {"REGISTER", "UNDO"}

    key: StringProperty()

    def execute(self, context):
        obj = context.active_object
        if not is_entity(obj) or self.key not in obj.keys() or self.key == "classname":
            return {"CANCELLED"}
        del obj[self.key]
        return {"FINISHED"}


class GOLDSRC_OT_apply_keys(Operator):
    bl_idname = "goldsrc.apply_keys"
    bl_label = "Apply Keys"
    bl_description = 'Move, turn and colour the selected entities as their "origin", "angles" and "_light" say'
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        entities = [o for o in context.selected_objects if is_entity(o)]
        for obj in entities:
            apply_keys(obj)
        context.view_layer.update()
        remember(entities)  # moved by their keys: nothing to write back
        return {"FINISHED"}


class GOLDSRC_OT_select_class(Operator):
    bl_idname = "goldsrc.select_class"
    bl_label = "Select Class"
    bl_description = "Select every entity of a class (by default the active entity's)"
    bl_options = {"REGISTER", "UNDO"}

    classname: StringProperty(name="Class")
    extend: BoolProperty(name="Extend", default=False)

    def execute(self, context):
        classname = self.classname or (context.active_object or {}).get("classname", "")
        if not classname:
            return {"CANCELLED"}
        count = _select(context, [o for o in scene_entities(context.scene) if o.get("classname") == classname],
                        self.extend)
        self.report({"INFO"}, f"{count} {classname} selected")
        return {"FINISHED"}


def _select(context, objects, extend=False) -> int:
    if not extend:
        for obj in context.selected_objects:
            obj.select_set(False)
    count = 0
    for obj in objects:
        if obj.name not in context.view_layer.objects:
            continue
        if obj.hide_get():
            obj.hide_set(False)
        obj.hide_viewport = False
        obj.select_set(True)
        count += obj.select_get()
    if count:
        context.view_layer.objects.active = next(o for o in objects if o.name in context.view_layer.objects)
    return count


def _frame(context) -> None:
    area = context.area
    if area is None or area.type != "VIEW_3D":
        return
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    if region is None:
        return
    with context.temp_override(area=area, region=region):
        bpy.ops.view3d.view_selected()


class GOLDSRC_OT_find_entities(Operator):
    bl_idname = "goldsrc.find_entities"
    bl_label = "Find Entities"
    bl_description = "Select the entities whose class, key or value match, and show them (as Hammer's Find Entities)"
    bl_options = {"REGISTER", "UNDO"}

    classname: StringProperty(name="Class", description="Part of the class name; empty for any")
    key: StringProperty(name="Key", description="A key the entity must have; empty for any")
    value: StringProperty(name="Value", description="Part of the key's value (or of any value); empty for any")
    exact: BoolProperty(name="Whole Words", description="Match whole names and values only", default=False)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def _matches(self, text: str, wanted: str) -> bool:
        if not wanted:
            return True
        text, wanted = text.lower(), wanted.lower()
        return text == wanted if self.exact else wanted in text

    def execute(self, context):
        found = []
        for obj in scene_entities(context.scene):
            if not self._matches(str(obj.get("classname", "")), self.classname):
                continue
            if self.key:
                keys = [k for k in entity_keys(obj) if self._matches(k, self.key)]
            else:
                keys = entity_keys(obj)
            if self.key and not keys:
                continue
            if self.value and not any(self._matches(str(obj[k]), self.value) for k in keys):
                continue
            found.append(obj)
        count = _select(context, found)
        if count:
            _frame(context)
        self.report({"INFO"}, f"{count} entities found")
        return {"FINISHED"}


class GOLDSRC_OT_select_targets(Operator):
    bl_idname = "goldsrc.select_targets"
    bl_label = "Select Targets"
    bl_description = "Select the entities the active entity targets"
    bl_options = {"REGISTER", "UNDO"}

    callers: BoolProperty(name="Callers", description="Select the entities that target the active one instead")

    def execute(self, context):
        obj = context.active_object
        if not is_entity(obj):
            return {"CANCELLED"}
        links = target_links(scene_entities(context.scene))
        if self.callers:
            found = [source for source, target in links if target == obj]
        else:
            found = [target for source, target in links if source == obj]
        count = _select(context, found)
        if count:
            _frame(context)
        self.report({"INFO"}, f"{count} entities selected")
        return {"FINISHED"}


class GOLDSRC_OT_refresh_classes(Operator):
    bl_idname = "goldsrc.refresh_classes"
    bl_label = "Refresh"
    bl_description = "List the entity classes of the scene"

    def execute(self, context):
        refresh_classes(context.scene)
        return {"FINISHED"}


def refresh_classes(scene) -> None:
    props = scene.goldsrc
    visible = {item.name: item.visible for item in props.classes}
    counts: dict[str, int] = {}
    for obj in scene_entities(scene):
        name = str(obj["classname"])
        counts[name] = counts.get(name, 0) + 1
    remember(scene_entities(scene))
    props.classes.clear()
    for name in sorted(counts):
        item = props.classes.add()
        item.name = name
        item.count = counts[name]
        # Set without the update callback firing on objects already as they should be.
        item["visible"] = visible.get(name, True)


class GOLDSRC_OT_show_all(Operator):
    bl_idname = "goldsrc.show_all"
    bl_label = "Show All"
    bl_description = "Show every entity class again"

    def execute(self, context):
        for item in context.scene.goldsrc.classes:
            item.visible = True
        for obj in context.view_layer.objects:
            if is_entity(obj):
                obj.hide_set(False)
        return {"FINISHED"}


class GOLDSRC_OT_hide_tool_brushes(Operator):
    bl_idname = "goldsrc.hide_tool_brushes"
    bl_label = "Hide Tool Brushes"
    bl_description = "Hide brush entities drawn only with tool textures (triggers, clips, origin brushes)"

    show: BoolProperty(name="Show", description="Show them again instead")

    def execute(self, context):
        count = 0
        for obj in context.view_layer.objects:
            if uses_only_tool_textures(obj):
                obj.hide_set(not self.show)
                count += 1
        self.report({"INFO"}, f"{count} tool brushes {'shown' if self.show else 'hidden'}")
        return {"FINISHED"}


class GOLDSRC_OT_add_entity(Operator):
    bl_idname = "goldsrc.add_entity"
    bl_label = "Add GoldSrc Entity"
    bl_description = "Add a point entity at the 3D cursor"
    bl_options = {"REGISTER", "UNDO"}

    classname: StringProperty(name="Class", default="info_target", search=_classname_search)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        classname = self.classname.strip()
        if not classname:
            return {"CANCELLED"}
        kind = LIGHT_CLASSES.get(classname)
        if kind:
            data = bpy.data.lights.new(classname, kind)
            data.energy = 200.0 if kind != "SUN" else 2.0
            obj = bpy.data.objects.new(classname, data)
            obj["_light"] = "255 255 255 200"
            if kind != "POINT":
                obj["pitch"] = "-90"
        else:
            obj = bpy.data.objects.new(classname, None)
            obj.empty_display_type = "ARROWS"
            obj.empty_display_size = 0.5
            obj.show_name = True
        obj["classname"] = classname
        obj.location = context.scene.cursor.location
        collection = _entities_collection(context)
        collection.objects.link(obj)
        context.view_layer.update()
        write_keys(obj, keys_from_transform(obj))
        if kind in ("SPOT", "SUN"):
            apply_keys(obj)
        context.view_layer.update()
        remember([obj])
        for other in context.selected_objects:
            other.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return {"FINISHED"}


def _entities_collection(context):
    """The entities collection of the active entity's map, or of the first imported map."""
    active = context.active_object
    maps = [c for c in bpy.data.collections if "goldimporter_map" in c]
    if active is not None:
        for collection in active.users_collection:
            for root in maps:
                if collection == root or collection in root.children_recursive:
                    maps.insert(0, root)
                    break
    if maps:
        root = maps[0]
        name = f"{root.name}_entities"
        collection = root.children.get(name) or bpy.data.collections.get(name)
        if collection is None:
            collection = bpy.data.collections.new(name)
            root.children.link(collection)
        if collection.name not in root.children:
            root.children.link(collection)
        collection["goldimporter_scale"] = root.get("goldimporter_scale", DEFAULT_SCALE)
        collection["goldimporter_offset"] = list(root.get("goldimporter_offset", (0.0, 0.0, 0.0)))
        return collection
    return context.scene.collection


# --------------------------------------------------------------------------- user interface


class GOLDSRC_UL_entities(UIList):
    """The Entity Report: every entity of the scene, filtered by class, name or value."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        kind_icons = {"light": "LIGHT", "brush": "MESH_CUBE", "model": "OUTLINER_OB_ARMATURE",
                      "sprite": "IMAGE_PLANE", "point": "EMPTY_AXIS"}
        row = layout.row(align=True)
        row.label(text=str(item.get("classname", "")), icon=kind_icons.get(entity_kind(item), "DOT"))
        row.label(text=str(item.get("targetname", "")))

    def filter_items(self, context, data, propname):
        objects = getattr(data, propname)
        in_scene = set(context.scene.objects)
        wanted = self.filter_name.lower()
        flags = []
        for obj in objects:
            show = obj in in_scene and is_entity(obj)
            if show and wanted:
                show = any(wanted in str(obj[k]).lower() for k in entity_keys(obj))
            flags.append(self.bitflag_filter_item if show else 0)
        order = []
        if self.use_filter_sort_alpha:
            order = bpy.types.UI_UL_list.sort_items_helper(
                [(i, str(o.get("classname", "")) + str(o.get("targetname", ""))) for i, o in enumerate(objects)],
                key=lambda pair: pair[1],
            )
        return flags, order


class GOLDSRC_UL_classes(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        row = layout.row(align=True)
        row.prop(item, "visible", text="", icon="HIDE_OFF" if item.visible else "HIDE_ON", emboss=False)
        row.label(text=item.name)
        row.label(text=str(item.count))
        op = row.operator("goldsrc.select_class", text="", icon="RESTRICT_SELECT_OFF", emboss=False)
        op.classname = item.name


class _GoldSrcPanel:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GoldSrc"


class GOLDSRC_PT_entity(_GoldSrcPanel, Panel):
    bl_label = "Object Properties"

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        if not is_entity(obj):
            layout.label(text="Select an entity", icon="INFO")
            layout.operator("goldsrc.add_entity", icon="ADD")
            return
        if obj.session_uid not in _seen:
            remember([obj])
        props = context.scene.goldsrc
        layout.prop(obj, '["classname"]', text="Class")
        column = layout.column(align=True)
        for key in entity_keys(obj):
            if key == "classname":
                continue
            row = column.row(align=True)
            row.prop(obj, f'["{bpy.utils.escape_identifier(key)}"]', text=key)
            row.operator("goldsrc.remove_key", text="", icon="X").key = key
        row = layout.row(align=True)
        row.prop(props, "new_key", text="")
        row.prop(props, "new_value", text="")
        row.operator("goldsrc.add_key", text="", icon="ADD")
        row = layout.row(align=True)
        row.operator("goldsrc.apply_keys", icon="FILE_REFRESH")
        row.operator("goldsrc.select_class", text="Same Class", icon="RESTRICT_SELECT_OFF").classname = ""
        row = layout.row(align=True)
        row.operator("goldsrc.select_targets", text="Targets", icon="FORWARD").callers = False
        row.operator("goldsrc.select_targets", text="Callers", icon="BACK").callers = True
        layout.prop(props, "sync_keys")


class GOLDSRC_PT_report(_GoldSrcPanel, Panel):
    bl_label = "Entity Report"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        layout.template_list(
            "GOLDSRC_UL_entities", "", bpy.data, "objects", context.scene.goldsrc, "active_object_index", rows=8
        )
        row = layout.row(align=True)
        row.operator("goldsrc.find_entities", icon="VIEWZOOM")
        row.operator("goldsrc.add_entity", text="Add", icon="ADD")


class GOLDSRC_PT_filters(_GoldSrcPanel, Panel):
    bl_label = "Filter Control"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        props = context.scene.goldsrc
        layout.template_list("GOLDSRC_UL_classes", "", props, "classes", props, "class_index", rows=6)
        row = layout.row(align=True)
        row.operator("goldsrc.refresh_classes", icon="FILE_REFRESH")
        row.operator("goldsrc.show_all", icon="HIDE_OFF")
        row = layout.row(align=True)
        row.operator("goldsrc.hide_tool_brushes", text="Hide Tool Brushes", icon="HIDE_ON").show = False
        row.operator("goldsrc.hide_tool_brushes", text="Show", icon="HIDE_OFF").show = True
        layout.prop(props, "show_links")


# --------------------------------------------------------------------------- target lines


_draw_handle = None


def _draw_links():
    context = bpy.context
    if not context.scene.goldsrc.show_links:
        return
    import gpu
    from gpu_extras.batch import batch_for_shader

    links = target_links([o for o in scene_entities(context.scene) if o.visible_get()])
    if not links:
        return
    points = []
    for source, target in links:
        points += [entity_centre(source), entity_centre(target)]
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    batch = batch_for_shader(shader, "LINES", {"pos": points})
    region = context.region
    shader.uniform_float("viewportSize", (region.width, region.height))
    shader.uniform_float("lineWidth", 2.0)
    shader.uniform_float("color", (1.0, 0.8, 0.1, 1.0))
    gpu.state.blend_set("ALPHA")
    batch.draw(shader)
    gpu.state.blend_set("NONE")


def menu_add(self, context):
    self.layout.operator("goldsrc.add_entity", text="GoldSrc Entity", icon="EMPTY_AXIS")


classes = (
    GOLDSRC_PG_class,
    GOLDSRC_PG_scene,
    GOLDSRC_OT_add_key,
    GOLDSRC_OT_remove_key,
    GOLDSRC_OT_apply_keys,
    GOLDSRC_OT_select_class,
    GOLDSRC_OT_find_entities,
    GOLDSRC_OT_select_targets,
    GOLDSRC_OT_refresh_classes,
    GOLDSRC_OT_show_all,
    GOLDSRC_OT_hide_tool_brushes,
    GOLDSRC_OT_add_entity,
    GOLDSRC_UL_entities,
    GOLDSRC_UL_classes,
    GOLDSRC_PT_entity,
    GOLDSRC_PT_report,
    GOLDSRC_PT_filters,
)


def register():
    global _draw_handle
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.goldsrc = PointerProperty(type=GOLDSRC_PG_scene)
    bpy.types.VIEW3D_MT_add.append(menu_add)
    bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_update)
    bpy.app.handlers.load_post.append(_on_load)
    if not bpy.app.background:
        _draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_links, (), "WINDOW", "POST_VIEW")


def unregister():
    global _draw_handle
    if _draw_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, "WINDOW")
        _draw_handle = None
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if _on_depsgraph_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_update)
    bpy.types.VIEW3D_MT_add.remove(menu_add)
    del bpy.types.Scene.goldsrc
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
