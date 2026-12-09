# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender objects for a map's decals, sky box and sprites."""

from __future__ import annotations

import hashlib
import os
from math import cos, radians, sin

import bpy
import numpy as np
from mathutils import Euler, Vector

from .bsp import Bsp
from .decals import Surfaces, decode_decal
from .entities import finite_int, set_entity_keys
from .gamefiles import find_file, find_in_paks, mod_folders
from .lightmap import Atlas
from .sky import SIDES, bake_equirectangular, find_sky, sky_name
from .spr import (
    ADDITIVE,
    ALPHA_TEST,
    FACING_UPRIGHT,
    INDEX_ALPHA,
    ORIENTED,
    PARALLEL_ORIENTED,
    PARALLEL_UPRIGHT,
    SprError,
    parse_spr,
)
from .textures import _listdir_lower, search_folders
from .wad import Wad, WadError

SPRITE_CLASSES = {"env_sprite", "env_glow"}
SKY_WIDTH = 2048  # of the panorama; the sides are 256 pixels, a quarter turn each


def _vec3(text: str, default=(0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    try:
        values = [float(v) for v in text.split()]
    except ValueError:
        return default
    return tuple(values[:3]) if len(values) >= 3 else default


def _number(entity: dict[str, str], key: str, default: float) -> float:
    try:
        return float(entity[key])
    except (KeyError, ValueError):
        return default


def _new_material(name: str) -> bpy.types.Material:
    material = bpy.data.materials.new(name)
    material.node_tree.nodes.clear()
    return material


def _render_method(material: bpy.types.Material, method: str) -> None:
    material.surface_render_method = method


def _packed_image(name: str, width: int, height: int, pixels: np.ndarray, key: str) -> bpy.types.Image:
    """A packed RGBA image, shared with an earlier import when ``key`` (its content) matches."""
    for image in bpy.data.images:
        if image.get("goldimporter_key") == key:
            return image
    image = bpy.data.images.new(name, width=width, height=height, alpha=True)
    image.pixels.foreach_set(pixels)
    image.pack()
    image["goldimporter_key"] = key
    return image


def _transparent_mix(tree, colour_socket, alpha_socket, location=(0, 0)):
    """Emission of ``colour_socket`` over a see-through surface, by ``alpha_socket``."""
    x, y = location
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.location = (x, y - 120)
    tree.links.new(colour_socket, emission.inputs["Color"])
    transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
    transparent.location = (x, y + 80)
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.location = (x + 220, y)
    if alpha_socket is None:
        mix.inputs["Fac"].default_value = 1.0
    else:
        tree.links.new(alpha_socket, mix.inputs["Fac"])
    tree.links.new(transparent.outputs["BSDF"], mix.inputs[1])
    tree.links.new(emission.outputs["Emission"], mix.inputs[2])
    return mix, emission


# --------------------------------------------------------------------------- decals


def decal_wad(map_path: str, texture_folders: list[str]) -> Wad | None:
    """The decals.wad the map's game uses: its mod's, else Half-Life's."""
    for folder in search_folders(map_path, texture_folders):
        path = _listdir_lower(folder).get("decals.wad")
        if path:
            try:
                return Wad(path)
            except (OSError, WadError):
                continue
    return None


def model_offsets(bsp: Bsp, brush_entities: dict[int, dict[str, str]]) -> dict[int, tuple[float, float, float]]:
    """Where each model's faces are in the map: brush entities with an origin are moved there."""
    offsets = {}
    for index in range(len(bsp.models)):
        entity = brush_entities.get(index)
        offsets[index] = _vec3(entity["origin"]) if entity is not None and "origin" in entity else (0.0, 0.0, 0.0)
    return offsets


def add_decals(
    bsp: Bsp,
    map_path: str,
    map_name: str,
    brush_entities: dict[int, dict[str, str]],
    imported_models: list[int],
    skipped_textures: set[str],
    options,
    atlas: Atlas | None,
    lightmap: bpy.types.Image | None,
    missing: list[str],
) -> tuple[bpy.types.Object | None, int]:
    """One mesh holding every infodecal that lies on an imported surface, and their count."""
    # A named infodecal appears only when triggered, so it is left out, as at the map's start.
    entities = [
        e
        for e in bsp.entities
        if e.get("classname") == "infodecal" and "origin" in e and e.get("texture") and not e.get("targetname")
    ]
    if not entities:
        return None, 0
    wad = decal_wad(map_path, options.texture_folders)
    # Every model is searched, so a decal on a brush entity that is not imported is
    # left out instead of landing on the nearest wall.
    surfaces = Surfaces(bsp, model_offsets(bsp, brush_entities), skipped_textures)
    imported = set(imported_models)

    positions: list[tuple[float, float, float]] = []
    polygons: list[list[int]] = []
    uvs: list[tuple[float, float]] = []
    light_uvs: list[tuple[float, float]] = []
    slots: list[int] = []
    materials: dict[str, int] = {}
    material_list: list[bpy.types.Material] = []
    placed = 0
    for entity in entities:
        name = entity["texture"]
        block = wad.read(name) if wad is not None else None
        if not block:
            if name not in missing:
                missing.append(name)
            continue
        try:
            width, height, pixels = decode_decal(block, name)
        except WadError:
            continue
        pieces = [p for p in surfaces.place(_vec3(entity["origin"]), width, height) if p.model in imported]
        if not pieces:
            continue
        key = name.lower()
        if key not in materials:
            image_key = f"decal:{key}:{hashlib.sha1(block).hexdigest()}"
            image = _packed_image(f"{name} (decal)", width, height, pixels, image_key)
            image["goldimporter_source"] = os.path.basename(wad.path)
            materials[key] = len(material_list)
            material_list.append(_decal_material(f"{map_name}/decal/{name}", image, lightmap, options))
        for piece in pieces:
            first = len(positions)
            positions.extend(piece.points)
            polygons.append(list(range(first, first + len(piece.points))))
            uvs.extend(piece.uvs)
            if atlas is not None:
                light_uvs.extend(atlas.uv(piece.face, s, t) for s, t in piece.st)
            slots.append(materials[key])
        placed += 1
    if not polygons:
        return None, 0

    name = f"{map_name}_decals"
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(np.asarray(positions, dtype=np.float32) * options.scale, [], polygons)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", np.asarray(uvs, dtype=np.float32).reshape(-1))
    if atlas is not None and lightmap is not None:
        light_layer = mesh.uv_layers.new(name="Lightmap")
        light_layer.data.foreach_set("uv", np.asarray(light_uvs, dtype=np.float32).reshape(-1))
        mesh.uv_layers.active = uv_layer
    mesh.polygons.foreach_set("material_index", np.asarray(slots, dtype=np.int32))
    for material in material_list:
        mesh.materials.append(material)
    mesh.validate(clean_customdata=False)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.visible_shadow = False
    return obj, placed


def _decal_material(name: str, image: bpy.types.Image, lightmap: bpy.types.Image | None, options):
    """The decal's colour, lit by the lightmap under it when there is one, over the surface."""
    material = _new_material(name)
    material.use_backface_culling = True
    tree = material.node_tree
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (500, 0)
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.location = (-700, 150)
    texture.image = image
    texture.interpolation = "Closest"
    texture.extension = "CLIP"
    colour = texture.outputs["Color"]
    if lightmap is not None:
        uv = tree.nodes.new("ShaderNodeUVMap")
        uv.location = (-900, -200)
        uv.uv_map = "Lightmap"
        light = tree.nodes.new("ShaderNodeTexImage")
        light.location = (-700, -200)
        light.image = lightmap
        light.interpolation = "Linear"
        light.extension = "EXTEND"
        tree.links.new(uv.outputs["UV"], light.inputs["Vector"])
        multiply = tree.nodes.new("ShaderNodeMix")
        multiply.location = (-400, 0)
        multiply.data_type = "RGBA"
        multiply.blend_type = "MULTIPLY"
        multiply.inputs["Factor"].default_value = 1.0
        tree.links.new(colour, multiply.inputs[6])
        tree.links.new(light.outputs["Color"], multiply.inputs[7])
        mix, emission = _transparent_mix(tree, multiply.outputs[2], texture.outputs["Alpha"], (0, 0))
        emission.inputs["Strength"].default_value = options.lightmap_brightness
    else:
        # Lit by Blender's lights, as the plain materials are.
        shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
        shader.location = (-200, -100)
        shader.inputs["Roughness"].default_value = 1.0
        tree.links.new(colour, shader.inputs["Base Color"])
        tree.links.new(texture.outputs["Alpha"], shader.inputs["Alpha"])
        mix = shader
    tree.links.new(mix.outputs[0], output.inputs["Surface"])
    _render_method(material, "BLENDED")
    return material


# --------------------------------------------------------------------------- sky


def _load_pixels(path: str) -> np.ndarray | None:
    """An image file's RGB pixels, rows top-down, without keeping it in the blend file."""
    try:
        image = bpy.data.images.load(path, check_existing=False)
    except RuntimeError:
        return None
    try:
        width, height = image.size
        if width == 0 or height == 0:
            return None
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        return pixels.reshape(height, width, 4)[::-1, :, :3]
    finally:
        bpy.data.images.remove(image)


def load_sky(bsp: Bsp, map_path: str) -> tuple[bpy.types.Image | None, str]:
    """The map's sky box as a panorama image (shared between imports of the same sky)."""
    name = sky_name(bsp.worldspawn)
    paths = find_sky(mod_folders(map_path), name)
    if paths is None:
        return None, name
    digest = hashlib.sha1()
    for side in SIDES:
        with open(paths[side], "rb") as file:
            digest.update(file.read())
    key = f"sky:{name.lower()}:{digest.hexdigest()}:{SKY_WIDTH}"
    for image in bpy.data.images:
        if image.get("goldimporter_key") == key:
            return image, name
    faces = {}
    for side in SIDES:
        pixels = _load_pixels(paths[side])
        if pixels is None:
            return None, name
        faces[side] = pixels
    if len({f.shape for f in faces.values()}) != 1:
        # Sides of different sizes: bring them all to the first one's size.
        size = faces["ft"].shape[:2]
        for side, pixels in faces.items():
            ys = np.arange(size[0]) * pixels.shape[0] // size[0]
            xs = np.arange(size[1]) * pixels.shape[1] // size[1]
            faces[side] = pixels[ys][:, xs]
    rgb = bake_equirectangular(faces, SKY_WIDTH)
    height, width = rgb.shape[:2]
    rgba = np.ones((height, width, 4), dtype=np.float32)
    rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)
    image = _packed_image(f"sky_{name}", width, height, rgba.reshape(-1), key)
    image["goldimporter_source"] = os.path.dirname(paths["ft"])
    return image, name


def set_world(scene: bpy.types.Scene, image: bpy.types.Image, name: str) -> bpy.types.World:
    """Make the scene's world show the sky in every direction."""
    world = bpy.data.worlds.new(f"sky_{name}")
    tree = world.node_tree
    tree.nodes.clear()
    texture = tree.nodes.new("ShaderNodeTexEnvironment")
    texture.location = (-300, 0)
    texture.image = image
    texture.interpolation = "Linear"
    background = tree.nodes.new("ShaderNodeBackground")
    background.location = (0, 0)
    background.inputs["Strength"].default_value = 1.0
    output = tree.nodes.new("ShaderNodeOutputWorld")
    output.location = (200, 0)
    tree.links.new(texture.outputs["Color"], background.inputs["Color"])
    tree.links.new(background.outputs["Background"], output.inputs["Surface"])
    scene.world = world
    return world


def sky_material(name: str, image: bpy.types.Image) -> bpy.types.Material:
    """For the map's sky faces: the sky seen through them by the camera, nothing for light."""
    material = _new_material(name)
    material["goldimporter_sky"] = True
    tree = material.node_tree
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    geometry.location = (-700, 0)
    # "Incoming" points back to the viewer; the sky lies the other way.
    flip = tree.nodes.new("ShaderNodeVectorMath")
    flip.location = (-500, 0)
    flip.operation = "SCALE"
    flip.inputs["Scale"].default_value = -1.0
    tree.links.new(geometry.outputs["Incoming"], flip.inputs[0])
    texture = tree.nodes.new("ShaderNodeTexEnvironment")
    texture.location = (-300, 0)
    texture.image = image
    tree.links.new(flip.outputs["Vector"], texture.inputs["Vector"])
    mix, _emission = _transparent_mix(tree, texture.outputs["Color"], None, (0, 0))
    path = tree.nodes.new("ShaderNodeLightPath")
    path.location = (-300, 300)
    tree.links.new(path.outputs["Is Camera Ray"], mix.inputs["Fac"])
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (500, 0)
    tree.links.new(mix.outputs[0], output.inputs["Surface"])
    material.use_backface_culling = True
    return material


# --------------------------------------------------------------------------- sprites


def _sprite_look(entity: dict[str, str], texture_format: int) -> tuple[str, tuple[float, float, float], float]:
    """How a sprite is drawn: "ADD", "BLEND", "CLIP" or "OPAQUE", its tint and strength.

    rendermode: 0 normal, 1 colour, 2 texture, 3 glow, 4 solid, 5 additive; renderamt
    0-255 is the strength; rendercolor tints, except "0 0 0", which maps leave for none.
    """
    mode = finite_int(entity.get("rendermode", "0"))
    amount = min(max(_number(entity, "renderamt", 255.0), 0.0), 255.0) / 255.0
    tint = tuple(min(max(c, 0.0), 255.0) / 255.0 for c in _vec3(entity.get("rendercolor", "0 0 0")))
    if tint == (0.0, 0.0, 0.0):
        tint = (1.0, 1.0, 1.0)
    if mode == 0:
        look = {ADDITIVE: "ADD", INDEX_ALPHA: "BLEND", ALPHA_TEST: "CLIP"}.get(texture_format, "OPAQUE")
        return look, (1.0, 1.0, 1.0), 1.0
    if mode in (3, 5) or texture_format == ADDITIVE:
        return "ADD", tint, amount
    if mode == 4:
        return "CLIP", (1.0, 1.0, 1.0), 1.0
    return "BLEND", tint, amount


ICON_SIZE = 16.0
# Keys an editor takes an entity's colour from, in order.
COLOUR_KEYS = ("rendercolor", "color", "_color", "_light", "light")


def entity_colour(entity: dict[str, str]) -> tuple[float, float, float]:
    """The colour an editor tints an entity's icon with (0-1), white when it has none.

    Three numbers all at most 1 are read as 0-1; black counts as none.
    """
    for key in COLOUR_KEYS:
        values = []
        for part in entity.get(key, "").split()[:3]:
            try:
                values.append(float(part))
            except ValueError:
                break
        if len(values) < 3 or any(v != v for v in values):
            continue
        if all(v <= 1.0 for v in values):
            values = [v * 255.0 for v in values]
        colour = tuple(min(max(v, 0.0), 255.0) / 255.0 for v in values)
        if colour != (0.0, 0.0, 0.0):
            return colour
    return (1.0, 1.0, 1.0)


def _icon_look(entity: dict[str, str]) -> tuple[str, tuple[float, float, float], float]:
    """Icons are cut out and tinted; a non-normal render mode makes them see-through."""
    tint = entity_colour(entity)
    if finite_int(entity.get("rendermode", "0")) == 0:
        return "CLIP", tint, 1.0
    amount = min(max(_number(entity, "renderamt", 255.0), 0.0), 255.0) / 255.0
    return "BLEND", tint, max(amount, 0.2)


def _sprite_material(name: str, image: bpy.types.Image, look: str, tint, amount: float) -> bpy.types.Material:
    material = _new_material(name)
    material.use_backface_culling = False
    tree = material.node_tree
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.location = (-700, 0)
    texture.image = image
    texture.extension = "CLIP"
    tinted = tree.nodes.new("ShaderNodeMix")
    tinted.location = (-400, 0)
    tinted.data_type = "RGBA"
    tinted.blend_type = "MULTIPLY"
    tinted.inputs["Factor"].default_value = 1.0
    tree.links.new(texture.outputs["Color"], tinted.inputs[6])
    tinted.inputs[7].default_value = (*tint, 1.0)
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (500, 0)
    if look == "ADD":
        # Added to what lies behind: black adds nothing.
        emission = tree.nodes.new("ShaderNodeEmission")
        emission.location = (-100, -120)
        emission.inputs["Strength"].default_value = amount
        tree.links.new(tinted.outputs[2], emission.inputs["Color"])
        transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
        transparent.location = (-100, 80)
        add = tree.nodes.new("ShaderNodeAddShader")
        add.location = (200, 0)
        tree.links.new(transparent.outputs["BSDF"], add.inputs[0])
        tree.links.new(emission.outputs["Emission"], add.inputs[1])
        tree.links.new(add.outputs["Shader"], output.inputs["Surface"])
        _render_method(material, "BLENDED")
        return material
    alpha = None
    if look in ("BLEND", "CLIP"):
        alpha = texture.outputs["Alpha"]
        if look == "CLIP":
            threshold = tree.nodes.new("ShaderNodeMath")
            threshold.location = (-400, -250)
            threshold.operation = "GREATER_THAN"
            threshold.inputs[1].default_value = 0.5
            tree.links.new(alpha, threshold.inputs[0])
            alpha = threshold.outputs["Value"]
        elif amount < 1.0:
            scaled = tree.nodes.new("ShaderNodeMath")
            scaled.location = (-400, -250)
            scaled.operation = "MULTIPLY"
            scaled.inputs[1].default_value = amount
            tree.links.new(alpha, scaled.inputs[0])
            alpha = scaled.outputs["Value"]
    texture.interpolation = "Closest" if look == "CLIP" else "Linear"
    mix, _emission = _transparent_mix(tree, tinted.outputs[2], alpha, (-100, 0))
    tree.links.new(mix.outputs[0], output.inputs["Surface"])
    _render_method(material, "DITHERED" if look in ("CLIP", "OPAQUE") else "BLENDED")
    return material


# An empty that follows the 3D view (moved by the add-on while Blender runs): sprites face
# it in the viewport, as billboards, and face the active camera in renders.
VIEW_OBJECT = "GoldSrc View"


def view_object() -> bpy.types.Object:
    obj = bpy.data.objects.get(VIEW_OBJECT)
    if obj is None:
        obj = bpy.data.objects.new(VIEW_OBJECT, None)
        obj.empty_display_size = 0.01
        obj.hide_render = True
        obj.hide_select = True
    scene = bpy.context.scene
    if scene is not None and obj.name not in scene.objects:
        scene.collection.objects.link(obj)
    for layer in scene.view_layers if scene is not None else ():
        try:
            obj.hide_set(True, view_layer=layer)
        except RuntimeError:
            pass
    return obj


def _facing_group(kind: str) -> bpy.types.NodeTree | None:
    """Geometry nodes turning a sprite towards the 3D view (in the viewport) or the active
    camera (in renders), as the engine turns it towards the player's eye.

    "PARALLEL": the sprite lies in the view plane. "FACING_UPRIGHT": it stays upright and
    turns about Z towards the camera. "PARALLEL_UPRIGHT": upright, facing the way the
    camera looks. None when this Blender has no Active Camera node.
    """
    name = f"GoldSrc sprite ({kind.lower().replace('_', ' ')})"
    group = bpy.data.node_groups.get(name)
    version = f"{kind}:view"
    if group is not None and group.get("goldimporter_sprite") == version:
        view_object()
        return group
    if group is not None:
        group.name += " (old)"
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group["goldimporter_sprite"] = version
    try:
        nodes, links = group.nodes, group.links
        group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        group_in = nodes.new("NodeGroupInput")
        group_out = nodes.new("NodeGroupOutput")
        camera = nodes.new("GeometryNodeInputActiveCamera")
        is_viewport = nodes.new("GeometryNodeIsViewport")
        eye = nodes.new("GeometryNodeSwitch")
        eye.input_type = "OBJECT"
        eye.inputs["True"].default_value = view_object()
        links.new(is_viewport.outputs[0], eye.inputs["Switch"])
        links.new(camera.outputs[0], eye.inputs["False"])
        info = nodes.new("GeometryNodeObjectInfo")
        info.transform_space = "RELATIVE"  # the eye seen from the sprite object
        links.new(eye.outputs[0], info.inputs["Object"])
        transform = nodes.new("GeometryNodeTransform")
        links.new(group_in.outputs[0], transform.inputs["Geometry"])
        links.new(transform.outputs[0], group_out.inputs[0])
        if kind == "PARALLEL":
            links.new(info.outputs["Rotation"], transform.inputs["Rotation"])
        else:
            if kind == "FACING_UPRIGHT":
                towards = info.outputs["Location"]
            else:
                # The camera looks down its -Z axis; its +Z points back at the viewer.
                back = nodes.new("FunctionNodeRotateVector")
                back.inputs["Vector"].default_value = (0.0, 0.0, 1.0)
                links.new(info.outputs["Rotation"], back.inputs["Rotation"])
                towards = back.outputs["Vector"]
            flat = nodes.new("ShaderNodeVectorMath")
            flat.operation = "MULTIPLY"
            flat.inputs[1].default_value = (1.0, 1.0, 0.0)
            links.new(towards, flat.inputs[0])
            align = nodes.new("FunctionNodeAlignRotationToVector")
            align.axis = "Y"
            align.pivot_axis = "Z"
            links.new(flat.outputs["Vector"], align.inputs["Vector"])
            links.new(align.outputs["Rotation"], transform.inputs["Rotation"])
    except (RuntimeError, KeyError):
        bpy.data.node_groups.remove(group)
        return None
    return group


def _sprite_mesh(name: str, frame, sprite_type: int, size: float, roll: float) -> bpy.types.Mesh:
    """The sprite's first frame as a quad, ``size`` Blender units per pixel.

    Facing kinds lie in the XY plane facing +Z (turned by geometry nodes), upright kinds
    in the XZ plane facing +Y, and oriented sprites in the YZ plane facing -X: seen by a
    viewer looking along the entity's forward axis, as parallel sprites are seen along
    the view, with the sprite's right along the entity's right (-Y).
    """
    left, top = frame.origin_x, frame.origin_y
    right, bottom = left + frame.width, top - frame.height
    corners = [(left, bottom), (right, bottom), (right, top), (left, top)]
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    if sprite_type == PARALLEL_ORIENTED and roll:
        c, s = cos(radians(roll)), sin(radians(roll))
        corners = [(x * c - y * s, x * s + y * c) for x, y in corners]
    if sprite_type in (PARALLEL_UPRIGHT, FACING_UPRIGHT):
        points = [(-x, 0.0, y) for x, y in corners]
    elif sprite_type == ORIENTED:
        points = [(0.0, -x, y) for x, y in corners]
    else:
        points = [(x, y, 0.0) for x, y in corners]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(c * size for c in p) for p in points], [], [[0, 1, 2, 3]])
    layer = mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", np.asarray(uvs, dtype=np.float32).reshape(-1))
    mesh.update()
    return mesh


def add_sprites(
    bsp: Bsp,
    map_path: str,
    map_name: str,
    options,
    missing: list[str],
    icons: dict[int, str] | None = None,
    built: set[int] | None = None,
    extra_folders: list[str] = (),
    sprite_classes: set[str] = frozenset(),
) -> list[bpy.types.Object]:
    """Objects for env_sprite and env_glow entities (and ``sprite_classes``, whose
    definitions show their "model" sprite) showing a .spr's first frame.

    With ``icons`` (sprite paths by id of the entity dict), objects for those entities
    instead, showing their class's icon sprite as an editor does: 16 units across,
    tinted by the entity's colour. Icons are also looked for in .pak archives of
    ``extra_folders`` (an editor's sprites.pak).
    """
    folders = mod_folders(map_path) + [f for f in extra_folders if os.path.isdir(f)]
    sprites: dict[str, tuple | None] = {}
    materials: dict[tuple, bpy.types.Material] = {}
    objects = []
    for entity in bsp.entities:
        if icons is not None:
            if id(entity) not in icons or "origin" not in entity:
                continue
            model = icons[id(entity)].replace("\\", "/")
        elif entity.get("classname") not in SPRITE_CLASSES | sprite_classes or "origin" not in entity:
            continue
        else:
            model = entity.get("model", "").replace("\\", "/")
        if not model.lower().endswith(".spr"):
            continue
        key = model.lower()
        if key not in sprites:
            path = find_file(folders, model)
            data = None
            if path:
                try:
                    with open(path, "rb") as file:
                        data = file.read()
                except OSError:
                    data = None
            elif icons is not None:
                packed = find_in_paks(folders, model)
                if packed is not None:
                    path, data = f"{packed[0]}/{model}", packed[1]
            loaded = None
            if data is not None:
                try:
                    sprite = parse_spr(data)
                    digest = hashlib.sha1(data).hexdigest()
                    frame = sprite.first_frame
                    image = _packed_image(
                        os.path.basename(model), frame.width, frame.height, sprite.rgba(), f"spr:{key}:{digest}"
                    )
                    image["goldimporter_source"] = path
                    loaded = (sprite, image)
                except (OSError, SprError):
                    loaded = None
            if loaded is None and model not in missing:
                missing.append(model)
            sprites[key] = loaded
        if sprites[key] is None:
            continue
        sprite, image = sprites[key]

        if icons is not None:
            look, tint, amount = _icon_look(entity)
        else:
            look, tint, amount = _sprite_look(entity, sprite.texture_format)
        material_key = (key, look, tint, round(amount, 4))
        if material_key not in materials:
            materials[material_key] = _sprite_material(
                f"{map_name}/sprite/{os.path.basename(model)}", image, look, tint, amount
            )
        if icons is not None:
            # Icons span ICON_SIZE units on their longer side, whatever their pixels.
            frame = sprite.first_frame
            scale = ICON_SIZE / max(frame.width, frame.height, 1)
        else:
            scale = _number(entity, "scale", 1.0)
            scale = scale if scale > 0 else 1.0
        pitch, yaw, roll = _vec3(entity.get("angles", ""))
        if "angle" in entity:
            yaw = _number(entity, "angle", yaw)
        name = entity.get("targetname") or entity["classname"]
        mesh = _sprite_mesh(name, sprite.first_frame, sprite.type, scale * options.scale, roll)
        mesh.materials.append(materials[material_key])
        obj = bpy.data.objects.new(name, mesh)
        obj.location = Vector(_vec3(entity["origin"])) * options.scale
        obj.visible_shadow = False
        if sprite.type == ORIENTED:
            obj.rotation_euler = Euler((radians(roll), radians(pitch), radians(yaw)), "XYZ")
        else:
            kind = {PARALLEL_UPRIGHT: "PARALLEL_UPRIGHT", FACING_UPRIGHT: "FACING_UPRIGHT"}.get(sprite.type, "PARALLEL")
            group = _facing_group(kind)
            if group is not None:
                modifier = obj.modifiers.new("Face camera", "NODES")
                modifier.node_group = group
        # A named env_sprite waits for a trigger unless flagged "Start on" (1).
        if entity["classname"] == "env_sprite" and entity.get("targetname"):
            if not finite_int(entity.get("spawnflags", "0")) & 1:
                obj.hide_render = True
                obj.hide_viewport = True
        set_entity_keys(obj, entity)
        objects.append(obj)
        if built is not None:
            built.add(id(entity))
    return objects
