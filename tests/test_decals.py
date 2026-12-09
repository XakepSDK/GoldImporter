"""Decal textures and where decals lie on the synthetic test map."""

import goldsrc_fixture as fx
import numpy as np
import pytest

from goldimporter.bsp import parse_bsp
from goldimporter.decals import SEARCH_DISTANCE, SURFACE_OFFSET, Surfaces, decode_decal


def test_decode_decal_index_is_opacity_and_colour_255_is_the_colour():
    texture = fx.decal_texture("{scorch", 16, 8, tint=(200, 30, 10))
    width, height, pixels = decode_decal(fx.miptex_block(texture))
    assert (width, height) == (16, 8)
    rgba = pixels.reshape(8, 16, 4)
    np.testing.assert_allclose(rgba[:, :, :3], np.broadcast_to(np.array([200, 30, 10]) / 255, (8, 16, 3)), atol=1e-6)
    for x, y in [(0, 0), (3, 5), (15, 7)]:
        # Blender rows are bottom-up: the miptex's row y is row 7 - y.
        assert rgba[7 - y, x, 3] == pytest.approx(min(16 * x + y, 255) / 255)


def _surfaces(models=None):
    bsp = parse_bsp(fx.make_map())
    return Surfaces(bsp, models if models is not None else {0: (0.0, 0.0, 0.0)}, {"sky"})


def _normal(points):
    a, b, c = (np.array(p) for p in points[:3])
    n = np.cross(b - a, c - a)
    return n / np.linalg.norm(n)


def test_nearest_face():
    surfaces = _surfaces()
    number, distance, spot = surfaces.nearest((10, 20, 3))
    assert surfaces.faces[number] == fx.FACE_FLOOR
    assert distance == pytest.approx(3)
    np.testing.assert_allclose(spot, (10, 20, 0))
    # Off the edge of a face: the nearest point of its edge.
    number, distance, spot = surfaces.nearest((-32 + 5, 40, 30))
    assert surfaces.faces[number] == fx.FACE_FENCE
    assert distance == pytest.approx((5**2 + 8**2) ** 0.5)
    np.testing.assert_allclose(spot, (-32, 32, 30))


def test_sky_and_special_faces_are_not_surfaces():
    surfaces = _surfaces()
    number, _distance, _spot = surfaces.nearest((0, 0, 127))
    assert surfaces.faces[number] != fx.FACE_SKY


def test_decal_on_the_floor():
    surfaces = _surfaces()
    pieces = surfaces.place((10, 20, 1), 16, 8)
    assert len(pieces) == 1
    piece = pieces[0]
    assert piece.face == fx.FACE_FLOOR and piece.model == 0
    points = np.array(piece.points)
    assert np.allclose(points[:, 2], SURFACE_OFFSET)
    assert (points[:, 0].min(), points[:, 0].max()) == pytest.approx((2, 18))
    assert (points[:, 1].min(), points[:, 1].max()) == pytest.approx((16, 24))
    # It faces up, as the floor does.
    np.testing.assert_allclose(_normal(piece.points), (0, 0, 1), atol=1e-9)
    # The floor's s axis is +x and its t axis -y: the decal's u grows with x, and its
    # rows go down the image as t grows, so v grows with y.
    for (x, y, _z), (u, v) in zip(piece.points, piece.uvs, strict=True):
        assert u == pytest.approx(0.5 + (x - 10) / 16)
        assert v == pytest.approx(0.5 + (y - 20) / 8)
    # The floor's own texture coordinates, for its lightmap.
    for (x, y, _z), (s, t) in zip(piece.points, piece.st, strict=True):
        assert (s, t) == pytest.approx((x, -y))


def test_decal_on_a_wall_keeps_the_texture_upright():
    surfaces = _surfaces()
    # The north wall (y = 128) has s = +x and t = -z: up the wall is up the image.
    (piece,) = surfaces.place((0, 126, 64), 32, 16)
    assert piece.face == fx.FACE_NORTH
    np.testing.assert_allclose(_normal(piece.points), (0, -1, 0), atol=1e-9)
    for (x, y, z), (u, v) in zip(piece.points, piece.uvs, strict=True):
        assert y == pytest.approx(128 - SURFACE_OFFSET)
        assert u == pytest.approx(0.5 + x / 32)
        assert v == pytest.approx(0.5 + (z - 64) / 16)


def test_decal_is_clipped_to_its_face():
    surfaces = _surfaces()
    # Near the floor's corner: the part beyond the walls is cut off, not bent onto them.
    pieces = surfaces.place((124, 124, 0), 32, 32)
    assert [p.face for p in pieces] == [fx.FACE_FLOOR]
    points = np.array(pieces[0].points)
    assert points[:, 0].max() == pytest.approx(128) and points[:, 1].max() == pytest.approx(128)
    assert points[:, 0].min() == pytest.approx(108) and points[:, 1].min() == pytest.approx(108)
    for (x, y, _z), (u, v) in zip(pieces[0].points, pieces[0].uvs, strict=True):
        assert (u, v) == pytest.approx((0.5 + (x - 124) / 32, 0.5 + (y - 124) / 32))


def test_decal_spreads_over_faces_in_one_plane():
    # Two floor tiles side by side, as a compiler splits a big floor.
    tile = dict(texture=0, s=(1, 0, 0), t=(0, -1, 0))
    model = fx.Model(
        [
            fx.Poly([(-64, -64, 0), (0, -64, 0), (0, 64, 0), (-64, 64, 0)], **tile),
            fx.Poly([(0, -64, 0), (64, -64, 0), (64, 64, 0), (0, 64, 0)], **tile),
        ]
    )
    bsp = parse_bsp(fx.build_bsp([{"classname": "worldspawn"}], [fx.FLOOR], [model]))
    pieces = Surfaces(bsp, {0: (0, 0, 0)}, set()).place((-4, 0, 2), 16, 16)
    assert sorted(p.face for p in pieces) == [0, 1]
    widths = sorted(np.ptp(np.array(p.points)[:, 0]) for p in pieces)
    assert widths == pytest.approx([4, 12])


def test_no_surface_near_enough():
    surfaces = _surfaces({1: (0.0, 0.0, 0.0)})  # the door cube alone, its top at z = 8
    assert surfaces.place((0, 0, 8 + SEARCH_DISTANCE + 1), 4, 4) == []
    assert len(surfaces.place((0, 0, 8 + SEARCH_DISTANCE - 1), 4, 4)) == 1


def test_brush_entity_faces_are_moved_to_their_origin():
    # The door cube (model 1) is stored around (0, 0, 0) and placed at its origin.
    surfaces = _surfaces({1: fx.DOOR_ORIGIN})
    ox, oy, oz = fx.DOOR_ORIGIN
    (piece,) = surfaces.place((ox, oy, oz + 9), 4, 4)
    assert piece.model == 1
    assert np.array(piece.points)[:, 2] == pytest.approx(oz + 8 + SURFACE_OFFSET)


def test_no_faces():
    surfaces = Surfaces(parse_bsp(fx.make_map()), {}, set())
    assert surfaces.nearest((0, 0, 0)) is None
    assert surfaces.place((0, 0, 0), 8, 8) == []
