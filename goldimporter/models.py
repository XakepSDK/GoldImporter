# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds Blender meshes, materials and objects from GoldSrc studio models (.mdl)."""

from __future__ import annotations

import dataclasses
import hashlib
import os
from dataclasses import dataclass, field
from math import radians

import bpy
import numpy as np
from mathutils import Euler, Vector

from . import mdl
from .entities import finite_int, set_entity_keys
from .textures import search_folders

MISSING_COLOUR = (1.0, 0.0, 1.0, 1.0)


@dataclass
class ModelOptions:
    scale: float = 0.03125
    create_materials: bool = True
    brightness_adjust: float = 0.0
    # "SEQUENCE": the first frame of the first sequence, as the game shows a model that is
    # not animated (the reference pose of characters faces -Y and stands with arms out).
    # "REFERENCE": the bones' default values, the pose the model was built in.
    pose: str = "SEQUENCE"
    # Which sequence "SEQUENCE" takes the first frame of.
    sequence: int = 0


@dataclass
class ModelImport:
    """What placing a map's models did."""

    objects: list[bpy.types.Object] = field(default_factory=list)
    missing_models: list[str] = field(default_factory=list)
    bad_models: list[str] = field(default_factory=list)
    entities: list[dict[str, str]] = field(default_factory=list)  # the entities placed, as objects


class ModelLibrary:
    """Reads each model file once and builds each mesh once, during one import.

    Meshes are also shared with earlier imports when the file, the body parts, the skin
    and the scale are the same.
    """

    def __init__(self, options: ModelOptions):
        self.options = options
        self._studios: dict[str, mdl.StudioModel] = {}

    def studio(self, path: str) -> mdl.StudioModel:
        key = os.path.normcase(os.path.abspath(path))
        if key not in self._studios:
            self._studios[key] = mdl.read_mdl(path)
        return self._studios[key]

    def mesh(self, path: str, body: int = 0, skin: int = 0, sequence: int | None = None) -> bpy.types.Mesh:
        """The model's mesh; ``sequence`` overrides the options' sequence (0 when invalid)."""
        studio = self.studio(path)
        options = self.options
        if sequence is not None and options.pose == "SEQUENCE":
            sequence = sequence if 0 <= sequence < len(studio.sequences) else 0
            options = dataclasses.replace(options, sequence=sequence)
        choice = tuple(part.model_index(body) for part in studio.bodyparts)
        families = studio.skins.shape[0] if studio.skins.size else 1
        skin = skin if 0 <= skin < families else 0
        key = _mesh_key(studio, choice, skin, options)
        for mesh in bpy.data.meshes:
            if mesh.get("goldimporter_mdl_key") == key:
                return mesh
        name = os.path.splitext(os.path.basename(path))[0]
        if any(choice):
            name += "_body" + "-".join(str(c) for c in choice)
        if skin:
            name += f"_skin{skin}"
        if options.pose == "SEQUENCE" and options.sequence:
            name += f"_seq{options.sequence}"
        mesh = build_mesh(studio, name, body, skin, options)
        mesh["goldimporter_mdl_key"] = key
        return mesh


def _mesh_key(studio: mdl.StudioModel, choice: tuple, skin: int, options: ModelOptions) -> str:
    stamps = []
    for path in (studio.path, studio.texture_path):
        if path:
            info = os.stat(path)
            stamps.append(f"{os.path.normcase(os.path.abspath(path))}:{info.st_size}:{info.st_mtime_ns}")
    return (
        f"{'|'.join(stamps)}:{choice}:{skin}:{options.scale:.6g}:"
        f"{int(options.create_materials)}:{options.brightness_adjust:.4f}:{options.pose}:{options.sequence}"
    )


def build_mesh(
    studio: mdl.StudioModel, name: str, body: int = 0, skin: int = 0, options: ModelOptions | None = None
) -> bpy.types.Mesh:
    """One mesh holding the chosen model of every body part, in the pose the options ask for."""
    options = options or ModelOptions()
    matrices = studio.bone_matrices(options.sequence if options.pose == "SEQUENCE" else None)
    positions, corners, uvs, normals, slots_of_face = [], [], [], [], []
    slots: dict[int, int] = {}
    first = 0
    for model in studio.models_for_body(body):
        points = mdl.posed_vertices(model, matrices)
        model_normals = mdl.posed_normals(model, matrices)
        for mesh in model.meshes:
            tris = mesh.triangles
            vertex = tris["vertex"].astype(np.int64)
            # Strips can hold degenerate triangles; Blender cannot.
            keep = (vertex[:, 0] != vertex[:, 1]) & (vertex[:, 1] != vertex[:, 2]) & (vertex[:, 0] != vertex[:, 2])
            tris, vertex = tris[keep], vertex[keep]
            if not len(tris):
                continue
            texture = studio.texture_for(mesh.skin_ref, skin)
            width, height = (texture.width, texture.height) if texture else (64, 64)
            corners.append(vertex + first)
            # Texture coordinates are texels from the top-left corner; Blender's v is up.
            uvs.append(np.stack([tris["s"] / width, 1.0 - tris["t"] / height], axis=-1))
            corner_normals = model_normals[np.minimum(tris["normal"], max(len(model_normals) - 1, 0))]
            if not len(model_normals):
                corner_normals = np.zeros((len(tris), 3, 3), dtype=np.float32)
            # Some models store normals pointing against their triangles' winding (barney's
            # holstered gun): turn those over, as the triangles' winding decides what is front.
            p = points[vertex]
            facing = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
            against = (facing * corner_normals.sum(axis=1)).sum(axis=1) < 0
            corner_normals[against] *= -1
            normals.append(corner_normals)
            slot = slots.setdefault(mesh.skin_ref, len(slots))
            slots_of_face.append(np.full(len(tris), slot, dtype=np.int32))
        positions.append(points)
        first += len(points)

    mesh = bpy.data.meshes.new(name)
    if not corners:
        return mesh
    positions = np.concatenate(positions) * options.scale
    faces = np.concatenate(corners)
    mesh.vertices.add(len(positions))
    mesh.vertices.foreach_set("co", positions.astype(np.float32).reshape(-1))
    mesh.loops.add(faces.size)
    mesh.loops.foreach_set("vertex_index", faces.astype(np.int32).reshape(-1))
    mesh.polygons.add(len(faces))
    mesh.polygons.foreach_set("loop_start", np.arange(0, faces.size, 3, dtype=np.int32))
    mesh.polygons.foreach_set("material_index", np.concatenate(slots_of_face))
    mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), dtype=bool))
    uv_layer = mesh.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", np.concatenate(uvs).astype(np.float32).reshape(-1))
    mesh.update()
    # Studio models are drawn smooth, with the normals the model stores.
    split = np.concatenate(normals).reshape(-1, 3)
    lengths = np.linalg.norm(split, axis=1, keepdims=True)
    split = np.where(lengths > 1e-8, split / np.maximum(lengths, 1e-8), 0.0)
    mesh.normals_split_custom_set(split.astype(np.float32).tolist())

    images: dict[int, bpy.types.Image | None] = {}
    for skin_ref in sorted(slots, key=slots.get):
        texture = studio.texture_for(skin_ref, skin)
        material = None
        if options.create_materials:
            material = _material(studio, texture, images, options)
        mesh.materials.append(material)
    mesh["goldimporter_mdl"] = os.path.basename(studio.path)
    return mesh


def _image(texture: mdl.Texture, options: ModelOptions) -> bpy.types.Image:
    digest = hashlib.sha1(texture.indices + texture.palette + bytes([texture.masked])).hexdigest()
    key = f"mdl:{texture.name.lower()}:{digest}:{options.brightness_adjust:.4f}"
    for image in bpy.data.images:
        if image.get("goldimporter_key") == key:
            return image
    pixels = texture.rgba()
    if options.brightness_adjust:
        pixels = pixels.reshape(-1, 4)
        pixels[:, :3] = np.clip(pixels[:, :3] + options.brightness_adjust, 0.0, 1.0)
        pixels = pixels.reshape(-1)
    image = bpy.data.images.new(os.path.splitext(texture.name)[0], texture.width, texture.height, alpha=True)
    image.pixels.foreach_set(pixels)
    image.pack()
    image["goldimporter_key"] = key
    return image


def _material(studio: mdl.StudioModel, texture: mdl.Texture | None, images: dict, options: ModelOptions):
    """A material per texture of a model file, shared by its meshes."""
    model_name = os.path.splitext(os.path.basename(studio.path))[0]
    texture_name = os.path.splitext(texture.name)[0] if texture else "missing"
    key = None
    if texture is not None:
        image = _image(texture, options)
        key = f"{image['goldimporter_key']}:{texture.flags}"
        for material in bpy.data.materials:
            if material.get("goldimporter_mdl_key") == key:
                return material
    material = bpy.data.materials.new(f"{model_name}/{texture_name}")
    material.preview_render_type = "SPHERE"
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (300, 0)
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    shader.location = (0, 0)
    shader.inputs["Roughness"].default_value = 1.0
    if "Specular IOR Level" in shader.inputs:
        shader.inputs["Specular IOR Level"].default_value = 0.0
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    if texture is None:
        material.diffuse_color = MISSING_COLOUR
        shader.inputs["Base Color"].default_value = MISSING_COLOUR
        material["goldimporter_missing"] = True
        return material

    node = tree.nodes.new("ShaderNodeTexImage")
    node.name = "Texture"
    node.location = (-400, 100)
    node.image = image
    node.interpolation = "Closest"
    tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    if texture.masked:
        # Alpha-tested: palette index 255 is see-through, as in BSP "{" textures.
        tree.links.new(node.outputs["Alpha"], shader.inputs["Alpha"])
        material.surface_render_method = "DITHERED"
    material["goldimporter_mdl_key"] = key
    material["goldimporter_texture_flags"] = texture.flags
    material["goldimporter_masked"] = texture.masked
    material["goldimporter_chrome"] = texture.chrome
    return material


# --------------------------------------------------------------------------- objects


def place(obj: bpy.types.Object, origin, angles, scale: float) -> None:
    """Puts an object at an entity's origin, turned by its pitch, yaw and roll (degrees).

    Models face +X at yaw 0, as Blender's +X; pitch and roll turn as for the empties.
    """
    pitch, yaw, roll = angles
    obj.location = Vector(origin) * scale
    obj.rotation_euler = Euler((radians(roll), radians(pitch), radians(yaw)), "XYZ")


def new_object(
    library: ModelLibrary, path: str, body: int = 0, skin: int = 0, name: str | None = None, sequence: int | None = None
):
    mesh = library.mesh(path, body, skin, sequence)
    obj = bpy.data.objects.new(name or os.path.splitext(os.path.basename(path))[0], mesh)
    return obj


def find_model(relative: str, folders: list[str]) -> str | None:
    """A model path from an entity ("models/x.mdl") in the first folder that holds it.

    Each part of the path is matched in any case, as on Windows, where the game runs.
    """
    parts = [p for p in relative.replace("\\", "/").split("/") if p and p != "."]
    if not parts or ".." in parts:
        return None
    for folder in folders:
        path = folder
        for part in parts:
            try:
                names = {name.lower(): name for name in os.listdir(path)}
            except OSError:
                path = None
                break
            name = names.get(part.lower())
            if name is None:
                path = None
                break
            path = os.path.join(path, name)
        if path and os.path.isfile(path):
            return path
    return None


def _int(entity: dict[str, str], key: str) -> int:
    return finite_int(entity.get(key, "0"))


def add_map_models(
    entities,
    map_path: str,
    options,
    root,
    result,
    angles_of,
    vec3,
    fallback_models=None,
    sequences=None,
    on_object=None,
) -> set[int]:
    """The map importer's hook: models of the map's entities in a "<map>_models" collection.

    Returns the ids of the entity dicts placed, which then need no empty.
    """
    found = import_entity_models(
        entities,
        map_path,
        ModelOptions(options.scale, options.create_materials, options.brightness_adjust),
        angles_of,
        vec3,
        options.texture_folders,
        fallback_models,
        sequences,
        on_object,
    )
    result.missing_models = found.missing_models + found.bad_models
    if found.objects:
        collection = bpy.data.collections.new(f"{result.map_name}_models")
        root.children.link(collection)
        for obj in found.objects:
            collection.objects.link(obj)
        result.models = len(found.objects)
    return {id(entity) for entity in found.entities}


def import_entity_models(
    entities: list[dict[str, str]],
    map_path: str,
    options: ModelOptions,
    angles_of,
    vec3,
    extra_folders: list[str] = (),
    fallback_models: dict[int, str] | None = None,
    sequences: dict[int, int] | None = None,
    on_object=None,
) -> ModelImport:
    """An object for each point entity whose "model" key names a .mdl file.

    ``angles_of`` and ``vec3`` read an entity's angles and origin as the map importer does.
    ``fallback_models`` gives, by id of the entity dict, the model of entities without a
    "model" key (from the game's entity definitions), and ``sequences`` the sequence
    their definitions show; an entity's own "sequence" key wins. ``on_object(obj, entity)``
    is called for each object made.
    """
    result = ModelImport()
    folders = search_folders(map_path, extra_folders)
    library = ModelLibrary(options)
    found: dict[str, str | None] = {}
    unreadable: set[str] = set()
    for entity in entities:
        model = entity.get("model", "").strip() or (fallback_models or {}).get(id(entity), "")
        if not model.lower().endswith(".mdl") or "origin" not in entity:
            continue
        key = model.replace("\\", "/").lower()
        if key not in found:
            found[key] = find_model(model, folders)
        path = found[key]
        if key in unreadable:
            continue
        if path is None:
            if model not in result.missing_models:
                result.missing_models.append(model)
            continue
        try:
            sequence = (sequences or {}).get(id(entity))
            if "sequence" in entity:
                sequence = _int(entity, "sequence")
            obj = new_object(library, path, _int(entity, "body"), _int(entity, "skin"), sequence=sequence)
        except (OSError, mdl.MdlError) as error:
            if str(error) not in result.bad_models:
                result.bad_models.append(str(error))
            unreadable.add(key)
            continue
        place(obj, vec3(entity["origin"]), angles_of(entity), options.scale)
        set_entity_keys(obj, entity)
        if on_object is not None:
            on_object(obj, entity)
        result.objects.append(obj)
        result.entities.append(entity)
    return result
