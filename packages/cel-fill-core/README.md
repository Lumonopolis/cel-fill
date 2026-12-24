# `cel-fill-core`

Zero-dependency TypeScript + freestanding `28 KB` WebAssembly engine for deterministic 2D cel animation flat-color gap closing, cross-frame region propagation, and PNG/ZIP/OpenRaster/Spritesheet export.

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
