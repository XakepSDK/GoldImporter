# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader for GoldSrc (Half-Life 1) BSP version 30 maps.

Pure Python: nothing here needs Blender, so it is tested on its own.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

BSP_VERSION = 30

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
) = range(15)
NUM_LUMPS = 15

_HEADER = struct.Struct("<i" + "ii" * NUM_LUMPS)
_MIPTEX = struct.Struct("<16sII4I")
_TEXINFO = struct.Struct("<8fii")
_FACE = struct.Struct("<HHiHH4Bi")
_EDGE = struct.Struct("<HH")
_VERTEX = struct.Struct("<3f")
_MODEL = struct.Struct("<9f4i3i")

# Known versions of other BSP formats, for a clearer error message.
_OTHER_FORMATS = {
    29: "Quake 1 (BSP v29)",
    b"BSP2": "Quake BSP2",
    b"2PSB": "Quake 2PSB",
    b"VBSP": "Source engine (VBSP)",
    b"IBSP": "Quake 2/3 (IBSP)",
}


class BspError(Exception):
    """The file is not a readable GoldSrc BSP v30 map."""


@dataclass
class MipTexture:
    name: str
    width: int
    height: int
    offsets: tuple[int, int, int, int]
    # The whole miptex block (header, four mip levels and palette) when the
    # texture is stored in the BSP; None when it lives in a WAD file.
    data: bytes | None = None

    @property
    def embedded(self) -> bool:
        return self.data is not None


@dataclass
class TexInfo:
    s: tuple[float, float, float]
    s_offset: float
    t: tuple[float, float, float]
    t_offset: float
    texture: int
    flags: int


@dataclass
class Face:
    plane: int
    side: int
    first_edge: int
    num_edges: int
    texinfo: int
    styles: tuple[int, int, int, int]
    light_offset: int


@dataclass
class Model:
    mins: tuple[float, float, float]
    maxs: tuple[float, float, float]
    origin: tuple[float, float, float]
    first_face: int
    num_faces: int


@dataclass
class Bsp:
    version: int
    entities: list[dict[str, str]] = field(default_factory=list)
    textures: list[MipTexture | None] = field(default_factory=list)
    texinfos: list[TexInfo] = field(default_factory=list)
    faces: list[Face] = field(default_factory=list)
    models: list[Model] = field(default_factory=list)
    vertices: list[tuple[float, float, float]] = field(default_factory=list)
    edges: list[tuple[int, int]] = field(default_factory=list)
    surfedges: list[int] = field(default_factory=list)
    lighting: bytes = b""

    @property
    def worldspawn(self) -> dict[str, str]:
        for entity in self.entities:
            if entity.get("classname") == "worldspawn":
                return entity
        return {}

    def face_vertex_indices(self, face: Face) -> list[int]:
        """Vertex indices of a face, in the BSP's winding order."""
        indices = []
        for i in range(face.first_edge, face.first_edge + face.num_edges):
            edge = self.surfedges[i]
            if edge >= 0:
                indices.append(self.edges[edge][0])
            else:
                indices.append(self.edges[-edge][1])
        return indices


def read_bsp(path: str) -> Bsp:
    with open(path, "rb") as file:
        data = file.read()
    return parse_bsp(data)


def parse_bsp(data: bytes) -> Bsp:
    if len(data) < _HEADER.size:
        raise BspError("file is too short to be a BSP map")
    magic = data[:4]
    if magic in _OTHER_FORMATS:
        raise BspError(f"{_OTHER_FORMATS[magic]} maps are not supported, only GoldSrc BSP v30")
    header = _HEADER.unpack_from(data)
    version = header[0]
    if version != BSP_VERSION:
        known = _OTHER_FORMATS.get(version)
        if known:
            raise BspError(f"{known} maps are not supported, only GoldSrc BSP v30")
        raise BspError(f"unknown BSP version {version}, expected {BSP_VERSION}")

    lumps = []
    for i in range(NUM_LUMPS):
        offset, length = header[1 + 2 * i], header[2 + 2 * i]
        if offset < 0 or length < 0 or offset + length > len(data):
            raise BspError(f"lump {i} lies outside the file (truncated or corrupt map)")
        lumps.append(memoryview(data)[offset : offset + length])

    # Blue Shift's maps swap the first two lumps: the entities are where the planes should be.
    if not _looks_like_entities(lumps[LUMP_ENTITIES]) and _looks_like_entities(lumps[LUMP_PLANES]):
        lumps[LUMP_ENTITIES], lumps[LUMP_PLANES] = lumps[LUMP_PLANES], lumps[LUMP_ENTITIES]

    bsp = Bsp(version=version)
    bsp.entities = parse_entities(bytes(lumps[LUMP_ENTITIES]))
    bsp.textures = _parse_textures(lumps[LUMP_TEXTURES])
    bsp.texinfos = [
        TexInfo(v[0:3], v[3], v[4:7], v[7], v[8], v[9])
        for v in _TEXINFO.iter_unpack(_trim(lumps[LUMP_TEXINFO], _TEXINFO.size))
    ]
    bsp.faces = [
        Face(v[0], v[1], v[2], v[3], v[4], v[5:9], v[9])
        for v in _FACE.iter_unpack(_trim(lumps[LUMP_FACES], _FACE.size))
    ]
    bsp.models = [
        Model(v[0:3], v[3:6], v[6:9], v[14], v[15])
        for v in _MODEL.iter_unpack(_trim(lumps[LUMP_MODELS], _MODEL.size))
    ]
    bsp.vertices = list(_VERTEX.iter_unpack(_trim(lumps[LUMP_VERTICES], _VERTEX.size)))
    bsp.edges = list(_EDGE.iter_unpack(_trim(lumps[LUMP_EDGES], _EDGE.size)))
    surfedges = _trim(lumps[LUMP_SURFEDGES], 4)
    bsp.surfedges = list(struct.unpack(f"<{len(surfedges) // 4}i", surfedges))
    bsp.lighting = bytes(lumps[LUMP_LIGHTING])
    return bsp


def _looks_like_entities(lump: memoryview) -> bool:
    return bytes(lump[:64]).lstrip().startswith(b"{")


def _trim(view: memoryview, size: int) -> memoryview:
    return view[: len(view) - len(view) % size]


def _parse_textures(lump: memoryview) -> list[MipTexture | None]:
    if len(lump) < 4:
        return []
    (count,) = struct.unpack_from("<i", lump)
    if count < 0 or 4 + 4 * count > len(lump):
        raise BspError("corrupt texture lump")
    offsets = struct.unpack_from(f"<{count}i", lump, 4)
    textures: list[MipTexture | None] = []
    for offset in offsets:
        # An offset of -1 marks a texture the compiler could not find.
        if offset < 0 or offset + _MIPTEX.size > len(lump):
            textures.append(None)
            continue
        name, width, height, *mips = _MIPTEX.unpack_from(lump, offset)
        data = None
        if mips[0] != 0:
            end = miptex_size(width, height)
            data = bytes(lump[offset : offset + end])
        textures.append(MipTexture(c_string(name), width, height, tuple(mips), data))
    return textures


def miptex_size(width: int, height: int) -> int:
    """Size of a miptex block with all four mip levels and a 256-colour palette."""
    pixels = sum((width >> i) * (height >> i) for i in range(4))
    return _MIPTEX.size + pixels + 2 + 256 * 3 + 2


def c_string(raw: bytes) -> str:
    """Decode a NUL-terminated name; some compilers leave garbage after the NUL."""
    return raw.split(b"\0", 1)[0].decode("latin-1")


def parse_entities(raw: bytes) -> list[dict[str, str]]:
    """Parse the entity lump: blocks of "key" "value" pairs inside braces."""
    text = raw.split(b"\0", 1)[0].decode("latin-1")
    entities: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    key: str | None = None
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c == "/" and text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end + 1
        elif c == "{" and current is None:
            current, key = {}, None
            i += 1
        elif c == "}" and current is not None:
            if "classname" in current:
                entities.append(current)
            current, key = None, None
            i += 1
        elif c == '"':
            end = text.find('"', i + 1)
            if end < 0:
                break
            token = text[i + 1 : end]
            i = end + 1
            if current is None:
                continue
            if key is None:
                key = token
            else:
                # Later duplicates win, as in the engine.
                current[key] = token
                key = None
        else:
            i += 1
    return entities
