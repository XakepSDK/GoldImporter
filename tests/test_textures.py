"""goldimporter.textures: where a map's WADs are searched and how textures are found."""

import os

import goldsrc_fixture as fx

from goldimporter import bsp, textures


def _bsp(game):
    return bsp.read_bsp(game.map_path)


def test_wad_names_from_windows_paths():
    parsed = bsp.parse_bsp(
        fx.make_map(wad="\\sierra\\half-life\\valve\\Test.WAD;c:/x/other.wad; ;\\a\\test.wad;plain.wad")
    )
    assert textures.wad_names(parsed) == ["test.wad", "other.wad", "plain.wad"]
    assert textures.wad_names(bsp.parse_bsp(fx.make_map(wad=""))) == []


def test_search_folders_follow_the_install_layout(game, tmp_path):
    root = game.root
    os.makedirs(os.path.join(root, "mod_downloads"))
    extra = tmp_path / "extra"
    extra.mkdir()
    folders = textures.search_folders(game.map_path, [str(extra), "", str(tmp_path / "does-not-exist")])
    assert folders == [
        str(extra),
        os.path.join(root, "mod", "maps"),
        os.path.join(root, "mod"),
        os.path.join(root, "mod_downloads"),
        os.path.join(root, "valve"),
    ]


def test_search_folders_find_valve_case_insensitively(game):
    os.rename(os.path.join(game.root, "valve"), os.path.join(game.root, "VALVE"))
    assert textures.search_folders(game.map_path)[-1] == os.path.join(game.root, "VALVE")


def test_search_folders_outside_a_maps_folder(tmp_path):
    path = tmp_path / "loose.bsp"
    path.write_bytes(fx.make_map())
    assert textures.search_folders(str(path)) == [str(tmp_path)]


def test_resolver_finds_embedded_first_then_the_listed_wad(game):
    parsed = _bsp(game)
    resolver = textures.TextureResolver(parsed, game.map_path)
    floor = resolver.find(parsed.textures[fx.TEX_FLOOR])
    assert floor.origin == "bsp" and floor.miptex == fx.miptex_block(fx.FLOOR)

    # Named "WadWall" in the map, "wadwall" in the WAD, which lies in the valve fallback.
    wall = resolver.find(parsed.textures[fx.TEX_WADWALL])
    assert wall.origin == "test.wad"
    assert wall.miptex == fx.miptex_block(fx.WADWALL)
    assert resolver.missing_wads == []
    assert resolver.find(parsed.textures[fx.TEX_SKY]) is None


def test_embedded_wins_over_a_wad_with_the_same_name(game):
    impostor = fx.Texture("FloorEmb", 16, 16, fx.pattern(16, 16), fx.make_palette(50))
    with open(game.wad_path, "wb") as file:
        file.write(fx.build_wad([impostor, fx.WADWALL]))
    parsed = _bsp(game)
    found = textures.TextureResolver(parsed, game.map_path).find(parsed.textures[fx.TEX_FLOOR])
    assert found.origin == "bsp"


def test_wad_file_name_is_case_insensitive(game):
    os.rename(game.wad_path, os.path.join(os.path.dirname(game.wad_path), "TEST.WAD"))
    parsed = _bsp(game)
    resolver = textures.TextureResolver(parsed, game.map_path)
    assert resolver.find(parsed.textures[fx.TEX_WADWALL]).origin == "TEST.WAD"
    assert resolver.missing_wads == []


def test_mod_folder_wad_comes_before_valve(game):
    own = fx.Texture("WadWall", 16, 16, fx.pattern(16, 16), fx.make_palette(77))
    with open(os.path.join(game.root, "mod", "test.wad"), "wb") as file:
        file.write(fx.build_wad([own]))
    parsed = _bsp(game)
    found = textures.TextureResolver(parsed, game.map_path).find(parsed.textures[fx.TEX_WADWALL])
    assert found.miptex == fx.miptex_block(own)


def test_missing_wads_are_reported(game):
    parsed = bsp.parse_bsp(fx.make_map(wad="\\sierra\\half-life\\valve\\absent.wad;" + fx.WAD_PATH_KEY))
    resolver = textures.TextureResolver(parsed, game.map_path)
    assert resolver.find(parsed.textures[fx.TEX_WADWALL]).origin == "test.wad"
    assert resolver.missing_wads == ["absent.wad"]


def test_unlisted_wads_in_the_search_folders_are_a_fallback(game):
    os.remove(game.wad_path)
    with open(os.path.join(game.root, "mod", "unlisted.wad"), "wb") as file:
        file.write(fx.make_wad())
    parsed = _bsp(game)
    resolver = textures.TextureResolver(parsed, game.map_path)
    assert resolver.find(parsed.textures[fx.TEX_WADWALL]).origin == "unlisted.wad"
    assert resolver.missing_wads == ["test.wad"]


def test_broken_wad_is_skipped(game):
    with open(game.wad_path, "wb") as file:
        file.write(b"not a wad at all")
    parsed = _bsp(game)
    assert textures.TextureResolver(parsed, game.map_path).find(parsed.textures[fx.TEX_WADWALL]) is None


def test_extracted_images_in_the_extra_folder(game, tmp_path):
    os.remove(game.wad_path)
    extra = tmp_path / "extracted"
    extra.mkdir()
    (extra / "WADWALL.PNG").write_bytes(b"not read by the resolver")
    parsed = _bsp(game)
    found = textures.TextureResolver(parsed, game.map_path, [str(extra)]).find(parsed.textures[fx.TEX_WADWALL])
    assert found.miptex is None
    assert found.image_path == str(extra / "WADWALL.PNG")


def test_read_pak_and_find_in_paks(tmp_path):
    import struct

    from goldimporter.gamefiles import find_in_paks, read_pak

    data = b"hello"
    entry = b"Sprites\\Light.spr".ljust(56, b"\0") + struct.pack("<ii", 12, len(data))
    pak = b"PACK" + struct.pack("<ii", 12 + len(data), len(entry)) + data + entry
    (tmp_path / "sprites.pak").write_bytes(pak)
    assert read_pak(str(tmp_path / "sprites.pak")) == {"sprites/light.spr": b"hello"}
    assert find_in_paks([str(tmp_path)], "sprites/LIGHT.spr") == (str(tmp_path / "sprites.pak"), b"hello")
    assert find_in_paks([str(tmp_path)], "sprites/other.spr") is None
    (tmp_path / "bad.pak").write_bytes(b"PACK" + struct.pack("<ii", 999, 64))
    assert read_pak(str(tmp_path / "bad.pak")) == {}


def _tool_map(game):
    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(extra_textures=[fx.Texture("AAATRIGGER", 16, 16)]))
    return _bsp(game)


def test_tool_textures_never_come_from_game_wads(game):
    # Half-Life's xeno.wad holds a face as "aaatrigger": a game WAD's tool name is not the tool.
    joke = fx.Texture("aaatrigger", 16, 16, fx.pattern(16, 16), fx.make_palette(9))
    valve = os.path.dirname(game.wad_path)
    with open(os.path.join(valve, "xeno.wad"), "wb") as file:
        file.write(fx.build_wad([joke]))
    with open(game.wad_path, "wb") as file:
        file.write(fx.build_wad([fx.WADWALL, joke]))
    parsed = _tool_map(game)
    assert textures.TextureResolver(parsed, game.map_path).find(parsed.textures[-1]) is None


def test_tool_textures_from_zhlt_wad_or_an_editors_folder(game, tmp_path):
    tool = fx.Texture("aaatrigger", 16, 16, fx.pattern(16, 16), fx.make_palette(4))
    parsed = _tool_map(game)
    editor = tmp_path / "editor"
    editor.mkdir()
    (editor / "tools.wad").write_bytes(fx.build_wad([tool]))
    found = textures.TextureResolver(parsed, game.map_path, tool_folders=[str(editor)]).find(parsed.textures[-1])
    assert found.origin == "tools.wad"
    with open(os.path.join(os.path.dirname(game.wad_path), "ZHLT.WAD"), "wb") as file:
        file.write(fx.build_wad([tool]))
    assert textures.TextureResolver(parsed, game.map_path).find(parsed.textures[-1]).origin == "ZHLT.WAD"


def test_tool_textures_embedded_in_the_map_are_not_used(game):
    joke = fx.Texture("aaatrigger", 16, 16, fx.pattern(16, 16), fx.make_palette(9))
    with open(game.map_path, "wb") as file:
        file.write(fx.make_map(extra_textures=[joke]))
    parsed = _bsp(game)
    assert parsed.textures[-1].embedded
    assert textures.TextureResolver(parsed, game.map_path).find(parsed.textures[-1]) is None


def test_find_editor_files(tmp_path):
    from goldimporter.editorfiles import find_editor_files

    game = tmp_path / "halflife"
    game.mkdir()
    for name in ("halflife-op4.fgd", "zhlt.fgd", "halflife.fgd"):
        (game / name).write_text("")
    (game / "ZHLT.WAD").write_bytes(b"")
    (tmp_path / "sprites.pak").write_bytes(b"")
    found = find_editor_files(str(tmp_path))
    # Half-Life's and the compiler's FGDs, not those of other games.
    assert [os.path.basename(p) for p in found.fgds] == ["halflife.fgd", "zhlt.fgd"]
    assert [os.path.basename(p) for p in found.tool_wads] == ["ZHLT.WAD"]
    assert [os.path.basename(p) for p in found.paks] == ["sprites.pak"]
    assert set(found.folders) == {str(game), str(tmp_path)}
    assert found.summary() == "halflife.fgd, zhlt.fgd, ZHLT.WAD, sprites.pak"
    assert find_editor_files(str(tmp_path / "nowhere")).summary() == ""


def test_list_maps_and_game_folder_of(tmp_path):
    from goldimporter.gamefiles import game_folder_of, list_maps

    for mod, name in (("valve", "c1a0"), ("cstrike", "de_dust2"), ("cstrike", "cs_office")):
        (tmp_path / mod / "maps").mkdir(parents=True, exist_ok=True)
        (tmp_path / mod / "maps" / f"{name}.bsp").write_bytes(b"")
    (tmp_path / "cstrike" / "maps" / "notes.txt").write_text("")
    (tmp_path / "logs").mkdir()
    found = list_maps(str(tmp_path))
    assert [(m, n) for m, n, _ in found] == [("cstrike", "cs_office"), ("cstrike", "de_dust2"), ("valve", "c1a0")]
    assert game_folder_of(found[0][2]) == str(tmp_path)
    assert game_folder_of(str(tmp_path / "loose.bsp")) == ""
    assert list_maps(str(tmp_path / "nowhere")) == []
