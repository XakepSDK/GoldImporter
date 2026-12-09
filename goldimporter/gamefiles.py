# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding a game's loose files (sprites, sky images) for a map.

Pure Python: nothing here needs Blender.
"""

from __future__ import annotations

import os

from .textures import FALLBACK_MODS, _listdir_lower

# The engine also reads a mod's files from these variants of its folder.
MOD_SUFFIXES = ("", "_downloads", "_addon", "_hd")


def mod_folders(map_path: str) -> list[str]:
    """Folders a map's game files are looked up in, in order of preference.

    For a map in <game>/<mod>/maps/: the mod folder and its variants, then Half-Life's
    valve folder and its variants. For a map elsewhere: the folder above the map's.
    """
    folders: list[str] = []

    def add(folder: str) -> None:
        folder = os.path.normpath(folder)
        if folder not in folders and os.path.isdir(folder):
            folders.append(folder)

    map_folder = os.path.dirname(os.path.abspath(map_path))
    if os.path.basename(map_folder).lower() == "maps":
        mod = os.path.dirname(map_folder)
        game = os.path.dirname(mod)
        for suffix in MOD_SUFFIXES:
            add(mod + suffix)
        for fallback in FALLBACK_MODS:
            path = _listdir_lower(game).get(fallback)
            if path:
                for suffix in MOD_SUFFIXES:
                    add(path + suffix)
    else:
        add(map_folder)
        add(os.path.dirname(map_folder))
    return folders


def find_in(folder: str, relative: str) -> str | None:
    """The file at ``relative`` (with / or \\) under ``folder``, ignoring case."""
    path = folder
    for part in relative.replace("\\", "/").split("/"):
        if not part:
            continue
        found = _listdir_lower(path).get(part.lower())
        if found is None:
            return None
        path = found
    return path if os.path.isfile(path) else None


def find_file(folders: list[str], relative: str) -> str | None:
    """The first of ``folders`` that holds ``relative``, ignoring case."""
    for folder in folders:
        path = find_in(folder, relative)
        if path:
            return path
    return None
