# GoldImporter
## GoldSrc (Half-Life 1) BSP importer for Blender

A Blender add-on that imports GoldSrc BSP v30 maps (Half-Life, Counter-Strike 1.6 and other
GoldSrc games) with their textures, baked lighting, lights, entities and studio models (`.mdl`).

Made for Blender 5.3.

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
- Places the studio models (`.mdl`) of point entities such as `env_model`, `cycler` and
  `monster_furniture`, with their textures, body parts (`body` key) and skins (`skin` key).
  Each model file is one mesh, shared by every entity that shows it. Models can also be
  imported on their own: File > Import > GoldSrc Model (.mdl).
- Sticks the map's decals (`infodecal`, from `decals.wad`) on the surfaces they lie on, lit by the
  baked lighting under them.
- Shows the map's sky box (`skyname`, from `gfx/env`) as the scene's world, and through the
  map's sky faces.
- Shows sprites (`env_sprite`, `env_glow`) as their first frame, facing the camera.
- Lines up maps of a campaign at their level changes (matching `info_landmark`s).
- Import several maps at once, or drag a `.bsp` file onto the 3D viewport.

## Maps panel
The 3D view's sidebar (press N), **GoldSrc** tab, lists every map of your Half-Life folder,
from all its mods, with a search box: click the import button beside a map, no file browser
needed. The folder is found by itself in a default Steam install or from a map imported
before; otherwise paste its path into the panel's **Half-Life** field once. Maps can also be
dragged from the system's file manager onto the 3D view.

## Hammer-style tools
After an import, the 3D view's sidebar (press N) has a **GoldSrc** tab:

- **Object Properties**: the active entity's class (click it to pick another from a searchable
  list of the FGD's classes, with their descriptions; keys are kept) and every key, editable, with keys added
  and removed as in Hammer's key/value table. Moving or turning an entity updates its
  `origin` and `angles` (turn off "Update Keys on Move" to edit them by hand), and **Apply Keys**
  moves, turns and colours entities from their keys. **Targets** and **Callers** select what an
  entity triggers and what triggers it.
- **Entity Report**: every entity of the scene, searchable by any key value; click to select.
- **Find Entities**: select entities by class, key and value, and frame them.
- **Filter Control**: show or hide entities by class, like visgroups, and hide tool brushes
  (triggers, clips) in one click. **Show Target Links** draws a line from each entity to its targets.
- **Add GoldSrc Entity** (also in Add menu, Shift+A): a point entity or light at the 3D cursor,
  its class picked from a searchable list of the FGD's classes (type to filter, by name or
  description).

### Entity definitions (FGD)
Like Hammer, the tools read the game's entity definitions from FGD files. The FGDs in the map's
mod folder (and in `valve`) are found by themselves, such as Counter-Strike's
`cstrike/halflife-cs.fgd`; more can be listed in the add-on's preferences (a mod's or an editor's
FGD, separated by `;`). With them:
- Add Entity offers the FGD's classes and fills in their default keys and flags.
- The key table shows each key's name from the FGD, a menu for its choices and flags
  (`spawnflags` as checkboxes), its help on the `?` button, and the class's keys not set yet.
- Entities without a `model` key show the model of their class (`studio(...)`, or the default of
  its `model` key, such as `hostage_entity`), in the sequence of its `sequence(...)` helper unless
  the entity's own `sequence` key says otherwise.
- The map looks as it does in an editor's 3D view (as JACK draws it):
  - Point entities are solid boxes of their class's size and colour (magenta, ±8 units, when the
    FGD names none), shaded by face direction, with a white arrow for classes with `flags(Angle)`.
  - Classes with an `iconsprite(...)` show it, 16 units across, tinted by the entity's colour,
    turned towards the 3D view as a billboard (towards the camera in renders); lights show
    theirs beside their Blender light.
  - Trigger, clip, origin, hint, skip and bevel textures are half see-through.
  - Brush entities and models in a render mode are see-through by `renderamt` (never fainter than
    0.2); glow and additive add light; `{` textures are cut out only in the colour, texture and
    solid modes, as in the game.

For the full editor look, set **Level Editor Folder** to your JACK (or other editor) folder,
either in the add-on's preferences or under **Game Data** at the top of the import dialog. The
add-on finds the editor's `halflife.fgd` and `zhlt.fgd` (models for every monster and item),
`zhlt.wad` (the trigger, clip and origin textures) and `sprites.pak` (entity icons) in it, and
shows what it found. The WADs a map uses are found in its game folder by themselves, as editors do.

Tool textures (trigger, clip, origin and the like) are only taken from a `zhlt.wad`, never from
the map or the game's WADs: Valve's maps and `xeno.wad` hold joke pictures under those names.
Without the editor folder they are drawn plain magenta.

Changes stay in the .blend file: nothing is written back to the .bsp yet.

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
| Import Models | On | Studio models (`.mdl`) of point entities, in a `<map>_models` collection, found in the same folders as WAD files. Missing ones are listed like missing textures. |
| Stitch Level Changes | On | Move the map so its `trigger_changelevel` landmark lines up with an imported map's. |
| Import Decals | On | One mesh (`<map>_decals`) holding the `infodecal`s, needs Create Materials. |
| Import Sprites | On | `env_sprite` and `env_glow` as planes in `<map>_sprites`, needs Create Materials. |
| Import Sky | On | The scene's world shows the map's sky box (maps with sky faces only). |
| Keep Sky Faces | On | The sky faces stay in the world mesh and show the sky; off, they are left out. |

Not imported: light styles other than the first (switchable and flickering lights show their
default state only), decals and the sky box. Models of entities that name no model file
themselves (`monster_scientist` and the like, whose model the game code chooses) are not
placed.

## Model import

File > Import > GoldSrc Model (.mdl) imports one or more model files at the 3D cursor. Textures
come from the model, or from the `<name>t.mdl` file beside it. Options: **Scale** (as for maps),
**Body** and **Skin** (as the entity keys), **Pose** and **Sequence**, **Create Materials**.

Models are posed in the first frame of their first sequence, as the game shows a model that is
not animated (the bones' default pose, *Reference*, is the pose the model was built in: characters
face -Y in it with their arms out). Sequences kept in sequence group files (`<name>01.mdl`) are not
read; a model whose sequence lives there is shown in its reference pose. Models are lit by
Blender's lights. Masked textures are alpha-tested; texture flags (chrome and others) are kept as
custom properties of the materials, not drawn.
default state only), decals sprayed during play (only the map's own `infodecal`s), sprite
animation (the first frame is shown) and models (`.mdl`).

### Decals
A decal is drawn as in the game: one texel per map unit, centred on the surface nearest the
entity (within 64 units), lined up with that surface's texture, and cut to the faces of its
plane. `decals.wad` textures are masks: each texel's palette index is its opacity and
palette colour 255 is the colour of the whole decal (measured on the `decals.wad` of Half-Life
and Counter-Strike: palette entries 0 to 254 only hold a grey preview ramp). Decals on brush
entities appear when the brush entities are imported.

### Sky
The six images are baked into one panorama (`sky_<name>`) for an Environment Texture. Their
layout was measured from the real skies, whose edges join (turning right from `ft`: `lf`,
`bk`, `rt`); which way `ft` faces is not documented, and was fitted to the sun of `des` and
de_dust2's `light_environment`: `ft` looks along +X. The sky faces' material shows the sky to
the camera only, so it neither hides the sky nor blocks Blender's lights.

### Sprites
Sprites are unlit planes. They turn towards the scene's active camera with a geometry-nodes
modifier as the camera moves ("parallel" sprites lie in the view plane, "upright" ones turn
about Z); "oriented" sprites keep their entity's `angles`. `rendermode` 3 (glow) and 5
(additive) sprites, and sprites made for adding, add their light (black adds nothing);
`renderamt` is their strength, or opacity for `rendermode` 1 and 2, and `rendercolor`
(except `0 0 0`) tints them. `scale` sizes them. Named `env_sprite`s that do not start on are
hidden, as they wait for a trigger in the game. Glows do not keep a fixed size on screen.

## Development

```
python -m venv .venv
.venv/bin/pip install "bpy==5.3.*" pytest ruff   # bpy (Blender as a module) needs Python 3.13
.venv/bin/python -m pytest          # the tests build small maps and WADs of their own
GOLDSRC_DIR=/path/to/Half-Life .venv/bin/python -m pytest   # also import de_dust2, c1a0, crossfire and models
GOLDSRC_DIR=/path/to/Half-Life .venv/bin/python -m pytest   # also the game's maps, skies and sprites
.venv/bin/ruff check .
python tools/build.py               # dist/goldimporter-<version>.zip
```

`goldimporter/bsp.py`, `wad.py`, `textures.py`, `lightmap.py` and `mdl.py` read the files and
need no Blender; `importer.py` and `models.py` build the Blender data, `__init__.py` and
`mdl_operator.py` hold the operators. CI runs the
`goldimporter/bsp.py`, `wad.py`, `textures.py`, `lightmap.py`, `decals.py`, `sky.py`, `spr.py`
and `gamefiles.py` read the files and need no Blender; `importer.py` builds the Blender data
(`scenery.py` the decals, sky and sprites) and `__init__.py` holds the operator. CI runs the
tests on Blender 5.3 and attaches the zip to a release when a `v*` tag is pushed.

## License
GPL-3.0-or-later.
