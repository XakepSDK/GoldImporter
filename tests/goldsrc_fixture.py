"""Writes small synthetic GoldSrc BSP v30 maps and WAD3 archives, from scratch.

Everything here is built with struct from the published layout of the formats, so the
test suite needs no game files. The standard test map is a closed box room:

* model 0 (the world): a floor with an embedded texture, four walls (two with a texture
  stored only in a WAD, two with the embedded one), a "sky" ceiling and an alpha-tested
  "{fence" quad standing in the middle of the room;
* model 1: a func_door, a cube stored around its "origin" key;
* point entities: info_player_start, light, light_spot, light_environment, info_landmark.

Every lit face gets a lightmap whose luxel values come from ``luxel_value``, so tests
can check where each sample ends up.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from math import ceil, floor

LUXEL = 16
TEX_SPECIAL = 1
NUM_LUMPS = 15
(
    LUMP_ENTITIES,
    LUMP_PLANES,
    LUMP_TEXTURES,
    LUMP_VERTICES,
    LUMP_VISIBILITY,
    LUMP_NODES,
    LUMP_TEXINFO,
    LUMP_FACES,
    LUMP_LIGHTING,
    LUMP_CLIPNODES,
    LUMP_LEAVES,
    LUMP_MARKSURFACES,
    LUMP_EDGES,
    LUMP_SURFEDGES,
    LUMP_MODELS,
) = range(NUM_LUMPS)

WAD_PATH_KEY = "\\sierra\\half-life\\valve\\test.wad"


# --------------------------------------------------------------------------- textures


def make_palette(seed: int = 0) -> list[tuple[int, int, int]]:
    """A palette whose colours are easy to predict; index 255 is pure blue."""
    palette = [((i + seed) % 256, (255 - i) % 256, (i * 7 + seed) % 256) for i in range(256)]
    palette[255] = (0, 0, 255)
    return palette


@dataclass
class Texture:
    name: str
    width: int
    height: int
    # Palette indices of the full-size mip level, top row first; None for a texture the
    # BSP only names (its pixels live in a WAD).
    indices: bytes | None = None
    palette: list[tuple[int, int, int]] = field(default_factory=make_palette)

    @property
    def embedded(self) -> bool:
        return self.indices is not None


def pattern(width: int, height: int, step: int = 1) -> bytes:
    """Palette indices that differ along both rows and columns (never 255 by itself)."""
    return bytes(((x * step + y * 3) % 250) for y in range(height) for x in range(width))


def miptex_block(texture: Texture, with_pixels: bool = True) -> bytes:
    """A miptex block: 40-byte header, four mip levels, colour count, palette, padding."""
    name = texture.name.encode("latin-1")[:15].ljust(16, b"\0")
    if not with_pixels:
        return struct.pack("<16sII4I", name, texture.width, texture.height, 0, 0, 0, 0)
    assert texture.indices is not None and len(texture.indices) == texture.width * texture.height
    levels = []
    for level in range(4):
        w, h, step = texture.width >> level, texture.height >> level, 1 << level
        levels.append(bytes(texture.indices[(y * step) * texture.width + x * step] for y in range(h) for x in range(w)))
    offsets = []
    at = 40
    for data in levels:
        offsets.append(at)
        at += len(data)
    header = struct.pack("<16sII4I", name, texture.width, texture.height, *offsets)
    palette = b"".join(bytes(colour) for colour in texture.palette)
    return header + b"".join(levels) + struct.pack("<H", 256) + palette + b"\0\0"


def build_wad(textures: list[Texture], names: dict[str, str] | None = None) -> bytes:
    """A WAD3 archive of miptex lumps; ``names`` may rename a texture's directory entry."""
    names = names or {}
    body = b""
    entries = []
    for texture in textures:
        block = miptex_block(texture)
        entries.append((12 + len(body), len(block), names.get(texture.name, texture.name)))
        body += block
        body += b"\0" * (-len(body) % 4)
    directory = 12 + len(body)
    table = b"".join(
        struct.pack("<iiibbh16s", offset, size, size, 0x43, 0, 0, name.encode("latin-1")[:15].ljust(16, b"\0"))
        for offset, size, name in entries
    )
    return struct.pack("<4sii", b"WAD3", len(entries), directory) + body + table


# --------------------------------------------------------------------------- geometry


@dataclass
class Poly:
    """A face. ``points`` wind counter-clockwise seen from the front (Blender's order);
    the writer stores them clockwise, as BSP files do."""

    points: list[tuple[float, float, float]]
    texture: int
    s: tuple[float, float, float]
    t: tuple[float, float, float]
    s_offset: float = 0.0
    t_offset: float = 0.0
    flags: int = 0
    lit: bool = True


@dataclass
class Model:
    polys: list[Poly]


def luxel_value(face: int, i: int, j: int) -> tuple[int, int, int]:
    """The RGB stored for luxel column i, row j of face number ``face``."""
    return ((face * 37 + i * 5) % 256, (face * 11 + j * 13) % 256, (face * 3 + i + j + 40) % 256)


def luxel_grid(poly: Poly) -> tuple[int, int, int, int]:
    """(min_s, min_t, width, height) of a face's lightmap, in luxels."""
    s_values = [sum(p[k] * poly.s[k] for k in range(3)) + poly.s_offset for p in poly.points]
    t_values = [sum(p[k] * poly.t[k] for k in range(3)) + poly.t_offset for p in poly.points]
    min_s, max_s = floor(min(s_values) / LUXEL), ceil(max(s_values) / LUXEL)
    min_t, max_t = floor(min(t_values) / LUXEL), ceil(max(t_values) / LUXEL)
    return min_s, min_t, max_s - min_s + 1, max_t - min_t + 1


def _normal(points):
    nx = ny = nz = 0.0
    for k, (x0, y0, z0) in enumerate(points):
        x1, y1, z1 = points[(k + 1) % len(points)]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    length = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
    return nx / length, ny / length, nz / length


def entity_lump(entities: list[dict[str, str]]) -> bytes:
    text = ""
    for entity in entities:
        text += "{\n" + "".join(f'"{k}" "{v}"\n' for k, v in entity.items()) + "}\n"
    return text.encode("latin-1") + b"\0"


def build_bsp(
    entities: list[dict[str, str]] | bytes,
    textures: list[Texture],
    models: list[Model],
    version: int = 30,
) -> bytes:
    """A BSP v30 file. Lumps the importer does not read (nodes, leaves, ...) stay empty."""
    vertices: list[tuple[float, float, float]] = []
    vertex_index: dict[tuple[float, float, float], int] = {}
    edges: list[tuple[int, int]] = [(0, 0)]  # edge 0 is unused: -0 would not be a valid surfedge
    edge_index: dict[tuple[int, int], int] = {}
    surfedges: list[int] = []
    planes = b""
    texinfos = b""
    faces = b""
    lighting = b""
    model_records = b""

    def vertex(p):
        p = tuple(float(c) for c in p)
        if p not in vertex_index:
            vertex_index[p] = len(vertices)
            vertices.append(p)
        return vertex_index[p]

    face_number = 0
    for model in models:
        first_face = face_number
        mins = [min(p[k] for poly in model.polys for p in poly.points) for k in range(3)]
        maxs = [max(p[k] for poly in model.polys for p in poly.points) for k in range(3)]
        for poly in model.polys:
            stored = [vertex(p) for p in reversed(poly.points)]  # clockwise, as in BSP files
            first_edge = len(surfedges)
            for k, a in enumerate(stored):
                b = stored[(k + 1) % len(stored)]
                if (b, a) in edge_index:  # an edge shared with an earlier face, walked backwards
                    surfedges.append(-edge_index[(b, a)])
                else:
                    edge_index[(a, b)] = len(edges)
                    edges.append((a, b))
                    surfedges.append(edge_index[(a, b)])
            normal = _normal(poly.points)
            dist = sum(normal[k] * poly.points[0][k] for k in range(3))
            plane = len(planes) // 20
            planes += struct.pack("<4fi", *normal, dist, 5)
            texinfo = len(texinfos) // 40
            texinfos += struct.pack("<8fii", *poly.s, poly.s_offset, *poly.t, poly.t_offset, poly.texture, poly.flags)
            if poly.lit:
                light_offset, styles = len(lighting), (0, 255, 255, 255)
                _min_s, _min_t, width, height = luxel_grid(poly)
                lighting += b"".join(bytes(luxel_value(face_number, i, j)) for j in range(height) for i in range(width))
            else:
                light_offset, styles = -1, (255, 255, 255, 255)
            faces += struct.pack("<HHiHH4Bi", plane, 0, first_edge, len(stored), texinfo, *styles, light_offset)
            face_number += 1
        model_records += struct.pack(
            "<9f4i3i", *mins, *maxs, 0.0, 0.0, 0.0, 0, 0, 0, 0, 0, first_face, len(model.polys)
        )

    texture_lump = struct.pack("<i", len(textures))
    blocks = b""
    offsets = []
    for texture in textures:
        offsets.append(4 + 4 * len(textures) + len(blocks))
        blocks += miptex_block(texture, with_pixels=texture.embedded)
        blocks += b"\0" * (-len(blocks) % 4)
    texture_lump += struct.pack(f"<{len(textures)}i", *offsets) + blocks

    lumps = [b""] * NUM_LUMPS
    lumps[LUMP_ENTITIES] = entities if isinstance(entities, bytes) else entity_lump(entities)
    lumps[LUMP_PLANES] = planes
    lumps[LUMP_TEXTURES] = texture_lump
    lumps[LUMP_VERTICES] = b"".join(struct.pack("<3f", *v) for v in vertices)
    lumps[LUMP_TEXINFO] = texinfos
    lumps[LUMP_FACES] = faces
    lumps[LUMP_LIGHTING] = lighting
    lumps[LUMP_EDGES] = b"".join(struct.pack("<HH", *e) for e in edges)
    lumps[LUMP_SURFEDGES] = struct.pack(f"<{len(surfedges)}i", *surfedges)
    lumps[LUMP_MODELS] = model_records

    header_size = 4 + 8 * NUM_LUMPS
    body = b""
    directory = []
    for lump in lumps:
        directory.append((header_size + len(body), len(lump)))
        body += lump
        body += b"\0" * (-len(body) % 4)
    header = struct.pack("<i", version) + b"".join(struct.pack("<ii", o, n) for o, n in directory)
    return header + body


# --------------------------------------------------------------------------- the test map

# Texture numbers in the test map's texture lump.
TEX_FLOOR, TEX_WADWALL, TEX_FENCE, TEX_SKY = range(4)
FLOOR = Texture("FloorEmb", 32, 32, pattern(32, 32), make_palette(0))
# The BSP names it in mixed case, the WAD directory in lower case.
WADWALL = Texture("WadWall", 16, 16, pattern(16, 16, step=2), make_palette(9))
FENCE_INDICES = bytes(255 if (x + y) % 4 == 0 else 17 for y in range(16) for x in range(16))
FENCE = Texture("{fence", 16, 16, FENCE_INDICES, make_palette(3))
SKY = Texture("sky", 16, 16)

ROOM = 128  # the room spans -128..128 in x and y, 0..128 in z
DOOR_ORIGIN = (64.0, 0.0, 32.0)

# Index of each face of the test map in the face lump.
FACE_FLOOR, FACE_SKY, FACE_NORTH, FACE_SOUTH, FACE_EAST, FACE_WEST, FACE_FENCE = range(7)
DOOR_FIRST_FACE = 7

WORLD_FACES = 7  # in model 0, the sky among them
DOOR_FACES = 6


def _quad(a, b, c, d):
    return [a, b, c, d]


def room_model(textures: tuple[int, int, int, int, int] = (TEX_FLOOR, TEX_WADWALL, TEX_FLOOR, TEX_FENCE, TEX_SKY)):
    """The box room, its faces pointing inwards. ``textures``: floor, x walls, y walls,
    the fence and the ceiling."""
    floor_tex, xwall_tex, ywall_tex, fence_tex, sky_tex = textures
    r, h = ROOM, 128
    return Model(
        [
            # floor, facing up
            Poly(_quad((-r, -r, 0), (r, -r, 0), (r, r, 0), (-r, r, 0)), floor_tex, (1, 0, 0), (0, -1, 0)),
            # sky ceiling, facing down; no lightmap, as the compilers write it
            Poly(
                _quad((-r, -r, h), (-r, r, h), (r, r, h), (r, -r, h)),
                sky_tex,
                (1, 0, 0),
                (0, -1, 0),
                flags=TEX_SPECIAL,
                lit=False,
            ),
            # north wall (y = +r), facing -y
            Poly(_quad((-r, r, 0), (r, r, 0), (r, r, h), (-r, r, h)), xwall_tex, (1, 0, 0), (0, 0, -1)),
            # south wall (y = -r), facing +y
            Poly(_quad((r, -r, 0), (-r, -r, 0), (-r, -r, h), (r, -r, h)), xwall_tex, (1, 0, 0), (0, 0, -1)),
            # east wall (x = +r), facing -x
            Poly(_quad((r, r, 0), (r, -r, 0), (r, -r, h), (r, r, h)), ywall_tex, (0, 1, 0), (0, 0, -1)),
            # west wall (x = -r), facing +x
            Poly(_quad((-r, -r, 0), (-r, r, 0), (-r, r, h), (-r, -r, h)), ywall_tex, (0, 1, 0), (0, 0, -1)),
            # the fence: a quad standing at x = -32, facing +x
            Poly(
                _quad((-32, -32, 0), (-32, 32, 0), (-32, 32, 64), (-32, -32, 64)),
                fence_tex,
                (0, 1, 0),
                (0, 0, -1),
            ),
        ]
    )


def cube_model(half: float = 8.0, texture: int = TEX_WADWALL, centre=(0.0, 0.0, 0.0)) -> Model:
    """A cube facing outwards, around ``centre``."""
    cx, cy, cz = centre
    a = half

    def p(x, y, z):
        return (cx + x, cy + y, cz + z)

    return Model(
        [
            Poly(_quad(p(-a, -a, a), p(a, -a, a), p(a, a, a), p(-a, a, a)), texture, (1, 0, 0), (0, -1, 0)),
            Poly(_quad(p(-a, -a, -a), p(-a, a, -a), p(a, a, -a), p(a, -a, -a)), texture, (1, 0, 0), (0, -1, 0)),
            Poly(_quad(p(a, -a, -a), p(a, a, -a), p(a, a, a), p(a, -a, a)), texture, (0, 1, 0), (0, 0, -1)),
            Poly(_quad(p(-a, -a, -a), p(-a, -a, a), p(-a, a, a), p(-a, a, -a)), texture, (0, 1, 0), (0, 0, -1)),
            Poly(_quad(p(-a, a, -a), p(-a, a, a), p(a, a, a), p(a, a, -a)), texture, (1, 0, 0), (0, 0, -1)),
            Poly(_quad(p(-a, -a, -a), p(a, -a, -a), p(a, -a, a), p(-a, -a, a)), texture, (1, 0, 0), (0, 0, -1)),
        ]
    )


def make_entities(wad: str = WAD_PATH_KEY) -> list[dict[str, str]]:
    return [
        {"classname": "worldspawn", "wad": wad, "mapversion": "220", "message": "Test map"},
        {"classname": "info_player_start", "origin": "-64 -64 36", "angles": "0 90 0"},
        {"classname": "light", "origin": "0 0 100", "_light": "255 128 64 300"},
        {
            "classname": "light_spot",
            "origin": "32 32 120",
            "pitch": "-90",
            "angles": "0 0 0",
            "_cone": "30",
            "_cone2": "45",
            "_light": "255 255 255 200",
        },
        {
            "classname": "light_environment",
            "origin": "0 0 110",
            "pitch": "-45",
            "angles": "0 90 0",
            "_light": "255 255 192 100",
        },
        {"classname": "info_landmark", "targetname": "lm1", "origin": "16 16 16"},
        {
            "classname": "func_door",
            "model": "*1",
            "origin": " ".join(f"{c:g}" for c in DOOR_ORIGIN),
            "targetname": "door1",
            "speed": "100",
        },
    ]


def make_map(wad: str = WAD_PATH_KEY, extra_textures: list[Texture] = (), entities=None) -> bytes:
    """The standard test map; ``extra_textures`` are appended to its texture lump."""
    textures = [FLOOR, Texture(WADWALL.name, 16, 16), FENCE, SKY, *extra_textures]
    return build_bsp(
        make_entities(wad) if entities is None else entities,
        textures,
        [room_model(), cube_model()],
    )


def make_wad() -> bytes:
    return build_wad([WADWALL], names={"WadWall": "wadwall"})


@dataclass
class Game:
    root: str  # the "Half-Life" folder
    map_path: str
    wad_path: str

    @property
    def maps(self) -> str:
        return os.path.dirname(self.map_path)


def make_game(base: str, mod: str = "mod", map_name: str = "test", bsp: bytes | None = None) -> Game:
    """Lays files out like an installation: <base>/game/<mod>/maps/<map>.bsp, and the WAD
    in <base>/game/valve/, the folder the engine falls back to."""
    root = os.path.join(base, "game")
    maps = os.path.join(root, mod, "maps")
    valve = os.path.join(root, "valve")
    os.makedirs(maps, exist_ok=True)
    os.makedirs(valve, exist_ok=True)
    map_path = os.path.join(maps, f"{map_name}.bsp")
    with open(map_path, "wb") as file:
        file.write(make_map() if bsp is None else bsp)
    wad_path = os.path.join(valve, "test.wad")
    with open(wad_path, "wb") as file:
        file.write(make_wad())
    return Game(root, map_path, wad_path)


def changelevel_map(
    landmark_origin: tuple[float, float, float],
    other_map: str | None = None,
    landmark: str = "lm1",
) -> bytes:
    """A small map for level-change stitching: a cube world with an info_landmark, and,
    when ``other_map`` is given, a trigger_changelevel leading to it."""
    entities = [
        {"classname": "worldspawn", "wad": WAD_PATH_KEY},
        {"classname": "info_landmark", "targetname": landmark, "origin": " ".join(f"{c:g}" for c in landmark_origin)},
    ]
    models = [cube_model(64, TEX_FLOOR)]
    textures = [FLOOR, Texture("aaatrigger", 16, 16)]
    if other_map:
        entities.append({"classname": "trigger_changelevel", "model": "*1", "map": other_map, "landmark": landmark})
        models.append(cube_model(8, 1, centre=landmark_origin))
    return build_bsp(entities, textures, models)


# --------------------------------------------------------------------------- decals, sky, sprites


def decal_palette(tint: tuple[int, int, int]) -> list[tuple[int, int, int]]:
    """A decals.wad palette: a grey ramp from white down, the decal's colour last."""
    return [(255 - i, 255 - i, 255 - i) for i in range(255)] + [tint]


def decal_texture(name: str, width: int, height: int, tint=(200, 30, 10)) -> Texture:
    """A decal whose opacity (its palette index) grows left to right: index = 16 * column
    + row, top row first, so every texel can be told apart."""
    indices = bytes(min(16 * x + y, 255) for y in range(height) for x in range(width))
    return Texture(name, width, height, indices, decal_palette(tint))


def build_spr(
    width: int,
    height: int,
    indices: bytes,
    palette: list[tuple[int, int, int]],
    sprite_type: int = 2,
    texture_format: int = 1,
    frames: int = 1,
    group: bool = False,
    origin: tuple[int, int] | None = None,
    version: int = 2,
) -> bytes:
    """A GoldSrc sprite: header, palette, ``frames`` copies of one picture (or one group)."""
    ox, oy = origin if origin is not None else (-(width // 2), height // 2)
    header = struct.pack(
        "<4siiifiiifi", b"IDSP", version, sprite_type, texture_format, 10.0, width, height, frames, 0.0, 0
    )
    body = struct.pack("<h", 256) + b"".join(bytes(c) for c in palette)
    picture = struct.pack("<4i", ox, oy, width, height) + indices
    if group:
        body += struct.pack("<ii", 1, frames) + struct.pack(f"<{frames}f", *([0.1] * frames)) + picture * frames
    else:
        body += (struct.pack("<i", 0) + picture) * frames
    return header + body


def tga(width: int, height: int, colour_at) -> bytes:
    """An uncompressed 24-bit TGA, top row first; ``colour_at(x, y)`` gives (r, g, b)."""
    header = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, width, height, 24, 0x20)
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            r, g, b = colour_at(x, y)
            pixels += bytes((b, g, r))
    return header + bytes(pixels)
