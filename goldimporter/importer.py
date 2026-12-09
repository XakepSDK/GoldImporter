# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds Blender objects, materials and lights from a GoldSrc BSP map."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from math import cos, radians, sin

import bpy
import numpy as np
from mathutils import Euler, Vector

from . import models, scenery
from .bsp import Bsp, BspError, read_bsp
from .editorfiles import find_editor_files
from .entities import set_entity_keys
from .fgd import Fgd, FgdError, find_fgds, read_fgd
from .gamefiles import mod_folders
from .lightmap import Atlas, build_atlas
from .textures import TOOL_TEXTURES, TextureResolver
from .wad import WadError, decode_miptex

# Faces with these textures are never drawn by the engine.
SKIPPED_TEXTURES = {"sky"}
# Compiler tool textures: they live in zhlt.wad, which the game does not ship.
# (TOOL_TEXTURES, from .textures)
# Tool textures an editor's 3D view draws half see-through, by texture name (any entity).
TRANSLUCENT_TEXTURES = {"aaatrigger", "clip", "origin", "hint", "skip", "bevel", "trigger"}
TRANSLUCENT_ALPHA = 0.5
LIGHT_CLASSES = {"light", "light_spot", "light_environment"}
MISSING_COLOUR = (1.0, 0.0, 1.0, 1.0)


@dataclass
class ImportOptions:
    scale: float = 0.03125
    # "LIGHTMAP": unlit materials with the map's baked lighting, as in the game.
    # "MATERIAL": plain textured materials lit by Blender lights.
    shading: str = "LIGHTMAP"
    lightmap_brightness: float = 2.0
    brightness_adjust: float = 0.0
    create_materials: bool = True
    import_lights: bool = True
    light_power: float = 1.0
    import_brush_entities: bool = False
    import_point_entities: bool = False
    stitch_changelevel: bool = True
    import_models: bool = True
    import_decals: bool = True
    import_sky: bool = True
    # Keep the sky faces, showing the sky (else they are left out, as before).
    sky_faces: bool = True
    import_sprites: bool = True
    texture_folders: list[str] = field(default_factory=list)
    # Entity definitions read besides those found in the map's mod folders.
    fgd_paths: list[str] = field(default_factory=list)
    # A level editor's folder (JACK's, say): its FGDs, tool textures and icon sprites.
    editor_folder: str = ""


@dataclass
class ImportResult:
    map_name: str
    collection: bpy.types.Collection | None = None
    objects: int = 0
    lights: int = 0
    entities: int = 0
    models: int = 0
    missing_models: list[str] = field(default_factory=list)
    decals: int = 0
    sprites: int = 0
    missing_textures: list[str] = field(default_factory=list)
    missing_wads: list[str] = field(default_factory=list)
    # Sprites, sky images and decal textures not found.
    missing_files: list[str] = field(default_factory=list)
    fgd_files: list[str] = field(default_factory=list)


class ImportError_(Exception):
    """A map could not be imported; the message is for the user."""


def import_bsp(context, filepath: str, options: ImportOptions) -> ImportResult:
    if not os.path.isfile(filepath):
        raise ImportError_(f"not a file: {filepath}")
    map_name = os.path.splitext(os.path.basename(filepath))[0]
    if bpy.data.collections.get(map_name):
        raise ImportError_(f"a collection named {map_name!r} already exists; remove it to import again")
    try:
        bsp = read_bsp(filepath)
    except (OSError, BspError) as error:
        raise ImportError_(f"{os.path.basename(filepath)}: {error}") from error

    if context.view_layer.objects.active and context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    result = ImportResult(map_name)
    brush_entities: dict[int, dict[str, str]] = {}
    for entity in bsp.entities:
        model = entity.get("model", "")
        if model.startswith("*") and model[1:].isdigit():
            brush_entities[int(model[1:])] = entity
    wanted_models = []
    for index in range(len(bsp.models)):
        entity = brush_entities.get(index)
        if index != 0 and entity is not None:
            if not options.import_brush_entities:
                continue
        wanted_models.append(index)

    atlas = None
    lightmap_image = None
    if options.create_materials and options.shading == "LIGHTMAP":
        faces = [
            f
            for m in wanted_models
            for f in range(bsp.models[m].first_face, bsp.models[m].first_face + bsp.models[m].num_faces)
        ]
        atlas = build_atlas(bsp, bsp.lighting, faces)
        if atlas is not None:
            lightmap_image = bpy.data.images.new(f"{map_name}_lightmap", atlas.width, atlas.height, alpha=False)
            lightmap_image.pixels.foreach_set(atlas.pixels)
            lightmap_image.pack()

    sky_image = None
    # Maps without sky faces never show the sky.
    if options.import_sky and any(t is not None and t.name.lower() in SKIPPED_TEXTURES for t in bsp.textures):
        sky_image, sky = scenery.load_sky(bsp, filepath)
        if sky_image is not None:
            scenery.set_world(context.scene, sky_image, sky)
        else:
            result.missing_files.append(f"gfx/env/{sky}*")

    editor_files = find_editor_files(options.editor_folder)
    fgd_paths = [*editor_files.fgds, *options.fgd_paths]
    editor_folders = [*editor_files.folders, *_editor_folders(options.fgd_paths)]

    skipped = SKIPPED_TEXTURES
    materials: list[bpy.types.Material | None] = []
    if options.create_materials:
        resolver = TextureResolver(bsp, filepath, options.texture_folders, editor_folders)
        materials = _create_materials(bsp, resolver, options, result, map_name, lightmap_image)
        result.missing_wads = resolver.missing_wads
        if sky_image is not None and options.sky_faces:
            sky_faces = [i for i, t in enumerate(bsp.textures) if t is not None and t.name.lower() in skipped]
            for i in sky_faces:
                bpy.data.materials.remove(materials[i])
            sky_material = scenery.sky_material(f"{map_name}/sky", sky_image)
            for i in sky_faces:
                materials[i] = sky_material
            skipped = set()

    root = bpy.data.collections.new(map_name)
    context.scene.collection.children.link(root)

    fgd_files, definitions = load_definitions(filepath, fgd_paths, result.missing_files)
    root["goldimporter_fgd"] = ";".join(fgd_files)
    root["goldimporter_path"] = os.path.abspath(filepath)
    result.fgd_files = fgd_files
    result.collection = root

    for index in wanted_models:
        entity = brush_entities.get(index)
        obj = _build_model(bsp, index, map_name, materials, options, atlas, skipped)
        if obj is None:
            continue
        if entity is not None and index != 0:
            apply_render_mode(obj, entity, definitions)
        if index == 0:
            entity = bsp.worldspawn or None
        if entity is not None:
            set_entity_keys(obj, entity)
            # Brush entities with an origin brush are stored around their origin.
            if "origin" in entity:
                obj.location = Vector(_vec3(entity["origin"])) * options.scale
        root.objects.link(obj)
        result.objects += 1

    if options.import_decals and options.create_materials:
        decals, result.decals = scenery.add_decals(
            bsp,
            filepath,
            map_name,
            brush_entities,
            wanted_models,
            SKIPPED_TEXTURES | TOOL_TEXTURES,
            options,
            atlas,
            lightmap_image,
            result.missing_files,
        )
        if decals is not None:
            root.objects.link(decals)
    # Classes whose definitions show their "model" sprite (sprite() helper).
    sprite_classes = set()
    if definitions is not None:
        sprite_classes = {c.name for c in definitions.classes.values() if c.is_point and c.sprite == ""}
    if options.import_sprites and options.create_materials:
        sprites = scenery.add_sprites(
            bsp, filepath, map_name, options, result.missing_files, sprite_classes=sprite_classes
        )
        if sprites:
            collection = bpy.data.collections.new(f"{map_name}_sprites")
            root.children.link(collection)
            for obj in sprites:
                collection.objects.link(obj)
            result.sprites = len(sprites)

    placed: set[int] = set()
    fgd_models = _fgd_models(bsp, definitions)
    if options.import_models:
        placed = models.add_map_models(
            bsp.entities,
            filepath,
            options,
            root,
            result,
            _entity_angles,
            _vec3,
            fgd_models,
            _fgd_sequences(bsp, definitions),
            apply_model_render,
        )

    # Point entities without a model show their class's icon sprite, as in an editor.
    icon_objects = []
    # Icon sprites come with editors, not games: a missing one is not worth a warning.
    # Editors keep them beside their FGDs.
    icon_folders = list(editor_folders)
    for path in fgd_files:
        folder = os.path.dirname(path)
        icon_folders += [f for f in (folder, os.path.dirname(folder)) if f not in icon_folders]
    show_icons = options.import_point_entities and options.create_materials and definitions is not None
    if show_icons:
        icons = _fgd_icons(bsp, definitions, placed | set(fgd_models))
        if icons:
            built: set[int] = set()
            icon_objects = scenery.add_sprites(bsp, filepath, map_name, options, [], icons, built, icon_folders)
            placed |= built

    lights = []
    light_entities = []
    points = []
    targets = {e["targetname"]: e for e in bsp.entities if "targetname" in e and "origin" in e}
    for entity in bsp.entities:
        classname = entity.get("classname", "")
        if entity.get("model", "").startswith("*") or "origin" not in entity:
            continue
        # Decals and sprites imported as objects of their own get no empty.
        if options.create_materials and (
            (options.import_decals and classname == "infodecal")
            or (
                options.import_sprites
                and classname in scenery.SPRITE_CLASSES | sprite_classes
                and entity.get("model", "").lower().endswith(".spr")
            )
        ):
            continue
        # Entities shown by their model get no empty either.
        if id(entity) in placed:
            continue
        if classname in LIGHT_CLASSES:
            if options.import_lights:
                lights.append(_light_add(entity, options, targets))
                light_entities.append(entity)
        elif options.import_point_entities:
            points.append(_entity_add(entity, options.scale, definitions))
    points = icon_objects + points

    if lights:
        collection = bpy.data.collections.new(f"{map_name}_lights")
        root.children.link(collection)
        for obj in lights:
            collection.objects.link(obj)
        result.lights = len(lights)
        if show_icons:
            icons = _light_icons(
                bsp, filepath, map_name, options, definitions, light_entities, lights, icon_folders
            )
            for icon in icons:
                collection.objects.link(icon)
    if points:
        collection = bpy.data.collections.new(f"{map_name}_entities")
        root.children.link(collection)
        for obj in points:
            collection.objects.link(obj)
        result.entities = len(points)

    _stitch(bsp, map_name, root, options)
    return result


def _vec3(text: str, default=(0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    try:
        values = [float(v) for v in text.split()]
    except ValueError:
        return default
    return tuple(values[:3]) if len(values) >= 3 else default


def _float(entity: dict[str, str], key: str, default: float) -> float:
    try:
        return float(entity[key])
    except (KeyError, ValueError):
        return default


def _entity_angles(entity: dict[str, str]) -> tuple[float, float, float]:
    """Pitch, yaw and roll in degrees; "angle" -1 and -2 mean up and down."""
    pitch, yaw, roll = _vec3(entity.get("angles", ""))
    if "angle" in entity:
        angle = _float(entity, "angle", 0.0)
        if angle == -1:
            pitch, yaw = -90.0, 0.0
        elif angle == -2:
            pitch, yaw = 90.0, 0.0
        else:
            yaw = angle
    return pitch, yaw, roll


def load_definitions(map_path: str, extra: list[str], missing: list[str]) -> tuple[list[str], Fgd | None]:
    """The FGD files for a map: Half-Life's, then its mod's, then the extra ones; read."""
    files = find_fgds(list(reversed(mod_folders(map_path))))
    for path in extra:
        if path and path not in files:
            files.append(path)
    readable = [path for path in files if os.path.isfile(path)]
    missing.extend(path for path in files if path not in readable and path not in missing)
    if not readable:
        return [], None
    try:
        return readable, read_fgd(readable)
    except (OSError, FgdError) as error:
        missing.append(str(error))
        return [], None


def _fgd_models(bsp: Bsp, definitions: Fgd | None) -> dict[int, str]:
    """Models of entities without a "model" key, as their class's definition shows them."""
    if definitions is None:
        return {}
    found = {}
    for entity in bsp.entities:
        if entity.get("model") or "origin" not in entity:
            continue
        entity_class = definitions.get(entity.get("classname", ""))
        if entity_class is None:
            continue
        model = entity_class.studio or ""
        if not model and entity_class.studio == "" and "model" in entity_class.keys:
            model = entity_class.keys["model"].default
        if model.lower().endswith(".mdl"):
            found[id(entity)] = model
    return found


# Render modes (the "rendermode" key): 0 normal, 1 colour, 2 texture, 3 glow, 4 solid, 5 additive.
RENDER_COLOUR, RENDER_TEXTURE, RENDER_GLOW, RENDER_SOLID, RENDER_ADDITIVE = 1, 2, 3, 4, 5
# Editors never draw a see-through entity fainter than this, so one at amount 0 can be found.
MIN_RENDER_AMOUNT = 0.2


def render_amount(entity: dict[str, str]) -> float:
    """renderamt as 0-1, 255 when absent, never below MIN_RENDER_AMOUNT."""
    try:
        amount = float(entity.get("renderamt", "255"))
    except ValueError:
        amount = 255.0
    if amount != amount:  # NaN
        amount = 255.0
    return max(min(max(amount, 0.0), 255.0) / 255.0, MIN_RENDER_AMOUNT)


def apply_render_mode(obj: bpy.types.Object, entity: dict[str, str], definitions: Fgd | None = None) -> None:
    """Draw an entity with its render mode and amount, as an editor's 3D view does.

    Colour (1) and texture (2) blend by the amount; glow (3) and additive (5) add to what
    lies behind; solid (4) stays opaque (faint at amount 0). Colour, texture and solid cut
    out the see-through pixels of "{" textures. rendercolor does not tint textures.
    """
    from .entities import finite_int

    mode = finite_int(entity.get("rendermode", "0"))
    if mode not in (RENDER_COLOUR, RENDER_TEXTURE, RENDER_GLOW, RENDER_SOLID, RENDER_ADDITIVE):
        return
    amount = render_amount(entity)
    if mode == RENDER_SOLID:
        amount = MIN_RENDER_AMOUNT if entity.get("renderamt", "255").strip() in ("0", "0.0") else 1.0
    for slot in obj.material_slots:
        if slot.material is None:
            continue
        key = f"{slot.material.name}|{mode}|{amount:.3f}"
        material = next((m for m in bpy.data.materials if m.get("goldimporter_render") == key), None)
        if material is None:
            material = _render_material(slot.material, mode, amount)
            material["goldimporter_render"] = key
        slot.link = "OBJECT"
        slot.material = material


def _render_material(base: bpy.types.Material, mode: int, amount: float) -> bpy.types.Material:
    material = base.copy()
    material.name = f"{base.name} (render {mode})"
    # The copy must never be found again as the model's shared material.
    if "goldimporter_mdl_key" in material:
        del material["goldimporter_mdl_key"]
    tree = material.node_tree
    shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    output = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if shader is None or output is None:
        return material
    material.use_backface_culling = True
    alpha = shader.inputs["Alpha"]
    texture = tree.nodes.get("Texture")
    masked = texture is not None and base.get("goldimporter_masked")
    if masked and mode in (RENDER_COLOUR, RENDER_TEXTURE, RENDER_SOLID):
        tree.links.new(texture.outputs["Alpha"], alpha)

    if mode in (RENDER_GLOW, RENDER_ADDITIVE):
        # Added to what lies behind: shown as emission over a transparent surface.
        material.surface_render_method = "BLENDED"
        source = None
        for name in ("Emission Color", "Base Color"):
            if shader.inputs[name].is_linked:
                source = shader.inputs[name].links[0].from_socket
                break
        if source is not None and not shader.inputs["Emission Color"].is_linked:
            tree.links.new(source, shader.inputs["Emission Color"])
            shader.inputs["Emission Strength"].default_value = 1.0
        for link in list(shader.inputs["Base Color"].links):
            tree.links.remove(link)
        shader.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        shader.inputs["Emission Strength"].default_value *= amount * alpha.default_value
        alpha.default_value = 1.0
        transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
        transparent.location = (shader.location.x, shader.location.y - 300)
        add = tree.nodes.new("ShaderNodeAddShader")
        add.location = (shader.location.x + 200, shader.location.y)
        tree.links.new(transparent.outputs["BSDF"], add.inputs[0])
        tree.links.new(shader.outputs["BSDF"], add.inputs[1])
        tree.links.new(add.outputs["Shader"], output.inputs["Surface"])
        return material

    if mode == RENDER_SOLID and amount >= 1.0:
        # Opaque, with the see-through pixels cut out.
        if masked:
            material.surface_render_method = "DITHERED"
        return material
    # See-through by the amount, times any alpha the texture or face has.
    material.surface_render_method = "BLENDED"
    if alpha.is_linked:
        multiply = tree.nodes.new("ShaderNodeMath")
        multiply.operation = "MULTIPLY"
        multiply.location = (shader.location.x - 200, shader.location.y - 400)
        tree.links.new(alpha.links[0].from_socket, multiply.inputs[0])
        multiply.inputs[1].default_value = amount * alpha.default_value
        tree.links.new(multiply.outputs["Value"], alpha)
    else:
        alpha.default_value *= amount
    return material


def _editor_folders(fgd_paths: list[str]) -> list[str]:
    """The folders of FGDs given by hand (an editor's, such as JACK's halflife/halflife.fgd)
    and the folders above them, where editors keep their zhlt.wad and sprites.pak."""
    folders = []
    for path in fgd_paths:
        if not path:
            continue
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        for candidate in (folder, os.path.dirname(folder)):
            if candidate and candidate not in folders:
                folders.append(candidate)
    return folders


def _fgd_sequences(bsp: Bsp, definitions: Fgd | None) -> dict[int, int]:
    """The sequence each entity's class definition shows its model in (sequence() helper)."""
    if definitions is None:
        return {}
    found = {}
    for entity in bsp.entities:
        entity_class = definitions.get(entity.get("classname", ""))
        if entity_class is not None and entity_class.sequence is not None:
            found[id(entity)] = entity_class.sequence
    return found


def apply_model_render(obj: bpy.types.Object, entity: dict[str, str]) -> None:
    """A model in any render mode but normal is drawn see-through by its amount
    (never below MIN_RENDER_AMOUNT), its masked textures cut out; rendercolor does not tint."""
    from .entities import finite_int

    if finite_int(entity.get("rendermode", "0")) == 0:
        return
    amount = render_amount(entity)
    for slot in obj.material_slots:
        if slot.material is None:
            continue
        key = f"{slot.material.name}|model|{amount:.3f}"
        material = next((m for m in bpy.data.materials if m.get("goldimporter_render") == key), None)
        if material is None:
            material = _render_material(slot.material, RENDER_TEXTURE, amount)
            material["goldimporter_render"] = key
        slot.link = "OBJECT"
        slot.material = material


def _light_icons(bsp, filepath, map_name, options, definitions, entities, lights, folders) -> list:
    """Icon sprites for lights, as editors show them, tinted by their colour: each a child of
    its Blender light, carrying no keys of its own (the light is the entity)."""
    icons = {}
    for entity in entities:
        entity_class = definitions.get(entity.get("classname", ""))
        if entity_class is not None and entity_class.iconsprite:
            icons[id(entity)] = entity_class.iconsprite
    if not icons:
        return []
    built: set[int] = set()
    objects = scenery.add_sprites(bsp, filepath, map_name, options, [], icons, built, folders)
    light_of = {id(e): light for e, light in zip(entities, lights, strict=True)}
    owners = [light_of[id(e)] for e in bsp.entities if id(e) in built]
    for icon, light in zip(objects, owners, strict=True):
        for key in list(icon.keys()):
            del icon[key]
        icon.name = f"{light.name} icon"
        icon.parent = light
        icon.location = (0.0, 0.0, 0.0)
        icon.rotation_euler = (0.0, 0.0, 0.0)
        # Clicking the icon would select it, not the light: the light's own handle selects.
        icon.hide_select = True
    return objects


def _fgd_icons(bsp: Bsp, definitions: Fgd, skip: set[int]) -> dict[int, str]:
    """Icon sprites of point entities whose class has one, by id of the entity dict."""
    icons = {}
    for entity in bsp.entities:
        classname = entity.get("classname", "")
        if id(entity) in skip or "origin" not in entity or classname in LIGHT_CLASSES:
            continue
        if entity.get("model") or classname in scenery.SPRITE_CLASSES or classname == "infodecal":
            continue
        entity_class = definitions.get(classname)
        if entity_class is not None and entity_class.iconsprite:
            icons[id(entity)] = entity_class.iconsprite
    return icons


# Hammer's colour for classes that name none.
DEFAULT_ENTITY_COLOUR = (220, 30, 220)
DEFAULT_ENTITY_SIZE = ((-8.0, -8.0, -8.0), (8.0, 8.0, 8.0))


def entity_box_mesh(size, scale: float, arrow: bool = False) -> bpy.types.Mesh:
    """A box mesh spanning an entity class's size, shared by every entity of that size.

    With ``arrow``, a white arrow (the second material slot) points from the box's centre
    along +X, the entity's forward direction: 1.25 times the box's width long, its head a
    quarter of the width, upright.
    """
    low, high = size
    key = f"{tuple(low)}{tuple(high)}@{scale:g}{'>' if arrow else ''}"
    for mesh in bpy.data.meshes:
        if mesh.get("goldimporter_box") == key:
            return mesh
    (x0, y0, z0), (x1, y1, z1) = (tuple(c * scale for c in low), tuple(c * scale for c in high))
    corners = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    faces = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    arrow_faces = 0
    if arrow:
        cx, cy, cz = (x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2
        width = x1 - x0
        length, head, thick = 1.25 * width, 0.25 * width, ARROW_THICKNESS * scale
        tip = cx + length
        neck = tip - head
        first = len(corners)
        # The shaft: a thin bar from the centre to the head's base.
        corners += [(x, cy + dy, cz + dz) for x in (cx, neck) for dy in (-thick, thick) for dz in (-thick, thick)]
        shaft = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
        faces += [[first + i for i in face] for face in shaft]
        # The head: a triangle in the upright plane through the arrow, seen from both sides.
        h = len(corners)
        corners += [(neck, cy, cz - head / 2), (neck, cy, cz + head / 2), (tip, cy, cz)]
        faces += [[h, h + 2, h + 1], [h, h + 1, h + 2]]
        arrow_faces = len(shaft) + 2
    mesh = bpy.data.meshes.new("entity_box")
    mesh.from_pydata(corners, [], faces)
    mesh.materials.append(None)
    if arrow:
        mesh.materials.append(None)
        indices = [0] * 6 + [1] * arrow_faces
        mesh.polygons.foreach_set("material_index", indices)
    mesh.update()
    mesh["goldimporter_box"] = key
    return mesh


# The arrow's shaft is this many units from its axis.
ARROW_THICKNESS = 0.5
ARROW_COLOUR = (255, 255, 255)


def entity_box_material(colour, shaded: bool = True) -> bpy.types.Material:
    """A flat material in an entity class's colour, shared by every class of that colour.

    Shaded as an editor's 3D view shades boxes: by face direction, min(1, 0.8 + 0.5 n.L)
    with L = (1, 2, 3) normalised; floors full, ceilings darkest.
    """
    key = "entity_box:{},{},{}".format(*colour) + ("" if shaded else ":flat")
    for material in bpy.data.materials:
        if material.get("goldimporter_box") == key:
            return material
    rgba = (*(c / 255.0 for c in colour), 1.0)
    material = bpy.data.materials.new(f"entity {colour[0]} {colour[1]} {colour[2]}" + ("" if shaded else " flat"))
    material.diffuse_color = rgba
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (300, 0)
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = rgba
    emission.location = (100, 0)
    tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    if shaded:
        geometry = tree.nodes.new("ShaderNodeNewGeometry")
        geometry.location = (-900, 0)
        dot = tree.nodes.new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        dot.location = (-700, 0)
        dot.inputs[1].default_value = tuple(c / 14**0.5 for c in SHADE_LIGHT)
        tree.links.new(geometry.outputs["Normal"], dot.inputs[0])
        shade = tree.nodes.new("ShaderNodeMath")
        shade.operation = "MULTIPLY_ADD"
        shade.location = (-500, 0)
        shade.inputs[1].default_value = 0.5
        shade.inputs[2].default_value = 0.8
        tree.links.new(dot.outputs["Value"], shade.inputs[0])
        clamp = tree.nodes.new("ShaderNodeMath")
        clamp.operation = "MINIMUM"
        clamp.location = (-300, 0)
        clamp.inputs[1].default_value = 1.0
        tree.links.new(shade.outputs["Value"], clamp.inputs[0])
        tint = tree.nodes.new("ShaderNodeMix")
        tint.data_type = "RGBA"
        tint.blend_type = "MULTIPLY"
        tint.location = (-100, 0)
        tint.inputs["Factor"].default_value = 1.0
        tint.inputs[6].default_value = rgba
        tree.links.new(clamp.outputs["Value"], tint.inputs[7])
        tree.links.new(tint.outputs[2], emission.inputs["Color"])
    material["goldimporter_box"] = key
    return material


# The direction faces are shaded against (not normalised), as editors shade boxes.
SHADE_LIGHT = (1.0, 2.0, 3.0)


def show_definition(obj: bpy.types.Object, entity_class, scale: float) -> None:
    """Draw a point entity as Hammer does: a box of its class's size and colour."""
    if entity_class is None:
        return
    if entity_class.size is not None:
        low, high = entity_class.size
        obj.empty_display_type = "CUBE"
        obj.empty_display_size = max(max(abs(c) for c in low), max(abs(c) for c in high)) * scale
    if entity_class.color is not None:
        obj.color = (*(c / 255.0 for c in entity_class.color), 1.0)


def style_point_entity(obj: bpy.types.Object, entity_class, scale: float) -> None:
    """Make a mesh object look as editors draw a point entity of ``entity_class`` (None for
    an unknown class): a box of its size and colour, with an arrow when it has a direction."""
    size = entity_class.size if entity_class is not None and entity_class.size else DEFAULT_ENTITY_SIZE
    colour = entity_class.color if entity_class is not None and entity_class.color else DEFAULT_ENTITY_COLOUR
    arrow = entity_class is not None and entity_class.has_direction
    obj.data = entity_box_mesh(size, scale, arrow)
    # The colour goes on the object's slot, so one box mesh serves every colour.
    obj.material_slots[0].link = "OBJECT"
    obj.material_slots[0].material = entity_box_material(colour)
    if arrow:
        obj.material_slots[1].link = "OBJECT"
        obj.material_slots[1].material = entity_box_material(ARROW_COLOUR, shaded=False)
    obj.color = (*(c / 255.0 for c in colour), 1.0)


def new_point_entity(classname: str, entity_class, scale: float) -> bpy.types.Object:
    """A new object for a point entity drawn as editors draw one without a model."""
    obj = bpy.data.objects.new(classname, entity_box_mesh(DEFAULT_ENTITY_SIZE, scale))
    style_point_entity(obj, entity_class, scale)
    obj.show_name = True
    return obj


def _entity_add(entity: dict[str, str], scale: float, definitions: Fgd | None = None) -> bpy.types.Object:
    """A point entity as editors draw one without a model: a box of its class's size and colour."""
    entity_class = definitions.get(entity["classname"]) if definitions is not None else None
    obj = new_point_entity(entity["classname"], entity_class, scale)
    obj.location = Vector(_vec3(entity["origin"])) * scale
    pitch, yaw, roll = _entity_angles(entity)
    obj.rotation_euler = Euler((radians(roll), radians(pitch), radians(yaw)), "XYZ")
    set_entity_keys(obj, entity)
    return obj


def _light_add(entity: dict[str, str], options: ImportOptions, targets: dict) -> bpy.types.Object:
    classname = entity["classname"]
    # "_light" is "r g b" or "r g b brightness" (0-255 colour); old maps use "light".
    values = []
    for part in entity.get("_light", "").split():
        try:
            values.append(float(part))
        except ValueError:
            break
    colour = (255.0, 255.0, 255.0)
    brightness = _float(entity, "light", 200.0)
    if len(values) >= 3:
        colour = tuple(values[:3])
        brightness = values[3] if len(values) >= 4 else max(values[:3])
    elif len(values) == 1:
        brightness = values[0]

    kind = {"light_spot": "SPOT", "light_environment": "SUN"}.get(classname, "POINT")
    data = bpy.data.lights.new(entity.get("targetname") or classname, kind)
    data.color = [min(c, 255.0) / 255.0 for c in colour]
    if kind == "SUN":
        data.energy = brightness / 50.0 * options.light_power
    else:
        data.energy = brightness * options.light_power
    if kind == "SPOT":
        inner = _float(entity, "_cone", 10.0)
        outer = _float(entity, "_cone2", 0.0)
        if outer <= 0:
            outer = max(inner, 1.0) + 10.0
        inner = min(inner, outer)
        data.spot_size = radians(min(outer * 2.0, 180.0))
        data.spot_blend = 1.0 - inner / outer

    obj = bpy.data.objects.new(entity.get("targetname") or classname, data)
    obj.location = Vector(_vec3(entity["origin"])) * options.scale
    if kind != "POINT":
        # For lights the "pitch" key overrides "angles" and is positive upwards.
        pitch, yaw, _roll = _entity_angles(entity)
        pitch = _float(entity, "pitch", -pitch)
        direction = Vector(
            (cos(radians(pitch)) * cos(radians(yaw)), cos(radians(pitch)) * sin(radians(yaw)), sin(radians(pitch)))
        )
        # A spot light aimed at an entity points at it whatever its angles say.
        target = targets.get(entity.get("target", ""))
        if kind == "SPOT" and target is not None:
            towards = Vector(_vec3(target["origin"])) - Vector(_vec3(entity["origin"]))
            if towards.length > 0:
                direction = towards.normalized()
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = direction.to_track_quat("-Z", "Y")
    set_entity_keys(obj, entity)
    return obj


def _build_model(
    bsp: Bsp,
    index: int,
    map_name: str,
    materials: list,
    options: ImportOptions,
    atlas: Atlas | None,
    skipped: set[str] = SKIPPED_TEXTURES,
) -> bpy.types.Object | None:
    model = bsp.models[index]
    local: dict[int, int] = {}
    positions: list[tuple[float, float, float]] = []
    polygons: list[list[int]] = []
    uvs: list[tuple[float, float]] = []
    light_uvs: list[tuple[float, float]] = []
    material_of_face: list[int] = []
    slots: dict[int, int] = {}

    for face_index in range(model.first_face, model.first_face + model.num_faces):
        face = bsp.faces[face_index]
        if face.texinfo >= len(bsp.texinfos):
            continue
        texinfo = bsp.texinfos[face.texinfo]
        texture = bsp.textures[texinfo.texture] if 0 <= texinfo.texture < len(bsp.textures) else None
        if texture is not None and texture.name.lower() in skipped:
            continue
        width = texture.width if texture and texture.width else 64
        height = texture.height if texture and texture.height else 64
        # BSP faces wind clockwise seen from the front; Blender expects counter-clockwise.
        indices = bsp.face_vertex_indices(face)[::-1]
        if len(indices) < 3:
            continue
        polygon = []
        for vertex in indices:
            if vertex not in local:
                local[vertex] = len(positions)
                positions.append(bsp.vertices[vertex])
            polygon.append(local[vertex])
            x, y, z = bsp.vertices[vertex]
            s, t = texinfo.s, texinfo.t
            tex_s = x * s[0] + y * s[1] + z * s[2] + texinfo.s_offset
            tex_t = x * t[0] + y * t[1] + z * t[2] + texinfo.t_offset
            uvs.append((tex_s / width, -tex_t / height))
            if atlas is not None:
                light_uvs.append(atlas.uv(face_index, tex_s, tex_t))
        polygons.append(polygon)
        slot = slots.setdefault(texinfo.texture, len(slots))
        material_of_face.append(slot)

    if not polygons:
        return None

    name = f"{map_name}_model_{index}"
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(np.asarray(positions, dtype=np.float32) * options.scale, [], polygons)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", np.asarray(uvs, dtype=np.float32).reshape(-1))
    if atlas is not None:
        light_layer = mesh.uv_layers.new(name="Lightmap")
        light_layer.data.foreach_set("uv", np.asarray(light_uvs, dtype=np.float32).reshape(-1))
        mesh.uv_layers.active = uv_layer
    mesh.polygons.foreach_set("material_index", np.asarray(material_of_face, dtype=np.int32))
    for texture_index in sorted(slots, key=slots.get):
        material = materials[texture_index] if texture_index < len(materials) else None
        mesh.materials.append(material)
    mesh.validate(clean_customdata=False)
    mesh.update()
    return bpy.data.objects.new(name, mesh)


def _create_materials(
    bsp: Bsp,
    resolver: TextureResolver,
    options: ImportOptions,
    result: ImportResult,
    map_name: str,
    lightmap: bpy.types.Image | None,
):
    """One new material per texture of this map, named "<map>/<texture>".

    Materials are never reused from an earlier import: the same name can stand for
    other pixels (embedded textures), another lightmap or a texture missing then.
    """
    materials = []
    for texture in bsp.textures:
        if texture is None:
            materials.append(None)
            continue
        image = _load_image(texture, resolver, options)
        if image is None and texture.name.lower() not in SKIPPED_TEXTURES | TOOL_TEXTURES:
            result.missing_textures.append(texture.name)
        name = f"{map_name}/{texture.name}"
        material = _new_material(name, texture.name, image, lightmap, options.lightmap_brightness)
        materials.append(material)
    return materials


def _image_key(texture_name: str, data: bytes | str, brightness: float) -> str:
    content = data.encode() if isinstance(data, str) else data
    return f"{texture_name.lower()}:{hashlib.sha1(content).hexdigest()}:{brightness:.4f}"


def _load_image(texture, resolver: TextureResolver, options: ImportOptions) -> bpy.types.Image | None:
    """The texture's image, shared between imports only when its pixels are the same."""
    source = resolver.find(texture)
    if source is None:
        return None
    key = _image_key(texture.name, source.miptex or source.image_path, options.brightness_adjust)
    for image in bpy.data.images:
        if image.get("goldimporter_key") == key:
            return image
    if source.image_path:
        image = bpy.data.images.load(source.image_path)
        image.name = texture.name
    else:
        try:
            width, height, pixels = decode_miptex(source.miptex, texture.name)
        except WadError:
            return None
        if options.brightness_adjust:
            pixels = pixels.reshape(-1, 4)
            pixels[:, :3] = np.clip(pixels[:, :3] + options.brightness_adjust, 0.0, 1.0)
            pixels = pixels.reshape(-1)
        image = bpy.data.images.new(texture.name, width=width, height=height, alpha=True)
        image.pixels.foreach_set(pixels)
        image.pack()
    image["goldimporter_key"] = key
    image["goldimporter_source"] = source.origin
    return image


def _new_material(
    name: str,
    texture_name: str,
    image: bpy.types.Image | None,
    lightmap: bpy.types.Image | None,
    lightmap_brightness: float,
) -> bpy.types.Material:
    material = bpy.data.materials.new(name)
    material.preview_render_type = "CUBE"
    material.use_backface_culling = True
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

    if image is None:
        material.diffuse_color = MISSING_COLOUR
        shader.inputs["Base Color"].default_value = MISSING_COLOUR
        material["goldimporter_missing"] = True
        colour = None
    else:
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.name = "Texture"
        texture.location = (-650, 150)
        texture.image = image
        texture.interpolation = "Closest"
        colour = texture.outputs["Color"]

    if lightmap is not None:
        # Unlit, as in the game: texture times baked lighting, as emission.
        uv = tree.nodes.new("ShaderNodeUVMap")
        uv.location = (-850, -200)
        uv.uv_map = "Lightmap"
        light = tree.nodes.new("ShaderNodeTexImage")
        light.location = (-650, -200)
        light.image = lightmap
        light.interpolation = "Linear"
        light.extension = "EXTEND"
        tree.links.new(uv.outputs["UV"], light.inputs["Vector"])
        multiply = tree.nodes.new("ShaderNodeMix")
        multiply.location = (-300, 0)
        multiply.data_type = "RGBA"
        multiply.blend_type = "MULTIPLY"
        multiply.inputs["Factor"].default_value = 1.0
        multiply.inputs[6].default_value = MISSING_COLOUR
        if colour is not None:
            tree.links.new(colour, multiply.inputs[6])
        tree.links.new(light.outputs["Color"], multiply.inputs[7])
        shader.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        tree.links.new(multiply.outputs[2], shader.inputs["Emission Color"])
        shader.inputs["Emission Strength"].default_value = lightmap_brightness
    elif colour is not None:
        tree.links.new(colour, shader.inputs["Base Color"])

    if image is not None and texture_name.startswith("{"):
        # Masked textures: palette index 255 is see-through, but only on entities whose
        # render mode cuts it out (colour, texture, solid); elsewhere the pixel shows.
        material["goldimporter_masked"] = True
    if texture_name.lower() in TRANSLUCENT_TEXTURES:
        material.surface_render_method = "BLENDED"
        shader.inputs["Alpha"].default_value = TRANSLUCENT_ALPHA
    return material


def _stitch(bsp: Bsp, map_name: str, root: bpy.types.Collection, options: ImportOptions) -> None:
    """Record the map's landmarks and, if asked, line it up with an already imported map.

    In a campaign, an info_landmark of the same name sits in both maps of a level
    change; moving this map by the difference of their positions joins the two.
    """
    landmarks = {
        entity["targetname"]: Vector(_vec3(entity["origin"])) * options.scale
        for entity in bsp.entities
        if entity.get("classname") == "info_landmark" and "targetname" in entity and "origin" in entity
    }
    offset = Vector((0.0, 0.0, 0.0))
    if options.stitch_changelevel and landmarks:
        offset = _find_stitch(bsp, root, landmarks) or offset
    if offset.length:
        for obj in root.all_objects:
            if obj.parent is None:
                obj.location += offset
        print(f"goldimporter: moved {map_name} by {tuple(offset)} to join an imported map")
    root["goldimporter_map"] = map_name.lower()
    root["goldimporter_scale"] = options.scale
    root["goldimporter_offset"] = list(offset)
    root["goldimporter_landmarks"] = {name: list(position + offset) for name, position in landmarks.items()}


def _find_stitch(bsp: Bsp, root: bpy.types.Collection, landmarks: dict[str, Vector]) -> Vector | None:
    for entity in bsp.entities:
        if entity.get("classname") != "trigger_changelevel":
            continue
        other_map = entity.get("map", "").lower()
        landmark = entity.get("landmark")
        if not other_map or landmark not in landmarks:
            continue
        for collection in bpy.data.collections:
            if collection == root or collection.get("goldimporter_map") != other_map:
                continue
            if collection.users == 0 or not _in_scene(collection):
                continue
            theirs = collection.get("goldimporter_landmarks", {}).get(landmark)
            if theirs is not None:
                return Vector(theirs) - landmarks[landmark]
    return None


def _in_scene(collection: bpy.types.Collection) -> bool:
    return any(collection in scene.collection.children_recursive for scene in bpy.data.scenes)
