# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding a game's loose files (sprites, sky images) for a map.

Pure Python: nothing here needs Blender.
"""

from __future__ import annotations

import functools
import os
import struct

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


# A PAK archive: "PACK", the directory's offset and length, then 64-byte entries of a
# 56-byte name and the file's offset and length (all little-endian).
PAK_ENTRY = 64


def read_pak(path: str) -> dict[str, bytes]:
    """The files of a PAK archive by lower-case path; empty when it is not one."""
    try:
        stamp = os.stat(path)
    except OSError:
        return {}
    return _read_pak(path, stamp.st_size, stamp.st_mtime_ns)


@functools.lru_cache(maxsize=8)
def _read_pak(path: str, _size: int, _mtime: int) -> dict[str, bytes]:
    try:
        with open(path, "rb") as file:
            data = file.read()
    except OSError:
        return {}
    if len(data) < 12 or data[:4] != b"PACK":
        return {}
    offset, length = struct.unpack_from("<ii", data, 4)
    if offset < 12 or length < 0 or offset + length > len(data):
        return {}
    files = {}
    for at in range(offset, offset + length - PAK_ENTRY + 1, PAK_ENTRY):
        name = data[at : at + 56].split(b"\0", 1)[0].decode("latin-1").replace("\\", "/").lower()
        start, size = struct.unpack_from("<ii", data, at + 56)
        if name and 0 <= start and 0 <= size and start + size <= len(data):
            files[name] = data[start : start + size]
    return files


def find_in_paks(folders: list[str], relative: str) -> tuple[str, bytes] | None:
    """A file inside a .pak archive of ``folders`` (as editors keep their sprites.pak):
    the archive's path and the file's bytes."""
    wanted = relative.replace("\\", "/").lower().lstrip("/")
    for folder in folders:
        for name, path in sorted(_listdir_lower(folder).items()):
            if name.endswith(".pak") and os.path.isfile(path):
                data = read_pak(path).get(wanted)
                if data is not None:
                    return path, data
    return None
