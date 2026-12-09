# SPDX-License-Identifier: GPL-3.0-or-later
"""Packs a GoldSrc map's baked lightmaps into one atlas image.

Each lit face has a small grid of light samples ("luxels"), one every 16
texels along the face's texture axes. Pure Python plus numpy.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor

import numpy as np

from .bsp import Bsp, Face

LUXEL_SIZE = 16
TEX_SPECIAL = 1  # texinfo flag: sky, water and the like, drawn without a lightmap
PADDING = 1


@dataclass
class FaceLightmap:
    min_s: int  # luxel grid origin, in luxels
    min_t: int
    width: int  # luxels
    height: int
    x: int = 0  # position in the atlas, padding excluded
    y: int = 0


@dataclass
class Atlas:
    width: int
    height: int
    pixels: np.ndarray  # flat float32 RGBA, rows bottom-up
    faces: dict[int, FaceLightmap]
    white: tuple[float, float]  # atlas UV of a full-bright pixel, for unlit faces

    def uv(self, face_index: int, s: float, t: float) -> tuple[float, float]:
        """Atlas UV for a point with texture coordinates s, t on a face."""
        lm = self.faces.get(face_index)
        if lm is None:
            return self.white
        u = lm.x + s / LUXEL_SIZE - lm.min_s + 0.5
        v = lm.y + t / LUXEL_SIZE - lm.min_t + 0.5
        return u / self.width, v / self.height


def face_extents(bsp: Bsp, face: Face) -> FaceLightmap:
    """The face's luxel grid, from the extents of its texture coordinates.

    Computed in single precision: that matches the sizes the map compilers wrote
    for nearly every face, where double precision is off by one luxel more often.
    """
    texinfo = bsp.texinfos[face.texinfo]
    f32 = np.float32
    s_values, t_values = [], []
    for index in bsp.face_vertex_indices(face):
        x, y, z = (f32(c) for c in bsp.vertices[index])
        for axis, offset, values in ((texinfo.s, texinfo.s_offset, s_values), (texinfo.t, texinfo.t_offset, t_values)):
            value = x * f32(axis[0])
            value = f32(value + y * f32(axis[1]))
            value = f32(value + z * f32(axis[2]))
            values.append(float(f32(value + f32(offset))))
    min_s, max_s = floor(min(s_values) / LUXEL_SIZE), ceil(max(s_values) / LUXEL_SIZE)
    min_t, max_t = floor(min(t_values) / LUXEL_SIZE), ceil(max(t_values) / LUXEL_SIZE)
    return FaceLightmap(min_s, min_t, max_s - min_s + 1, max_t - min_t + 1)


def _fit(lm: FaceLightmap, luxels: int) -> FaceLightmap | None:
    """Correct a grid that is one luxel off from the size the compiler stored."""
    if lm.width * lm.height == luxels:
        return lm
    for dw, dh in ((0, -1), (-1, 0), (0, 1), (1, 0), (-1, -1), (1, 1), (-1, 1), (1, -1)):
        if (lm.width + dw) * (lm.height + dh) == luxels and lm.width + dw > 0 and lm.height + dh > 0:
            return FaceLightmap(lm.min_s, lm.min_t, lm.width + dw, lm.height + dh)
    return None


def build_atlas(bsp: Bsp, lighting: bytes, face_indices: list[int] | None = None) -> Atlas | None:
    """Pack the first light style of each lit face. None when the map has no lighting."""
    if not lighting:
        return None
    if face_indices is None:
        face_indices = list(range(len(bsp.faces)))
    lit = [
        i
        for i, face in enumerate(bsp.faces)
        if face.light_offset >= 0
        and face.styles[0] != 255
        and face.num_edges >= 3
        and face.texinfo < len(bsp.texinfos)
        and not bsp.texinfos[face.texinfo].flags & TEX_SPECIAL
    ]
    # Each face's samples run up to the next face's, which tells the stored size.
    ends = sorted({bsp.faces[i].light_offset for i in lit}) + [len(lighting)]
    next_offset = {ends[k]: ends[k + 1] for k in range(len(ends) - 1)}
    wanted = set(face_indices)
    faces: dict[int, FaceLightmap] = {}
    for index in lit:
        if index not in wanted:
            continue
        face = bsp.faces[index]
        styles = sum(1 for style in face.styles if style != 255)
        luxels = (next_offset[face.light_offset] - face.light_offset) // (3 * styles)
        lm = _fit(face_extents(bsp, face), luxels)
        if lm is not None:
            faces[index] = lm

    # Shelf packing, tallest first. A 2x2 white block comes first for unlit faces.
    order = sorted(faces, key=lambda i: (-faces[i].height, -faces[i].width))
    area = sum((lm.width + 2 * PADDING) * (lm.height + 2 * PADDING) for lm in faces.values())
    atlas_width = 64
    widest = max((lm.width for lm in faces.values()), default=0) + 2 * PADDING
    while atlas_width < widest:
        atlas_width *= 2
    while atlas_width * atlas_width < area * 1.3 and atlas_width < 8192:
        atlas_width *= 2
    x, y, shelf = 2 + 2 * PADDING, 0, 2 + 2 * PADDING
    for index in order:
        lm = faces[index]
        w, h = lm.width + 2 * PADDING, lm.height + 2 * PADDING
        if x + w > atlas_width:
            x, y, shelf = 0, y + shelf, 0
        lm.x, lm.y = x + PADDING, y + PADDING
        x += w
        shelf = max(shelf, h)
    atlas_height = 1
    while atlas_height < y + shelf:
        atlas_height *= 2

    rgb = np.zeros((atlas_height, atlas_width, 3), dtype=np.uint8)
    # Faces without a lightmap (water, sky) are drawn at their texture's colour. The
    # importer doubles the lightmap by default (lightmap_brightness 2.0), so store
    # half of white in linear terms: 188 in sRGB.
    rgb[PADDING : PADDING + 2, PADDING : PADDING + 2] = 188
    data = np.frombuffer(lighting, dtype=np.uint8)
    for index, lm in faces.items():
        offset = bsp.faces[index].light_offset
        block = data[offset : offset + lm.width * lm.height * 3].reshape(lm.height, lm.width, 3)
        # Repeat the edge luxels into the padding so filtering does not bleed.
        block = np.pad(block, ((PADDING, PADDING), (PADDING, PADDING), (0, 0)), mode="edge")
        rgb[lm.y - PADDING : lm.y + lm.height + PADDING, lm.x - PADDING : lm.x + lm.width + PADDING] = block

    pixels = np.ones((atlas_height, atlas_width, 4), dtype=np.float32)
    pixels[:, :, :3] = rgb / 255.0
    white = ((PADDING + 1.0) / atlas_width, (PADDING + 1.0) / atlas_height)
    return Atlas(atlas_width, atlas_height, pixels.reshape(-1), faces, white)
