# cel-fill

Paint one frame and carry its colors through the shot. Close line gaps, seal open outlines, cast cel shadows, and export layered PSD sequences from the Studio, Python, or TypeScript — or send propagated flats to a layer in Krita.

**Try it:** [Browser Studio](https://lumonopolis.github.io/cel-fill/) · [Watch Film (24.6 s, 1280×720)](https://lumonopolis.github.io/cel-fill/showcase/) · [Benchmarks](BENCHMARKS.md)

<p align="center">
  <a href="https://lumonopolis.github.io/cel-fill/showcase/">
    <img src="docs/assets/cel-fill-showcase.webp" alt="Ochy-Bala on the cel-fill registration board: 49 fills, light sweep, 26 px tunic seal and PSD export" width="100%" />
  </a>
  <br />
  <em>Silent preview — <a href="https://lumonopolis.github.io/cel-fill/showcase/">click to watch the full 24.6 s walkthrough (1280×720)</a> · <a href="https://lumonopolis.github.io/cel-fill/">Open Studio</a></em>
</p>

## Why use it

- **Closes stroke gaps without pinching fine art:** Bridges `2–12 px` gaps in hand-drawn ink while keeping fingers, hair tips, and thin lines sharp, and fills under anti-aliased strokes to reduce light fringes.
- **Seal (`B`) for wider breaks:** Draw an invisible barrier across open cuffs or rough outlines that automatic gap closing misses. Guides stay hidden during playback and out of every export, with stroke undo/redo.
- **Cel shadows (`S`):** Drag the light ball to cast a directional shadow inside each painted region on a separate Multiply layer (or shadow mattes for PNG sequences).
- **In-motion review & live palette:** Scrub and play at `12 / 24 fps` (`Space`) with dual onion skin (`O`), jump to uncertain regions (**To check**, `C`), and recolor any swatch across the shot in `< 5 ms` on the test shot.
- **Your files stay on your device:** Pure CPU geometry with no neural weights — identical output across Python/C99, the freestanding `33.4 KiB` WASM kernel, and pure TypeScript.

## Using the Studio

Open the [Browser Studio](https://lumonopolis.github.io/cel-fill/) (or serve `web/` locally with `python3 -m http.server -d web 8080`):

1. Choose a demo or load PNG, WebP, or JPEG frames by clicking **Load frames** or dropping files onto the board.
2. Pick a paint pot and tap a region on frame one. Edit the hex value to recolor that swatch across the shot. Toggle **Velvet** to spot unpainted holes.
3. If a fill is rejected, the Studio marks the open region in red. Use **Seal** (`B`) to close the gap, then **Paint** (`P`) to repaint.
4. Press `Space` to play at 12 or 24 fps, tap **To check** to inspect uncertain frames, or turn on **Shadow** (`S`) and drag the light ball.
5. Pick an export under **Ship**.

## Exports

- **Layered `.psd` (single frame or sequence `.zip`):** Per-swatch flat layers, optional `Cel Shadows` (`Multiply`), and `Line Art` — opens natively in Clip Studio Paint, Photoshop, Procreate, After Effects, and Krita.
- **Transparent flat PNG sequence (`.zip`):** Ready to import beneath line art in Krita, OpenToonz/Tahoma2D, Blender, or Toon Boom (includes `shadows/` mattes when enabled).
- **Per-color alpha mattes (`.zip`)**, **layered OpenRaster (`.ora`)**, and **animated spritesheet + JSON manifest (`.zip`)** for compositing and game engines.
- **Krita 5.x plugin ([`plugins/krita-cel-fill/`](plugins/krita-cel-fill/README.md)):** Writes propagated flats directly to a `Cel Fill Flats` layer beneath animated line art.

## Quickstart

Requires Python `>= 3.10` and a C99 compiler (`cc`, `clang`, or `gcc`) on first native use. Download `cel_fill-0.3.0-py3-none-any.whl` from [GitHub Releases](https://github.com/Lumonopolis/cel-fill/releases) or install from a local checkout:

```bash
pip install ./cel_fill-0.3.0-py3-none-any.whl   # or from a checkout: pip install -e .
cel-fill path/to/frames/ --seed keyframe0_flat.png --out shot_psd.zip --format psd-zip --cel-shadow
# Formats: psd, psd-zip, png-zip, mattes, ora, spritesheet
```

```python
from cel_fill import CelShadowOptions, Swatch, analyze_shot, export_layered_psd, propagate_labels

cache = analyze_shot(line_gray_frames, max_gap_px=8)
result = propagate_labels(cache, {0: {region_id: swatch_id}})
psd_bytes = export_layered_psd(
    cache, result, [Swatch(1, "Skin", "#f4bc9c")], frame_idx=0,
    cel_shadow=CelShadowOptions(enabled=True, light_x=-0.7071, light_y=-0.7071, width_px=12.0),
)
```

```ts
// Download cel-fill-core-0.3.0.tgz from GitHub Releases: npm install ./cel-fill-core-0.3.0.tgz
import { initWasm, analyzeShot, propagateLabels, exportLayeredPsd } from "cel-fill-core";

await initWasm(); // 33.4 KiB WASM kernel; omit for identical pure-TS fallback
const cache = analyzeShot(lineGrays, width, height, { maxGapPx: 8 });
const result = propagateLabels(cache, { 0: { 1: 1, 2: 2 } });
const psdBytes = exportLayeredPsd(cache, result, palette, 0, { enabled: true, widthPx: 12 });
```

## Benchmarks

| Benchmark | Naive Flood | Morph Close | Flow Majority | **`cel-fill`** |
| --- | ---: | ---: | ---: | ---: |
| 1080p gap closing (`2–8 px`, 8 cases, IoU ↑) | 0.591 | 0.930 | — | **0.997** (`100 ms/f`) |
| 13-shot propagation (1 keyframe, Macro-IoU ↑) | 0.478 | 0.565 | 0.814 | **0.949** (`0.19%` flip) |
| Full occlusion & re-entry shot (Macro-IoU ↑) | 0.379 | 0.484 | 0.520 | **0.877** |

Full per-shot scores, 3-way pixel parity (`Python/C99 ↔ 33.4 KiB WASM kernel ↔ Pure TS`), and real-art timings: [BENCHMARKS.md](BENCHMARKS.md).

## Limits and license

Automatic gap closing handles `2–12 px` breaks; wider open outlines (such as `20–30 px` rough cuffs) require a quick **Seal (`B`)** stroke. The Python package compiles a bundled single-file C99 accelerator on first native use, so `cc`, `clang`, or `gcc` must be available.

- **Code:** [MIT](LICENSE).
- **Sample line art:** Built-in Studio demos (`web/demos/*_sheet.png`) and showcase media (`docs/assets/`) adapt hand-drawn animation frames from **Ochy-Bala — Episode 1** by **Anastasia Maizhegisheva / Morevna Project**, licensed under [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) (`https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01`); a `26 px` tunic break was added for the seal demo. See [`web/demos/ATTRIBUTION.md`](web/demos/ATTRIBUTION.md).
- **Studio fonts:** [Jost](web/fonts/jost-OFL.txt) under the SIL Open Font License 1.1 and [Permanent Marker](web/fonts/permanent-marker-Apache-2.0.txt) under Apache 2.0.
