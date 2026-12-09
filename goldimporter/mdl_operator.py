# SPDX-License-Identifier: GPL-3.0-or-later
"""File > Import > GoldSrc Model (.mdl): studio models on their own."""

from __future__ import annotations

import os

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import FileHandler, Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper, poll_file_object_drop

from . import mdl, models


class GOLDIMPORTER_OT_mdl(Operator, ImportHelper):
    """Import GoldSrc (Half-Life 1) studio models with their textures"""

    bl_idname = "goldimporter.mdl"
    bl_label = "Import GoldSrc Model"
    bl_options = {"REGISTER", "UNDO", "PRESET"}

    filename_ext = ".mdl"
    filter_glob: StringProperty(default="*.mdl", options={"HIDDEN"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})
    files: CollectionProperty(type=OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})

    scale: FloatProperty(
        name="Scale",
        description="Size of one model unit in Blender units (0.03125: 32 units are 1 m, as for maps)",
        min=0.0001,
        max=10.0,
        soft_min=0.001,
        soft_max=1.0,
        default=0.03125,
        precision=5,
    )
    body: IntProperty(
        name="Body",
        description='Which model of each body part to show, as the entity key "body" chooses',
        min=0,
        default=0,
    )
    skin: IntProperty(
        name="Skin",
        description='Skin family, as the entity key "skin" chooses',
        min=0,
        default=0,
    )
    pose: EnumProperty(
        name="Pose",
        description="Which pose the model's vertices are put in",
        items=(
            ("SEQUENCE", "First Frame", "The first frame of the model's first sequence, as the game shows it"),
            ("REFERENCE", "Reference", "The bones' default values, the pose the model was built in"),
        ),
        default="SEQUENCE",
    )
    sequence: IntProperty(
        name="Sequence",
        description="Which sequence's first frame to pose the model in (0: the first, as the game shows it)",
        min=0,
        default=0,
    )
    create_materials: BoolProperty(
        name="Create Materials",
        description="Load the model's textures into materials",
        default=True,
    )

    def invoke(self, context, event):
        if self.properties.is_property_set("filepath"):
            return context.window_manager.invoke_props_dialog(self, confirm_text="Import", title=self.filepath)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def model_paths(self) -> list[str]:
        directory = self.directory or os.path.dirname(self.filepath)
        names = [entry.name for entry in self.files if entry.name]
        if names:
            return [os.path.join(directory, name) for name in names]
        if self.filepath and os.path.isfile(self.filepath):
            return [self.filepath]
        return []

    def execute(self, context):
        paths = self.model_paths()
        if not paths:
            self.report({"ERROR"}, "Select a .mdl model file to import")
            return {"CANCELLED"}
        if context.view_layer.objects.active and context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        library = models.ModelLibrary(
            models.ModelOptions(
                scale=self.scale, create_materials=self.create_materials, pose=self.pose, sequence=self.sequence
            )
        )
        added = []
        for path in paths:
            try:
                obj = models.new_object(library, path, self.body, self.skin)
            except (OSError, mdl.MdlError) as error:
                self.report({"ERROR"}, str(error))
                continue
            obj.location = context.scene.cursor.location
            context.collection.objects.link(obj)
            added.append(obj)
            if self.create_materials and not library.studio(path).textures:
                self.report({"WARNING"}, f"{os.path.basename(path)}: no textures (and no <name>t.mdl beside it)")
        if not added:
            return {"CANCELLED"}
        for obj in context.view_layer.objects:
            obj.select_set(False)
        for obj in added:
            obj.select_set(True)
        context.view_layer.objects.active = added[-1]
        return {"FINISHED"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        for name in ("scale", "body", "skin", "pose"):
            layout.prop(self, name)
        row = layout.row()
        row.enabled = self.pose == "SEQUENCE"
        row.prop(self, "sequence")
        layout.prop(self, "create_materials")


class GOLDIMPORTER_FH_mdl(FileHandler):
    bl_idname = "GOLDIMPORTER_FH_mdl"
    bl_label = "GoldSrc Model"
    bl_import_operator = GOLDIMPORTER_OT_mdl.bl_idname
    bl_file_extensions = ".mdl"

    @classmethod
    def poll_drop(cls, context):
        return poll_file_object_drop(context)


classes = (GOLDIMPORTER_OT_mdl, GOLDIMPORTER_FH_mdl)


def menu_func(self, context):
    self.layout.operator(GOLDIMPORTER_OT_mdl.bl_idname, text="GoldSrc Model (.mdl)")
