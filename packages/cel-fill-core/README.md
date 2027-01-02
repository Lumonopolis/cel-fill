# `cel-fill-core`

Zero-dependency TypeScript + freestanding `41.6 KiB` (`42,550 B`) WebAssembly SIMD128 engine for deterministic 2D cel animation gap closing, cross-frame region propagation, anime `kage-sen` shadow-line handling, and layered `.psd`/`.png`/`.ora`/Spritesheet export (`7.4×` faster `1080p` WASM-SIMD128 analysis at `15.1 ms/frame` median and `0.79 ms` live click ripple in `v0.4.1`).

- **Live Browser Studio:** https://lumonopolis.github.io/cel-fill/
- **18 s Walkthrough (1080p):** https://lumonopolis.github.io/cel-fill/showcase/
- **Repository:** https://github.com/Lumonopolis/cel-fill

## Usage
```ts
import { initWasm, analyzeShot, propagateLabels, exportFlatPngSequenceZip } from "cel-fill-core";

await initWasm(); // optional; falls back to bit-exact pure-TS pixel.ts if skipped
const cache = analyzeShot(lineGrays, width, height, { maxGapPx: 8 });
const result = propagateLabels(cache, { 0: { 1: 1, 2: 2 } });
const zipBytes = await exportFlatPngSequenceZip(cache, result, palette);
```
