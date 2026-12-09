"""goldimporter.wad: WAD3 archives and miptex decoding."""

import struct

import goldsrc_fixture as fx
import numpy as np
import pytest

from goldimporter import wad


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_wad_directory(tmp_path):
    archive = wad.Wad(_write(tmp_path, "test.wad", fx.make_wad()))
    assert archive.names() == ["wadwall"]
    assert "WadWall" in archive and "WADWALL" in archive and "wadwall" in archive
    assert "other" not in archive


def test_wad_read_is_case_insensitive(tmp_path):
    archive = wad.Wad(_write(tmp_path, "test.wad", fx.make_wad()))
    block = fx.miptex_block(fx.WADWALL)
    assert archive.read("WadWall") == block
    assert archive.read("WADWALL") == block
    assert archive.read("missing") is None


def test_wad_skips_non_miptex_and_compressed_entries(tmp_path):
    data = bytearray(fx.build_wad([fx.FLOOR, fx.WADWALL, fx.FENCE]))
    _magic, _count, directory = struct.unpack_from("<4sii", data)
    data[directory + 12] = 0x42  # first entry: a qpic, not a miptex
    data[directory + 32 + 13] = 1  # second entry: compressed
    archive = wad.Wad(_write(tmp_path, "mixed.wad", bytes(data)))
    assert archive.names() == ["{fence"]


@pytest.mark.parametrize(
    "data, message",
    [(b"WAD3", "too short"), (b"WAD2" + bytes(8), "not a WAD3 file"), (b"PK\x03\x04" + bytes(20), "not a WAD3 file")],
)
def test_bad_wads(tmp_path, data, message):
    with pytest.raises(wad.WadError, match=message):
        wad.Wad(_write(tmp_path, "bad.wad", data))


def _rgba(texture, x, y, palette_index=None):
    """The colour a decoded texture must have at column x, row y counted from the top."""
    index = texture.indices[y * texture.width + x] if palette_index is None else palette_index
    r, g, b = texture.palette[index]
    return [r / 255, g / 255, b / 255, 1.0]


def test_decode_palette_colours_and_rows_bottom_up():
    texture = fx.FLOOR
    width, height, pixels = wad.decode_miptex(fx.miptex_block(texture))
    assert (width, height) == (32, 32)
    assert pixels.dtype == np.float32 and pixels.shape == (32 * 32 * 4,)
    image = pixels.reshape(32, 32, 4)
    for x, y in [(0, 0), (5, 0), (31, 0), (0, 7), (13, 21), (31, 31)]:
        # Blender rows go bottom-up: the miptex's top row is the image's last.
        np.testing.assert_allclose(image[31 - y, x], _rgba(texture, x, y), atol=1e-6)


def test_decode_uses_the_textures_own_palette():
    a = fx.Texture("same", 16, 16, fx.pattern(16, 16), fx.make_palette(0))
    b = fx.Texture("same", 16, 16, fx.pattern(16, 16), fx.make_palette(100))
    _, _, pa = wad.decode_miptex(fx.miptex_block(a))
    _, _, pb = wad.decode_miptex(fx.miptex_block(b))
    assert not np.allclose(pa, pb)
    np.testing.assert_allclose(pb.reshape(16, 16, 4)[15, 3], _rgba(b, 3, 0), atol=1e-6)


def test_index_255_is_transparent_only_for_brace_names():
    block = fx.miptex_block(fx.FENCE)
    _, _, masked = wad.decode_miptex(block)  # the name in the block: "{fence"
    masked = masked.reshape(16, 16, 4)
    np.testing.assert_array_equal(masked[15, 0], [0, 0, 0, 0])  # (0, 0) is index 255
    np.testing.assert_allclose(masked[15, 1], _rgba(fx.FENCE, 1, 0), atol=1e-6)
    assert (masked[:, :, 3] == 0).sum() == sum(1 for i in fx.FENCE.indices if i == 255)

    # The same pixels under a name without "{": index 255 is just a colour (blue here).
    _, _, opaque = wad.decode_miptex(block, name="fence")
    opaque = opaque.reshape(16, 16, 4)
    np.testing.assert_allclose(opaque[15, 0], [0, 0, 1, 1])
    assert (opaque[:, :, 3] == 1).all()


def test_decode_name_argument_overrides_block_name():
    plain = fx.Texture("plain", 16, 16, fx.FENCE_INDICES)
    _, _, pixels = wad.decode_miptex(fx.miptex_block(plain), name="{plain")
    assert (pixels.reshape(-1, 4)[:, 3] == 0).any()


def test_decode_errors():
    with pytest.raises(wad.WadError, match="too short"):
        wad.decode_miptex(b"\0" * 10)
    with pytest.raises(wad.WadError, match="bad size or offsets"):
        wad.decode_miptex(fx.miptex_block(fx.SKY, with_pixels=False))  # header only: offsets 0, no pixels
    with pytest.raises(wad.WadError, match="bad size"):
        wad.decode_miptex(fx.miptex_block(fx.FLOOR)[:600])


def test_decode_short_palette_is_tolerated():
    block = fx.miptex_block(fx.FLOOR)
    cut = block[: len(block) - 2 - 3 * 200]  # only 56 palette colours left
    width, height, pixels = wad.decode_miptex(cut)
    assert (width, height) == (32, 32) and np.isfinite(pixels).all()
