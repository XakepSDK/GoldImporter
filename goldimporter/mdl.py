# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader for GoldSrc (Half-Life 1) studio models: .mdl files of version 10.

Pure Python plus numpy: nothing here needs Blender.

Written from the public description of the format (the "MDL: Half-Life 1 file format"
page of the malortie/assimp wiki) and, where that page is silent or wrong, from
measurements of the game's own files:

* the vertex and normal bone tables hold one byte per entry (padded to 4 bytes), not ints;
* a mesh's "numtris" counts triangles, and its command list ends with a count of 0;
* the skin table holds 16-bit texture indices, families one after the other;
* a texture's pixels (width * height palette indices, top row first) are followed by
  its 256-colour RGB palette;
* bone rotations are in radians; a bone's matrix rotates about X, then Y, then Z;
* texture flag 0x40 marks masked (alpha-tested) textures and 0x3 chrome ones;
* triangle strips and fans wind clockwise seen from the front, as BSP faces do;
* an animation channel is a list of runs: a byte "valid", a byte "total", then "valid"
  16-bit values for the run's first frames, the last of them held for the rest of its
  "total" frames (every channel of the game's models adds up to its sequence's frames
  this way); a frame's value is the bone's default value plus the stored value times
  the bone's scale. Offsets of 0 mean the channel keeps the default value.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field

import numpy as np

MDL_VERSION = 10

_HEADER = struct.Struct("<4si64si15fi26i")
_BONE = struct.Struct("<32sii6i6f6f")
_TEXTURE = struct.Struct("<64s4i")
_SEQUENCE = struct.Struct("<32sf10i3f2i6fii2i2f2f6i")
_ANIM = struct.Struct("<6H")
_BODYPART = struct.Struct("<64s3i")
_MODEL = struct.Struct("<64sif10i")
_MESH = struct.Struct("<5i")
_TRIVERT = np.dtype([("vertex", "<i2"), ("normal", "<i2"), ("s", "<i2"), ("t", "<i2")])

# Texture flags. Measured on the game's models: foliage carries 0x40 and is drawn with
# holes where the palette index is 255; textures named "chrome" carry 0x3.
TEXTURE_CHROME = 0x3
TEXTURE_MASKED = 0x40
PALETTE_SIZE = 768


class MdlError(Exception):
    """The file is not a readable GoldSrc studio model."""


def c_string(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("latin-1")


@dataclass
class Bone:
    name: str
    parent: int
    # The reference (default) pose, relative to the parent bone: a position and
    # rotations about X, Y and Z in radians.
    position: tuple[float, float, float]
    rotation: tuple[float, float, float]
    # Multiplies the stored animation values of each of the six channels.
    scale: tuple[float, ...] = (1.0,) * 6


@dataclass
class Sequence:
    name: str
    fps: float
    frames: int
    group: int
    blends: int
    # Where the first blend's channel offsets start, in the file of the sequence's group.
    anim_offset: int


@dataclass
class Texture:
    name: str
    flags: int
    width: int
    height: int
    # Palette indices, top row first.
    indices: bytes
    # 256 RGB colours.
    palette: bytes

    @property
    def masked(self) -> bool:
        return bool(self.flags & TEXTURE_MASKED)

    @property
    def chrome(self) -> bool:
        return bool(self.flags & TEXTURE_CHROME)

    def rgba(self) -> np.ndarray:
        """The pixels as a flat float32 RGBA array, rows bottom-up as Blender stores them.

        In masked textures palette index 255 is fully transparent.
        """
        indices = np.frombuffer(self.indices, dtype=np.uint8)
        palette = np.frombuffer(self.palette, dtype=np.uint8).reshape(256, 3)
        rgba = np.empty((indices.size, 4), dtype=np.float32)
        rgba[:, :3] = palette[indices] / 255.0
        rgba[:, 3] = 1.0
        if self.masked:
            rgba[indices == 255] = 0.0
        rgba = rgba.reshape(self.height, self.width, 4)[::-1]
        return np.ascontiguousarray(rgba).reshape(-1)


@dataclass
class Mesh:
    skin_ref: int
    # One row per triangle and one column per corner, counter-clockwise seen from the
    # front (Blender's winding). Each corner is a trivert: vertex, normal, s, t; the
    # texture coordinates are in texels of the mesh's texture, from its top-left corner.
    triangles: np.ndarray
    strips: int = 0
    fans: int = 0


@dataclass
class Model:
    name: str
    vertices: np.ndarray  # (n, 3) float32, each relative to its bone
    vertex_bones: np.ndarray  # (n,) uint8
    normals: np.ndarray  # (m, 3) float32, each relative to its bone
    normal_bones: np.ndarray  # (m,) uint8
    meshes: list[Mesh] = field(default_factory=list)


@dataclass
class BodyPart:
    name: str
    base: int
    models: list[Model] = field(default_factory=list)

    def model_index(self, body: int) -> int:
        """Which of this part's models the entity's "body" value picks."""
        if not self.models:
            return 0
        return (body // max(self.base, 1)) % len(self.models)


@dataclass
class StudioModel:
    name: str
    path: str
    flags: int
    bones: list[Bone] = field(default_factory=list)
    bodyparts: list[BodyPart] = field(default_factory=list)
    textures: list[Texture] = field(default_factory=list)
    # (families, skin_ref) texture indices: family f draws skin_ref r with skins[f, r].
    skins: np.ndarray = field(default_factory=lambda: np.zeros((0, 0), dtype=np.int16))
    sequences: list[Sequence] = field(default_factory=list)
    # The <name>t.mdl file the textures came from, if any.
    texture_path: str | None = None
    data: bytes = field(default=b"", repr=False)

    def texture_for(self, skin_ref: int, family: int = 0) -> Texture | None:
        """The texture that a mesh's skin reference stands for in a skin family."""
        index = skin_ref
        if self.skins.size and 0 <= skin_ref < self.skins.shape[1]:
            family = family if 0 <= family < self.skins.shape[0] else 0
            index = int(self.skins[family, skin_ref])
        return self.textures[index] if 0 <= index < len(self.textures) else None

    def models_for_body(self, body: int = 0) -> list[Model]:
        """The model chosen in each body part by an entity's "body" value."""
        return [part.models[part.model_index(body)] for part in self.bodyparts if part.models]

    def pose(self, sequence: int = 0, frame: int = 0) -> list[tuple[tuple, tuple]] | None:
        """Each bone's position and rotation in a frame of a sequence (its first blend).

        None when the model has no such sequence or keeps it in a sequence group file.
        """
        if not 0 <= sequence < len(self.sequences):
            return None
        seq = self.sequences[sequence]
        if seq.group != 0 or seq.frames <= 0:
            return None
        frame = min(max(frame, 0), seq.frames - 1)
        reader = _Reader(self.data, os.path.basename(self.path))
        pose = []
        for index, bone in enumerate(self.bones):
            at = seq.anim_offset + index * _ANIM.size
            offsets = reader.unpack(_ANIM, at, "an animation")
            values = list(bone.position + bone.rotation)
            for channel, offset in enumerate(offsets):
                if offset:
                    values[channel] += _anim_value(reader, at + offset, frame) * bone.scale[channel]
            pose.append((tuple(values[:3]), tuple(values[3:])))
        return pose

    def bone_matrices(self, sequence: int | None = None, frame: int = 0) -> np.ndarray:
        """Each bone's 4x4 matrix in model space: in the reference pose, or in a frame
        of a sequence when the model holds that sequence itself."""
        pose = self.pose(sequence, frame) if sequence is not None else None
        return bone_matrices(self.bones, pose)


def rotation_matrix(angles) -> np.ndarray:
    """The 3x3 matrix rotating about X, then Y, then Z by the given radians."""
    x, y, z = angles
    cx, sx, cy, sy, cz, sz = np.cos(x), np.sin(x), np.cos(y), np.sin(y), np.cos(z), np.sin(z)
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rz @ ry @ rx


def bone_matrices(bones: list[Bone], pose: list[tuple[tuple, tuple]] | None = None) -> np.ndarray:
    """Model-space matrices of the bones, in the reference pose or a given one
    (a position and a rotation per bone, relative to its parent)."""
    matrices = np.tile(np.eye(4), (len(bones), 1, 1))
    for index, bone in enumerate(bones):
        position, rotation = pose[index] if pose else (bone.position, bone.rotation)
        local = np.eye(4)
        local[:3, :3] = rotation_matrix(rotation)
        local[:3, 3] = position
        # Bones are stored parents first.
        if 0 <= bone.parent < index:
            matrices[index] = matrices[bone.parent] @ local
        else:
            matrices[index] = local
    return matrices


def posed_vertices(model: Model, matrices: np.ndarray) -> np.ndarray:
    """The model's vertices in model space, each moved by its bone's matrix."""
    if not len(model.vertices):
        return np.zeros((0, 3), dtype=np.float32)
    bones = np.minimum(model.vertex_bones, len(matrices) - 1) if len(matrices) else None
    if bones is None:
        return model.vertices.copy()
    m = matrices[bones]
    return (np.einsum("nij,nj->ni", m[:, :3, :3], model.vertices) + m[:, :3, 3]).astype(np.float32)


def posed_normals(model: Model, matrices: np.ndarray) -> np.ndarray:
    if not len(model.normals) or not len(matrices):
        return model.normals.copy()
    bones = np.minimum(model.normal_bones, len(matrices) - 1)
    return np.einsum("nij,nj->ni", matrices[bones][:, :3, :3], model.normals).astype(np.float32)


# --------------------------------------------------------------------------- reading


class _Reader:
    def __init__(self, data: bytes, name: str):
        self.data = data
        self.name = name

    def check(self, offset: int, size: int, what: str) -> None:
        if size < 0 or offset < 0 or offset + size > len(self.data):
            raise MdlError(f"{self.name}: {what} lies outside the file")

    def unpack(self, fmt: struct.Struct, offset: int, what: str):
        self.check(offset, fmt.size, what)
        return fmt.unpack_from(self.data, offset)

    def array(self, dtype, count: int, offset: int, what: str) -> np.ndarray:
        dtype = np.dtype(dtype)
        self.check(offset, dtype.itemsize * count, what)
        return np.frombuffer(self.data, dtype=dtype, count=count, offset=offset)


def _anim_value(reader: _Reader, offset: int, frame: int) -> int:
    """A channel's stored value in a frame: runs of "valid" values covering "total" frames."""
    data = reader.data
    while True:
        reader.check(offset, 2, "an animation value")
        valid, total = data[offset], data[offset + 1]
        if total == 0 or valid == 0:
            raise MdlError(f"{reader.name}: a bad animation value")
        if frame < total:
            index = min(frame, valid - 1)
            reader.check(offset + 2 + 2 * index, 2, "an animation value")
            return struct.unpack_from("<h", data, offset + 2 + 2 * index)[0]
        frame -= total
        offset += 2 * (valid + 1)


def _header(reader: _Reader) -> dict:
    if len(reader.data) < _HEADER.size:
        raise MdlError(f"{reader.name}: too short to be a model")
    values = _HEADER.unpack_from(reader.data)
    magic, version, name = values[0], values[1], values[2]
    if magic == b"IDSQ":
        raise MdlError(f"{reader.name}: a sequence group file, not a model")
    if magic != b"IDST":
        raise MdlError(f"{reader.name}: not a GoldSrc model ({magic!r})")
    if version != MDL_VERSION:
        kind = "a Source engine model" if version >= 44 else f"version {version}"
        raise MdlError(f"{reader.name}: {kind}, not a GoldSrc model of version {MDL_VERSION}")
    ints = values[20:]
    keys = (
        "numbones boneindex numbonecontrollers bonecontrollerindex numhitboxes hitboxindex numseq seqindex "
        "numseqgroups seqgroupindex numtextures textureindex texturedataindex numskinref numskinfamilies "
        "skinindex numbodyparts bodypartindex numattachments attachmentindex soundtable soundindex soundgroups "
        "soundgroupindex numtransitions transitionindex"
    ).split()
    header = dict(zip(keys, ints, strict=True))
    header["name"] = c_string(name)
    header["flags"] = values[19]
    return header


def _bones(reader: _Reader, header: dict) -> list[Bone]:
    bones = []
    for index in range(header["numbones"]):
        values = reader.unpack(_BONE, header["boneindex"] + index * _BONE.size, "a bone")
        name, parent = c_string(values[0]), values[1]
        value = values[9:15]
        bones.append(Bone(name, parent, tuple(value[:3]), tuple(value[3:6]), tuple(values[15:21])))
    return bones


def _sequences(reader: _Reader, header: dict) -> list[Sequence]:
    sequences = []
    for index in range(header["numseq"]):
        v = reader.unpack(_SEQUENCE, header["seqindex"] + index * _SEQUENCE.size, "a sequence")
        sequences.append(Sequence(c_string(v[0]), v[1], v[7], v[32], v[23], v[24]))
    return sequences


def _textures(reader: _Reader, header: dict) -> tuple[list[Texture], np.ndarray]:
    textures = []
    for index in range(header["numtextures"]):
        name, flags, width, height, offset = reader.unpack(
            _TEXTURE, header["textureindex"] + index * _TEXTURE.size, "a texture"
        )
        name = c_string(name)
        if width <= 0 or height <= 0:
            raise MdlError(f"{reader.name}: texture {name!r} has a bad size")
        reader.check(offset, width * height + PALETTE_SIZE, f"the pixels of texture {name!r}")
        indices = reader.data[offset : offset + width * height]
        palette = reader.data[offset + width * height : offset + width * height + PALETTE_SIZE]
        textures.append(Texture(name, flags, width, height, indices, palette))
    families, refs = header["numskinfamilies"], header["numskinref"]
    if families > 0 and refs > 0:
        skins = reader.array("<i2", families * refs, header["skinindex"], "the skin table").reshape(families, refs)
    else:
        skins = np.zeros((0, 0), dtype=np.int16)
    return textures, skins.copy()


def _commands(reader: _Reader, offset: int, triangles: int) -> tuple[np.ndarray, int, int]:
    """Triangles from a mesh's command list: strips and fans, each led by its signed length."""
    corners = []
    strips = fans = 0
    data = reader.data
    # A list never holds more triangles than the mesh counts; the limit guards bad files.
    for _ in range(max(triangles, 0) + 1):
        reader.check(offset, 2, "a triangle command")
        (count,) = struct.unpack_from("<h", data, offset)
        offset += 2
        if count == 0:
            break
        length = abs(count)
        verts = reader.array(_TRIVERT, length, offset, "a triangle command")
        offset += length * _TRIVERT.itemsize
        if length < 3:
            continue
        index = np.arange(length - 2)
        if count > 0:
            strips += 1
            # Every second triangle of a strip has its first two corners swapped, so all
            # triangles keep the winding of the first.
            even = index % 2 == 0
            a = np.where(even, index, index + 1)
            b = np.where(even, index + 1, index)
            c = index + 2
        else:
            fans += 1
            a = np.zeros_like(index)
            b = index + 1
            c = index + 2
        # The file winds clockwise seen from the front; Blender wants counter-clockwise.
        corners.append(np.stack([verts[c], verts[b], verts[a]], axis=1))
    else:
        raise MdlError(f"{reader.name}: a triangle command list does not end")
    if corners:
        return np.concatenate(corners), strips, fans
    return np.zeros((0, 3), dtype=_TRIVERT), strips, fans


def _bodyparts(reader: _Reader, header: dict) -> list[BodyPart]:
    parts = []
    for index in range(header["numbodyparts"]):
        name, count, base, offset = reader.unpack(
            _BODYPART, header["bodypartindex"] + index * _BODYPART.size, "a body part"
        )
        part = BodyPart(c_string(name), base)
        for m in range(count):
            values = reader.unpack(_MODEL, offset + m * _MODEL.size, "a model")
            name = c_string(values[0])
            nmesh, mesh_at, nverts, vinfo_at, verts_at, nnorms, ninfo_at, norms_at = values[3:11]
            model = Model(
                name,
                reader.array("<f4", nverts * 3, verts_at, "vertices").reshape(-1, 3),
                reader.array(np.uint8, nverts, vinfo_at, "vertex bones"),
                reader.array("<f4", nnorms * 3, norms_at, "normals").reshape(-1, 3),
                reader.array(np.uint8, nnorms, ninfo_at, "normal bones"),
            )
            for k in range(nmesh):
                ntris, tris_at, skin_ref, _nnorms, _unused = reader.unpack(_MESH, mesh_at + k * _MESH.size, "a mesh")
                triangles, strips, fans = _commands(reader, tris_at, ntris)
                if len(triangles) and (
                    triangles["vertex"].max() >= nverts
                    or triangles["vertex"].min() < 0
                    or triangles["normal"].max() >= max(nnorms, 1)
                    or triangles["normal"].min() < 0
                ):
                    raise MdlError(f"{reader.name}: model {name!r} refers to a missing vertex")
                model.meshes.append(Mesh(skin_ref, triangles, strips, fans))
            part.models.append(model)
        parts.append(part)
    return parts


def texture_file(path: str) -> str | None:
    """The <name>t.mdl beside a model, holding its textures; any case of the "t"."""
    folder, base = os.path.split(path)
    stem = os.path.splitext(base)[0].lower()
    try:
        names = os.listdir(folder or ".")
    except OSError:
        return None
    for name in sorted(names):
        if name.lower() == f"{stem}t.mdl":
            return os.path.join(folder, name)
    return None


def read_mdl(path: str, external_textures: bool = True) -> StudioModel:
    """Reads a model; its textures come from <name>t.mdl when the model holds none."""
    with open(path, "rb") as file:
        data = file.read()
    reader = _Reader(data, os.path.basename(path))
    header = _header(reader)
    studio = StudioModel(header["name"], path, header["flags"], data=data)
    studio.bones = _bones(reader, header)
    studio.sequences = _sequences(reader, header)
    studio.bodyparts = _bodyparts(reader, header)
    studio.textures, studio.skins = _textures(reader, header)
    if not studio.textures and external_textures:
        external = texture_file(path)
        if external:
            with open(external, "rb") as file:
                tex_reader = _Reader(file.read(), os.path.basename(external))
            studio.textures, studio.skins = _textures(tex_reader, _header(tex_reader))
            studio.texture_path = external
    return studio
