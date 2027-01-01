# cel-fill

**Paint the first frame and carry its colors through a hand-drawn shot.** Built for **prepared, closed drawings with artist review**: fill frame one, step flagged regions one at a time, seal open breaks, and export layered PSDs or native Krita / Blender flats. Your drawings stay local.

[Open Studio](https://lumonopolis.github.io/cel-fill/) · [Watch the 59.1 s walkthrough (1080p)](https://lumonopolis.github.io/cel-fill/showcase/) · [Download Krita 5.3 & Blender 5.2 ZIPs](https://github.com/Lumonopolis/cel-fill/releases/latest) · [Benchmarks](BENCHMARKS.md)

<p align="center">
  <a href="https://lumonopolis.github.io/cel-fill/showcase/">
    <img src="docs/assets/cel-fill-v04.webp" alt="cel-fill v0.4.0 walkthrough: kage-sen shadow-line absorption, Krita 5.3 & Blender 5.2 native propagation, single-region Check stepping, and layered PSD export" width="100%" />
  </a>
  <br />
  <em>Preview — <a href="https://lumonopolis.github.io/cel-fill/showcase/">click to watch the full 59.1 s 1080p film</a> · <a href="https://lumonopolis.github.io/cel-fill/">Open Studio</a></em>
</p>

The walkthrough demonstrates real production line art across `kage-sen` shadow-line absorption, Krita 5.3, Blender 5.2 Grease Pencil v3, single-region `Check` stepping, and layered PSD export. Adapted from *Ochy-Bala — Episode 1* (Morevna Project, CC-BY 4.0); [Animation by Anastasia Maizhegisheva](web/demos/ATTRIBUTION.md).

---

## Why `cel-fill`

Frame-by-frame flatting and shading burns hours per shot: paint-bucket tools leak through `2–8 px` stroke gaps, morphological closing pinches fingers and hair tips, rough clean-up drawings leave `20–30 px` open cuffs/jackets, Krita Colorize Masks cannot animate across frames, `.ora` won't open natively in Clip Studio Paint / Photoshop / After Effects, and video-diffusion colorizers boil lines and destroy crisp palette indices.

`cel-fill` solves 2D cel ink-and-paint finishing with pure deterministic geometry, region-graph matching, and zero-dependency binary exporters:

- **Closes hand-drawn gaps without pinching fine geometry:** ridge-gated hysteresis ink continuity + active skeleton endpoint/border bridging + trapped-ball exterior guarding closes `2–12 px` stroke gaps while keeping 5-finger hands, thin bangs, and 18-band bull horns sharp, with Voronoi under-stroke overfill eliminating white AA halos.
- **Seal (`B`)** Draw across a break that the automatic gap closure misses. The seal guides stay hidden during playback and in every export. Undo and redo work on individual strokes.
- **Cel shadows (`S`)** Drag the sun around the light ball to cast a single shade inside each painted region. Set the width, depth and tint. PSD and ORA exports keep the shadows on a separate Multiply layer. Flat PNG bundles include shadow mattes.
- **Zero-Dep Layered `.psd` Export (Single Frame & Sequence `.zip`):** PackBits-RLE multi-layer Adobe Photoshop `.psd` files with separate per-swatch flat layers, `Cel Shadows` (`Multiply`), and `Line Art` — opens natively in **Clip Studio Paint, Adobe Photoshop, Procreate, After Effects, and Krita**.
- **In-Motion Animator Review & Live Linked Style Palette:** check flats in motion with drift-free `12 / 24 fps` playback (`Space`), dual onion skin (`O`: `t-1` blue / `t+1` green), uncertainty review (`C` / **To check**), `<5 ms` Live Linked Style Palette recoloring across all frames, and off-main-thread Web Worker WASM analysis so 1080p uploads stay responsive.
- **Anime `kage-sen` (Red / Blue / Green) trace-line absorption & auto-shading:** subtractive black/chroma ink separation with 2-ring AA fringe removal and black T-junction protection seals red highlight, blue 1st-shadow, and green 2nd-shadow trace lines as fill barriers, strips every trace pixel cleanly from line art, and can auto-derive Highlight / Shadow / Deep Shadow swatches directly from your base flats (`--kage-sen`, `--auto-shade-kage`).
- **Zero-Pip 1-Click Krita 5.3 & Blender 5.2 Extensions (tested):** work directly inside **Krita 5.3** (dockable `Cel Fill` panel with live Linked Palette, `Cel Fill Barriers`, `kage-sen` absorption, one-region-at-a-time `Check` selection stepping, hold-preserving keyframe mode, and animated `Cel Fill Shadows` — zero `pip`, zero NumPy, zero Pillow) or **Blender 5.2** (Grease Pencil v3 Chaikin-smoothed, depth-ordered vector fills with visibility-safe Eberly transparent hole cutouts, single-region `Check` contour stepping, and per-object linked `CelFill_*` materials).
- **Zero-ML, zero-upload, bit-exact parity:** identical `0`-pixel-diff output across Python/C99, the freestanding `41.6 KiB` (`42,550 B`) WebAssembly SIMD128 core, Pure TypeScript, and the zero-dependency standalone plugin engine (C99 + float32-matched Pure Python stdlib) — plus byte-for-byte identical `.psd` output between Python and TypeScript.

![Ochy-Bala flats and shadows, a Steppe Bull detail, a sealed break and the exported PSD layers](docs/assets/cel-fill-v02-hero-showcase.png)

## Exports & Integrations

Every export runs 100% locally in both the Browser Studio and Python CLI:

- **Layered Frame (`.psd`) & Layered Sequence (`.psd .zip`)** — PackBits-RLE multi-layer Adobe `.psd` (`Line Art` + optional `Cel Shadows [Multiply]` + per-swatch flat layers) for Clip Studio Paint, Photoshop, Procreate, After Effects, and Krita.
- **Transparent Flat PNG Sequence (`.zip`)** — ready to import beneath line art in Krita (`File -> Import Animation Frames`), OpenToonz/Tahoma2D, Blender, or Toon Boom (includes `shadows/` matte PNGs when Cel Shadows are enabled).
- **Per-Color Alpha Mattes (`.zip`)** — isolated per-swatch matte sequences for compositing.
- **Layered OpenRaster (`.ora`)** — line art + optional `svg:multiply` `Cel Shadows` + color-separated flat layers.
- **Animated Spritesheet + JSON Manifest (`.zip`)** — frame/palette metadata for Godot, Unity, or Aseprite.
- **Krita 5.3 Animation DockWidget (`dist/krita-cel-fill-v0.4.0.zip`, `72.0 KB`)** — zero-pip, zero-NumPy, zero-Pillow 1-click `.zip` plugin with live Linked Palette recoloring, `Cel Fill Barriers`, `kage-sen` absorption/auto-shading, hold-preserving line-keyframe mode, one-region-at-a-time `Check` stepping, and animated `Cel Fill Shadows`.
- **Blender 5.2 Grease Pencil v3 Extension (`dist/blender-cel-fill-v0.4.0.zip`, `92.3 KB`)** — zero-pip 1-click extension (`blender_manifest.toml`, GPL-3.0-or-later) generating Chaikin-smoothed, depth-ordered vector fill polygons (with visibility-safe Eberly transparent hole cutouts), single-region `Check` contour stepping, and per-object linked `CelFill_*` materials on `Cel Fill Flats`.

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

# Absorb red/blue/green anime kage-sen shadow trace lines & auto-derive shaded swatches
cel-fill path/to/douga_rgba/ --seed keyframe0_flat.png --out shot_kage.psd --format psd --kage-sen --auto-shade-kage
```
Supported `--format` options: `psd`, `psd-zip`, `png-zip`, `mattes`, `ora`, `spritesheet` (with optional `--kage-sen`, `--auto-shade-kage`, `--chroma-thresh`, `--cel-shadow`, `--light-angle`, `--shadow-width`, `--shadow-opacity`, `--shadow-tint`).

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

await initWasm(); // 41.6 KiB WASM-SIMD128; omit to use bit-exact pure-TS fallback
let cache = analyzeShot(lineGrays, width, height, { maxGapPx: 8 });
const barrierMask = rasterizeBarrierStrokes([{ points: [[120, 48], [150, 48]] }], width, height);
cache = updateFrameInShot(cache, 0, lineGrays[0], { barrierMask });
const result = propagateLabels(cache, { 0: { 1: 1, 2: 2 } });
const psdBytes = exportLayeredPsd(cache, result, palette, 0, { enabled: true, widthPx: 12 });
```

### 4. Krita 5.3 & Blender 5.2 Plugins (Tested, Zero-Pip 1-Click ZIP)
Download ready-to-install `.zip` archives from [GitHub Releases (`v0.4.0`)](https://github.com/Lumonopolis/cel-fill/releases/latest) or build locally via `python3 scripts/build_plugins.py` (writes `dist/krita-cel-fill-v0.4.0.zip` and `dist/blender-cel-fill-v0.4.0.zip`):
- **Krita 5.3:** `Tools -> Scripts -> Import Python Plugin from File...` -> select `krita-cel-fill-v0.4.0.zip`, restart, enable **Cel Fill Studio**, and open **`Settings -> Dockers -> Cel Fill`**. See [`plugins/krita-cel-fill/README.md`](plugins/krita-cel-fill/README.md).
- **Blender 5.2 (Grease Pencil v3):** `Edit -> Preferences -> Get Extensions -> Install from Disk...` -> select `blender-cel-fill-v0.4.0.zip`, select a Grease Pencil object, and open **`3D Viewport -> Sidebar (N) -> Cel Fill`**. See [`plugins/blender-cel-fill/README.md`](plugins/blender-cel-fill/README.md).

## Scope & Known Limitations

- **Prepared, closed drawings with artist review:** `cel-fill` is designed for closed cleanup drawings (with barrier strokes on wide breaks) followed by artist review via `Check`. It is not a hands-off auto-colorizer for unclosed roughs.
- **Unprepared open ink (*Ochy-Bala* scene `007`):** On raw drawings with large open or missing boundaries and no barriers or mid-shot seeds, `cel-fill` fails safe by leaving open shapes unfilled (`20.5%` pixel-weighted base fill, `0.000058%` spill across six drawings) rather than bleeding paint across the canvas.
- **`Check` review triage (no blanket precision claim):** `Check` steps through flagged regions one at a time. On *Ochy-Bala* `014` (`12` keys), recall is `100%` for solvable `>500 px` errors both before and after edits, while precision is `62.5%` (Krita 5.3) / `50.0%` (Blender 5.2) before edits and drops to `40%` / `20%` after fixing drawing 12 as real errors clear and 3–4 conservative flags remain.
- **Mid-shot air openings:** Empty-region merge recovery restores regions that return to a Key-0 empty shape; empty air opening mid-shot with no Key-0 counterpart is not auto-restored.
- **Tested host versions:** Native acceptance is verified on **Krita 5.3** (GUI, clean exit `0` via window close and `File > Quit`) and **Blender 5.2.1 LTS** (Grease Pencil v3; live Metal GPU `SpaceView3D` `Check` `POLYLINE_UNIFORM_COLOR` contour overlay verified in GUI with `--debug-gpu`, zero Python/GPU errors).

## Development & Verification
```bash
# Rebuild 41.6 KiB WASM-SIMD128 (requires clang + wasm-ld), Studio bundle, and 1-click plugin ZIPs
./scripts/build_wasm.sh && ./scripts/build_web.sh && python3 scripts/build_plugins.py

# Run TypeScript + WASM unit tests (10/10)
(cd packages/cel-fill-core && npm install && npm run typecheck && npm run build && npm test)

# Run 5-way parity, PSD/exporter, Krita PluginImporter, and Blender GPv3 tests (20/20)
pytest -s tests/test_cel_fill.py tests/test_exporters_and_krita.py tests/test_v04_plugins_and_kage_sen.py

# Exercise the Studio and render the film with FFmpeg on PATH
python -m pip install numpy pillow playwright
python -m playwright install chromium
python tests/playwright_studio_qa.py
python scripts/render_showcase_video.py --review-dir bench/results/film
```

Full single-frame (`1920×1080`), 13-shot articulated multi-frame, 283.2M-pixel 3-way parity, PSD/Cel-Shadow/Barrier verification, and real-art production benchmark tables live in [`BENCHMARKS.md`](BENCHMARKS.md).

## Demo Art Attribution & License
- **Code:** Core `cel-fill` source code (`python/`, `packages/`, `web/*.{html,css,js}`, `plugins/krita-cel-fill/`, `bench/`, `tests/`) is licensed under the **MIT License** ([`LICENSE`](LICENSE)). The Blender Extension (`plugins/blender-cel-fill/`) is licensed under **GPL-3.0-or-later** ([`plugins/blender-cel-fill/LICENSE`](plugins/blender-cel-fill/LICENSE)) for Blender Extensions compatibility.
- **Sample Line Art:** Built-in Studio demos (`web/demos/*_sheet.png`) and showcase images and video (`docs/assets/`) feature hand-drawn animation frames from **Ochy-Bala — Episode 1** by **Anastasia Maizhegisheva / Morevna Project**, licensed under [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) (`https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01`). See [`web/demos/ATTRIBUTION.md`](web/demos/ATTRIBUTION.md) for exact scene paths and modifications.
- **Studio fonts** [Jost](web/fonts/jost-OFL.txt) under the SIL Open Font License and [Permanent Marker](web/fonts/permanent-marker-Apache-2.0.txt) under Apache 2.0.
