# Krita Plugin: `cel-fill`

Deterministic cross-frame cel flat-color propagator for Krita 5.x (zero ML, CPU-only).

## Install
1. Install the `cel-fill` Python package into Krita's Python environment (or add `python/` from this repository to `PYTHONPATH`).
2. Copy `krita_cel_fill.desktop` and `krita_cel_fill/` into Krita's `pykrita` resource directory (`Settings -> Manage Resources -> Open Resource Folder -> pykrita/`).
3. Restart Krita and enable **Cel Fill Propagator** in `Settings -> Configure Krita -> Python Plugin Manager`.

## Usage
1. Paint flat colors on Frame 0 (and any optional correction keyframes) on a layer named **`Cel Fill Seeds`** (or the layer directly below your line art).
2. Select your animated line-art Paint Layer.
3. Run **`Tools -> Scripts -> Cel Fill: Propagate Flat Colors`**.
4. Crisp transparent flat-color frames are written to **`Cel Fill Flats`** underneath your line art.
