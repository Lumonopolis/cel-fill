// Freestanding WASM pixel backend loader (compiled from python/cel_fill/_accel.c).
// Delivers ~100-120 ms/f 1080p shot analysis with 0-pixel-diff parity against Python/C99 and pixel.ts.

import {
  computeCelShadowTs as tsComputeCelShadow,
  computeCoarseFlow as tsComputeCoarseFlow,
  extractInk as tsExtractInk,
  regionStatsAndRag as tsRegionStatsAndRag,
  segmentFrame as tsSegmentFrame,
  warpedOverlap as tsWarpedOverlap,
} from "./pixel.ts";

export interface PixelBackend {
  readonly name: "wasm" | "ts";
  extractInk(
    gray: Uint8Array,
    W: number,
    H: number,
    inkThreshold?: number,
    denoiseMode?: number
  ): { inkAlpha: Uint8Array; isInk: Uint8Array };
  segmentFrame(
    isInk: Uint8Array,
    inkAlpha: Uint8Array,
    W: number,
    H: number,
    maxGapPx?: number,
    sliverMaxArea?: number,
    userBarrier?: Uint8Array | null
  ): { regionMap: Int32Array; edtSqOut: Int32Array; nRegions: number };
  computeCoarseFlow(
    edtA: Int32Array,
    edtB: Int32Array,
    W: number,
    H: number,
    initDx4: number,
    initDy4: number
  ): { flowX: Float32Array; flowY: Float32Array; W4: number; H4: number };
  regionStatsAndRag(
    regionMap: Int32Array,
    W: number,
    H: number,
    nRegions: number
  ): {
    area: Int32Array;
    sumX: Float64Array;
    sumY: Float64Array;
    bbox: Int32Array;
    perim: Int32Array;
    ragCounts: Int32Array;
  };
  warpedOverlap(
    rmA: Int32Array,
    rmB: Int32Array,
    flowX: Float32Array,
    flowY: Float32Array,
    W: number,
    H: number,
    nA: number,
    nB: number
  ): Int32Array;
  computeCelShadow(
    labels: Int32Array,
    W: number,
    H: number,
    lightX?: number,
    lightY?: number,
    widthPx?: number,
    softness?: number
  ): Uint8Array;
}

export const pureTsBackend: PixelBackend = {
  name: "ts",
  extractInk: tsExtractInk,
  segmentFrame: tsSegmentFrame,
  computeCoarseFlow: tsComputeCoarseFlow,
  regionStatsAndRag: tsRegionStatsAndRag,
  warpedOverlap: tsWarpedOverlap,
  computeCelShadow: tsComputeCelShadow,
};

interface WasmExports {
  memory: WebAssembly.Memory;
  cf_wasm_mark(): number;
  cf_wasm_reset(mark: number): void;
  cf_wasm_alloc(bytes: number): number;
  cf_extract_ink(
    grayPtr: number,
    inkAlphaPtr: number,
    isInkPtr: number,
    W: number,
    H: number,
    inkThreshold: number,
    denoiseMode: number
  ): void;
  cf_segment_frame(
    isInkPtr: number,
    inkAlphaPtr: number,
    regionMapPtr: number,
    edtSqOutPtr: number,
    W: number,
    H: number,
    maxGapPx: number,
    sliverMaxArea: number
  ): number;
  cf_segment_frame_barrier(
    isInkPtr: number,
    inkAlphaPtr: number,
    userBarrierPtr: number,
    regionMapPtr: number,
    edtSqOutPtr: number,
    W: number,
    H: number,
    maxGapPx: number,
    sliverMaxArea: number
  ): number;
  cf_compute_coarse_flow(
    edtAPtr: number,
    edtBPtr: number,
    flowXPtr: number,
    flowYPtr: number,
    W: number,
    H: number,
    initDx4: number,
    initDy4: number
  ): void;
  cf_region_stats_and_rag(
    regionMapPtr: number,
    W: number,
    H: number,
    nRegions: number,
    areaPtr: number,
    sumXPtr: number,
    sumYPtr: number,
    bboxPtr: number,
    perimPtr: number,
    ragCountsPtr: number
  ): void;
  cf_warped_overlap(
    rmAPtr: number,
    rmBPtr: number,
    flowXPtr: number,
    flowYPtr: number,
    W: number,
    H: number,
    nA: number,
    nB: number,
    overlapPtr: number
  ): void;
  cf_compute_cel_shadow(
    labelsPtr: number,
    W: number,
    H: number,
    lightX: number,
    lightY: number,
    widthPx: number,
    softness: number,
    shadowOutPtr: number
  ): void;
}

const MAX_REGIONS_MATRIX = 4096;

function assertMatrixBound(nA: number, nB: number, label: string): void {
  if (nA <= 0 || nB <= 0 || nA > MAX_REGIONS_MATRIX || nB > MAX_REGIONS_MATRIX) {
    throw new RangeError(
      `cel-fill ${label} region count (${nA}x${nB}) exceeds safe limit (${MAX_REGIONS_MATRIX}); increase ink threshold or denoise.`
    );
  }
}

function createWasmBackend(ex: WasmExports): PixelBackend {
  return {
    name: "wasm",
    extractInk(gray, W, H, inkThreshold = 96, denoiseMode = 1) {
      const N = W * H;
      const mark = ex.cf_wasm_mark();
      try {
        const pGray = ex.cf_wasm_alloc(N);
        const pAlpha = ex.cf_wasm_alloc(N);
        const pInk = ex.cf_wasm_alloc(N);
        new Uint8Array(ex.memory.buffer, pGray, N).set(gray);
        ex.cf_extract_ink(pGray, pAlpha, pInk, W, H, inkThreshold, denoiseMode);
        const inkAlpha = new Uint8Array(ex.memory.buffer, pAlpha, N).slice();
        const isInk = new Uint8Array(ex.memory.buffer, pInk, N).slice();
        return { inkAlpha, isInk };
      } finally {
        ex.cf_wasm_reset(mark);
      }
    },

    segmentFrame(isInk, inkAlpha, W, H, maxGapPx = 8, sliverMaxArea = 24, userBarrier = null) {
      if (W <= 0 || H <= 0) {
        return { regionMap: new Int32Array(0), edtSqOut: new Int32Array(0), nRegions: 1 };
      }
      const N = W * H;
      if (userBarrier != null && userBarrier.length !== N) {
        throw new RangeError(`userBarrier length (${userBarrier.length}) does not match frame (${N})`);
      }
      const mark = ex.cf_wasm_mark();
      try {
        const pInk = ex.cf_wasm_alloc(N);
        const pAlpha = ex.cf_wasm_alloc(N);
        const pBar = userBarrier != null ? ex.cf_wasm_alloc(N) : 0;
        const pRm = ex.cf_wasm_alloc(N * 4);
        const pEdt = ex.cf_wasm_alloc(N * 4);
        new Uint8Array(ex.memory.buffer, pInk, N).set(isInk);
        new Uint8Array(ex.memory.buffer, pAlpha, N).set(inkAlpha);
        if (pBar && userBarrier) new Uint8Array(ex.memory.buffer, pBar, N).set(userBarrier);
        const nRegions = ex.cf_segment_frame_barrier(
          pInk,
          pAlpha,
          pBar,
          pRm,
          pEdt,
          W,
          H,
          maxGapPx,
          sliverMaxArea
        );
        const regionMap = new Int32Array(ex.memory.buffer, pRm, N).slice();
        const edtSqOut = new Int32Array(ex.memory.buffer, pEdt, N).slice();
        return { regionMap, edtSqOut, nRegions };
      } finally {
        ex.cf_wasm_reset(mark);
      }
    },

    computeCoarseFlow(edtA, edtB, W, H, initDx4, initDy4) {
      const N = W * H;
      const W4 = (W + 3) >> 2;
      const H4 = (H + 3) >> 2;
      const N4 = W4 * H4;
      const mark = ex.cf_wasm_mark();
      try {
        const pA = ex.cf_wasm_alloc(N * 4);
        const pB = ex.cf_wasm_alloc(N * 4);
        const pFx = ex.cf_wasm_alloc(N4 * 4);
        const pFy = ex.cf_wasm_alloc(N4 * 4);
        new Int32Array(ex.memory.buffer, pA, N).set(edtA);
        new Int32Array(ex.memory.buffer, pB, N).set(edtB);
        ex.cf_compute_coarse_flow(pA, pB, pFx, pFy, W, H, initDx4, initDy4);
        const flowX = new Float32Array(ex.memory.buffer, pFx, N4).slice();
        const flowY = new Float32Array(ex.memory.buffer, pFy, N4).slice();
        return { flowX, flowY, W4, H4 };
      } finally {
        ex.cf_wasm_reset(mark);
      }
    },

    regionStatsAndRag(regionMap, W, H, nRegions) {
      assertMatrixBound(nRegions, nRegions, "RAG");
      const N = W * H;
      const mark = ex.cf_wasm_mark();
      try {
        const pRm = ex.cf_wasm_alloc(N * 4);
        const pArea = ex.cf_wasm_alloc(nRegions * 4);
        const pSx = ex.cf_wasm_alloc(nRegions * 8);
        const pSy = ex.cf_wasm_alloc(nRegions * 8);
        const pBbox = ex.cf_wasm_alloc(nRegions * 16);
        const pPerim = ex.cf_wasm_alloc(nRegions * 4);
        const pRag = ex.cf_wasm_alloc(nRegions * nRegions * 4);
        new Int32Array(ex.memory.buffer, pRm, N).set(regionMap);
        ex.cf_region_stats_and_rag(pRm, W, H, nRegions, pArea, pSx, pSy, pBbox, pPerim, pRag);
        const area = new Int32Array(ex.memory.buffer, pArea, nRegions).slice();
        const sumX = new Float64Array(ex.memory.buffer, pSx, nRegions).slice();
        const sumY = new Float64Array(ex.memory.buffer, pSy, nRegions).slice();
        const bbox = new Int32Array(ex.memory.buffer, pBbox, nRegions * 4).slice();
        const perim = new Int32Array(ex.memory.buffer, pPerim, nRegions).slice();
        const ragCounts = new Int32Array(ex.memory.buffer, pRag, nRegions * nRegions).slice();
        return { area, sumX, sumY, bbox, perim, ragCounts };
      } finally {
        ex.cf_wasm_reset(mark);
      }
    },

    warpedOverlap(rmA, rmB, flowX, flowY, W, H, nA, nB) {
      assertMatrixBound(nA, nB, "warpedOverlap");
      const N = W * H;
      const N4 = flowX.length;
      const mark = ex.cf_wasm_mark();
      try {
        const pA = ex.cf_wasm_alloc(N * 4);
        const pB = ex.cf_wasm_alloc(N * 4);
        const pFx = ex.cf_wasm_alloc(N4 * 4);
        const pFy = ex.cf_wasm_alloc(N4 * 4);
        const pOv = ex.cf_wasm_alloc(nA * nB * 4);
        new Int32Array(ex.memory.buffer, pA, N).set(rmA);
        new Int32Array(ex.memory.buffer, pB, N).set(rmB);
        new Float32Array(ex.memory.buffer, pFx, N4).set(flowX);
        new Float32Array(ex.memory.buffer, pFy, N4).set(flowY);
        ex.cf_warped_overlap(pA, pB, pFx, pFy, W, H, nA, nB, pOv);
        return new Int32Array(ex.memory.buffer, pOv, nA * nB).slice();
      } finally {
        ex.cf_wasm_reset(mark);
      }
    },

    computeCelShadow(labels, W, H, lightX = -0.70710678, lightY = -0.70710678, widthPx = 12.0, softness = 0.15) {
      const N = W * H;
      if (W <= 0 || H <= 0 || labels.length < N) return new Uint8Array(0);
      const mark = ex.cf_wasm_mark();
      try {
        const pLbl = ex.cf_wasm_alloc(N * 4);
        const pOut = ex.cf_wasm_alloc(N);
        new Int32Array(ex.memory.buffer, pLbl, N).set(labels.subarray(0, N));
        ex.cf_compute_cel_shadow(pLbl, W, H, lightX, lightY, widthPx, softness, pOut);
        return new Uint8Array(ex.memory.buffer, pOut, N).slice();
      } finally {
        ex.cf_wasm_reset(mark);
      }
    },
  };
}

let activeWasmBackend: PixelBackend | null = null;

export function getWasmBackend(): PixelBackend | null {
  return activeWasmBackend;
}

export function getActiveBackend(pref: "auto" | "wasm" | "ts" = "auto"): PixelBackend {
  if (pref === "ts") return pureTsBackend;
  if (pref === "wasm") {
    if (!activeWasmBackend) {
      throw new Error("cel-fill WASM backend requested before initWasm() completed");
    }
    return activeWasmBackend;
  }
  return activeWasmBackend ?? pureTsBackend;
}

export async function initWasm(
  wasmSource?: ArrayBuffer | Uint8Array | URL | string | Response
): Promise<PixelBackend> {
  let bytes: ArrayBuffer;
  if (wasmSource instanceof ArrayBuffer) {
    bytes = wasmSource;
  } else if (wasmSource instanceof Uint8Array) {
    bytes = wasmSource.buffer.slice(
      wasmSource.byteOffset,
      wasmSource.byteOffset + wasmSource.byteLength
    ) as ArrayBuffer;
  } else if (typeof wasmSource === "object" && wasmSource !== null && "arrayBuffer" in wasmSource) {
    const resp = wasmSource as Response;
    if (!resp.ok) throw new Error(`Failed to fetch cel-fill WASM: HTTP ${resp.status}`);
    bytes = await resp.arrayBuffer();
  } else {
    const url = wasmSource ?? new URL("./cel_fill_accel.wasm", import.meta.url);
    const urlStr = url instanceof URL ? url.href : String(url);
    if (urlStr.startsWith("file://")) {
      const fsSpec: string = "node:fs";
      const fsMod = (await import(fsSpec)) as { readFileSync(p: URL): Uint8Array };
      const buf = fsMod.readFileSync(new URL(urlStr));
      bytes = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) as ArrayBuffer;
    } else {
      const resp = await fetch(urlStr);
      if (!resp.ok) throw new Error(`Failed to fetch cel-fill WASM (${urlStr}): HTTP ${resp.status}`);
      bytes = await resp.arrayBuffer();
    }
  }

  const { instance } = await WebAssembly.instantiate(bytes, {});
  activeWasmBackend = createWasmBackend(instance.exports as unknown as WasmExports);
  return activeWasmBackend;
}
