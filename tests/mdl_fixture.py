"""Writes small synthetic GoldSrc studio models (.mdl version 10), from scratch.

Built with struct from the published layout of the format, so the tests need no game
files. The standard test model, ``crate_model``, is a box made of two body parts:

* bone 0 "root" at (0, 0, 8); bone 1 "lid", a child of bone 0, 8 units above it and
  turned a quarter turn about Z;
* body part "body": one model, the box's four sides (strips) and its bottom (a fan),
  all on bone 0, drawn with skin reference 0;
* body part "lid": two models, "lid_closed" (a quad on bone 1, skin reference 1) and
  "lid_open" (no geometry), so "body" 0 and 1 choose between them (base 1);
* two textures, "wood" 16x8 and "{grate" 8x8 (masked), and two skin families: the second
  draws skin reference 0 with a third texture, "metal";
* one sequence, "idle", of three frames: the root rises by 8 units from the second frame
  on, and the lid is not turned in the first two frames (it is in the reference pose).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from math import pi

HEADER = struct.Struct("<4si64si15fi26i")


def make_palette(seed: int = 0) -> list[tuple[int, int, int]]:
    palette = [((i * 3 + seed) % 256, (255 - i) % 256, (i * 5 + seed) % 256) for i in range(256)]
    palette[255] = (0, 0, 255)
    return palette


@dataclass
class Bone:
    name: str
    parent: int
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, ...] = (1.0,) * 6


@dataclass
class Sequence:
    """An animation: for each animated (bone, channel), its stored value in every frame.

    Channels 0-2 are positions and 3-5 rotations; a frame's value is the bone's default
    plus the stored value times the bone's scale. ``group`` other than 0 stands for a
    sequence kept in a sequence group file.
    """

    name: str
    frames: int
    channels: dict[tuple[int, int], list[int]] = field(default_factory=dict)
    group: int = 0
    run: int = 255


def encode_channel(values: list[int], run: int = 255) -> bytes:
    """Runs of up to ``run`` frames: "valid", "total", then the run's values up to its
    last change (the last one is held for the rest of the run)."""
    out = b""
    for start in range(0, len(values), run):
        chunk = values[start : start + run]
        valid = len(chunk)
        while valid > 1 and chunk[valid - 1] == chunk[valid - 2]:
            valid -= 1
        out += bytes([valid, len(chunk)]) + struct.pack(f"<{valid}h", *chunk[:valid])
    return out


@dataclass
class Command:
    """A strip (fan=False) or fan of triverts: (vertex, normal, s, t)."""

    triverts: list[tuple[int, int, int, int]]
    fan: bool = False


@dataclass
class Mesh:
    skin_ref: int
    commands: list[Command]

    @property
    def triangles(self) -> int:
        return sum(len(c.triverts) - 2 for c in self.commands)


@dataclass
class Model:
    name: str
    vertices: list[tuple[float, float, float]] = field(default_factory=list)
    vertex_bones: list[int] = field(default_factory=list)
    normals: list[tuple[float, float, float]] = field(default_factory=list)
    normal_bones: list[int] = field(default_factory=list)
    meshes: list[Mesh] = field(default_factory=list)


@dataclass
class BodyPart:
    name: str
    base: int
    models: list[Model]


@dataclass
class Texture:
    name: str
    width: int
    height: int
    flags: int = 0
    indices: bytes | None = None
    palette: list[tuple[int, int, int]] = field(default_factory=make_palette)

    def pixels(self) -> bytes:
        if self.indices is not None:
            return self.indices
        return bytes((x * 7 + y * 3) % 250 for y in range(self.height) for x in range(self.width))


class _Writer:
    def __init__(self):
        self.data = bytearray(HEADER.size)

    def add(self, block: bytes) -> int:
        while len(self.data) % 4:
            self.data.append(0)
        offset = len(self.data)
        self.data += block
        return offset


def _name(text: str, size: int) -> bytes:
    return text.encode("latin-1")[: size - 1].ljust(size, b"\0")


def build_mdl(
    bones: list[Bone] = (),
    bodyparts: list[BodyPart] = (),
    textures: list[Texture] = (),
    skins: list[list[int]] | None = None,
    name: str = "test.mdl",
    version: int = 10,
    magic: bytes = b"IDST",
    sequences: list[Sequence] = (),
) -> bytes:
    """A model file; with no bones or body parts it is a texture file (<name>t.mdl)."""
    w = _Writer()
    bone_at = w.add(
        b"".join(
            struct.pack(
                "<32sii6i6f6f", _name(b.name, 32), b.parent, 0, *([-1] * 6), *b.position, *b.rotation, *b.scale
            )
            for b in bones
        )
    )

    # Sequences: each one's offset table (six per bone), then its channels' runs.
    sequence_at = w.add(bytes(176 * len(sequences)))
    for q, sequence in enumerate(sequences):
        table = bytearray(12 * len(bones))
        values = b""
        for (bone, channel), frames in sorted(sequence.channels.items()):
            struct.pack_into("<H", table, 12 * bone + 2 * channel, 12 * len(bones) - 12 * bone + len(values))
            values += encode_channel(frames, sequence.run)
        anim_at = w.add(bytes(table) + values)
        struct.pack_into(
            "<32sf10i3f2i6fii2i2f2f6i",
            w.data,
            sequence_at + 176 * q,
            _name(sequence.name, 32),
            30.0,
            *([0] * 5),
            sequence.frames,
            *([0] * 4),
            *([0.0] * 3),
            0,
            0,
            *([0.0] * 6),
            1,
            anim_at,
            0,
            0,
            0.0,
            0.0,
            0.0,
            0.0,
            0,
            sequence.group,
            0,
            0,
            0,
            0,
        )

    # Body parts, then for each model its tables and meshes; offsets are patched in.
    part_at = w.add(bytes(76 * len(bodyparts)))
    for p, part in enumerate(bodyparts):
        model_at = w.add(bytes(112 * len(part.models)))
        struct.pack_into(
            "<64s3i", w.data, part_at + 76 * p, _name(part.name, 64), len(part.models), part.base, model_at
        )
        for m, model in enumerate(part.models):
            vinfo = w.add(bytes(model.vertex_bones))
            ninfo = w.add(bytes(model.normal_bones))
            verts = w.add(b"".join(struct.pack("<3f", *v) for v in model.vertices))
            norms = w.add(b"".join(struct.pack("<3f", *n) for n in model.normals))
            mesh_at = w.add(bytes(20 * len(model.meshes)))
            for k, mesh in enumerate(model.meshes):
                commands = b""
                for command in mesh.commands:
                    count = len(command.triverts)
                    commands += struct.pack("<h", -count if command.fan else count)
                    commands += b"".join(struct.pack("<4h", *t) for t in command.triverts)
                tris = w.add(commands + struct.pack("<h", 0))
                struct.pack_into(
                    "<5i", w.data, mesh_at + 20 * k, mesh.triangles, tris, mesh.skin_ref, len(model.normals), 0
                )
            struct.pack_into(
                "<64sif10i",
                w.data,
                model_at + 112 * m,
                _name(model.name, 64),
                0,
                0.0,
                len(model.meshes),
                mesh_at,
                len(model.vertices),
                vinfo,
                verts,
                len(model.normals),
                ninfo,
                norms,
                0,
                0,
            )

    texture_at = w.add(bytes(80 * len(textures)))
    if skins is None:
        skins = [list(range(len(textures)))] if textures else []
    refs = len(skins[0]) if skins else 0
    skin_at = w.add(b"".join(struct.pack(f"<{refs}h", *family) for family in skins))
    data_at = len(w.data)
    for t, texture in enumerate(textures):
        offset = w.add(texture.pixels() + bytes(c for colour in texture.palette for c in colour))
        if t == 0:
            data_at = offset
        struct.pack_into(
            "<64s4i",
            w.data,
            texture_at + 80 * t,
            _name(texture.name, 64),
            texture.flags,
            texture.width,
            texture.height,
            offset,
        )

    ints = [
        len(bones), bone_at, 0, bone_at, 0, bone_at, len(sequences), sequence_at, 0, bone_at,
        len(textures), texture_at if textures else 0, data_at if textures else 0,
        refs, len(skins), skin_at if skins else 0,
        len(bodyparts), part_at, 0, part_at, 0, 0, 0, 0, 0, part_at,
    ]  # fmt: skip
    floats = [0.0] * 15
    struct.pack_into(HEADER.format, w.data, 0, magic, version, _name(name, 64), len(w.data), *floats, 0, *ints)
    return bytes(w.data)


# --------------------------------------------------------------------------- the test model

WOOD = Texture("wood", 16, 8)
GRATE = Texture("{grate", 8, 8, flags=0x40, indices=bytes([255, 1] * 32))
METAL = Texture("metal", 8, 4, palette=make_palette(seed=40))


def crate_bones() -> list[Bone]:
    return [
        Bone("root", -1, (0.0, 0.0, 8.0)),
        Bone("lid", 0, (0.0, 0.0, 8.0), (0.0, 0.0, pi / 2), scale=(1.0,) * 5 + (pi / 2000,)),
    ]


def crate_sequence() -> Sequence:
    return Sequence("idle", 3, {(0, 2): [0, 8, 8], (1, 5): [-1000, -1000, 0]})


def crate_body() -> Model:
    """The box's sides and bottom, 16 units wide, around bone 0 (from z -8 to 8)."""
    h = 8.0
    corners = [(-h, -h), (h, -h), (h, h), (-h, h)]
    vertices = [(x, y, -h) for x, y in corners] + [(x, y, h) for x, y in corners]
    normals = [(x / h, y / h, 0.0) for x, y in corners] + [(0.0, 0.0, -1.0)]
    # Two strips around the box, each two sides: bottom and top vertices alternate.
    # Seen from outside, the triangles of a strip wind clockwise, as the format stores them.
    strip_a = Command([(0, 0, 0, 8), (4, 0, 0, 0), (1, 1, 8, 8), (5, 1, 8, 0), (2, 2, 16, 8), (6, 2, 16, 0)])
    strip_b = Command([(2, 2, 0, 8), (6, 2, 0, 0), (3, 3, 8, 8), (7, 3, 8, 0), (0, 0, 16, 8), (4, 0, 16, 0)])
    # The bottom, seen from below: clockwise from below is 0, 1, 2, 3.
    bottom = Command([(0, 4, 0, 0), (1, 4, 16, 0), (2, 4, 16, 8), (3, 4, 0, 8)], fan=True)
    return Model(
        "crate_body",
        vertices,
        [0] * len(vertices),
        normals,
        [0] * len(normals),
        [Mesh(0, [strip_a, strip_b, bottom])],
    )


def crate_lid() -> Model:
    """A quad at the height of bone 1, facing up; in the bone's space x runs along +Y."""
    h = 8.0
    vertices = [(-h, -h, 0.0), (h, -h, 0.0), (h, h, 0.0), (-h, h, 0.0)]
    # Clockwise seen from above: 0, 3, 2, 1.
    fan = Command([(0, 0, 0, 0), (3, 0, 0, 8), (2, 0, 8, 8), (1, 0, 8, 0)], fan=True)
    return Model("lid_closed", vertices, [1] * 4, [(0.0, 0.0, 1.0)], [1], [Mesh(1, [fan])])


def crate_model(with_textures: bool = True, name: str = "crate.mdl") -> bytes:
    return build_mdl(
        crate_bones(),
        [BodyPart("body", 1, [crate_body()]), BodyPart("lid", 1, [crate_lid(), Model("lid_open")])],
        [WOOD, GRATE, METAL] if with_textures else [],
        [[0, 1], [2, 1]] if with_textures else None,
        name=name,
        sequences=[crate_sequence()],
    )


def crate_textures() -> bytes:
    """The crate's textures alone, as in a <name>t.mdl file."""
    return build_mdl(textures=[WOOD, GRATE, METAL], skins=[[0, 1], [2, 1]], name="")
