import { readFileSync, writeFileSync } from "node:fs";
import {
  analyzeShot,
  computeCelShadow,
  exportColorMattesZip,
  exportFlatPngSequenceZip,
  exportLayeredOra,
  exportLayeredPsd,
  exportPsdSequenceZip,
  exportSpritesheetBundle,
  initWasm,
  propagateLabels,
  rasterizeBarrierStrokes,
  updateFrameInShot,
  type CelShadowOptions,
  type Swatch,
} from "../src/index.ts";

interface ExportCfg {
  width: number;
  height: number;
  nFrames: number;
  framesPath: string;
  edits: Record<number, Record<number, number>>;
  palette: Swatch[];
  outDir: string;
  celShadow?: CelShadowOptions;
  barrierFrame?: number;
  barrierStrokes?: Array<{ points: Array<[number, number]> }>;
}

const cfg: ExportCfg = JSON.parse(readFileSync(process.argv[2]!, "utf-8"));
await initWasm();

const raw = readFileSync(cfg.framesPath);
const sz = cfg.width * cfg.height;
const frames: Uint8Array[] = [];
for (let t = 0; t < cfg.nFrames; t++) {
  frames.push(new Uint8Array(raw.buffer, raw.byteOffset + t * sz, sz));
}

let cache = analyzeShot(frames, cfg.width, cfg.height, { maxGapPx: 8, backend: "wasm" });
if (cfg.barrierFrame !== undefined && cfg.barrierStrokes) {
  const bmask = rasterizeBarrierStrokes(cfg.barrierStrokes, cfg.width, cfg.height);
  cache = updateFrameInShot(cache, cfg.barrierFrame, frames[cfg.barrierFrame]!, {
    barrierMask: bmask,
    backend: "wasm",
  });
}
const res = propagateLabels(cache, cfg.edits);

const flatZip = await exportFlatPngSequenceZip(cache, res, cfg.palette, false, cfg.celShadow ?? null);
const mattesZip = await exportColorMattesZip(cache, res, cfg.palette);
const oraBytes = await exportLayeredOra(cache, res, cfg.palette, 0, cfg.celShadow ?? null);
const psdBytes = exportLayeredPsd(cache, res, cfg.palette, 0, null);
const psdShadowBytes = cfg.celShadow
  ? exportLayeredPsd(cache, res, cfg.palette, 0, { ...cfg.celShadow, backend: "wasm" })
  : psdBytes;
const psdZipBytes = exportPsdSequenceZip(cache, res, cfg.palette, cfg.celShadow ?? null);
const spriteBundle = await exportSpritesheetBundle(cache, res, cfg.palette, 12, cfg.celShadow ?? null);

writeFileSync(`${cfg.outDir}/flat_ts.zip`, flatZip);
writeFileSync(`${cfg.outDir}/mattes_ts.zip`, mattesZip);
writeFileSync(`${cfg.outDir}/frame0_ts.ora`, oraBytes);
writeFileSync(`${cfg.outDir}/frame0_ts.psd`, psdBytes);
writeFileSync(`${cfg.outDir}/frame0_shadow_ts.psd`, psdShadowBytes);
writeFileSync(`${cfg.outDir}/seq_ts.psd.zip`, psdZipBytes);
writeFileSync(`${cfg.outDir}/spritesheet_ts.zip`, spriteBundle.zipBytes);

if (cfg.celShadow?.enabled) {
  const lbl0 = res.renderFrame(0);
  const shWasm = computeCelShadow(lbl0, cfg.width, cfg.height, {
    lightX: cfg.celShadow.lightX,
    lightY: cfg.celShadow.lightY,
    widthPx: cfg.celShadow.widthPx,
    softness: cfg.celShadow.softness,
    backend: "wasm",
  });
  const shTs = computeCelShadow(lbl0, cfg.width, cfg.height, {
    lightX: cfg.celShadow.lightX,
    lightY: cfg.celShadow.lightY,
    widthPx: cfg.celShadow.widthPx,
    softness: cfg.celShadow.softness,
    backend: "ts",
  });
  writeFileSync(`${cfg.outDir}/shadow_wasm.bin`, shWasm);
  writeFileSync(`${cfg.outDir}/shadow_ts.bin`, shTs);
}
