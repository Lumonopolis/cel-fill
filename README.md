# cel-fill

**Paint Keyframe 1 once. Propagate crisp, palette-indexed flat colors across your whole 2D cel animation shot — directly in the browser, with zero generative AI and zero uploads.**

[**Open Live Studio -> https://lumonopolis.github.io/cel-fill/**](https://lumonopolis.github.io/cel-fill/)

![cel-fill Studio showing hand-drawn Ochy-Bala animation flatted across 12 frames](docs/assets/studio-hero-ochy.png)
*Browser Studio flatting real hand-drawn cleanup line art from Ochy-Bala — Episode 1 (Anastasia Maizhegisheva / Morevna Project, CC-BY 4.0) via a 28 KB freestanding WebAssembly core.*

---

## Why `cel-fill`

Hand-drawn frame-by-frame flat coloring burns hours per shot: paint-bucket tools leak through tiny `2–8 px` stroke gaps, morphological closing pinches fingers and hair tips, anti-aliased brushes leave white halos under strokes, Krita Colorize Masks cannot animate across frames, and video-diffusion colorizers boil lines and destroy crisp palette indices.

`cel-fill` solves cel flatting with pure deterministic geometry and region-graph matching:

- **Closes hand-drawn gaps without wrecking fine geometry:** ridge-gated hysteresis ink extraction + active skeleton endpoint/border bridging + trapped-ball exterior guarding closes `2–12 px` stroke gaps while keeping 5-finger hands, thin bangs, and horn bands sharp, with under-stroke Voronoi overfill to eliminate anti-aliased white halos.
- **Survives blinks, smears, and occlusions:** combines coarse optical flow, containment/inclusion trees, region-adjacency graphs, and Hungarian assignment to carry flat palette IDs across multi-frame full occlusions, eye blinks, fast smears, and crossing characters.
- **Instant artist ripple (`<10 ms`) & Confidence Triage:** click any frame to correct a newly-unoccluded region and watch downstream frames update in ~`1–2 ms`; toggle the **Confidence Heatmap** (`C`) or click the `?` triage badge to jump straight to ambiguous regions.
- **Live Linked Style Palette (`<5 ms`):** edit any palette swatch color once to instantaneously recolor that region class across every frame in the shot — reflected cleanly in all exports, with full Undo/Redo/Reset.
- **Zero-ML, zero-upload, bit-exact 3-way parity:** identical `0`-pixel-diff output across the Python/C99 core, the freestanding `28 KB` browser WebAssembly binary, and the zero-dependency pure-TypeScript fallback.

![Real hand-drawn Ochy-Bala animation sequences flatted from Keyframe 1](docs/assets/real-art-flatting-sheet.png)
*Cold 1-keyframe propagation across 4 real hand-drawn production sequences from Ochy-Bala (CC-BY 4.0): Ochy-Bala, Armor Morph, Altai Warrior, and Steppe Bull.*

![Live Linked Style Palette recoloring tunic to emerald across all 12 frames in 1.4 ms](docs/assets/linked-palette-recolor.png)
*Live Linked Style Palette editing recolors every matching region across all 12 frames in 1.4 ms without re-running propagation.*

## Exports & Integrations

Every export runs 100% locally in both the Browser Studio and Python CLI:

- **Transparent Flat PNG Sequence (`.zip`)** — ready to import beneath line art in Krita (`File -> Import Animation Frames`), OpenToonz/Tahoma2D, Clip Studio Paint, Blender, After Effects, or Toon Boom.
- **Per-Color Alpha Mattes (`.zip`)** — isolated per-swatch matte sequences for instant cel-shading and compositing.
- **Layered OpenRaster (`.ora`)** — line art + color-separated flat layers for static/keyframe editing.
- **Animated Spritesheet + JSON Manifest (`.zip`)** — frame/palette metadata for Godot, Unity, or Aseprite.
- **Krita 5.x Plugin (`plugins/krita-cel-fill/`)** — writes propagated flat frames directly onto a `Cel Fill Flats` layer underneath your animated line-art layer.

## Quickstart

### 1. Browser Studio (Zero Install)
Open [**https://lumonopolis.github.io/cel-fill/**](https://lumonopolis.github.io/cel-fill/) or run locally from any static server:
```bash
python3 -m http.server -d web 8080
```
Drop a PNG/WebP/JPEG line-art sequence directly onto the stage (or pick any built-in sample), paint Keyframe 1, adjust the **Gap** slider if needed, inspect any `?` flagged frames, and export.

### 2. Python Library & CLI
Requires Python `>=3.10` and a standard C99 compiler (`cc`, `clang`, or `gcc`) to compile the bundled single-file `_accel.c` accelerator on first import.

```bash
pip install cel-fill
# or directly from source:
pip install "git+https://github.com/Lumonopolis/cel-fill.git"

# Propagate flats from a painted Keyframe 0 onto a PNG sequence
cel-fill path/to/frames/ --seed keyframe0_flat.png --out flats.zip --format png-zip
```
Supported `--format` options: `png-zip`, `mattes`, `ora`, `spritesheet`.

```python
from cel_fill import analyze_shot, propagate_labels

cache = analyze_shot(line_gray_frames, max_gap_px=8)
result = propagate_labels(cache, edits={0: {region_id: swatch_id}})
flat_frames = result.render_all()
```

### 3. TypeScript / WebAssembly (`cel-fill-core`)
```ts
import { initWasm, analyzeShot, propagateLabels, exportFlatPngSequenceZip } from "cel-fill-core";

await initWasm(); // 28 KB WASM; omit to use bit-exact pure-TS fallback
const cache = analyzeShot(lineGrays, width, height, { maxGapPx: 8 });
const result = propagateLabels(cache, { 0: { 1: 1, 2: 2 } });
const zipBytes = await exportFlatPngSequenceZip(cache, result, palette);
```

### 4. Krita 5.x Plugin
See [`plugins/krita-cel-fill/README.md`](plugins/krita-cel-fill/README.md) for 3-step `pykrita` installation and usage.

## Development & Verification
```bash
# Rebuild 28 KB WASM (requires clang + wasm-ld) and browser Studio bundle
./scripts/build_wasm.sh && ./scripts/build_web.sh

# Run TypeScript + WASM unit tests
(cd packages/cel-fill-core && npm install && npm run typecheck && npm run build && npm test)

# Run 3-way Python/C99 <-> WASM <-> Pure-TS 0-diff parity + exporter + Krita tests
pytest -s tests/test_cel_fill.py tests/test_exporters_and_krita.py
```

Full single-frame (`1920×1080`), 13-shot articulated multi-frame, 283.2M-pixel 3-way parity, and real-art production benchmark tables live in [`BENCHMARKS.md`](BENCHMARKS.md).

## Demo Art Attribution & License
- **Code:** All `cel-fill` source code (`python/`, `packages/`, `web/*.{html,css,js}`, `plugins/`, `bench/`, `tests/`) is licensed under the **MIT License** ([`LICENSE`](LICENSE)).
- **Sample Line Art:** Built-in Studio demos (`web/demos/*_sheet.png`) and README showcase images (`docs/assets/*.png`) feature hand-drawn animation frames from **Ochy-Bala — Episode 1** by **Anastasia Maizhegisheva / Morevna Project**, licensed under [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) (`https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01`). See [`web/demos/ATTRIBUTION.md`](web/demos/ATTRIBUTION.md) for exact scene paths and modifications.
