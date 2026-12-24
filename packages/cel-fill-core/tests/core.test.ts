import test from "node:test";
import assert from "node:assert/strict";
import { analyzeFrame, analyzeShot, initWasm, propagateLabels } from "../src/index.ts";

function drawRect(buf: Uint8Array, W: number, H: number, x0: number, y0: number, x1: number, y1: number, gapTop = 0): void {
  const midX = (x0 + x1) >> 1;
  for (let x = x0; x <= x1; x++) {
    if (gapTop > 0 && Math.abs(x - midX) < (gapTop >> 1)) continue;
    for (let dy = 0; dy < 2; dy++) {
      if (y0 + dy < H) buf[(y0 + dy) * W + x] = 0;
      if (y1 - dy >= 0) buf[(y1 - dy) * W + x] = 0;
    }
  }
  for (let y = y0; y <= y1; y++) {
    for (let dx = 0; dx < 2; dx++) {
      if (x0 + dx < W) buf[y * W + (x0 + dx)] = 0;
      if (x1 - dx >= 0) buf[y * W + (x1 - dx)] = 0;
    }
  }
}

test("handles blank white and solid black frames cleanly", () => {
  const W = 64;
  const H = 64;
  const white = new Uint8Array(W * H).fill(255);
  const fw = analyzeFrame(white, W, H);
  assert.equal(fw.nRegions, 1);
  assert.equal(fw.regionMap[0], 0);

  const black = new Uint8Array(W * H).fill(0);
  const fb = analyzeFrame(black, W, H);
  assert.equal(fb.nRegions, 1);
});

test("closes 6px line-art gap and tracks translated shape across frames", () => {
  const W = 128;
  const H = 96;
  const frames: Uint8Array[] = [];
  for (let t = 0; t < 4; t++) {
    const g = new Uint8Array(W * H).fill(255);
    const ox = t * 10;
    drawRect(g, W, H, 20 + ox, 20, 60 + ox, 70, 6);
    frames.push(g);
  }
  const cache = analyzeShot(frames, W, H, { maxGapPx: 8 });
  assert.ok(cache.frames[0]!.nRegions >= 2, "expected enclosed interior region despite 6px gap");
  const insideRid = cache.frames[0]!.regionMap[45 * W + 40]!;
  assert.ok(insideRid > 0, "center of gapped box must be foreground region");

  const res = propagateLabels(cache, { 0: { [insideRid]: 7 } });
  for (let t = 0; t < 4; t++) {
    const rendered = res.renderFrame(t);
    const ox = t * 10;
    assert.equal(rendered[45 * W + 40 + ox], 7, `frame ${t} interior must receive label 7`);
    assert.equal(rendered[2 * W + 2], 0, `frame ${t} exterior corner must remain background`);
  }
});

test("artist correction click ripples cleanly and deterministically", () => {
  const W = 128;
  const H = 96;
  const frames: Uint8Array[] = [];
  for (let t = 0; t < 5; t++) {
    const g = new Uint8Array(W * H).fill(255);
    drawRect(g, W, H, 20 + t * 4, 20, 70 + t * 4, 70, 0);
    frames.push(g);
  }
  const cache = analyzeShot(frames, W, H);
  const r0 = cache.frames[0]!.regionMap[45 * W + 45]!;
  const r2 = cache.frames[2]!.regionMap[45 * W + 53]!;
  const resA = propagateLabels(cache, { 0: { [r0]: 3 }, 2: { [r2]: 9 } });
  const resB = propagateLabels(cache, { 0: { [r0]: 3 }, 2: { [r2]: 9 } });

  assert.deepEqual(resA.renderAll(), resB.renderAll());
  assert.equal(resA.renderFrame(2)[45 * W + 53], 9);
  assert.equal(resA.renderFrame(4)[45 * W + 61], 9);
});

test("WASM backend matches pure-TS backend bit-for-bit", async () => {
  const backend = await initWasm();
  assert.equal(backend.name, "wasm");
  const W = 128;
  const H = 96;
  const frames: Uint8Array[] = [];
  for (let t = 0; t < 4; t++) {
    const g = new Uint8Array(W * H).fill(255);
    drawRect(g, W, H, 18 + t * 8, 18, 62 + t * 8, 74, 6);
    frames.push(g);
  }
  const cacheTs = analyzeShot(frames, W, H, { maxGapPx: 8, backend: "ts" });
  const cacheWasm = analyzeShot(frames, W, H, { maxGapPx: 8, backend: "wasm" });
  for (let t = 0; t < 4; t++) {
    assert.deepEqual(cacheWasm.frames[t]!.regionMap, cacheTs.frames[t]!.regionMap);
  }
  const r0 = cacheTs.frames[0]!.regionMap[45 * W + 40]!;
  const resTs = propagateLabels(cacheTs, { 0: { [r0]: 4 } });
  const resWasm = propagateLabels(cacheWasm, { 0: { [r0]: 4 } });
  assert.deepEqual(resWasm.renderAll(), resTs.renderAll());
});
