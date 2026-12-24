import { readFileSync, writeFileSync } from "node:fs";
import { performance } from "node:perf_hooks";
import { analyzeShot, initWasm, propagateLabels } from "../src/index.ts";

interface ParityConfig {
  width: number;
  height: number;
  nFrames: number;
  maxGapPx: number;
  inkThreshold: number;
  denoiseMode: number;
  sliverMaxArea: number;
  backend?: "wasm" | "ts";
  framesPath: string;
  edits1kf: Record<number, Record<number, number>>;
  editsClick: Record<number, Record<number, number>>;
  outRegionsPath: string;
  out1kfPath: string;
  outClickPath: string;
}

const cfgPath = process.argv[2];
if (!cfgPath) {
  console.error("Usage: node --experimental-strip-types parity_cli.ts <config.json>");
  process.exit(2);
}

const cfg: ParityConfig = JSON.parse(readFileSync(cfgPath, "utf-8"));
const backendMode = cfg.backend ?? "ts";
if (backendMode === "wasm") {
  await initWasm();
}

const rawBuf = readFileSync(cfg.framesPath);
const frameSize = cfg.width * cfg.height;
const frames: Uint8Array[] = [];
for (let t = 0; t < cfg.nFrames; t++) {
  const start = rawBuf.byteOffset + t * frameSize;
  frames.push(new Uint8Array(rawBuf.buffer, start, frameSize));
}

const t0 = performance.now();
const cache = analyzeShot(frames, cfg.width, cfg.height, {
  maxGapPx: cfg.maxGapPx,
  inkThreshold: cfg.inkThreshold,
  denoiseMode: cfg.denoiseMode,
  sliverMaxArea: cfg.sliverMaxArea,
  backend: backendMode,
});
const t1 = performance.now();

const res1 = propagateLabels(cache, cfg.edits1kf);
const t2 = performance.now();

// Measure steady-state interactive click ripple (median of 5 clicks after JIT warmup)
const rippleSamples: number[] = [];
let res2 = propagateLabels(cache, cfg.editsClick);
for (let k = 0; k < 5; k++) {
  const ts0 = performance.now();
  res2 = propagateLabels(cache, cfg.editsClick);
  rippleSamples.push(performance.now() - ts0);
}
rippleSamples.sort((a, b) => a - b);
const rippleMedianMs = rippleSamples[2]!;

const t5 = performance.now();
const renderedFrame0 = res2.renderFrame(0);
const t6 = performance.now();
void renderedFrame0;

const allRegions = new Int32Array(cfg.nFrames * frameSize);
const all1kf = new Int32Array(cfg.nFrames * frameSize);
const allClick = new Int32Array(cfg.nFrames * frameSize);
const r1 = res1.renderAll();
const r2 = res2.renderAll();
for (let t = 0; t < cfg.nFrames; t++) {
  allRegions.set(cache.frames[t]!.regionMap, t * frameSize);
  all1kf.set(r1[t]!, t * frameSize);
  allClick.set(r2[t]!, t * frameSize);
}

writeFileSync(cfg.outRegionsPath, Buffer.from(allRegions.buffer, allRegions.byteOffset, allRegions.byteLength));
writeFileSync(cfg.out1kfPath, Buffer.from(all1kf.buffer, all1kf.byteOffset, all1kf.byteLength));
writeFileSync(cfg.outClickPath, Buffer.from(allClick.buffer, allClick.byteOffset, allClick.byteLength));

const stats = {
  analyzeTotalMs: t1 - t0,
  analyzeMsPerFrame: (t1 - t0) / cfg.nFrames,
  prop1kfMs: t2 - t1,
  rippleClickMs: rippleMedianMs,
  renderOneFrameMs: t6 - t5,
  nRegionsPerFrame: cache.frames.map((f) => f.nRegions),
};
process.stdout.write(JSON.stringify(stats) + "\n");
