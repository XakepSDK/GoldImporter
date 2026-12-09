# SPDX-License-Identifier: GPL-3.0-or-later
"""The Maps panel: every map of the Half-Life folder, searchable, imported with a click,
without Blender's file browser."""

from __future__ import annotations

import os

import bpy
from bpy.props import CollectionProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup, UIList

from .gamefiles import game_folder_of, guess_game_folder, list_maps


def _preferences(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon is not None else None


def game_folder(context) -> str:
    """The Half-Life folder: as set in the preferences, else that of an imported map, else
    Steam's default."""
    preferences = _preferences(context)
    if preferences is not None and preferences.game_folder:
        return bpy.path.abspath(preferences.game_folder)
    for collection in bpy.data.collections:
        folder = game_folder_of(str(collection.get("goldimporter_path", "")))
        if folder and os.path.isdir(folder):
            return folder
    return guess_game_folder()


class GOLDSRC_PG_map(PropertyGroup):
    name: StringProperty()  # the map's name
    mod: StringProperty()
    path: StringProperty()


class GOLDSRC_PG_maps(PropertyGroup):
    maps: CollectionProperty(type=GOLDSRC_PG_map)
    index: IntProperty(name="Map")
    folder: StringProperty()  # the folder the list was made from


def refresh(context) -> None:
    state = context.window_manager.goldsrc_maps
    folder = game_folder(context)
    state.maps.clear()
    state.folder = folder
    for mod, name, path in list_maps(folder):
        item = state.maps.add()
        item.name, item.mod, item.path = name, mod, path
    state.index = min(state.index, max(len(state.maps) - 1, 0))


class GOLDSRC_OT_refresh_maps(Operator):
    bl_idname = "goldsrc.refresh_maps"
    bl_label = "Refresh"
    bl_description = "List the maps of the Half-Life folder again"

    def execute(self, context):
        refresh(context)
        return {"FINISHED"}


class GOLDSRC_OT_import_map(Operator):
    bl_idname = "goldsrc.import_map"
    bl_label = "Import Map"
    bl_description = "Import this map with the import settings used last"
    bl_options = {"REGISTER", "UNDO"}

    path: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        path = self.path
        if not path:
            state = context.window_manager.goldsrc_maps
            if not 0 <= state.index < len(state.maps):
                return {"CANCELLED"}
            path = state.maps[state.index].path
        if not os.path.isfile(path):
            self.report({"ERROR"}, f"Map not found: {path}")
            return {"CANCELLED"}
        if _imported(path):
            self.report(
                {"WARNING"},
                f"{os.path.basename(path)} is already in the scene: delete its collection to import it again",
            )
            return {"CANCELLED"}
        return bpy.ops.goldimporter.bsp("EXEC_DEFAULT", filepath=path)


def _imported(path: str) -> bool:
    wanted = os.path.normcase(os.path.abspath(path))
    return any(os.path.normcase(str(c.get("goldimporter_path", ""))) == wanted for c in bpy.data.collections)


class GOLDSRC_UL_maps(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon="CHECKMARK" if _imported(item.path) else "WORLD")
        sub = row.row()
        sub.alignment = "RIGHT"
        sub.label(text=item.mod)
        row.operator("goldsrc.import_map", text="", icon="IMPORT", emboss=False).path = item.path

    def filter_items(self, context, data, propname):
        maps = getattr(data, propname)
        wanted = self.filter_name.lower()
        flags = [self.bitflag_filter_item if not wanted or wanted in f"{m.mod}/{m.name}".lower() else 0 for m in maps]
        return flags, []


class GOLDSRC_PT_maps(Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GoldSrc"
    bl_label = "Maps"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.goldsrc_maps
        folder = game_folder(context)
        preferences = _preferences(context)
        if preferences is not None:
            layout.prop(preferences, "game_folder", text="Half-Life")
        if not folder:
            layout.label(text="Set the Half-Life folder (paste its path)", icon="INFO")
            return
        if state.folder != folder:
            layout.operator("goldsrc.refresh_maps", text="List Maps", icon="FILE_REFRESH")
            return
        if not state.maps:
            layout.label(text="No maps in this folder", icon="ERROR")
        layout.template_list("GOLDSRC_UL_maps", "", state, "maps", state, "index", rows=8)
        row = layout.row(align=True)
        row.operator("goldsrc.import_map", icon="IMPORT")
        row.operator("goldsrc.refresh_maps", text="", icon="FILE_REFRESH")
        row.operator("goldimporter.bsp", text="", icon="FILEBROWSER")


classes = (
    GOLDSRC_PG_map,
    GOLDSRC_PG_maps,
    GOLDSRC_OT_refresh_maps,
    GOLDSRC_OT_import_map,
    GOLDSRC_UL_maps,
    GOLDSRC_PT_maps,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.goldsrc_maps = PointerProperty(type=GOLDSRC_PG_maps)


def unregister():
    del bpy.types.WindowManager.goldsrc_maps
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
