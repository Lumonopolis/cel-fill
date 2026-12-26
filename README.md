# cel-fill

**Paint the first frame and carry its colors through a hand-drawn shot.** Check the moving flats, seal open outlines and export a layered PSD sequence. Your drawings stay in the browser.

[Open Studio](https://lumonopolis.github.io/cel-fill/) · [Watch full-res 24.6 s walkthrough (1280×720)](https://lumonopolis.github.io/cel-fill/showcase/)

[![Ochy-Bala on the cel-fill registration board: 49 fills, light sweep, 26 px tunic seal and PSD export](docs/assets/cel-fill-showcase.webp)](https://lumonopolis.github.io/cel-fill/showcase/)

The film shows 49 fills on frame one, a light sweep and a tunic repair. The rough sequence is adapted from Ochy-Bala (Morevna Project, CC-BY 4.0); 26 px break added for the demo. [Animation by Anastasia Maizhegisheva](web/demos/ATTRIBUTION.md).

---

## Why `cel-fill`

Frame-by-frame flatting and shading burns hours per shot: paint-bucket tools leak through `2–8 px` stroke gaps, morphological closing pinches fingers and hair tips, rough clean-up drawings leave `20–30 px` open cuffs/jackets, Krita Colorize Masks cannot animate across frames, `.ora` won't open natively in Clip Studio Paint / Photoshop / After Effects, and video-diffusion colorizers boil lines and destroy crisp palette indices.

`cel-fill` solves 2D cel ink-and-paint finishing with pure deterministic geometry, region-graph matching, and zero-dependency binary exporters:

- **Closes hand-drawn gaps without pinching fine geometry:** ridge-gated hysteresis ink continuity + active skeleton endpoint/border bridging + trapped-ball exterior guarding closes `2–12 px` stroke gaps while keeping 5-finger hands, thin bangs, and 18-band bull horns sharp, with Voronoi under-stroke overfill eliminating white AA halos.
- **Seal (`B`)** Draw across a break that the automatic gap closure misses. The seal guides stay hidden during playback and in every export. Undo and redo work on individual strokes.
- **Cel shadows (`S`)** Drag the sun around the light ball to cast a single shade inside each painted region. Set the width, depth and tint. PSD and ORA exports keep the shadows on a separate Multiply layer. Flat PNG bundles include shadow mattes.
- **Zero-Dep Layered `.psd` Export (Single Frame & Sequence `.zip`):** PackBits-RLE multi-layer Adobe Photoshop `.psd` files with separate per-swatch flat layers, `Cel Shadows` (`Multiply`), and `Line Art` — opens natively in **Clip Studio Paint, Adobe Photoshop, Procreate, After Effects, and Krita**.
- **In-Motion Animator Review & Live Linked Style Palette:** check flats in motion with drift-free `12 / 24 fps` playback (`Space`), dual onion skin (`O`: `t-1` blue / `t+1` green), uncertainty review (`C` / **To check**), `<5 ms` Live Linked Style Palette recoloring across all frames, and off-main-thread Web Worker WASM analysis so 1080p uploads stay responsive.
- **Zero-ML, zero-upload, bit-exact parity:** identical `0`-pixel-diff output across Python/C99, the freestanding `33 KB` WebAssembly core, and the zero-dependency pure-TypeScript fallback — and byte-for-byte identical `.psd` output between Python and TypeScript.

![Ochy-Bala flats and shadows, a Steppe Bull detail, a sealed break and the exported PSD layers](docs/assets/cel-fill-v02-hero-showcase.png)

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
1. Choose a scene or use **Load frames** with PNG, WebP or JPEG drawings. You can also drop files on the board.
2. Pick a pot and tap a region on frame one. Tap the hex value to change that paint across the shot. Use **Velvet** to spot unpainted holes.
3. If a region opens to the outside, red hatching shows the leak. Use **Seal** (`B`) to draw across the break, then **Paint** (`P`) to fill again. The hatching and seal guides stay out of exports.
4. Press `Space` to play at 12 or 24 fps. Tap **To check** to inspect uncertain frames. Turn on **Shadow** (`S`) and drag the sun to move the light.
5. Choose a format under **Ship**. **Shipped** records the last download.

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

# Exercise the Studio and render the film with FFmpeg on PATH
python -m pip install numpy pillow playwright
python -m playwright install chromium
python tests/playwright_studio_qa.py
python scripts/render_showcase_video.py --review-dir bench/results/film
```

Full single-frame (`1920×1080`), 13-shot articulated multi-frame, 283.2M-pixel 3-way parity, PSD/Cel-Shadow/Barrier verification, and real-art production benchmark tables live in [`BENCHMARKS.md`](BENCHMARKS.md).

## Demo Art Attribution & License
- **Code:** All `cel-fill` source code (`python/`, `packages/`, `web/*.{html,css,js}`, `plugins/`, `bench/`, `tests/`) is licensed under the **MIT License** ([`LICENSE`](LICENSE)).
- **Sample Line Art:** Built-in Studio demos (`web/demos/*_sheet.png`) and showcase images and video (`docs/assets/`) feature hand-drawn animation frames from **Ochy-Bala — Episode 1** by **Anastasia Maizhegisheva / Morevna Project**, licensed under [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) (`https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01`). See [`web/demos/ATTRIBUTION.md`](web/demos/ATTRIBUTION.md) for exact scene paths and modifications.
- **Studio fonts** [Jost](web/fonts/jost-OFL.txt) under the SIL Open Font License and [Permanent Marker](web/fonts/permanent-marker-Apache-2.0.txt) under Apache 2.0.
