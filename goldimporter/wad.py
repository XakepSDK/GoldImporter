# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader for GoldSrc WAD3 texture archives and miptex decoding.

Pure Python plus numpy (which ships with Blender).
"""

from __future__ import annotations

import struct

import numpy as np

from .bsp import _MIPTEX, c_string

_WAD_HEADER = struct.Struct("<4sii")
_WAD_ENTRY = struct.Struct("<iiibbh16s")
TYPE_MIPTEX = 0x43


class WadError(Exception):
    """The file is not a readable WAD3 archive."""


class Wad:
    """A WAD3 archive. Reads the directory up front and texture data on demand."""

    def __init__(self, path: str):
        self.path = path
        self._entries: dict[str, tuple[int, int]] = {}
        with open(path, "rb") as file:
            header = file.read(_WAD_HEADER.size)
            if len(header) < _WAD_HEADER.size:
                raise WadError(f"{path}: too short to be a WAD file")
            magic, count, directory = _WAD_HEADER.unpack(header)
            if magic != b"WAD3":
                raise WadError(f"{path}: not a WAD3 file ({magic!r})")
            file.seek(directory)
            table = file.read(count * _WAD_ENTRY.size)
        for entry in _WAD_ENTRY.iter_unpack(table[: len(table) - len(table) % _WAD_ENTRY.size]):
            offset, disk_size, _size, kind, compression, _pad, name = entry
            if kind == TYPE_MIPTEX and compression == 0:
                self._entries.setdefault(c_string(name).lower(), (offset, disk_size))

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._entries

    def names(self) -> list[str]:
        return list(self._entries)

    def read(self, name: str) -> bytes | None:
        entry = self._entries.get(name.lower())
        if entry is None:
            return None
        offset, size = entry
        with open(self.path, "rb") as file:
            file.seek(offset)
            return file.read(size)


def decode_miptex(block: bytes, name: str | None = None) -> tuple[int, int, np.ndarray]:
    """Decode the first mip level of a miptex block to RGBA.

    Returns (width, height, pixels) with pixels a flat float32 array, rows
    bottom-up as Blender stores them. Textures whose name starts with "{" are
    alpha-tested: palette index 255 becomes fully transparent.
    """
    if len(block) < _MIPTEX.size:
        raise WadError("miptex block too short")
    raw_name, width, height, *offsets = _MIPTEX.unpack_from(block)
    name = name if name is not None else c_string(raw_name)
    count = width * height
    if width <= 0 or height <= 0 or offsets[0] + count > len(block):
        raise WadError(f"texture {name!r}: bad size or offsets")
    indices = np.frombuffer(block, dtype=np.uint8, count=count, offset=offsets[0])

    # The palette follows the last mip level: a 16-bit colour count, then RGB triples.
    palette_at = offsets[3] + (width // 8) * (height // 8)
    palette = np.zeros((256, 3), dtype=np.uint8)
    if palette_at + 2 <= len(block):
        (colours,) = struct.unpack_from("<H", block, palette_at)
        colours = min(colours, 256, (len(block) - palette_at - 2) // 3)
        palette[:colours] = np.frombuffer(
            block, dtype=np.uint8, count=colours * 3, offset=palette_at + 2
        ).reshape(colours, 3)

    rgba = np.empty((count, 4), dtype=np.float32)
    rgba[:, :3] = palette[indices] / 255.0
    rgba[:, 3] = 1.0
    if name.startswith("{"):
        transparent = indices == 255
        rgba[transparent] = 0.0
    # Miptex rows are top-down, Blender's are bottom-up.
    rgba = rgba.reshape(height, width, 4)[::-1]
    return width, height, np.ascontiguousarray(rgba).reshape(-1)
