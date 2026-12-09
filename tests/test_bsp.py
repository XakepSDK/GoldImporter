"""goldimporter.bsp: the BSP v30 reader and the entity lump parser."""

import struct

import goldsrc_fixture as fx
import pytest

from goldimporter import bsp


@pytest.fixture(scope="module")
def parsed() -> bsp.Bsp:
    return bsp.parse_bsp(fx.make_map())


def test_counts(parsed):
    assert parsed.version == 30
    assert len(parsed.faces) == fx.WORLD_FACES + fx.DOOR_FACES
    assert len(parsed.texinfos) == len(parsed.faces)
    assert len(parsed.models) == 2
    assert (parsed.models[0].first_face, parsed.models[0].num_faces) == (0, fx.WORLD_FACES)
    assert (parsed.models[1].first_face, parsed.models[1].num_faces) == (fx.DOOR_FIRST_FACE, fx.DOOR_FACES)
    # 8 room corners, 4 fence corners, 8 door corners
    assert len(parsed.vertices) == 20
    assert len(parsed.entities) == 7


def test_model_bounds(parsed):
    world, door = parsed.models
    assert world.mins == (-128.0, -128.0, 0.0) and world.maxs == (128.0, 128.0, 128.0)
    # The door's geometry is stored around its origin.
    assert door.mins == (-8.0, -8.0, -8.0) and door.maxs == (8.0, 8.0, 8.0)


def test_worldspawn(parsed):
    assert parsed.worldspawn["wad"] == fx.WAD_PATH_KEY
    assert parsed.worldspawn["message"] == "Test map"
    assert bsp.parse_bsp(fx.build_bsp([{"classname": "info_null"}], [], [])).worldspawn == {}


def test_textures(parsed):
    names = [t.name for t in parsed.textures]
    assert names == ["FloorEmb", "WadWall", "{fence", "sky"]
    assert [t.embedded for t in parsed.textures] == [True, False, True, False]
    floor = parsed.textures[fx.TEX_FLOOR]
    assert (floor.width, floor.height) == (32, 32)
    assert floor.offsets == (40, 40 + 1024, 40 + 1024 + 256, 40 + 1024 + 256 + 64)
    # The whole block, palette included, is kept for decoding.
    assert floor.data == fx.miptex_block(fx.FLOOR)
    assert len(floor.data) == bsp.miptex_size(32, 32)
    assert parsed.textures[fx.TEX_WADWALL].data is None


def test_missing_texture_offset_gives_none():
    data = bytearray(fx.build_bsp([{"classname": "worldspawn"}], [fx.FLOOR, fx.SKY], []))
    (offset, _length) = struct.unpack_from("<ii", data, 4 + 8 * bsp.LUMP_TEXTURES)
    struct.pack_into("<i", data, offset + 4, -1)  # the first texture's offset: not found by the compiler
    textures = bsp.parse_bsp(bytes(data)).textures
    assert textures[0] is None
    assert textures[1].name == "sky"


def test_texinfo_and_faces(parsed):
    sky = parsed.faces[fx.FACE_SKY]
    assert parsed.texinfos[sky.texinfo].flags == fx.TEX_SPECIAL
    assert sky.light_offset == -1 and sky.styles == (255, 255, 255, 255)
    floor = parsed.faces[fx.FACE_FLOOR]
    assert floor.light_offset == 0 and floor.styles == (0, 255, 255, 255)
    texinfo = parsed.texinfos[floor.texinfo]
    assert texinfo.s == (1.0, 0.0, 0.0) and texinfo.t == (0.0, -1.0, 0.0)
    assert texinfo.texture == fx.TEX_FLOOR


def test_lighting_lump(parsed):
    polys = fx.room_model().polys + fx.cube_model().polys
    expected = sum(fx.luxel_grid(p)[2] * fx.luxel_grid(p)[3] * 3 for p in polys if p.lit)
    assert len(parsed.lighting) == expected
    assert parsed.lighting[:3] == bytes(fx.luxel_value(fx.FACE_FLOOR, 0, 0))


def test_face_vertex_indices_follow_surfedges(parsed):
    # Edges shared between faces are walked backwards: negative surfedges.
    assert any(edge < 0 for edge in parsed.surfedges)
    polys = fx.room_model().polys + fx.cube_model().polys
    for number, (face, poly) in enumerate(zip(parsed.faces, polys, strict=True)):
        points = [parsed.vertices[i] for i in parsed.face_vertex_indices(face)]
        # BSP faces wind clockwise seen from the front: the reverse of the fixture's order.
        expected = [tuple(float(c) for c in p) for p in reversed(poly.points)]
        assert points == expected, f"face {number}"


def test_quake_header_is_refused():
    data = struct.pack("<i", 29) + bytes(4 + 8 * 15)
    with pytest.raises(bsp.BspError, match=r"Quake 1 \(BSP v29\) maps are not supported"):
        bsp.parse_bsp(data)


@pytest.mark.parametrize(
    "magic, name",
    [(b"VBSP", "Source engine"), (b"IBSP", "Quake 2/3"), (b"BSP2", "Quake BSP2")],
)
def test_other_engines_are_refused(magic, name):
    data = magic + struct.pack("<i", 20) + bytes(1028)
    with pytest.raises(bsp.BspError, match=name):
        bsp.parse_bsp(data)


def test_unknown_version():
    with pytest.raises(bsp.BspError, match="unknown BSP version 31, expected 30"):
        bsp.parse_bsp(struct.pack("<i", 31) + bytes(8 * 15))


@pytest.mark.parametrize("length", [0, 3, 50, 4 + 8 * 15 - 1])
def test_too_short(length):
    with pytest.raises(bsp.BspError, match="too short"):
        bsp.parse_bsp(fx.make_map()[:length])


def test_truncated_file():
    data = fx.make_map()
    with pytest.raises(bsp.BspError, match=r"lump \d+ lies outside the file"):
        bsp.parse_bsp(data[: len(data) // 2])


def test_read_bsp(game):
    assert len(bsp.read_bsp(game.map_path).faces) == fx.WORLD_FACES + fx.DOOR_FACES


# --------------------------------------------------------------------------- entities


def test_entities_basic():
    raw = fx.entity_lump([{"classname": "worldspawn", "wad": "a.wad"}, {"classname": "light", "origin": "1 2 3"}])
    assert bsp.parse_entities(raw) == [
        {"classname": "worldspawn", "wad": "a.wad"},
        {"classname": "light", "origin": "1 2 3"},
    ]


def test_entities_braces_inside_values():
    raw = b'{"classname" "info_target" "message" "a { b } c"}\n{"classname" "x" "k" "}"}'
    assert bsp.parse_entities(raw) == [
        {"classname": "info_target", "message": "a { b } c"},
        {"classname": "x", "k": "}"},
    ]


def test_entities_odd_whitespace_and_multiline_values():
    raw = b'\r\n{\t"classname"\t\t"game_text"\r\n  "message"   "line one\nline two"\x0b}\n\n'
    assert bsp.parse_entities(raw) == [{"classname": "game_text", "message": "line one\nline two"}]


def test_entities_comments():
    raw = b'// a comment with "quotes" and { braces\n{\n"classname" "light" // trailing comment\n"url" "http://x"\n}'
    assert bsp.parse_entities(raw) == [{"classname": "light", "url": "http://x"}]


def test_entities_without_classname_are_dropped():
    raw = b'{"origin" "0 0 0"}{"classname" "info_null"}{}'
    assert bsp.parse_entities(raw) == [{"classname": "info_null"}]


def test_entities_later_duplicate_key_wins_and_dangling_key_ignored():
    raw = b'{"classname" "a" "k" "1" "k" "2" "dangling"}'
    assert bsp.parse_entities(raw) == [{"classname": "a", "k": "2"}]


def test_entities_stop_at_nul_and_unterminated_input():
    assert bsp.parse_entities(b'{"classname" "a"}\0{"classname" "garbage"}') == [{"classname": "a"}]
    assert bsp.parse_entities(b'{"classname" "a"}{"classname" "b') == [{"classname": "a"}]
    assert bsp.parse_entities(b"") == []


def test_entities_latin1():
    assert bsp.parse_entities('{"classname" "a" "message" "caf\xe9"}'.encode("latin-1")) == [
        {"classname": "a", "message": "caf\xe9"}
    ]
