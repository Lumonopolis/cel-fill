import test from "node:test";
import assert from "node:assert/strict";
import {
  analyzeFrame,
  analyzeShot,
  analyzeShotRgba,
  autoSeedKageRegions,
  computeCelShadow,
  exportLayeredPsd,
  exportPsdSequenceZip,
  extractKageSen,
  initWasm,
  propagateLabels,
  rasterizeBarrierStrokes,
  updateFrameInShot,
} from "../src/index.ts";

function drawRect(buf: Uint8Array, W: number, H: number, x0: number, y0: number, x1: number, y1: number, gapTop = 0): void {
  const midX = (x0 + x1) >> 1;
  for (let x = x0; x <= x1; x++) {
    const inGap = gapTop > 0 && Math.abs(x - midX) < (gapTop >> 1);
    for (let dy = 0; dy < 2; dy++) {
      if (!inGap && y0 + dy < H) buf[(y0 + dy) * W + x] = 0;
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

test("invisible barrier pen seals 24px open gap with zero slit and matches full analyzeShot", async () => {
  await initWasm();
  const W = 160;
  const H = 120;
  const frames: Uint8Array[] = [];
  for (let t = 0; t < 3; t++) {
    const g = new Uint8Array(W * H).fill(255);
    // Frame 0 has a massive 24px top opening (exceeds maxGapPx=6)
    drawRect(g, W, H, 30 + t * 8, 24, 96 + t * 8, 92, t === 0 ? 24 : 0);
    frames.push(g);
  }

  // Without barrier: frame 0 leaks into background (interior has rid 0)
  const rawCache = analyzeShot(frames, W, H, { maxGapPx: 6, backend: "wasm" });
  assert.equal(rawCache.frames[0]!.regionMap[58 * W + 60], 0, "unsealed 24px gap must leak to bg");

  // Paint invisible barrier stroke across the 24px opening on frame 0
  const bmask = rasterizeBarrierStrokes([{ points: [[48, 24], [78, 24]] }], W, H);
  const updatedWasm = updateFrameInShot(rawCache, 0, frames[0]!, { barrierMask: bmask, backend: "wasm" });
  const updatedTs = updateFrameInShot(
    analyzeShot(frames, W, H, { maxGapPx: 6, backend: "ts" }),
    0,
    frames[0]!,
    { barrierMask: bmask, backend: "ts" }
  );
  const freshWasm = analyzeShot(frames, W, H, {
    maxGapPx: 6,
    barrierMasks: new Map([[0, bmask]]),
    backend: "wasm",
  });

  // Must seal interior cleanly and produce bit-exact match across WASM/TS and fresh analyzeShot
  const sealedRid = updatedWasm.frames[0]!.regionMap[58 * W + 60]!;
  assert.ok(sealedRid > 0, "barrier must enclose the 24px gap");
  assert.deepEqual(updatedWasm.frames[0]!.regionMap, updatedTs.frames[0]!.regionMap);
  assert.deepEqual(updatedWasm.frames[0]!.regionMap, freshWasm.frames[0]!.regionMap);

  // Zero uncolored slit along the barrier seam itself!
  assert.equal(
    updatedWasm.frames[0]!.regionMap[24 * W + 63],
    sealedRid,
    "Step 4 foreground-priority overfill must seamlessly color the barrier seam"
  );

  // Ripple across frames 1 and 2 cleanly
  const resUpd = propagateLabels(updatedWasm, { 0: { [sealedRid]: 5 } });
  const resFresh = propagateLabels(freshWasm, { 0: { [sealedRid]: 5 } });
  assert.deepEqual(resUpd.renderAll(), resFresh.renderAll());
  assert.equal(resUpd.renderFrame(2)[58 * W + 76], 5);
});

test("deterministic cel shadow matches WASM <-> TS bit-for-bit and respects light direction", async () => {
  await initWasm();
  const W = 128;
  const H = 128;
  const labels = new Int32Array(W * H);
  // Filled circle r=34 centered at (64, 64) + thin vertical finger (6px wide)
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      if ((x - 64) * (x - 64) + (y - 64) * (y - 64) <= 34 * 34) labels[y * W + x] = 1;
      if (x >= 106 && x <= 111 && y >= 30 && y <= 90) labels[y * W + x] = 2;
    }
  }

  for (const [lx, ly, widthPx, softness] of [
    [-0.70710678, -0.70710678, 12.0, 0.15],
    [0.8660254, 0.5, 16.0, 0.0],
    [0.0, -1.0, 8.0, 0.35],
  ] as const) {
    const shWasm = computeCelShadow(labels, W, H, { lightX: lx, lightY: ly, widthPx, softness, backend: "wasm" });
    const shTs = computeCelShadow(labels, W, H, { lightX: lx, lightY: ly, widthPx, softness, backend: "ts" });
    assert.deepEqual(shWasm, shTs, `WASM/TS shadow mismatch for light (${lx},${ly})`);
    // Strictly clipped to foreground labels
    for (let i = 0; i < W * H; i++) {
      if (labels[i] === 0) assert.equal(shWasm[i], 0, "shadow must never bleed onto background");
    }
  }

  // Light from top-left (-1,-1): top-left rim of circle lit (~0), bottom-right rim shadowed (>180)
  const shTL = computeCelShadow(labels, W, H, { lightX: -0.7071, lightY: -0.7071, widthPx: 14, softness: 0.15, backend: "wasm" });
  assert.ok(shTL[44 * W + 44]! < 30, `lit top-left edge should be unshadowed, got ${shTL[44 * W + 44]}`);
  assert.ok(shTL[84 * W + 84]! > 180, `shadowed bottom-right edge should be dark, got ${shTL[84 * W + 84]}`);

  // Light flipped to bottom-right (+1,+1): sides invert cleanly!
  const shBR = computeCelShadow(labels, W, H, { lightX: 0.7071, lightY: 0.7071, widthPx: 14, softness: 0.15, backend: "wasm" });
  assert.ok(shBR[44 * W + 44]! > 180, `flipped light should shadow top-left, got ${shBR[44 * W + 44]}`);
  assert.ok(shBR[84 * W + 84]! < 30, `flipped light should illuminate bottom-right, got ${shBR[84 * W + 84]}`);
});

test("zero-dep layered PSD and PSD-sequence ZIP emit valid Adobe PSD v1 structure", async () => {
  await initWasm();
  const W = 96;
  const H = 80;
  const g = new Uint8Array(W * H).fill(255);
  drawRect(g, W, H, 16, 16, 72, 64, 0);
  const cache = analyzeShot([g, g], W, H, { maxGapPx: 6, backend: "wasm" });
  const rid = cache.frames[0]!.regionMap[40 * W + 40]!;
  const res = propagateLabels(cache, { 0: { [rid]: 1 } });
  const pal = [{ id: 1, name: "Tunic — Sky", hex: "#5a9bd5" }];
  const psd = exportLayeredPsd(cache, res, pal, 0, {
    enabled: true,
    lightX: -0.70710678,
    lightY: -0.70710678,
    widthPx: 12,
    softness: 0.15,
    opacity: 0.45,
    tintHex: "#584c7a",
    backend: "wasm",
  });
  assert.equal(String.fromCharCode(psd[0]!, psd[1]!, psd[2]!, psd[3]!), "8BPS");
  assert.equal((psd[4]! << 8) | psd[5]!, 1);
  assert.equal((psd[12]! << 8) | psd[13]!, 4);
  const zipBytes = exportPsdSequenceZip(cache, res, pal, { enabled: true });
  assert.ok(zipBytes.byteLength > psd.byteLength);
});

test("audit regressions: float32 overflow 1e40 parity, NaN barrier/opacity safety, non-BMP PSD", async () => {
  await initWasm();
  const W = 48;
  const H = 48;
  // B7: NaN/Infinity coordinates in rasterizeBarrierStrokes must never hang
  const safeMask = rasterizeBarrierStrokes(
    [{ points: [[Number.NaN, 10], [Number.POSITIVE_INFINITY, 20], [5, 5], [15, 5]] }],
    W,
    H
  );
  assert.equal(safeMask[5 * W + 10], 1);

  // B6: finite float64 overflowing float32 (1e40) must match WASM <-> TS identically
  const labels = new Int32Array(W * H);
  for (let y = 8; y < 40; y++) {
    for (let x = 8; x < 40; x++) labels[y * W + x] = 1;
  }
  const shWasm = computeCelShadow(labels, W, H, { lightX: 1e40, lightY: -1, widthPx: 8, backend: "wasm" });
  const shTs = computeCelShadow(labels, W, H, { lightX: 1e40, lightY: -1, widthPx: 8, backend: "ts" });
  assert.deepEqual(shWasm, shTs);

  // I2: short userBarrier and empty analyzeShot must throw RangeError
  assert.throws(() => analyzeShot([], W, H), RangeError);
  const g = new Uint8Array(W * H).fill(255);
  assert.throws(
    () => analyzeFrame(g, W, H, { barrierMask: new Uint8Array(10), backend: "wasm" }),
    RangeError
  );
  assert.throws(
    () => analyzeFrame(g, W, H, { barrierMask: new Uint8Array(10), backend: "ts" }),
    RangeError
  );

  // B5: NaN cel-shadow opacity must emit valid finite opacity in .ora stack.xml
  drawRect(g, W, H, 8, 8, 40, 40, 0);
  const c = analyzeShot([g, g], W, H, { maxGapPx: 6, backend: "wasm" });
  const rid = c.frames[0]!.regionMap[24 * W + 24]!;
  const res = propagateLabels(c, { 0: { [rid]: 1 } });
  const { exportLayeredOra } = await import("../src/index.ts");
  const ora = await exportLayeredOra(c, res, [{ id: 1, name: 'Skin "Warm" 🎨', hex: "#f4bc9c" }], 0, {
    enabled: true,
    opacity: Number.NaN,
  });
  const oraTxt = new TextDecoder().decode(ora);
  assert.ok(!oraTxt.includes('opacity="NaN"'), "ORA stack.xml must never emit NaN opacity");
  assert.ok(oraTxt.includes("&quot;Warm&quot;"), "ORA stack.xml must escape quotes");

  // I1: updateFrameInShot on T>1 preserves shot-level maxGapPx
  const cUpd = updateFrameInShot(c, 0, g, { maxGapPx: 2, backend: "wasm" });
  assert.equal(cUpd.maxGapPx, 6);
});

test("anime kage-sen R/B/G extraction, cyan barrier sealing, and autoSeedKageRegions match WASM <-> TS bit-for-bit", async () => {
  await initWasm();
  const W = 96;
  const H = 80;
  const frames: Uint8Array[] = [];
  for (let t = 0; t < 2; t++) {
    const rgba = new Uint8Array(W * H * 4).fill(255);
    const ox = t * 6;
    const put = (x: number, y: number, r: number, g: number, b: number) => {
      if (x < 0 || x >= W || y < 0 || y >= H) return;
      const o = (y * W + x) * 4;
      rgba[o] = r;
      rgba[o + 1] = g;
      rgba[o + 2] = b;
      rgba[o + 3] = 255;
    };
    // Black outer box [10+ox..74+ox, 10..68]
    for (let x = 10 + ox; x <= 74 + ox; x++) {
      for (let dy = 0; dy < 3; dy++) {
        put(x, 10 + dy, 14, 14, 16);
        put(x, 66 + dy, 14, 14, 16);
      }
    }
    for (let y = 10; y <= 68; y++) {
      for (let dx = 0; dx < 3; dx++) {
        put(10 + ox + dx, y, 14, 14, 16);
        put(72 + ox + dx, y, 14, 14, 16);
      }
    }
    // High-luma cyan kage-sen shadow divider at x = 44+ox + red highlight at x = 24+ox + green deep-shadow inside blue
    for (let y = 13; y <= 65; y++) {
      for (let dx = 0; dx < 2; dx++) {
        put(44 + ox + dx, y, 60, 235, 255);
        put(24 + ox + dx, y, 255, 24, 24);
      }
    }
    for (let x = 46 + ox; x <= 71 + ox; x++) {
      for (let dy = 0; dy < 2; dy++) put(x, 42 + dy, 0, 215, 40);
    }
    frames.push(rgba);
  }

  const extWasm = extractKageSen(frames[0]!, W, H, { backend: "wasm" });
  const extTs = extractKageSen(frames[0]!, W, H, { backend: "ts" });
  assert.deepEqual(extWasm.mainInkAlpha, extTs.mainInkAlpha);
  assert.deepEqual(extWasm.wallAlpha, extTs.wallAlpha);
  assert.deepEqual(extWasm.isWall, extTs.isWall);
  assert.deepEqual(extWasm.kageType, extTs.kageType);
  assert.equal(extWasm.kageType[30 * W + 44], 2);
  assert.equal(extWasm.isWall[30 * W + 44], 1);
  assert.equal(extWasm.mainInkAlpha[30 * W + 44], 0);

  const cWasm = analyzeShotRgba(frames, W, H, { maxGapPx: 6, absorbKageSen: true, backend: "wasm" });
  const cTs = analyzeShotRgba(frames, W, H, { maxGapPx: 6, absorbKageSen: true, backend: "ts" });
  assert.deepEqual(cWasm.frames[0]!.regionMap, cTs.frames[0]!.regionMap);
  assert.deepEqual(cWasm.frames[1]!.regionMap, cTs.frames[1]!.regionMap);

  const rLit = cWasm.frames[0]!.regionMap[35 * W + 34]!;
  assert.ok(rLit > 0);
  const autoW = autoSeedKageRegions(cWasm.frames[0]!, { [rLit]: 1 }, [{ id: 1, name: "Skin", hex: "#f6d4bc" }]);
  const autoT = autoSeedKageRegions(cTs.frames[0]!, { [rLit]: 1 }, [{ id: 1, name: "Skin", hex: "#f6d4bc" }]);
  assert.deepEqual(autoW, autoT);
  const names = autoW.swatches.map((s) => s.name);
  assert.ok(names.includes("Skin Highlight") && names.includes("Skin Shadow") && names.includes("Skin Deep Shadow"));

  const resW = propagateLabels(cWasm, { 0: autoW.edits });
  const resT = propagateLabels(cTs, { 0: autoT.edits });
  assert.deepEqual(resW.renderAll(), resT.renderAll());

  // Audit regressions:
  // 1. kageMaskFlags=1 (red only) must NOT erase a blue stroke crossing near a red stroke
  const cross = new Uint8Array(32 * 32 * 4).fill(255);
  for (let i = 4; i < 28; i++) {
    const oR = (16 * 32 + i) * 4;
    cross[oR] = 255; cross[oR + 1] = 20; cross[oR + 2] = 20; cross[oR + 3] = 255;
    const oB = (i * 32 + 16) * 4;
    if (i !== 16) {
      cross[oB] = 15; cross[oB + 1] = 40; cross[oB + 2] = 255; cross[oB + 3] = 255;
    }
  }
  const cw = extractKageSen(cross, 32, 32, { kageMaskFlags: 1, backend: "wasm" });
  const ct = extractKageSen(cross, 32, 32, { kageMaskFlags: 1, backend: "ts" });
  assert.deepEqual(cw.mainInkAlpha, ct.mainInkAlpha);
  assert.ok(cw.mainInkAlpha[15 * 32 + 16]! > 150, "Adjacent blue stroke must stay intact when only Red is enabled");
  assert.equal(cw.mainInkAlpha[16 * 32 + 10], 0, "Enabled Red stroke must still vanish from main ink");

  // 2. updateFrameInShot on RGBA preserves kageMap
  const cUpd = updateFrameInShot(cWasm, 0, frames[0]!, { backend: "wasm" });
  assert.ok(cUpd.frames[0]!.kageMap !== null);
  assert.deepEqual(cUpd.frames[0]!.regionMap, cWasm.frames[0]!.regionMap);

  // 3. Invalid negative / oversized dims in WASM must never crash or return stale memory
  const badNeg = extractKageSen(new Uint8Array(16), -1, 4, { backend: "wasm" });
  assert.equal(badNeg.mainInkAlpha.length, 0);
  const badHuge = extractKageSen(new Uint8Array(16), 30001, 2, { backend: "wasm" });
  assert.equal(badHuge.mainInkAlpha.length, 0);

  // 4. deriveAnimeShadeHex half-up parity & invalid-hex safety
  const edgeSw = autoSeedKageRegions(cWasm.frames[0]!, { [rLit]: 1 }, [{ id: 1, name: "Edge", hex: "#191919" }]).swatches;
  assert.equal(edgeSw.find((s) => s.name === "Edge Shadow")?.hex, "#131214");
  const badHexSw = autoSeedKageRegions(cWasm.frames[0]!, { [rLit]: 1 }, [{ id: 1, name: "Bad", hex: "nothex" }]).swatches;
  assert.ok(!badHexSw.some((s) => s.hex.includes("NaN")));
});

test("WASM-SIMD128 binary <= 42 KiB, 1080p EDT/resident parity, and RangeError bounds guards", async () => {
  const fs = await import("node:fs");
  const wasmUrl = new URL("../src/cel_fill_accel.wasm", import.meta.url);
  const wasmBytes = fs.readFileSync(wasmUrl);
  assert.ok(
    wasmBytes.byteLength <= 43008,
    `cel_fill_accel.wasm (${wasmBytes.byteLength} B) exceeds 42 KiB (43,008 B) cap`
  );

  const backend = await initWasm(wasmBytes);
  assert.equal(backend.name, "wasm");
  assert.equal(typeof backend.analyzeShotResident, "function");

  // Bounds guards on all direct WASM kernels
  assert.throws(() => backend.extractInk(new Uint8Array(4), 16, 16), RangeError);
  assert.equal(backend.extractInk(new Uint8Array(16), -4, 4).inkAlpha.length, 0);
  assert.throws(() => backend.segmentFrame(new Uint8Array(4), new Uint8Array(4), 8, 8), RangeError);
  assert.throws(() => backend.computeCoarseFlow(new Int32Array(4), new Int32Array(4), 8, 8, 0, 0), RangeError);
  assert.throws(() => backend.computeCoarseFlow(new Int32Array(16), new Int32Array(16), -4, 4, 0, 0), RangeError);
  assert.throws(() => backend.regionStatsAndRag(new Int32Array(4), 8, 8, 2), RangeError);
  assert.throws(() => backend.regionStatsAndRag(new Int32Array(64), 8, 8, 5000), RangeError);
  assert.throws(
    () => backend.warpedOverlap(new Int32Array(4), new Int32Array(64), new Float32Array(4), new Float32Array(4), 8, 8, 2, 2),
    RangeError
  );
  assert.throws(
    () =>
      backend.analyzeShotResident!(
        [new Uint8Array(10)],
        {
          W: 8,
          H: 8,
          isRgba: false,
          maxGapPx: 6,
          inkThreshold: 96,
          denoiseMode: 1,
          sliverMaxArea: 24,
          chromaThresh: 42,
          kageMaskFlags: 7,
        },
        (t) => t,
        () => [0, 0],
        () => {}
      ),
    RangeError
  );

  // Full 1920x1080 single-frame EDT + segmentation WASM <-> Pure-TS bit-exact parity
  const W = 1920;
  const H = 1080;
  const g1080 = new Uint8Array(W * H).fill(255);
  drawRect(g1080, W, H, 120, 90, 940, 820, 8);
  drawRect(g1080, W, H, 1080, 180, 1780, 950, 6);
  const fWasm = analyzeFrame(g1080, W, H, { maxGapPx: 8, backend: "wasm" });
  const fTs = analyzeFrame(g1080, W, H, { maxGapPx: 8, backend: "ts" });
  assert.equal(fWasm.nRegions, fTs.nRegions);
  assert.deepEqual(fWasm.edtSq, fTs.edtSq);
  assert.deepEqual(fWasm.regionMap, fTs.regionMap);

  // Resident shot path with barrier mask matches Pure-TS across grayscale and RGBA
  const W2 = 128;
  const H2 = 96;
  const gFrames = [new Uint8Array(W2 * H2).fill(255), new Uint8Array(W2 * H2).fill(255)];
  drawRect(gFrames[0]!, W2, H2, 20, 18, 90, 76, 16);
  drawRect(gFrames[1]!, W2, H2, 26, 18, 96, 76, 0);
  const bm = rasterizeBarrierStrokes([{ points: [[44, 18], [66, 18]] }], W2, H2);
  const cW = analyzeShot(gFrames, W2, H2, { maxGapPx: 6, barrierMasks: [bm, null], backend: "wasm" });
  const cT = analyzeShot(gFrames, W2, H2, { maxGapPx: 6, barrierMasks: [bm, null], backend: "ts" });
  for (let t = 0; t < 2; t++) {
    assert.deepEqual(cW.frames[t]!.regionMap, cT.frames[t]!.regionMap);
    assert.deepEqual(cW.frames[t]!.edtSq, cT.frames[t]!.edtSq);
    assert.deepEqual(cW.frames[t]!.openAreas, cT.frames[t]!.openAreas);
  }
  const rgbaFrames = gFrames.map((g) => {
    const out = new Uint8Array(W2 * H2 * 4);
    for (let i = 0; i < W2 * H2; i++) {
      out[i * 4] = g[i]!; out[i * 4 + 1] = g[i]!; out[i * 4 + 2] = g[i]!; out[i * 4 + 3] = 255;
    }
    return out;
  });
  const rW = analyzeShotRgba(rgbaFrames, W2, H2, { maxGapPx: 6, barrierMasks: [bm, null], backend: "wasm" });
  const rT = analyzeShotRgba(rgbaFrames, W2, H2, { maxGapPx: 6, barrierMasks: [bm, null], backend: "ts" });
  for (let t = 0; t < 2; t++) {
    assert.deepEqual(rW.frames[t]!.regionMap, rT.frames[t]!.regionMap);
    assert.deepEqual(rW.frames[t]!.edtSq, rT.frames[t]!.edtSq);
  }
});
