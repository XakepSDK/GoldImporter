# SPDX-License-Identifier: GPL-3.0-or-later
"""A level editor's own files (JACK, Hammer and the like): its FGDs, its zhlt.wad with the
compiler's tool textures, and its sprites.pak with the entity icons.

Given the editor's folder, they are found in it and in its folders one level down (JACK
keeps them in "halflife"). Pure Python: nothing here needs Blender.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from .textures import TOOL_WAD, _listdir_lower

# Editors ship an FGD per game; these are Half-Life's and the compiler's, read in this order.
PREFERRED_FGDS = ("halflife.fgd", "zhlt.fgd")


@dataclass
class EditorFiles:
    folder: str = ""
    fgds: list[str] = field(default_factory=list)
    tool_wads: list[str] = field(default_factory=list)
    paks: list[str] = field(default_factory=list)

    @property
    def folders(self) -> list[str]:
        """The folders holding any of the files found, the editor's own first."""
        found = []
        for path in [*self.tool_wads, *self.paks, *self.fgds]:
            folder = os.path.dirname(path)
            if folder not in found:
                found.append(folder)
        if self.folder and self.folder not in found:
            found.insert(0, self.folder)
        return found

    def summary(self) -> str:
        names = [os.path.basename(p) for p in [*self.fgds, *self.tool_wads, *self.paks]]
        return ", ".join(names)


def find_editor_files(folder: str) -> EditorFiles:
    """The editor files in ``folder`` and its folders one level down."""
    files = EditorFiles(folder=folder)
    if not folder or not os.path.isdir(folder):
        return files
    folders = [folder]
    for path in sorted(_listdir_lower(folder).values()):
        if os.path.isdir(path):
            folders.append(path)
    fgds: dict[str, list[str]] = {}
    for current in folders:
        for lower, path in sorted(_listdir_lower(current).items()):
            if not os.path.isfile(path):
                continue
            if lower.endswith(".fgd"):
                fgds.setdefault(lower, []).append(path)
            elif lower == TOOL_WAD:
                files.tool_wads.append(path)
            elif lower.endswith(".pak"):
                files.paks.append(path)
    # Picked one level too deep (JACK's "halflife" folder): its icons lie in the folder above.
    if not files.paks:
        parent = os.path.dirname(os.path.normpath(folder))
        for lower, path in sorted(_listdir_lower(parent).items()):
            if lower.endswith(".pak") and os.path.isfile(path):
                files.paks.append(path)
    preferred = [fgds[name][0] for name in PREFERRED_FGDS if name in fgds]
    # Without Half-Life's own, every FGD there (an editor set up for one game only).
    files.fgds = preferred or [p for name in sorted(fgds) for p in fgds[name]]
    return files
