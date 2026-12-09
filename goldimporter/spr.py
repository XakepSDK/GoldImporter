# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader for GoldSrc sprites (.spr, "IDSP" version 2).

Pure Python plus numpy: nothing here needs Blender.

Layout, from public descriptions of the format, checked on all 236 sprites of Half-Life
and Counter-Strike (each one read to its exact last byte):

* header: "IDSP", version (2), type, texture format, bounding radius (float), largest
  frame width and height, frame count, beam length (float), sync type;
* a 16-bit colour count (256 in every file) and that many RGB colours;
* frames: a 32-bit kind (0 one picture, 1 a group: a count, that many float intervals,
  then the pictures); each picture is its origin x and y (the position of its top-left
  corner relative to the sprite's centre, y up), width, height and one palette index per
  pixel, top row first.

How the texture formats use the palette (measured on the same files):

* NORMAL: opaque colours;
* ADDITIVE (177 sprites): added to the scene, so black is nothing (the background index
  is black in all of them);
* INDEX_ALPHA: as decals, palette colour 255 everywhere and the index as opacity;
* ALPHA_TEST: index 255 is see-through (its colour is a key: magenta, blue...).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

_HEADER = struct.Struct("<4siiifiiifi")

# Sprite types: how the sprite turns towards the viewer.
PARALLEL_UPRIGHT, FACING_UPRIGHT, PARALLEL, ORIENTED, PARALLEL_ORIENTED = range(5)
# Texture formats.
NORMAL, ADDITIVE, INDEX_ALPHA, ALPHA_TEST = range(4)


class SprError(Exception):
    """The file is not a readable GoldSrc sprite."""


@dataclass
class SpriteFrame:
    origin_x: int  # left edge, relative to the sprite's centre
    origin_y: int  # top edge, relative to the sprite's centre (y up)
    width: int
    height: int
    indices: bytes  # palette indices, top row first


@dataclass
class Sprite:
    type: int
    texture_format: int
    frame_count: int
    palette: np.ndarray  # (256, 3) uint8
    first_frame: SpriteFrame

    def rgba(self) -> np.ndarray:
        """The first frame as flat float32 RGBA, rows bottom-up as Blender stores them."""
        frame = self.first_frame
        indices = np.frombuffer(frame.indices, dtype=np.uint8)
        rgba = np.empty((len(indices), 4), dtype=np.float32)
        if self.texture_format == INDEX_ALPHA:
            rgba[:, :3] = self.palette[255] / 255.0
            rgba[:, 3] = indices / 255.0
        else:
            rgba[:, :3] = self.palette[indices] / 255.0
            rgba[:, 3] = 1.0
            if self.texture_format == ALPHA_TEST:
                rgba[indices == 255] = 0.0
        rgba = rgba.reshape(frame.height, frame.width, 4)[::-1]
        return np.ascontiguousarray(rgba).reshape(-1)


def read_spr(path: str) -> Sprite:
    with open(path, "rb") as file:
        return parse_spr(file.read())


def parse_spr(data: bytes) -> Sprite:
    if len(data) < _HEADER.size + 2:
        raise SprError("file is too short to be a sprite")
    ident, version, kind, texture_format, _radius, _width, _height, frames, _beam, _sync = _HEADER.unpack_from(data)
    if ident != b"IDSP":
        raise SprError(f"not a sprite ({ident!r})")
    if version != 2:
        raise SprError(f"sprite version {version} is not supported, only GoldSrc's version 2")
    if frames < 1:
        raise SprError("sprite has no frames")
    at = _HEADER.size
    (colours,) = struct.unpack_from("<h", data, at)
    at += 2
    if colours < 0 or colours > 256 or at + 3 * colours > len(data):
        raise SprError("bad palette")
    palette = np.zeros((256, 3), dtype=np.uint8)
    palette[:colours] = np.frombuffer(data, dtype=np.uint8, count=3 * colours, offset=at).reshape(colours, 3)
    at += 3 * colours

    try:
        (frame_kind,) = struct.unpack_from("<i", data, at)
        at += 4
        if frame_kind != 0:
            # A group: its picture count and intervals, then the pictures.
            (count,) = struct.unpack_from("<i", data, at)
            at += 4 + 4 * max(count, 0)
        origin_x, origin_y, width, height = struct.unpack_from("<4i", data, at)
        at += 16
    except struct.error as error:
        raise SprError("truncated sprite") from error
    if width <= 0 or height <= 0 or at + width * height > len(data):
        raise SprError("bad frame size")
    frame = SpriteFrame(origin_x, origin_y, width, height, data[at : at + width * height])
    return Sprite(kind, texture_format, frames, palette, frame)
