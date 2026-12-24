import { readFileSync, writeFileSync } from "node:fs";
import {
  analyzeShot,
  exportColorMattesZip,
  exportFlatPngSequenceZip,
  exportLayeredOra,
  exportSpritesheetBundle,
  initWasm,
  propagateLabels,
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
}

const cfg: ExportCfg = JSON.parse(readFileSync(process.argv[2]!, "utf-8"));
await initWasm();

const raw = readFileSync(cfg.framesPath);
const sz = cfg.width * cfg.height;
const frames: Uint8Array[] = [];
for (let t = 0; t < cfg.nFrames; t++) {
  frames.push(new Uint8Array(raw.buffer, raw.byteOffset + t * sz, sz));
}

const cache = analyzeShot(frames, cfg.width, cfg.height, { maxGapPx: 8, backend: "wasm" });
const res = propagateLabels(cache, cfg.edits);

const flatZip = await exportFlatPngSequenceZip(cache, res, cfg.palette);
const mattesZip = await exportColorMattesZip(cache, res, cfg.palette);
const oraBytes = await exportLayeredOra(cache, res, cfg.palette, 0);
const spriteBundle = await exportSpritesheetBundle(cache, res, cfg.palette, 12);

writeFileSync(`${cfg.outDir}/flat_ts.zip`, flatZip);
writeFileSync(`${cfg.outDir}/mattes_ts.zip`, mattesZip);
writeFileSync(`${cfg.outDir}/frame0_ts.ora`, oraBytes);
writeFileSync(`${cfg.outDir}/spritesheet_ts.zip`, spriteBundle.zipBytes);
