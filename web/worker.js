import {
  analyzeShot,
  getActiveBackend,
  initWasm,
  propagateLabels,
  updateFrameInShot,
} from "./vendor/cel-fill-core/index.js";

let readyPromise = null;
let workerCache = null;

function ensureReady() {
  if (!readyPromise) {
    readyPromise = (async () => {
      try {
        await initWasm("./vendor/cel-fill-core/cel_fill_accel.wasm");
      } catch (err) {
        console.warn("[cel-fill worker] WASM init failed; using pure-TS fallback:", err);
      }
      return getActiveBackend().name;
    })();
  }
  return readyPromise;
}

function cloneFrameForTransfer(f, transfer) {
  const rm = f.regionMap.slice();
  const ia = f.inkAlpha.slice();
  const ed = f.edtSq.slice();
  transfer.push(rm.buffer, ia.buffer, ed.buffer);
  return {
    width: f.width,
    height: f.height,
    nRegions: f.nRegions,
    regionMap: rm,
    inkAlpha: ia,
    edtSq: ed,
    fgBbox: f.fgBbox,
    fgArea: f.fgArea,
    nFgObjects: f.nFgObjects,
    objects: f.objects,
    regions: f.regions,
  };
}

function makeDelta(cache, idx, transfer) {
  const T = cache.frames.length;
  return {
    frameIdx: idx,
    frame: cloneFrameForTransfer(cache.frames[idx], transfer),
    curFwdEdges: cache.fwdEdges[idx],
    curBwdEdges: cache.bwdEdges[idx],
    curFwdIn: cache.fwdIn[idx],
    curBwdIn: cache.bwdIn[idx],
    prevFwdEdges: idx > 0 ? cache.fwdEdges[idx - 1] : null,
    prevBwdIn: idx > 0 ? cache.bwdIn[idx - 1] : null,
    nextBwdEdges: idx < T - 1 ? cache.bwdEdges[idx + 1] : null,
    nextFwdIn: idx < T - 1 ? cache.fwdIn[idx + 1] : null,
  };
}

self.onmessage = async (ev) => {
  const msg = ev.data;
  if (!msg || typeof msg !== "object") return;
  const { id, type } = msg;
  try {
    const backend = await ensureReady();

    if (type === "init") {
      self.postMessage({ id, type: "ready", backend });
      return;
    }

    if (type === "analyzeShot") {
      const t0 = performance.now();
      const barrierMasks = msg.barrierMasks ? new Map(msg.barrierMasks) : undefined;
      workerCache = analyzeShot(msg.lineGrays, msg.width, msg.height, {
        maxGapPx: msg.maxGapPx,
        barrierMasks,
      });
      const elapsedMs = performance.now() - t0;
      const transfer = [];
      const clonedFrames = workerCache.frames.map((f) => cloneFrameForTransfer(f, transfer));
      const payloadCache = {
        width: workerCache.width,
        height: workerCache.height,
        frames: clonedFrames,
        fwdEdges: workerCache.fwdEdges,
        bwdEdges: workerCache.bwdEdges,
        fwdIn: workerCache.fwdIn,
        bwdIn: workerCache.bwdIn,
        objRelockGeom: workerCache.objRelockGeom,
        maxGapPx: workerCache.maxGapPx,
        inkThreshold: workerCache.inkThreshold,
        denoiseMode: workerCache.denoiseMode,
        sliverMaxArea: workerCache.sliverMaxArea,
      };
      self.postMessage(
        { id, type: "analyzeShotDone", cache: payloadCache, elapsedMs, backend },
        transfer
      );
      return;
    }

    if (type === "batchUpdateFrames") {
      if (!workerCache) throw new Error("Worker cache not initialized");
      const t0 = performance.now();
      const updates = Array.isArray(msg.updates) ? msg.updates : [];
      const touched = new Set();
      for (const u of updates) {
        workerCache = updateFrameInShot(workerCache, u.frameIdx, u.lineGray, {
          maxGapPx: msg.maxGapPx,
          barrierMask: u.barrierMask || null,
        });
        touched.add(u.frameIdx);
      }
      const elapsedMs = performance.now() - t0;
      const transfer = [];
      const deltas = [];
      for (const idx of touched) {
        deltas.push(makeDelta(workerCache, idx, transfer));
      }
      self.postMessage(
        {
          id,
          type: "batchUpdateFramesDone",
          deltas,
          objRelockGeom: workerCache.objRelockGeom,
          elapsedMs,
          backend,
        },
        transfer
      );
      return;
    }

    if (type === "bench1080p") {
      const nFrames = Math.max(1, Math.min(24, Number(msg.nFrames) || 6));
      const W = 1920;
      const H = 1080;
      const frames = [];
      for (let t = 0; t < nFrames; t++) {
        const g = new Uint8Array(W * H).fill(255);
        const ox = t * 18;
        for (let x = 300 + ox; x <= 900 + ox; x++) {
          for (let d = 0; d < 3; d++) {
            g[(240 + d) * W + x] = 0;
            g[(820 + d) * W + x] = 0;
          }
        }
        for (let y = 240; y <= 820; y++) {
          for (let d = 0; d < 3; d++) {
            g[y * W + (300 + ox + d)] = 0;
            g[y * W + (900 + ox + d)] = 0;
          }
        }
        frames.push(g);
      }
      const t0 = performance.now();
      const c = analyzeShot(frames, W, H, { maxGapPx: 8 });
      const t1 = performance.now();
      const r0 = c.frames[0].regionMap[500 * W + 600];
      const t2 = performance.now();
      propagateLabels(c, { 0: { [r0]: 1 } });
      const t3 = performance.now();
      self.postMessage({
        id,
        type: "bench1080pDone",
        result: {
          backend,
          worker: true,
          width: W,
          height: H,
          frames: nFrames,
          analyzeMsPerFrame: Number(((t1 - t0) / nFrames).toFixed(2)),
          rippleMs: Number((t3 - t2).toFixed(2)),
        },
      });
      return;
    }
  } catch (err) {
    self.postMessage({
      id,
      type: "error",
      name: String(err?.name || "Error"),
      message: String(err?.message || err),
    });
  }
};
