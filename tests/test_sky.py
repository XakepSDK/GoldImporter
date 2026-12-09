"""The sky box: finding its images and baking them into a panorama."""

import os

import numpy as np
import pytest

from goldimporter import gamefiles
from goldimporter.sky import (
    DEFAULT_SKY,
    SIDES,
    _sample,
    bake_equirectangular,
    equirectangular_directions,
    face_uv,
    find_sky,
    sky_name,
)

GOLDSRC_DIR = os.environ.get("GOLDSRC_DIR", "")

# The measured orientation, written out independently of the code: for each image, the
# direction of its centre, and the directions its u (left to right) and v (top to bottom)
# run along. Map axes, Z up.
LAYOUT = {
    "ft": ((1, 0, 0), (0, -1, 0), (0, 0, -1)),
    "lf": ((0, -1, 0), (-1, 0, 0), (0, 0, -1)),
    "bk": ((-1, 0, 0), (0, 1, 0), (0, 0, -1)),
    "rt": ((0, 1, 0), (1, 0, 0), (0, 0, -1)),
    "up": ((0, 0, 1), (1, 0, 0), (0, 1, 0)),
    "dn": ((0, 0, -1), (1, 0, 0), (0, -1, 0)),
}


def _direction(side, u, v):
    centre, along_u, along_v = (np.array(a, float) for a in LAYOUT[side])
    d = centre + (2 * u - 1) * along_u + (2 * v - 1) * along_v
    return d / np.linalg.norm(d)


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("u, v", [(0.5, 0.5), (0.1, 0.2), (0.9, 0.3), (0.25, 0.95)])
def test_face_uv_follows_the_measured_layout(side, u, v):
    found, fu, fv = face_uv(_direction(side, u, v)[None, :])
    assert SIDES[found[0]] == side
    assert (fu[0], fv[0]) == pytest.approx((u, v))


def test_the_sides_turn_right_from_ft_to_lf():
    # Looking along +X (ft), the right-hand side (-Y) is lf.
    side, u, _v = face_uv(np.array([[1.0, -0.999, 0.0], [0.999, -1.0, 0.0]]))
    assert [SIDES[s] for s in side] == ["ft", "lf"]
    assert u[0] == pytest.approx(1, abs=1e-3) and u[1] == pytest.approx(0, abs=1e-3)


def test_equirectangular_directions_follow_blender():
    # Blender's environment images: the middle column looks along +X, the left quarter
    # along -Y... u = 0.5 - atan2(y, x) / 2 pi; the top row looks up.
    width, height = 8, 4
    directions = equirectangular_directions(width, height).reshape(height, width, 3)
    middle = directions[1:3, 3:5].mean(axis=(0, 1))
    assert middle / np.linalg.norm(middle) == pytest.approx((1, 0, 0), abs=1e-6)
    quarter = directions[1:3, 1:3].mean(axis=(0, 1))
    assert quarter / np.linalg.norm(quarter) == pytest.approx((0, 1, 0), abs=1e-6)
    assert directions[-1, :, 2].min() > 0.9 and directions[0, :, 2].max() < -0.9


def test_bake_reproduces_a_smooth_sky():
    """Images made from a smooth function of the direction bake back to that function."""
    size = 64

    def colour(d):
        return np.stack([0.5 + 0.5 * d[..., 0], 0.5 + 0.5 * d[..., 1], 0.5 + 0.5 * d[..., 2]], axis=-1)

    faces = {}
    centres = (np.arange(size) + 0.5) / size
    for side in SIDES:
        grid = np.array([[_direction(side, u, v) for u in centres] for v in centres])
        faces[side] = colour(grid).astype(np.float32)
    width = 256
    baked = bake_equirectangular(faces, width)
    assert baked.shape == (width // 2, width, 3)
    expected = colour(equirectangular_directions(width, width // 2)).reshape(baked.shape)
    assert np.abs(baked - expected).max() < 0.03


def test_bilinear_sample():
    image = np.array([[[0.0], [1.0]], [[2.0], [3.0]]])
    assert _sample(image, np.array([0.5]), np.array([0.5]))[0, 0] == pytest.approx(1.5)
    assert _sample(image, np.array([0.0]), np.array([0.0]))[0, 0] == pytest.approx(0.0)


def test_sky_name():
    assert sky_name({"skyname": "des"}) == "des"
    assert sky_name({"skyname": " "}) == DEFAULT_SKY == "desert"
    assert sky_name({}) == "desert"


def _touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as file:
        file.write(b"x")


def test_find_sky_ignores_case_and_prefers_the_mod(tmp_path):
    game = tmp_path / "game"
    for side in SIDES:
        _touch(str(game / "mod" / "gfx" / "env" / f"Des{side.upper()}.tga"))
        _touch(str(game / "valve" / "gfx" / "env" / f"des{side}.tga"))
    os.makedirs(game / "mod" / "maps")
    folders = gamefiles.mod_folders(str(game / "mod" / "maps" / "x.bsp"))
    paths = find_sky(folders, "des")
    assert set(paths) == set(SIDES)
    assert all(os.sep + "mod" + os.sep in p for p in paths.values())
    assert os.path.basename(paths["ft"]) == "DesFT.tga"


def test_find_sky_falls_back_to_bmp_and_valve(tmp_path):
    game = tmp_path / "game"
    for side in SIDES:
        _touch(str(game / "valve" / "gfx" / "env" / f"night{side}.bmp"))
    os.makedirs(game / "cstrike" / "maps")
    folders = gamefiles.mod_folders(str(game / "cstrike" / "maps" / "x.bsp"))
    paths = find_sky(folders, "night")
    assert paths["up"].endswith(os.path.join("valve", "gfx", "env", "nightup.bmp"))
    os.remove(paths["dn"])
    assert find_sky(folders, "night") is None


def _load_tga(path):
    """Uncompressed or run-length TGA (24 or 32 bits) to RGB floats, rows top-down."""
    with open(path, "rb") as file:
        data = file.read()
    id_length, _map_type, kind = data[0], data[1], data[2]
    width, height, depth, descriptor = (
        int.from_bytes(data[12:14], "little"),
        int.from_bytes(data[14:16], "little"),
        data[16],
        data[17],
    )
    channels = depth // 8
    at = 18 + id_length
    if kind == 2:
        pixels = np.frombuffer(data, np.uint8, width * height * channels, at)
    elif kind == 10:
        out = bytearray()
        while len(out) < width * height * channels:
            packet = data[at]
            at += 1
            count = (packet & 0x7F) + 1
            if packet & 0x80:
                out += data[at : at + channels] * count
                at += channels
            else:
                out += data[at : at + channels * count]
                at += channels * count
        pixels = np.frombuffer(bytes(out), np.uint8)
    else:
        pytest.skip(f"TGA type {kind}")
    image = pixels.reshape(height, width, channels)[:, :, 2::-1] / 255.0
    return image if descriptor & 0x20 else image[::-1]


def _seam_errors(faces):
    """For each of the cube's 12 edges: how much the colours just either side differ."""
    axes = np.eye(3)
    t = np.linspace(-0.95, 0.95, 64)
    eps = 0.004  # half a pixel of a 256-pixel image
    errors = []
    for i in range(3):
        for j in range(i + 1, 3):
            k = 3 - i - j
            for a in (-1, 1):
                for b in (-1, 1):
                    colours = []
                    for one, two in ((1 + eps, 1 - eps), (1 - eps, 1 + eps)):
                        points = (a * one * axes[i] + b * two * axes[j])[None] + t[:, None] * axes[k]
                        side, u, v = face_uv(points / np.linalg.norm(points, axis=1, keepdims=True))
                        colours.append(
                            np.array(
                                [_sample(faces[SIDES[s]], u[n : n + 1], v[n : n + 1])[0] for n, s in enumerate(side)]
                            )
                        )
                    errors.append(float(np.abs(colours[0] - colours[1]).mean()))
    return errors


@pytest.mark.original
@pytest.mark.skipif(not os.path.isdir(GOLDSRC_DIR), reason="set GOLDSRC_DIR to a Half-Life folder")
@pytest.mark.parametrize("folder, name", [("cstrike", "Des"), ("cstrike", "city1"), ("valve", "night")])
def test_real_skies_join_at_every_edge(folder, name):
    """Directions just either side of each edge of the cube see nearly the same colour,
    and far more so than with the left and right images swapped."""
    paths = find_sky([os.path.join(GOLDSRC_DIR, folder)], name)
    if paths is None or not all(p.lower().endswith(".tga") for p in paths.values()):
        pytest.skip(f"{name} sky not in {folder}")
    faces = {side: _load_tga(path) for side, path in paths.items()}
    errors = _seam_errors(faces)
    swapped = _seam_errors({**faces, "lf": faces["rt"], "rt": faces["lf"]})
    # Measured: 0.026 (Des), 0.037 (city1), 0.020 (night) on average; with lf and rt
    # swapped 0.11, 0.11 and 0.05. (city1's own lf and up differ by 0.1 along their edge.)
    assert np.mean(errors) < 0.05, errors
    assert np.mean(errors) < 0.5 * np.mean(swapped)
