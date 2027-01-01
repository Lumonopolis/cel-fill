# `cel-fill-core`

Zero-dependency TypeScript + freestanding `41.6 KiB` (`42,550 B`) WebAssembly SIMD128 engine for deterministic 2D cel animation flat-color gap closing, cross-frame region propagation, and layered PSD/PNG/ZIP/OpenRaster/Spritesheet export.

- **Live Browser Studio:** https://lumonopolis.github.io/cel-fill/
- **Repository:** https://github.com/Lumonopolis/cel-fill

## Usage
```ts
import { initWasm, analyzeShot, propagateLabels, exportFlatPngSequenceZip } from "cel-fill-core";

await initWasm(); // optional; falls back to bit-exact pure-TS pixel.ts if skipped
const cache = analyzeShot(lineGrays, width, height, { maxGapPx: 8 });
const result = propagateLabels(cache, { 0: { 1: 1, 2: 2 } });
const zipBytes = await exportFlatPngSequenceZip(cache, result, palette);
```
