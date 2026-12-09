# SPDX-License-Identifier: GPL-3.0-or-later
"""Decals: the infodecal entities' textures and where they lie on the map's surfaces.

Pure Python plus numpy: nothing here needs Blender.

A decal texture in decals.wad is a mask, not a picture (measured on the decals.wad of
Half-Life and of Counter-Strike): in nearly every texture, palette entries 0 to 254 are a
grey ramp (255 - i, or i in a few) that only previews the mask in a paint program, entry
255 holds the decal's one colour, and index 0, the most common, is the empty background.
So a texel's palette index is its opacity (0 clear, 255 opaque) and palette colour 255
is the colour of the whole decal.

An infodecal sticks its texture on the nearest surface, one texel per map unit, lined up
with that surface's texture axes. Here the decal's rectangle is clipped to every face that
lies in the same plane, so it does not hang over edges.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from .bsp import _MIPTEX, Bsp, c_string
from .lightmap import TEX_SPECIAL
from .wad import WadError

# Not measured: how far the engine looks for a surface. Every infodecal of the measured
# maps (cs_assault, cs_office, de_aztec, de_nuke, c1a1, c1a1a, c1a2, c2a5, stalkyard)
# but one lies within 64 units of a surface, nearly all on one.
SEARCH_DISTANCE = 64.0
# How far decals float in front of their surface, in map units.
SURFACE_OFFSET = 0.25
# Faces in one plane: normals this close (cosine) and planes this close (map units).
_COPLANAR_COS = 1.0 - 1e-4
_COPLANAR_DIST = 0.1


def decode_decal(block: bytes, name: str | None = None) -> tuple[int, int, np.ndarray]:
    """Decode the first mip level of a decals.wad texture to RGBA.

    Every texel has palette colour 255; its alpha is its palette index / 255.
    Returns (width, height, pixels): flat float32, rows bottom-up as Blender stores them.
    """
    if len(block) < _MIPTEX.size:
        raise WadError("miptex block too short")
    raw_name, width, height, *offsets = _MIPTEX.unpack_from(block)
    name = name if name is not None else c_string(raw_name)
    count = width * height
    if width <= 0 or height <= 0 or offsets[0] + count > len(block):
        raise WadError(f"decal {name!r}: bad size or offsets")
    indices = np.frombuffer(block, dtype=np.uint8, count=count, offset=offsets[0])
    palette_at = offsets[3] + (width // 8) * (height // 8)
    colour = np.zeros(3, dtype=np.float32)
    if palette_at + 2 <= len(block):
        (colours,) = struct.unpack_from("<H", block, palette_at)
        last = palette_at + 2 + 255 * 3
        if colours >= 256 and last + 3 <= len(block):
            colour = np.frombuffer(block, dtype=np.uint8, count=3, offset=last).astype(np.float32) / 255.0
    rgba = np.empty((count, 4), dtype=np.float32)
    rgba[:, :3] = colour
    rgba[:, 3] = indices / 255.0
    rgba = rgba.reshape(height, width, 4)[::-1]
    return width, height, np.ascontiguousarray(rgba).reshape(-1)


@dataclass
class DecalPiece:
    """The part of a decal lying on one face."""

    face: int  # index in the BSP's face lump
    model: int
    points: list[tuple[float, float, float]]  # map units, counter-clockwise from the front, offset
    uvs: list[tuple[float, float]]  # in the decal's texture
    st: list[tuple[float, float]]  # the face's own texture coordinates, for its lightmap


class Surfaces:
    """The faces decals can stick to, for finding the nearest one to a point.

    ``models`` maps each model index to the offset of its faces (a brush entity built
    around an origin brush is stored around (0, 0, 0) and placed at its "origin").
    """

    def __init__(self, bsp: Bsp, models: dict[int, tuple[float, float, float]], skipped_textures: set[str]):
        self.bsp = bsp
        faces, owners, polygons = [], [], []
        for model_index, offset in models.items():
            model = bsp.models[model_index]
            for face_index in range(model.first_face, model.first_face + model.num_faces):
                face = bsp.faces[face_index]
                if face.texinfo >= len(bsp.texinfos):
                    continue
                texinfo = bsp.texinfos[face.texinfo]
                if texinfo.flags & TEX_SPECIAL:
                    continue
                texture = bsp.textures[texinfo.texture] if 0 <= texinfo.texture < len(bsp.textures) else None
                if texture is not None and texture.name.lower() in skipped_textures:
                    continue
                # Counter-clockwise seen from the front.
                indices = bsp.face_vertex_indices(face)[::-1]
                if len(indices) < 3:
                    continue
                points = np.asarray([bsp.vertices[i] for i in indices], dtype=np.float64) + np.asarray(offset)
                faces.append(face_index)
                owners.append(model_index)
                polygons.append(points)
        self.faces = faces
        self.models = owners
        self.polygons = polygons
        if not polygons:
            self.normals = np.zeros((0, 3))
            self.dists = np.zeros(0)
            return
        normals = np.array([_newell(p) for p in polygons])
        self.normals = normals
        self.dists = np.array([n @ p.mean(axis=0) for n, p in zip(normals, polygons, strict=True)])
        # Every edge, grouped by face.
        self._starts = np.concatenate(polygons)
        self._ends = np.concatenate([np.roll(p, -1, axis=0) for p in polygons])
        counts = np.array([len(p) for p in polygons])
        self._edge_face = np.repeat(np.arange(len(polygons)), counts)
        self._first_edge = np.concatenate([[0], np.cumsum(counts)[:-1]])

    def nearest(self, point) -> tuple[int, float, np.ndarray] | None:
        """(surface number, distance, nearest point) of the face nearest to ``point``."""
        if not self.polygons:
            return None
        p = np.asarray(point, dtype=np.float64)
        n = self.normals
        heights = n @ p - self.dists
        projected = p - heights[:, None] * n
        # Inside a face: on the inner side of each of its edges.
        a, b = self._starts, self._ends
        edge = b - a
        q = projected[self._edge_face]
        side = np.einsum("ij,ij->i", np.cross(edge, q - a), n[self._edge_face])
        inside = np.minimum.reduceat(side, self._first_edge) >= -1e-6
        # Otherwise the nearest point of its edges.
        lengths = np.einsum("ij,ij->i", edge, edge)
        t = np.clip(np.einsum("ij,ij->i", p - a, edge) / np.where(lengths > 0, lengths, 1.0), 0.0, 1.0)
        closest = a + t[:, None] * edge
        edge_dist = np.linalg.norm(p - closest, axis=1)
        nearest_edge = np.minimum.reduceat(edge_dist, self._first_edge)
        distance = np.where(inside, np.abs(heights), nearest_edge)
        best = int(np.argmin(distance))
        if inside[best]:
            spot = projected[best]
        else:
            first = self._first_edge[best]
            count = len(self.polygons[best])
            spot = closest[first + int(np.argmin(edge_dist[first : first + count]))]
        return best, float(distance[best]), spot

    def place(
        self, origin, width: float, height: float, search: float = SEARCH_DISTANCE, offset: float = SURFACE_OFFSET
    ) -> list[DecalPiece]:
        """The pieces of a ``width`` by ``height`` decal centred on the surface nearest ``origin``."""
        found = self.nearest(origin)
        if found is None or found[1] > search:
            return []
        number, _distance, centre = found
        normal = self.normals[number]
        texinfo = self.bsp.texinfos[self.bsp.faces[self.faces[number]].texinfo]
        s_axis, t_axis = _plane_axes(normal, np.asarray(texinfo.s, float), np.asarray(texinfo.t, float))
        half_w, half_h = width / 2.0, height / 2.0
        rectangle = [(-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h)]
        same_plane = (self.normals @ normal > _COPLANAR_COS) & (
            np.abs(self.dists - self.dists[number]) < _COPLANAR_DIST
        )
        pieces = []
        for other in np.flatnonzero(same_plane):
            relative = self.polygons[other] - centre
            flat = [(float(v @ s_axis), float(v @ t_axis)) for v in relative]
            xs, ys = zip(*flat, strict=True)
            if max(xs) <= -half_w or min(xs) >= half_w or max(ys) <= -half_h or min(ys) >= half_h:
                continue
            # Clip in the rectangle's winding, and give the piece back the face's own.
            mirrored = (_area(flat) > 0) != (_area(rectangle) > 0)
            clipped = _clip(flat[::-1] if mirrored else flat, rectangle)
            if mirrored:
                clipped = clipped[::-1]
            if len(clipped) < 3:
                continue
            face_index = self.faces[other]
            face_texinfo = self.bsp.texinfos[self.bsp.faces[face_index].texinfo]
            points, uvs, st = [], [], []
            for x, y in clipped:
                on_surface = centre + x * s_axis + y * t_axis
                lifted = on_surface + offset * normal
                points.append(tuple(float(c) for c in lifted))
                # Texture rows go down as t grows, as for the world's textures.
                uvs.append((0.5 + x / width, 0.5 - y / height))
                st.append(
                    (
                        float(on_surface @ face_texinfo.s) + face_texinfo.s_offset,
                        float(on_surface @ face_texinfo.t) + face_texinfo.t_offset,
                    )
                )
            pieces.append(DecalPiece(face_index, self.models[other], points, uvs, st))
        return pieces


def _newell(points: np.ndarray) -> np.ndarray:
    following = np.roll(points, -1, axis=0)
    normal = np.array(
        [
            np.sum((points[:, 1] - following[:, 1]) * (points[:, 2] + following[:, 2])),
            np.sum((points[:, 2] - following[:, 2]) * (points[:, 0] + following[:, 0])),
            np.sum((points[:, 0] - following[:, 0]) * (points[:, 1] + following[:, 1])),
        ]
    )
    length = np.linalg.norm(normal)
    return normal / length if length > 0 else np.array([0.0, 0.0, 1.0])


def _plane_axes(normal: np.ndarray, s: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unit vectors in the plane along the face's texture axes s and t."""
    s_axis = s - (s @ normal) * normal
    if np.linalg.norm(s_axis) < 1e-6:
        s_axis = np.cross(normal, [0.0, 0.0, 1.0] if abs(normal[2]) < 0.9 else [1.0, 0.0, 0.0])
    s_axis /= np.linalg.norm(s_axis)
    t_axis = t - (t @ normal) * normal - (t @ s_axis) * s_axis
    if np.linalg.norm(t_axis) < 1e-6:
        t_axis = -np.cross(normal, s_axis)
    t_axis /= np.linalg.norm(t_axis)
    return s_axis, t_axis


def _area(polygon) -> float:
    return 0.5 * sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1], strict=True))


def _clip(polygon, window):
    """Sutherland-Hodgman: the part of ``polygon`` inside the convex ``window``.

    Both wind the same way; the result keeps the polygon's winding.
    """
    orientation = 1.0 if _area(window) > 0 else -1.0
    output = list(polygon)
    for (x0, y0), (x1, y1) in zip(window, window[1:] + window[:1], strict=True):
        if not output:
            break

        def inside(p, x0=x0, y0=y0, x1=x1, y1=y1):
            return orientation * ((x1 - x0) * (p[1] - y0) - (y1 - y0) * (p[0] - x0)) >= -1e-9

        def cross_point(p, q, x0=x0, y0=y0, x1=x1, y1=y1):
            dp = (x1 - x0) * (p[1] - y0) - (y1 - y0) * (p[0] - x0)
            dq = (x1 - x0) * (q[1] - y0) - (y1 - y0) * (q[0] - x0)
            k = dp / (dp - dq)
            return (p[0] + k * (q[0] - p[0]), p[1] + k * (q[1] - p[1]))

        result = []
        for i, current in enumerate(output):
            previous = output[i - 1]
            if inside(current):
                if not inside(previous):
                    result.append(cross_point(previous, current))
                result.append(current)
            elif inside(previous):
                result.append(cross_point(previous, current))
        output = result
    # Drop repeated points left where the polygon touches the window.
    cleaned = []
    for p in output:
        if not cleaned or abs(p[0] - cleaned[-1][0]) > 1e-7 or abs(p[1] - cleaned[-1][1]) > 1e-7:
            cleaned.append(p)
    if len(cleaned) > 1 and abs(cleaned[0][0] - cleaned[-1][0]) < 1e-7 and abs(cleaned[0][1] - cleaned[-1][1]) < 1e-7:
        cleaned.pop()
    return cleaned
