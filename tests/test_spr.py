"""The GoldSrc sprite reader, on synthetic sprites and, with GOLDSRC_DIR, the game's own."""

import glob
import os

import goldsrc_fixture as fx
import numpy as np
import pytest

from goldimporter import spr

GOLDSRC_DIR = os.environ.get("GOLDSRC_DIR", "")

PALETTE = fx.make_palette(5)
# Index 0 top-left, then counting along the rows; 255 in the bottom-right corner.
INDICES = bytes(list(range(11)) + [255])


def test_header_and_first_frame():
    data = fx.build_spr(4, 3, INDICES, PALETTE, sprite_type=spr.ORIENTED, texture_format=spr.ALPHA_TEST, frames=3)
    sprite = spr.parse_spr(data)
    assert (sprite.type, sprite.texture_format, sprite.frame_count) == (spr.ORIENTED, spr.ALPHA_TEST, 3)
    frame = sprite.first_frame
    assert (frame.origin_x, frame.origin_y, frame.width, frame.height) == (-2, 1, 4, 3)
    assert frame.indices == INDICES
    assert sprite.palette.shape == (256, 3)
    assert tuple(sprite.palette[7]) == PALETTE[7]


def test_group_frames_give_their_first_picture():
    sprite = spr.parse_spr(fx.build_spr(4, 3, INDICES, PALETTE, frames=2, group=True, origin=(-1, 2)))
    frame = sprite.first_frame
    assert (frame.origin_x, frame.origin_y, frame.width, frame.height) == (-1, 2, 4, 3)
    assert frame.indices == INDICES


def _rgba(texture_format):
    sprite = spr.parse_spr(fx.build_spr(4, 3, INDICES, PALETTE, texture_format=texture_format))
    return sprite.rgba().reshape(3, 4, 4)


@pytest.mark.parametrize("texture_format", [spr.NORMAL, spr.ADDITIVE])
def test_opaque_colours(texture_format):
    rgba = _rgba(texture_format)
    # Rows are bottom-up: the sprite's top row is the last.
    np.testing.assert_allclose(rgba[2, 1, :3], np.array(PALETTE[1]) / 255, atol=1e-6)
    np.testing.assert_allclose(rgba[0, 3, :3], np.array(PALETTE[255]) / 255, atol=1e-6)
    assert (rgba[:, :, 3] == 1).all()


def test_alpha_test_keys_out_index_255():
    rgba = _rgba(spr.ALPHA_TEST)
    assert rgba[0, 3, 3] == 0 and (rgba[0, 3, :3] == 0).all()
    assert (rgba[:, :, 3] == 1).sum() == 11


def test_index_alpha_is_colour_255_with_the_index_as_opacity():
    rgba = _rgba(spr.INDEX_ALPHA)
    np.testing.assert_allclose(rgba[:, :, :3], np.broadcast_to(np.array(PALETTE[255]) / 255, (3, 4, 3)), atol=1e-6)
    assert rgba[2, 0, 3] == 0
    assert rgba[1, 2, 3] == pytest.approx(6 / 255)
    assert rgba[0, 3, 3] == 1


@pytest.mark.parametrize(
    "data, message",
    [
        (b"IDSP", "too short"),
        (b"IDPO" + bytes(60), "not a sprite"),
        (fx.build_spr(2, 2, bytes(4), PALETTE, version=1), "version 1"),
        (fx.build_spr(2, 2, bytes(4), PALETTE, frames=0), "no frames"),
        (fx.build_spr(4, 4, bytes(16), PALETTE)[:-3], "bad frame size"),
    ],
    ids=["short", "magic", "version", "no-frames", "truncated"],
)
def test_errors(data, message):
    with pytest.raises(spr.SprError, match=message):
        spr.parse_spr(data)


@pytest.mark.original
@pytest.mark.skipif(not os.path.isdir(GOLDSRC_DIR), reason="set GOLDSRC_DIR to a Half-Life folder")
def test_every_sprite_of_the_game_reads():
    paths = glob.glob(os.path.join(GOLDSRC_DIR, "*", "sprites", "*.spr"))
    if not paths:
        pytest.skip("no sprites in GOLDSRC_DIR")
    for path in paths:
        sprite = spr.read_spr(path)
        frame = sprite.first_frame
        assert frame.width > 0 and frame.height > 0, path
        assert sprite.rgba().size == frame.width * frame.height * 4
