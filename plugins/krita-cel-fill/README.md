# Krita 5.2+ / 5.3+ Plugin: `cel-fill` (Zero-Pip 1-Click ZIP)

Self-contained deterministic cross-frame cel flat-color & anime `kage-sen` shadow-line propagator for Krita 5.2+ and 5.3+ (zero `pip`, zero NumPy, zero Pillow, zero ML).

## 1-Click Install
1. Download `krita-cel-fill-v0.4.0.zip` (or build locally via `python3 scripts/build_plugins.py`).
2. In Krita, open **`Tools → Scripts → Import Python Plugin from File...`** and select `krita-cel-fill-v0.4.0.zip`.
3. Restart Krita and enable **Cel Fill Studio** in **`Settings → Configure Krita → Python Plugin Manager`**.
4. Open the dockable panel via **`Settings → Dockers → Cel Fill`**.

## Workflow
1. Select your animated line-art Paint Layer (supports black ink plus red/blue/green anime `kage-sen` shadow/highlight trace lines).
2. Click **`+ Seeds`** and drop flat colour fills on Frame 0 (and optional correction keyframes).
3. *(Optional)* Click **`+ Barriers`** to draw invisible gap seals across wide open regions (`>16 px`).
4. Click **`Fill shot`** — crisp animated flats appear on **`Cel Fill Flats`** (plus optional **`Cel Fill Shadows`** multiply layer and **`Cel Fill Clean Line Art`** with colour lines cleanly absorbed).
5. Use **`Check N`** when uncertain frames appear, or click any colour chip in **`Palette`** to recolour that region class across every frame instantaneously.
