"""goldimporter.lightmap: packing the baked lightmaps into one atlas."""

import goldsrc_fixture as fx
import numpy as np
import pytest

from goldimporter import bsp, lightmap


@pytest.fixture(scope="module")
def parsed():
    return bsp.parse_bsp(fx.make_map())


@pytest.fixture(scope="module")
def atlas(parsed):
    return lightmap.build_atlas(parsed, parsed.lighting)


def _polys():
    return fx.room_model().polys + fx.cube_model().polys


def test_face_extents_match_the_stored_sizes(parsed):
    for index, poly in enumerate(_polys()):
        if poly.lit:
            lm = lightmap.face_extents(parsed, parsed.faces[index])
            assert (lm.min_s, lm.min_t, lm.width, lm.height) == fx.luxel_grid(poly)


def test_every_lit_face_is_placed(parsed, atlas):
    lit = {i for i, poly in enumerate(_polys()) if poly.lit}
    assert fx.FACE_SKY not in lit
    assert set(atlas.faces) == lit
    assert atlas.width & (atlas.width - 1) == 0 and atlas.height & (atlas.height - 1) == 0
    assert atlas.pixels.shape == (atlas.width * atlas.height * 4,)


def _rectangles(atlas):
    """Every block in the atlas with its padding, the white block included."""
    p = lightmap.PADDING
    rects = [(0, 0, 2 + 2 * p, 2 + 2 * p)]
    for lm in atlas.faces.values():
        rects.append((lm.x - p, lm.y - p, lm.width + 2 * p, lm.height + 2 * p))
    return rects


def test_blocks_do_not_overlap_and_stay_inside(atlas):
    used = np.zeros((atlas.height, atlas.width), dtype=np.int32)
    for x, y, w, h in _rectangles(atlas):
        assert x >= 0 and y >= 0 and x + w <= atlas.width and y + h <= atlas.height
        used[y : y + h, x : x + w] += 1
    assert used.max() == 1


def _pixel(atlas, u, v):
    image = atlas.pixels.reshape(atlas.height, atlas.width, 4)
    return image[int(v * atlas.height), int(u * atlas.width)]


def test_luxels_land_where_uv_points(parsed, atlas):
    checked = 0
    for index, lm in atlas.faces.items():
        for j in range(lm.height):
            for i in range(lm.width):
                s, t = (lm.min_s + i) * fx.LUXEL, (lm.min_t + j) * fx.LUXEL
                expected = np.array(fx.luxel_value(index, i, j)) / 255
                np.testing.assert_allclose(_pixel(atlas, *atlas.uv(index, s, t))[:3], expected, atol=1e-6)
                checked += 1
    assert checked == len(parsed.lighting) // 3


def test_padding_repeats_edge_luxels(atlas):
    image = atlas.pixels.reshape(atlas.height, atlas.width, 4)
    lm = atlas.faces[fx.FACE_FLOOR]
    np.testing.assert_array_equal(image[lm.y - 1, lm.x - 1], image[lm.y, lm.x])
    np.testing.assert_array_equal(image[lm.y + lm.height, lm.x + 3], image[lm.y + lm.height - 1, lm.x + 3])


def test_unlit_faces_map_to_white(atlas):
    assert atlas.uv(fx.FACE_SKY, 0, 0) == atlas.white
    np.testing.assert_allclose(_pixel(atlas, *atlas.white), [188 / 255, 188 / 255, 188 / 255, 1])


def test_only_the_wanted_faces(parsed):
    atlas = lightmap.build_atlas(parsed, parsed.lighting, [fx.FACE_FLOOR, fx.FACE_SKY])
    assert set(atlas.faces) == {fx.FACE_FLOOR}


def test_no_lighting():
    parsed = bsp.parse_bsp(fx.make_map())
    assert lightmap.build_atlas(parsed, b"") is None


def test_several_light_styles():
    """A face with two styles stores two maps one after the other; only the first is used."""
    parsed = bsp.parse_bsp(fx.make_map())
    face = parsed.faces[fx.FACE_FLOOR]
    size = 17 * 17 * 3
    face.styles = (0, 32, 255, 255)
    lighting = parsed.lighting[:size] + bytes(size) + parsed.lighting[size:]
    for other in parsed.faces[fx.FACE_FLOOR + 1 :]:
        if other.light_offset >= 0:
            other.light_offset += size
    atlas = lightmap.build_atlas(parsed, lighting)
    lm = atlas.faces[fx.FACE_FLOOR]
    assert (lm.width, lm.height) == (17, 17)
    expected = np.array(fx.luxel_value(fx.FACE_FLOOR, 2, 3)) / 255
    uv = atlas.uv(fx.FACE_FLOOR, (lm.min_s + 2) * 16, (lm.min_t + 3) * 16)
    np.testing.assert_allclose(_pixel(atlas, *uv)[:3], expected, atol=1e-6)


def test_a_long_face_in_a_small_map():
    # One face 2048 units long with a 1:1 texture scale: 129 x 2 luxels.
    long_face = fx.Poly([(0, 0, 0), (2048, 0, 0), (2048, 16, 0), (0, 16, 0)], 0, (1, 0, 0), (0, -1, 0))
    parsed = bsp.parse_bsp(fx.build_bsp([{"classname": "worldspawn"}], [fx.FLOOR], [fx.Model([long_face])]))
    atlas = lightmap.build_atlas(parsed, parsed.lighting)
    assert atlas.faces[0].width == 129
