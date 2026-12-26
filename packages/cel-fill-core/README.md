# `cel-fill-core`

Zero-dependency TypeScript + freestanding `33.4 KiB` WebAssembly kernel for 2D cel animation flat-color gap closing, cross-frame propagation, cel shadows, and layered PSD / PNG / OpenRaster / spritesheet export.

- **Browser Studio:** https://lumonopolis.github.io/cel-fill/
- **Repository & Benchmarks:** https://github.com/Lumonopolis/cel-fill

## Install

Download `cel-fill-core-0.3.0.tgz` from [GitHub Releases](https://github.com/Lumonopolis/cel-fill/releases):

```bash
npm install ./cel-fill-core-0.3.0.tgz
```

## Quickstart

```ts
import { initWasm, analyzeShot, propagateLabels, exportLayeredPsd } from "cel-fill-core";

await initWasm(); // optional 33.4 KiB WASM kernel; falls back to identical pure-TS if skipped
const cache = analyzeShot(lineGrays, width, height, { maxGapPx: 8 });
const result = propagateLabels(cache, { 0: { 1: 1, 2: 2 } });
const psdBytes = exportLayeredPsd(cache, result, palette, 0, { enabled: true, widthPx: 12 });
```

## License

MIT
