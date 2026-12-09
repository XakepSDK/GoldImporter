# SPDX-License-Identifier: GPL-3.0-or-later
"""The sky box: finding its six images and turning them into one panorama.

Pure Python plus numpy: nothing here needs Blender (loading the images does).

The worldspawn key "skyname" names six images in <mod>/gfx/env/: <name>ft, bk, lf, rt,
up and dn, as .tga (or .bmp). Their orientation was measured on the skies of Half-Life
and Counter-Strike (city1, des, night: the edges of neighbouring images match to within
a few percent, against 10 to 15 percent for any other pairing):

* the four sides are upright pictures; turning right from ft one sees lf, then bk, then rt;
* up is seen from below with its right edge against ft's top and its top edge against lf's;
* dn is seen from above with its right edge against ft's bottom and its top edge against rt's.

Which way ft faces in the map is not documented anywhere reachable here. The sun of the
des sky (de_dust2) lies 116 degrees clockwise of ft, 70 degrees up; de_dust2's
light_environment puts it 137 degrees clockwise of +X, 60 degrees up. So ft faces +X
(21 degrees off; the next quarter turn would be 69 degrees off). Half-Life's desert sky
fits its maps' suns less well (64 degrees off), so this is the best fit, not a certainty.
"""

from __future__ import annotations

import numpy as np

from .gamefiles import find_file

SIDES = ("ft", "bk", "lf", "rt", "up", "dn")
EXTENSIONS = (".tga", ".bmp")
# Used by the engine when worldspawn has no "skyname".
DEFAULT_SKY = "desert"

# Where each side image looks (map axes, Z up) and its right-hand direction.
_SIDE_AXES = {
    "ft": ((1.0, 0.0, 0.0), (0.0, -1.0, 0.0)),
    "lf": ((0.0, -1.0, 0.0), (-1.0, 0.0, 0.0)),
    "bk": ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "rt": ((0.0, 1.0, 0.0), (1.0, 0.0, 0.0)),
}


def sky_name(worldspawn: dict[str, str]) -> str:
    return worldspawn.get("skyname", "").strip() or DEFAULT_SKY


def find_sky(folders: list[str], name: str) -> dict[str, str] | None:
    """Paths of the six images of sky ``name``, or None when any is missing."""
    paths = {}
    for side in SIDES:
        for extension in EXTENSIONS:
            path = find_file(folders, f"gfx/env/{name}{side}{extension}")
            if path:
                paths[side] = path
                break
        else:
            return None
    return paths


def face_uv(direction: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For unit directions (N, 3): the side each one sees (index in SIDES) and where on
    it, u from the image's left edge and v from its top edge, both 0 to 1."""
    x, y, z = direction[:, 0], direction[:, 1], direction[:, 2]
    ax, ay, az = np.abs(x), np.abs(y), np.abs(z)
    side = np.empty(len(direction), dtype=np.int32)
    u = np.empty(len(direction))
    v = np.empty(len(direction))
    vertical = (az >= ax) & (az >= ay)
    for name, (look, right) in _SIDE_AXES.items():
        look, right = np.asarray(look), np.asarray(right)
        depth = direction @ look
        mask = ~vertical & (depth > 0) & (depth >= np.abs(direction @ right))
        side[mask] = SIDES.index(name)
        d = depth[mask]
        u[mask] = ((direction[mask] @ right) / d + 1.0) / 2.0
        v[mask] = (1.0 - z[mask] / d) / 2.0
    up = vertical & (z > 0)
    side[up] = SIDES.index("up")
    u[up] = (x[up] / z[up] + 1.0) / 2.0
    v[up] = (y[up] / z[up] + 1.0) / 2.0
    down = vertical & (z <= 0)
    depth = np.maximum(-z[down], 1e-12)
    side[down] = SIDES.index("dn")
    u[down] = (x[down] / depth + 1.0) / 2.0
    v[down] = (-y[down] / depth + 1.0) / 2.0
    return side, np.clip(u, 0.0, 1.0), np.clip(v, 0.0, 1.0)


def equirectangular_directions(width: int, height: int) -> np.ndarray:
    """The direction of each pixel of a Blender environment image, rows bottom-up.

    Blender's equirectangular mapping: u = 0.5 - atan2(y, x) / 2pi, v = 0.5 + latitude / pi.
    """
    u = (np.arange(width) + 0.5) / width
    v = (np.arange(height) + 0.5) / height
    longitude = (0.5 - u) * 2.0 * np.pi
    latitude = (v - 0.5) * np.pi
    lon, lat = np.meshgrid(longitude, latitude)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1).reshape(-1, 3)


def _sample(image: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Bilinear samples of ``image`` (rows top-down, (H, W, C)) at u, v in 0..1."""
    height, width = image.shape[:2]
    x = np.clip(u * width - 0.5, 0.0, width - 1.0)
    y = np.clip(v * height - 0.5, 0.0, height - 1.0)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    top = image[y0, x0] * (1 - fx) + image[y0, x1] * fx
    bottom = image[y1, x0] * (1 - fx) + image[y1, x1] * fx
    return top * (1 - fy) + bottom * fy


def bake_equirectangular(faces: dict[str, np.ndarray], width: int = 2048) -> np.ndarray:
    """A width x width/2 panorama of the six images (each (H, W, C), rows top-down).

    Returns (height, width, C) float32 with rows bottom-up, as Blender stores images.
    """
    height = width // 2
    directions = equirectangular_directions(width, height)
    side, u, v = face_uv(directions)
    channels = next(iter(faces.values())).shape[2]
    out = np.zeros((len(directions), channels), dtype=np.float32)
    for index, name in enumerate(SIDES):
        mask = side == index
        if mask.any():
            out[mask] = _sample(faces[name].astype(np.float32), u[mask], v[mask])
    return out.reshape(height, width, channels)
