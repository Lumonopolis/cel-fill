# cel-fill

**Paint Keyframe 1 once. Flat, cel-shade, seal rough gaps, and export layered `.psd` files across your whole 2D cel animation shot — directly in the browser, with zero generative AI and zero uploads.**

[**Open Live Studio -> https://lumonopolis.github.io/cel-fill/**](https://lumonopolis.github.io/cel-fill/)

![cel-fill v0.2 hero showcase: 12-frame Ochy-Bala flats and auto cel-shadows, Steppe Bull horn bands, Invisible Gap-Barrier Pen sealing a 26px break, and exploded layered PSD stack](docs/assets/cel-fill-v02-hero-showcase.png)
*Real hand-drawn production cleanup animation from Ochy-Bala — Episode 1 (Anastasia Maizhegisheva / Morevna Project, CC-BY 4.0) flatted, cel-shaded, gap-sealed, and exported to multi-layer `.psd` via a 33 KB local WebAssembly engine.*

---

## Why `cel-fill`

Frame-by-frame flatting and shading burns hours per shot: paint-bucket tools leak through `2–8 px` stroke gaps, morphological closing pinches fingers and hair tips, rough clean-up drawings leave `20–30 px` open cuffs/jackets, Krita Colorize Masks cannot animate across frames, `.ora` won't open natively in Clip Studio Paint / Photoshop / After Effects, and video-diffusion colorizers boil lines and destroy crisp palette indices.

`cel-fill` solves 2D cel ink-and-paint finishing with pure deterministic geometry, region-graph matching, and zero-dependency binary exporters:

- **Closes hand-drawn gaps without pinching fine geometry:** ridge-gated hysteresis ink continuity + active skeleton endpoint/border bridging + trapped-ball exterior guarding closes `2–12 px` stroke gaps while keeping 5-finger hands, thin bangs, and 18-band bull horns sharp, with Voronoi under-stroke overfill eliminating white AA halos.
- **Invisible Gap-Barrier Pen (`B`):** when rough animation leaves a wide `18–30 px` open jacket or missing edge beyond auto-bridging, draw a quick invisible barrier stroke directly on the frame to seal the leak in `<15 ms` with zero uncolored slit — completely invisible during playback and in every export, with full Undo/Redo.
- **Deterministic Multi-Frame Auto Cel-Shadowing (`S` + Light Puck):** drag the 2D Light Puck to synthesize crisp, temporally coherent 1-tone anime cel shadows from interior distance-field normals, clipped strictly inside each painted region, with Width, Multiply Depth, and Cool/Warm/Slate studio tint presets — exported as a dedicated `Cel Shadows` (`Multiply`) layer in `.psd`, `.ora`, and PNG zips.
- **Zero-Dep Layered `.psd` Export (Single Frame & Sequence `.zip`):** PackBits-RLE multi-layer Adobe Photoshop `.psd` files with separate per-swatch flat layers, `Cel Shadows` (`Multiply`), and `Line Art` — opens natively in **Clip Studio Paint, Adobe Photoshop, Procreate, After Effects, and Krita**.
- **In-Motion Animator Review & Live Linked Style Palette:** check flats in motion with drift-free `12 / 24 fps` playback (`Space`), dual onion skin (`O`: `t-1` blue / `t+1` green), Confidence Heatmap triage (`C` / `?` jump), `<5 ms` Live Linked Style Palette recoloring across all frames, and off-main-thread Web Worker WASM analysis so 1080p uploads stay responsive.
- **Zero-ML, zero-upload, bit-exact parity:** identical `0`-pixel-diff output across Python/C99, the freestanding `33 KB` WebAssembly core, and the zero-dependency pure-TypeScript fallback — and byte-for-byte identical `.psd` output between Python and TypeScript.

![cel-fill Studio with Auto Cel-Shadows and interactive 2D Light Puck on Ochy-Bala](docs/assets/studio-hero-ochy.png)
*Browser Studio with Auto Cel-Shadows, interactive 2D Light Puck, Barrier Pen (`B`), Linked Style Palette, and instant cross-frame ripple running 100% locally.*

## Exports & Integrations

Every export runs 100% locally in both the Browser Studio and Python CLI:

- **Layered Frame (`.psd`) & Layered Sequence (`.psd .zip`)** — PackBits-RLE multi-layer Adobe `.psd` (`Line Art` + optional `Cel Shadows [Multiply]` + per-swatch flat layers) for Clip Studio Paint, Photoshop, Procreate, After Effects, and Krita.
- **Transparent Flat PNG Sequence (`.zip`)** — ready to import beneath line art in Krita (`File -> Import Animation Frames`), OpenToonz/Tahoma2D, Blender, or Toon Boom (includes `shadows/` matte PNGs when Cel Shadows are enabled).
- **Per-Color Alpha Mattes (`.zip`)** — isolated per-swatch matte sequences for compositing.
- **Layered OpenRaster (`.ora`)** — line art + optional `svg:multiply` `Cel Shadows` + color-separated flat layers.
- **Animated Spritesheet + JSON Manifest (`.zip`)** — frame/palette metadata for Godot, Unity, or Aseprite.
- **Krita 5.x Plugin (`plugins/krita-cel-fill/`)** — writes propagated flat frames directly onto a `Cel Fill Flats` layer underneath your animated line-art layer.

## Quickstart

### 1. Browser Studio (Zero Install)
Open [**https://lumonopolis.github.io/cel-fill/**](https://lumonopolis.github.io/cel-fill/) or run locally from any static server:
```bash
python3 -m http.server -d web 8080
```
Drop a PNG/WebP/JPEG line-art sequence onto the stage (or pick any built-in sample), paint Keyframe 1, seal any wide `20+ px` rough breaks with **Barrier (`B`)**, drag the **Shadow (`S`)** Light Puck if desired, check motion at `12/24 fps` (`Space`), and export `.psd` or `.zip`.

### 2. Python Library & CLI
Requires Python `>=3.10` and a standard C99 compiler (`cc`, `clang`, or `gcc`) to compile the bundled single-file `_accel.c` accelerator on first import.

```bash
pip install cel-fill
# or directly from source:
pip install "git+https://github.com/Lumonopolis/cel-fill.git"

# Propagate flats + auto cel-shadows and export a layered PSD sequence ZIP
cel-fill path/to/frames/ --seed keyframe0_flat.png --out shot_psd.zip --format psd-zip --cel-shadow
```
Supported `--format` options: `psd`, `psd-zip`, `png-zip`, `mattes`, `ora`, `spritesheet` (with optional `--cel-shadow`, `--light-angle`, `--shadow-width`, `--shadow-opacity`, `--shadow-tint`).

```python
from cel_fill import CelShadowOptions, Swatch, analyze_shot, export_layered_psd, propagate_labels

cache = analyze_shot(line_gray_frames, max_gap_px=8)
result = propagate_labels(cache, {0: {region_id: swatch_id}})
psd_bytes = export_layered_psd(
    cache,
    result,
    [Swatch(1, "Skin", "#f4bc9c")],
    frame_idx=0,
    cel_shadow=CelShadowOptions(enabled=True, light_x=-0.7071, light_y=-0.7071, width_px=12.0),
)
```

### 3. TypeScript / WebAssembly (`cel-fill-core`)
```ts
import {
  initWasm,
  analyzeShot,
  propagateLabels,
  rasterizeBarrierStrokes,
  updateFrameInShot,
  exportLayeredPsd,
} from "cel-fill-core";

await initWasm(); // 33 KB WASM; omit to use bit-exact pure-TS fallback
let cache = analyzeShot(lineGrays, width, height, { maxGapPx: 8 });
const barrierMask = rasterizeBarrierStrokes([{ points: [[120, 48], [150, 48]] }], width, height);
cache = updateFrameInShot(cache, 0, lineGrays[0], { barrierMask });
const result = propagateLabels(cache, { 0: { 1: 1, 2: 2 } });
const psdBytes = exportLayeredPsd(cache, result, palette, 0, { enabled: true, widthPx: 12 });
```

### 4. Krita 5.x Plugin
See [`plugins/krita-cel-fill/README.md`](plugins/krita-cel-fill/README.md) for 3-step `pykrita` installation and usage.

## Development & Verification
```bash
# Rebuild 33 KB WASM (requires clang + wasm-ld) and browser Studio bundle
./scripts/build_wasm.sh && ./scripts/build_web.sh

# Run TypeScript + WASM unit tests
(cd packages/cel-fill-core && npm install && npm run typecheck && npm run build && npm test)

# Run 3-way Python/C99 <-> WASM <-> Pure-TS 0-diff parity + PSD + exporter + Krita tests
pytest -s tests/test_cel_fill.py tests/test_exporters_and_krita.py
```

Full single-frame (`1920×1080`), 13-shot articulated multi-frame, 283.2M-pixel 3-way parity, PSD/Cel-Shadow/Barrier verification, and real-art production benchmark tables live in [`BENCHMARKS.md`](BENCHMARKS.md).

## Demo Art Attribution & License
- **Code:** All `cel-fill` source code (`python/`, `packages/`, `web/*.{html,css,js}`, `plugins/`, `bench/`, `tests/`) is licensed under the **MIT License** ([`LICENSE`](LICENSE)).
- **Sample Line Art:** Built-in Studio demos (`web/demos/*_sheet.png`) and README showcase images (`docs/assets/*.png`) feature hand-drawn animation frames from **Ochy-Bala — Episode 1** by **Anastasia Maizhegisheva / Morevna Project**, licensed under [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) (`https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01`). See [`web/demos/ATTRIBUTION.md`](web/demos/ATTRIBUTION.md) for exact scene paths and modifications.
