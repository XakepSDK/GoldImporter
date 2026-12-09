# GoldImporter
## GoldSrc (Half-Life 1) BSP importer for Blender

A Blender add-on that imports GoldSrc BSP v30 maps (Half-Life, Counter-Strike 1.6 and other
GoldSrc games) with their textures, baked lighting, lights and entities.

Works with Blender 4.2 and later, and is tested on Blender 5.3.

*Forked from [stalker2106x/GoldImporter](https://github.com/stalker2106x/GoldImporter) by Maxime
Martens, itself a GoldSrc fork of [blender_io_mesh_bsp](https://github.com/andyp123/blender_io_mesh_bsp/)
by Andrew Palmer.*

![Imported level (c0a0)](README_img/c0a0.png)

## Features
- Imports the world and, optionally, brush entities (doors, triggers, func_wall...) as meshes.
  Brush entities built around an origin brush are placed at their origin.
- Finds every texture by itself: textures embedded in the BSP, then the WAD files the map lists,
  looked up in the map's mod folder (and its `_downloads`, `_addon`, `_hd` variants) and in
  Half-Life's `valve` folder. Textures whose name starts with `{` are alpha-tested.
- Shows the map's baked lighting (its lightmaps) as in the game, or plain materials for
  Blender's own lights.
- Imports `light`, `light_spot` and `light_environment` as Blender lights (colour, brightness,
  pitch, cone, target).
- Imports point entities as empties, with every key as a custom property.
- Lines up maps of a campaign at their level changes (matching `info_landmark`s).
- Import several maps at once, or drag a `.bsp` file onto the 3D viewport.

## Installation
1. Download `goldimporter-<version>.zip` from the [releases](https://github.com/XakepSDK/GoldImporter/releases)
   (or build it, below). Don't unpack it.
2. In Blender: Edit > Preferences > Get Extensions, then the drop-down menu at the top right,
   Install from Disk..., and pick the zip.
3. If an older GoldImporter is installed as a legacy add-on (Add-ons list, "goldimporter"),
   remove it first.

## Usage
File > Import > GoldSrc BSP (.bsp), and pick one or more maps inside a game installation, for
example `Half-Life/cstrike/maps/de_dust2.bsp`. Textures are found automatically when the map
sits in `<game>/<mod>/maps/`.

For maps outside an installation, set **Extra texture folder** in the add-on's preferences to a
folder holding the WAD files, or textures extracted from WADs as images (one file per texture,
named like the texture).

Missing textures show as magenta and are listed in Blender's status bar and Info editor.

For colours as in the game, set Render Properties > Color Management > View Transform to
**Standard**.

## Import options

| Option | Default | |
| --- | --- | --- |
| Scale | 0.03125 | Blender units per map unit: 32 map units make 1 m. |
| Create Materials | On | Load the textures into materials. |
| Shading | Baked Lightmaps | *Baked Lightmaps*: unlit materials showing the map's own lighting, as in the game (one lightmap image per map, on a second UV map named `Lightmap`). *Blender Lights*: plain textured materials for Blender's lights. |
| Lightmap Brightness | 2.0 | Strength of the baked lighting. |
| Texture Brightness | 0.0 | Added to the textures' colours. |
| Import Lights | On | Lights from light entities. |
| Light Power | 1.0 | Multiplies the lights' power. |
| Import Brush Entities | Off | Doors, triggers, func_wall and the like. |
| Import Point Entities | Off | Empties for point entities. |
| Stitch Level Changes | On | Move the map so its `trigger_changelevel` landmark lines up with an imported map's. |

Not imported: light styles other than the first (switchable and flickering lights show their
default state only), decals, models (`.mdl`) and the sky box.

## Development

```
python -m venv .venv
.venv/bin/pip install "bpy==5.3.*" pytest ruff   # bpy (Blender as a module) needs Python 3.13
.venv/bin/python -m pytest          # the tests build small maps and WADs of their own
GOLDSRC_DIR=/path/to/Half-Life .venv/bin/python -m pytest   # also import de_dust2, c1a0, crossfire
.venv/bin/ruff check .
python tools/build.py               # dist/goldimporter-<version>.zip
```

`goldimporter/bsp.py`, `wad.py`, `textures.py` and `lightmap.py` read the files and need no
Blender; `importer.py` builds the Blender data and `__init__.py` holds the operator. CI runs the
tests on Blender 4.2 and 5.3 and attaches the zip to a release when a `v*` tag is pushed.

## License
GPL-3.0-or-later.
