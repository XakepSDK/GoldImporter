# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding a map's textures: in the BSP, in WAD files, or as extracted images.

Pure Python: nothing here needs Blender.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .bsp import Bsp, MipTexture
from .wad import Wad, WadError

IMAGE_EXTENSIONS = (".png", ".tga", ".bmp", ".jpg", ".jpeg")

# Mod folders searched after the map's own mod, as the engine falls back to Half-Life's.
FALLBACK_MODS = ("valve",)


@dataclass
class TextureSource:
    """Where a texture's pixels come from: a miptex block or an image file."""

    miptex: bytes | None = None
    image_path: str | None = None
    origin: str = ""


def _listdir_lower(folder: str) -> dict[str, str]:
    try:
        return {name.lower(): os.path.join(folder, name) for name in os.listdir(folder)}
    except OSError:
        return {}


def wad_names(bsp: Bsp) -> list[str]:
    """Base names (lower case) of the WAD files the map's worldspawn lists."""
    names = []
    for entry in bsp.worldspawn.get("wad", "").split(";"):
        base = entry.strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
        if base and base not in names:
            names.append(base)
    return names


def search_folders(map_path: str, extra_folders: list[str] = ()) -> list[str]:
    """Folders to look for WAD files in, in order of preference.

    A map normally sits in <game>/<mod>/maps/. The engine finds WADs in the mod
    folder, its _downloads and _addon variants, then in Half-Life's own valve folder.
    """
    folders: list[str] = []

    def add(folder: str) -> None:
        folder = os.path.normpath(folder)
        if folder not in folders and os.path.isdir(folder):
            folders.append(folder)

    for extra in extra_folders:
        if extra:
            add(extra)
    map_folder = os.path.dirname(os.path.abspath(map_path))
    add(map_folder)
    if os.path.basename(map_folder).lower() == "maps":
        mod = os.path.dirname(map_folder)
        game = os.path.dirname(mod)
        for suffix in ("", "_downloads", "_addon", "_hd"):
            add(mod + suffix)
        for fallback in FALLBACK_MODS:
            path = _listdir_lower(game).get(fallback)
            if path:
                for suffix in ("", "_downloads", "_addon", "_hd"):
                    add(path + suffix)
    return folders


# Compiler tool textures. They come with the map compiler and editors (zhlt.wad); a game WAD
# or a map that holds one of these names may hold something else (Half-Life's xeno.wad and
# its campaign maps have a face as "aaatrigger"), so they are only taken from zhlt.wad or the
# folders given for them, and are otherwise drawn in a plain colour.
TOOL_TEXTURES = frozenset(
    {"aaatrigger", "trigger", "clip", "origin", "null", "skip", "hint", "bevel", "solidhint", "bevelhint", "noclip",
     "contentempty", "contentwater", "cliphull1", "cliphull2", "cliphull3"}
)
TOOL_WAD = "zhlt.wad"


class TextureResolver:
    """Finds each texture of a map, opening WAD files only when needed."""

    def __init__(self, bsp: Bsp, map_path: str, extra_folders: list[str] = (), tool_folders: list[str] = ()):
        self.folders = search_folders(map_path, extra_folders)
        self.extra_folders = [f for f in extra_folders if f]
        # Where tool textures may come from besides a zhlt.wad: the extra folders and these
        # (an editor's folders, found from its FGD).
        self.tool_folders = [f for f in (*self.extra_folders, *tool_folders) if f and os.path.isdir(f)]
        self._tool_order: list[Wad] | None = None
        self._listed = wad_names(bsp)
        self._wads: dict[str, Wad | None] = {}
        self._search_order: list[Wad] | None = None
        self.missing_wads: list[str] = []

    def _open(self, path: str) -> Wad | None:
        key = os.path.normcase(os.path.abspath(path))
        if key not in self._wads:
            try:
                self._wads[key] = Wad(path)
            except (OSError, WadError):
                self._wads[key] = None
        return self._wads[key]

    def _listed_wads(self) -> list[Wad]:
        wads = []
        for name in self._listed:
            for folder in self.folders:
                path = _listdir_lower(folder).get(name)
                if path:
                    wad = self._open(path)
                    if wad:
                        wads.append(wad)
                    break
            else:
                if name not in self.missing_wads:
                    self.missing_wads.append(name)
        return wads

    def _other_wads(self) -> list[Wad]:
        wads = []
        for folder in self.folders:
            for lower, path in sorted(_listdir_lower(folder).items()):
                if lower.endswith(".wad"):
                    wad = self._open(path)
                    if wad:
                        wads.append(wad)
        return wads

    def find(self, texture: MipTexture) -> TextureSource | None:
        # Tool textures first, even before the map's own copy: Valve's maps embed joke
        # pictures under these names (a face as "aaatrigger"), which no editor shows.
        if texture.name.lower() in TOOL_TEXTURES:
            return self._find_tool(texture)
        if texture.embedded:
            return TextureSource(miptex=texture.data, origin="bsp")
        # The WADs the map lists come first, then any other WAD in the search folders.
        if self._search_order is None:
            listed = self._listed_wads()
            self._search_order = listed + [w for w in self._other_wads() if w not in listed]
        for wad in self._search_order:
            data = wad.read(texture.name)
            if data:
                return TextureSource(miptex=data, origin=os.path.basename(wad.path))
        # Last, images extracted from WADs (one file per texture) in the extra folders.
        for folder in self.extra_folders:
            files = _listdir_lower(folder)
            for extension in IMAGE_EXTENSIONS:
                path = files.get(texture.name.lower() + extension)
                if path:
                    return TextureSource(image_path=path, origin=path)
        return None

    def _find_tool(self, texture: MipTexture) -> TextureSource | None:
        if self._tool_order is None:
            wads = []
            for folder in [*self.tool_folders, *self.folders]:
                for lower, path in sorted(_listdir_lower(folder).items()):
                    in_tool_folder = folder in self.tool_folders and lower.endswith(".wad")
                    if lower == TOOL_WAD or in_tool_folder:
                        wad = self._open(path)
                        if wad and wad not in wads:
                            wads.append(wad)
            self._tool_order = wads
        for wad in self._tool_order:
            data = wad.read(texture.name)
            if data:
                return TextureSource(miptex=data, origin=os.path.basename(wad.path))
        return None
