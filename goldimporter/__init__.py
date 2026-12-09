# SPDX-License-Identifier: GPL-3.0-or-later
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""Import GoldSrc (Half-Life 1) BSP v30 maps and studio models into Blender.

Forked from Maxime Martens' GoldImporter, itself forked from Andrew Palmer's
blender_io_mesh_bsp (with contributions from Ian Cunningham).
"""

if "bpy" in locals():
    import importlib

    for _module in (  # noqa: F821
        bsp, wad, textures, lightmap, entities, fgd, gamefiles, mdl, models,
        decals, sky, spr, scenery, editorfiles, importer, mdl_operator, editor, mapbrowser,
    ):
        importlib.reload(_module)
else:
    from . import (  # noqa: F401
        bsp,
        decals,
        editor,
        editorfiles,
        entities,
        fgd,
        gamefiles,
        importer,
        lightmap,
        mapbrowser,
        mdl,
        mdl_operator,
        models,
        scenery,
        sky,
        spr,
        textures,
        wad,
    )

import os
import time

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, StringProperty
from bpy.types import AddonPreferences, FileHandler, Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper, poll_file_object_drop


class GoldImporterPreferences(AddonPreferences):
    bl_idname = __package__

    game_folder: StringProperty(
        name="Half-Life Folder",
        description=(
            "Half-Life's folder (steamapps/common/Half-Life): the Maps panel lists its maps. "
            "Found by itself in a default Steam install or from a map you imported"
        ),
        subtype="DIR_PATH",
    )
    editor_folder: StringProperty(
        name="Level Editor Folder",
        description=(
            "Your level editor's folder (JACK, Hammer). Its entity definitions (halflife.fgd, zhlt.fgd), "
            "tool textures (zhlt.wad) and entity icons (sprites.pak) are found in it by themselves"
        ),
        subtype="DIR_PATH",
    )
    wadpath: StringProperty(
        name="Extra Texture Folder",
        description=(
            "Optional folder with more WAD files, or with textures extracted from WADs as images "
            "(one file per texture, named like the texture). The WADs a map lists are found in its "
            "game folder by themselves"
        ),
        subtype="DIR_PATH",
    )
    fgd_paths: StringProperty(
        name="More FGD Files",
        description=(
            "FGD files to read besides the game's and the editor's, separated by ';'. "
            "Later files replace classes of earlier ones"
        ),
    )

    def draw(self, context):
        draw_game_data(self.layout, self)


def draw_game_data(layout, preferences) -> None:
    """The game and editor folders with what was found in the latter, then advanced settings."""
    layout.prop(preferences, "game_folder")
    layout.prop(preferences, "editor_folder")
    folder = bpy.path.abspath(preferences.editor_folder) if preferences.editor_folder else ""
    if folder:
        found = editorfiles.find_editor_files(folder)
        if found.summary():
            layout.label(text=f"Found: {found.summary()}", icon="CHECKMARK")
        else:
            layout.label(text="No FGD, zhlt.wad or sprites.pak in this folder", icon="ERROR")
    else:
        layout.label(text="Set it for models, tool textures and icons as the editor shows them", icon="INFO")
    header, body = layout.panel("goldimporter_advanced_data", default_closed=True)
    header.label(text="Advanced")
    if body is not None:
        body.prop(preferences, "wadpath")
        body.prop(preferences, "fgd_paths")


class GOLDIMPORTER_OT_bsp(Operator, ImportHelper):
    """Import geometry, textures, lights and entities from a GoldSrc BSP v30 map"""

    bl_idname = "goldimporter.bsp"
    bl_label = "Import GoldSrc BSP"
    bl_options = {"REGISTER", "UNDO", "PRESET"}

    filename_ext = ".bsp"
    filter_glob: StringProperty(default="*.bsp", options={"HIDDEN"})

    # The file browser fills "directory" and one "files" entry per selected map.
    # Both must be skipped when saving, or a later call reuses stale names.
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})
    files: CollectionProperty(type=OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})

    scale: FloatProperty(
        name="Scale",
        description="Size of one map unit in Blender units (0.03125: 32 units are 1 m)",
        min=0.0001,
        max=10.0,
        soft_min=0.001,
        soft_max=1.0,
        default=0.03125,
        precision=5,
    )
    shading: EnumProperty(
        name="Shading",
        description="How the imported map is lit",
        items=(
            ("LIGHTMAP", "Baked Lightmaps", "Unlit materials showing the map's baked lighting, as in the game"),
            ("MATERIAL", "Blender Lights", "Plain textured materials, lit by Blender lights"),
        ),
        default="LIGHTMAP",
    )
    lightmap_brightness: FloatProperty(
        name="Lightmap Brightness",
        description="Strength of the baked lighting (the game draws lightmaps brighter than their stored values)",
        min=0.0,
        soft_max=8.0,
        default=2.0,
    )
    brightness_adjust: FloatProperty(
        name="Texture Brightness",
        description="Add to the brightness of imported textures",
        min=-1.0,
        max=1.0,
        default=0.0,
    )
    create_materials: BoolProperty(
        name="Create Materials",
        description="Load the map's textures (from the BSP and its WAD files) into materials",
        default=True,
    )
    import_lights: BoolProperty(
        name="Import Lights",
        description="Create Blender lights from light, light_spot and light_environment entities",
        default=True,
    )
    light_power: FloatProperty(
        name="Light Power",
        description="Multiplies the power of imported lights",
        min=0.0,
        soft_max=100.0,
        default=1.0,
    )
    import_brush_entities: BoolProperty(
        name="Import Brush Entities",
        description="Import brush entities such as doors, triggers and func_wall",
        default=True,
    )
    import_point_entities: BoolProperty(
        name="Import Point Entities",
        description=(
            "Import point entities: their model, icon sprite or a box of their class's size and colour, "
            "with their keys as custom properties"
        ),
        default=True,
    )
    import_models: BoolProperty(
        name="Import Models",
        description="Place the studio models (.mdl) that point entities such as env_model and cycler show",
        default=True,
    )
    stitch_changelevel: BoolProperty(
        name="Stitch Level Changes",
        description="Move the map so its trigger_changelevel lines up with an already imported map",
        default=True,
    )

    import_decals: BoolProperty(
        name="Import Decals",
        description="Stick the infodecal entities' decals (from decals.wad) on the nearest surface",
        default=True,
    )
    import_sky: BoolProperty(
        name="Import Sky",
        description="Make the scene's world show the map's sky box (the worldspawn's skyname, from gfx/env)",
        default=True,
    )
    sky_faces: BoolProperty(
        name="Keep Sky Faces",
        description="Keep the map's sky faces, showing the sky behind them, instead of leaving them out",
        default=True,
    )
    import_sprites: BoolProperty(
        name="Import Sprites",
        description="Show env_sprite and env_glow entities' sprites (.spr) as planes facing the camera",
        default=True,
    )

    def invoke(self, context, event):
        # From a drag and drop the path is set already: confirm in a popup.
        return self.invoke_popup(context)

    def map_paths(self) -> list[str]:
        directory = self.directory or os.path.dirname(self.filepath)
        names = [entry.name for entry in self.files if entry.name]
        if names:
            return [os.path.join(directory, name) for name in names]
        if self.filepath and os.path.isfile(self.filepath):
            return [self.filepath]
        return []

    def execute(self, context):
        paths = self.map_paths()
        if not paths:
            self.report({"ERROR"}, "Select a .bsp map file to import")
            return {"CANCELLED"}

        addon = context.preferences.addons.get(__package__)
        folder = addon.preferences.wadpath if addon else ""
        editor_folder = addon.preferences.editor_folder if addon else ""
        fgd_paths = [bpy.path.abspath(p.strip()) for p in (addon.preferences.fgd_paths if addon else "").split(";")]
        options = importer.ImportOptions(
            scale=self.scale,
            shading=self.shading,
            lightmap_brightness=self.lightmap_brightness,
            brightness_adjust=self.brightness_adjust,
            create_materials=self.create_materials,
            import_lights=self.import_lights,
            light_power=self.light_power,
            import_brush_entities=self.import_brush_entities,
            import_point_entities=self.import_point_entities,
            stitch_changelevel=self.stitch_changelevel,
            import_models=self.import_models,
            import_decals=self.import_decals,
            import_sky=self.import_sky,
            sky_faces=self.sky_faces,
            import_sprites=self.import_sprites,
            texture_folders=[bpy.path.abspath(folder)] if folder else [],
            fgd_paths=[p for p in fgd_paths if p],
            editor_folder=bpy.path.abspath(editor_folder) if editor_folder else "",
        )

        imported = 0
        for path in paths:
            start = time.perf_counter()
            try:
                result = importer.import_bsp(context, path, options)
            except importer.ImportError_ as error:
                self.report({"ERROR"}, str(error))
                continue
            imported += 1
            print(
                f"goldimporter: {path}: {result.objects} meshes, {result.lights} lights, "
                f"{result.entities} entities, {result.models} models, {result.decals} decals, "
                f"{result.sprites} sprites "
                f"in {time.perf_counter() - start:.2f} s"
            )
            if result.missing_wads:
                self.report({"WARNING"}, f"{result.map_name}: WAD files not found: {', '.join(result.missing_wads)}")
            if result.missing_textures:
                shown = ", ".join(result.missing_textures[:8])
                more = len(result.missing_textures) - 8
                self.report(
                    {"WARNING"},
                    f"{result.map_name}: {len(result.missing_textures)} textures not found "
                    f"(magenta): {shown}{f' and {more} more' if more > 0 else ''}",
                )
            if result.missing_models:
                shown = ", ".join(result.missing_models[:8])
                more = len(result.missing_models) - 8
                self.report(
                    {"WARNING"},
                    f"{result.map_name}: {len(result.missing_models)} models not found or unreadable: "
                    f"{shown}{f' and {more} more' if more > 0 else ''}",
                )
            if result.missing_files:
                self.report({"WARNING"}, f"{result.map_name}: files not found: {', '.join(result.missing_files)}")
        if imported:
            editor.refresh_classes(context.scene)
        return {"FINISHED"} if imported else {"CANCELLED"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        addon = context.preferences.addons.get(__package__)
        if addon is not None and addon.preferences is not None:
            header, body = layout.panel("goldimporter_bsp_data", default_closed=bool(addon.preferences.editor_folder))
            header.label(text="Game Data")
            if body is not None:
                draw_game_data(body, addon.preferences)

        layout.prop(self, "scale")
        header, body = layout.panel("goldimporter_bsp_look", default_closed=False)
        header.label(text="Textures and Lighting")
        if body is not None:
            body.prop(self, "create_materials")
            column = body.column()
            column.enabled = self.create_materials
            column.prop(self, "shading")
            row = column.row()
            row.enabled = self.shading == "LIGHTMAP"
            row.prop(self, "lightmap_brightness")
            column.prop(self, "brightness_adjust")
            body.prop(self, "import_lights")
            row = body.row()
            row.enabled = self.import_lights
            row.prop(self, "light_power")

        header, body = layout.panel("goldimporter_bsp_entities", default_closed=False)
        header.label(text="Entities")
        if body is not None:
            body.prop(self, "import_brush_entities", text="Brush Entities")
            body.prop(self, "import_point_entities", text="Point Entities")
            body.prop(self, "import_models", text="Models")
            column = body.column()
            column.enabled = self.create_materials
            column.prop(self, "import_decals", text="Decals")
            column.prop(self, "import_sprites", text="Sprites")

        header, body = layout.panel("goldimporter_bsp_scenery", default_closed=True)
        header.label(text="Sky and Level Changes")
        if body is not None:
            body.prop(self, "import_sky")
            row = body.row()
            row.enabled = self.import_sky and self.create_materials
            row.prop(self, "sky_faces")
            body.prop(self, "stitch_changelevel")


class GOLDIMPORTER_FH_bsp(FileHandler):
    bl_idname = "GOLDIMPORTER_FH_bsp"
    bl_label = "GoldSrc BSP"
    bl_import_operator = GOLDIMPORTER_OT_bsp.bl_idname
    bl_file_extensions = ".bsp"

    @classmethod
    def poll_drop(cls, context):
        return poll_file_object_drop(context)


classes = (GoldImporterPreferences, GOLDIMPORTER_OT_bsp, GOLDIMPORTER_FH_bsp, *mdl_operator.classes)


def menu_func(self, context):
    self.layout.operator(GOLDIMPORTER_OT_bsp.bl_idname, text="GoldSrc BSP (.bsp)")


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_func)
    bpy.types.TOPBAR_MT_file_import.append(mdl_operator.menu_func)
    editor.register()
    mapbrowser.register()


def unregister():
    mapbrowser.unregister()
    editor.unregister()
    bpy.types.TOPBAR_MT_file_import.remove(mdl_operator.menu_func)
    bpy.types.TOPBAR_MT_file_import.remove(menu_func)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
