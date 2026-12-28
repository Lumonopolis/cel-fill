# Blender 4.3+ / 5.x Extension: `cel-fill` (Grease Pencil v3, Zero-Pip 1-Click ZIP)

Self-contained deterministic cross-frame gap-closing flatting and anime `kage-sen` (red/blue/green shadow-line) propagator for **Blender 4.3+, 4.4, 4.5, and 5.x Grease Pencil v3** (`GREASEPENCIL`). Zero `pip`, zero external downloads, zero ML.

## 1-Click Install
1. Download `blender-cel-fill-v0.4.0.zip` (or build locally via `python3 scripts/build_plugins.py`).
2. In Blender 4.3+ / 5.x, open **`Edit → Preferences → Get Extensions → ▾ (top-right) → Install from Disk...`** (or drag-and-drop the `.zip` into Blender).
3. Select any **Grease Pencil** object and open the **`3D Viewport → Sidebar (N) → Cel Fill`** tab.

## Workflow
1. Keep animated line art on your Grease Pencil layer (supports black ink plus red/blue/green anime `kage-sen` shadow/highlight strokes).
2. Click **`+ Seeds`** to create **`Cel Fill Seeds`** and paint filled shapes or color dabs on Frame 0 (plus optional correction keyframes).
3. *(Optional)* Click **`+ Barriers`** to draw invisible seals across very wide gaps.
4. Click **`Fill shot`** — clean, depth-ordered vector fill polygons (with exact transparent hole cutouts) are written onto **`Cel Fill Flats`** below your lines, using linked `CelFill_*` materials so editing any material's fill colour updates the entire animation instantaneously.
