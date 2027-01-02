# Cel Fill for Blender (4.3–5.2+)

Deterministic cross-frame gap-closing flatting and anime `kage-sen` (red, blue, and green shadow-line) propagation for Blender 4.3–5.2+ Grease Pencil v3 (`GREASEPENCIL`). Everything runs locally with no `pip`, no external downloads, and no ML models.

## Install

1. Download `blender-cel-fill-v0.4.1.zip` from [GitHub Releases](https://github.com/Lumonopolis/cel-fill/releases) (or build it locally with `python3 scripts/build_plugins.py`).
2. In Blender, open **Edit → Preferences → Get Extensions → ▾ → Install from Disk...** and select the ZIP, or drag and drop the ZIP straight into Blender.
3. Select any Grease Pencil object and open **3D Viewport → Sidebar (N) → Cel Fill**.

## Use

1. Keep your animated cleanup lines on your Grease Pencil layer (black ink plus optional red, blue, or green anime `kage-sen` shadow and highlight strokes).
2. Click **+ Seeds** to create a **`Cel Fill Seeds`** layer and drop color dabs or filled shapes on Frame 0, plus optional correction keys on later frames.
3. If a drawing has a very wide gap, click **+ Barriers** to draw an invisible seal across the opening.
4. Click **Fill shot**. Clean, depth-ordered vector fill polygons (with transparent hole cutouts) land on **`Cel Fill Flats`** below your lines, using linked `CelFill_*` materials so editing any material color updates the whole shot right away.

Licensed under GPL-3.0-or-later ([LICENSE](LICENSE)).
