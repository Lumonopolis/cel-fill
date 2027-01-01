// Freestanding WASM-SIMD128 pixel backend loader (compiled from python/cel_fill/_accel.c).
// Delivers <= 20 ms/f 1080p shot analysis with 0-pixel-diff parity against Python/C99 and pixel.ts.
var __rewriteRelativeImportExtension = (this && this.__rewriteRelativeImportExtension) || function (path, preserveJsx) {
    if (typeof path === "string" && /^\.\.?\//.test(path)) {
        return path.replace(/\.(tsx)$|((?:\.d)?)((?:\.[^./]+?)?)\.([cm]?)ts$/i, function (m, tsx, d, ext, cm) {
            return tsx ? preserveJsx ? ".jsx" : ".js" : d && (!ext || !cm) ? m : (d + ext + "." + cm.toLowerCase() + "js");
        });
    }
    return path;
};
import { computeCelShadowTs as tsComputeCelShadow, computeCoarseFlow as tsComputeCoarseFlow, extractInk as tsExtractInk, extractKageSenTs as tsExtractKageSen, regionStatsAndRag as tsRegionStatsAndRag, segmentFrame as tsSegmentFrame, warpedOverlap as tsWarpedOverlap, } from "./pixel.js";
export const pureTsBackend = {
    name: "ts",
    extractInk: tsExtractInk,
    extractKageSen: tsExtractKageSen,
    segmentFrame: tsSegmentFrame,
    computeCoarseFlow: tsComputeCoarseFlow,
    regionStatsAndRag: tsRegionStatsAndRag,
    warpedOverlap: tsWarpedOverlap,
    computeCelShadow: tsComputeCelShadow,
};
const MAX_REGIONS_MATRIX = 4096;
function cfDimsOk(W, H) {
    return Number.isInteger(W) && Number.isInteger(H) && W > 0 && H > 0 && W <= 30000 && H <= 30000 && W * H <= 67108864;
}
function assertMatrixBound(nA, nB, label) {
    if (nA <= 0 || nB <= 0 || nA > MAX_REGIONS_MATRIX || nB > MAX_REGIONS_MATRIX) {
        throw new RangeError(`cel-fill ${label} region count (${nA}x${nB}) exceeds safe limit (${MAX_REGIONS_MATRIX}); increase ink threshold or denoise.`);
    }
}
function createWasmBackend(ex) {
    return {
        name: "wasm",
        extractInk(gray, W, H, inkThreshold = 96, denoiseMode = 1) {
            if (!cfDimsOk(W, H)) {
                return { inkAlpha: new Uint8Array(0), isInk: new Uint8Array(0) };
            }
            const N = W * H;
            if (gray.length < N) {
                throw new RangeError(`extractInk buffer length (${gray.length}) < ${N}`);
            }
            const mark = ex.cf_wasm_mark();
            try {
                const pGray = ex.cf_wasm_alloc(N);
                const pAlpha = ex.cf_wasm_alloc(N);
                const pInk = ex.cf_wasm_alloc(N);
                new Uint8Array(ex.memory.buffer, pGray, N).set(gray.subarray(0, N));
                ex.cf_extract_ink(pGray, pAlpha, pInk, W, H, inkThreshold, denoiseMode);
                const inkAlpha = new Uint8Array(ex.memory.buffer, pAlpha, N).slice();
                const isInk = new Uint8Array(ex.memory.buffer, pInk, N).slice();
                return { inkAlpha, isInk };
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
        extractKageSen(rgba, W, H, inkThreshold = 96, chromaThresh = 42, kageMaskFlags = 7) {
            const valid = cfDimsOk(W, H);
            const N = valid ? W * H : 0;
            if (!valid || rgba.length < N * 4) {
                return {
                    mainInkAlpha: new Uint8Array(N),
                    wallAlpha: new Uint8Array(N),
                    isWall: new Uint8Array(N),
                    kageType: new Uint8Array(N),
                };
            }
            const mark = ex.cf_wasm_mark();
            try {
                const pRgba = ex.cf_wasm_alloc(N * 4);
                const pMain = ex.cf_wasm_alloc(N);
                const pWall = ex.cf_wasm_alloc(N);
                const pIsW = ex.cf_wasm_alloc(N);
                const pKage = ex.cf_wasm_alloc(N);
                new Uint8Array(ex.memory.buffer, pRgba, N * 4).set(rgba.subarray(0, N * 4));
                ex.cf_extract_kage_sen(pRgba, pMain, pWall, pIsW, pKage, W, H, inkThreshold, chromaThresh, kageMaskFlags);
                return {
                    mainInkAlpha: new Uint8Array(ex.memory.buffer, pMain, N).slice(),
                    wallAlpha: new Uint8Array(ex.memory.buffer, pWall, N).slice(),
                    isWall: new Uint8Array(ex.memory.buffer, pIsW, N).slice(),
                    kageType: new Uint8Array(ex.memory.buffer, pKage, N).slice(),
                };
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
        segmentFrame(isInk, inkAlpha, W, H, maxGapPx = 8, sliverMaxArea = 24, userBarrier = null) {
            if (!cfDimsOk(W, H)) {
                return { regionMap: new Int32Array(0), edtSqOut: new Int32Array(0), nRegions: 1 };
            }
            const N = W * H;
            if (isInk.length < N || inkAlpha.length < N) {
                throw new RangeError(`segmentFrame buffer length < ${N}`);
            }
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
                new Uint8Array(ex.memory.buffer, pInk, N).set(isInk.subarray(0, N));
                new Uint8Array(ex.memory.buffer, pAlpha, N).set(inkAlpha.subarray(0, N));
                if (pBar && userBarrier)
                    new Uint8Array(ex.memory.buffer, pBar, N).set(userBarrier.subarray(0, N));
                const nRegions = ex.cf_segment_frame_barrier(pInk, pAlpha, pBar, pRm, pEdt, W, H, maxGapPx, sliverMaxArea);
                const regionMap = new Int32Array(ex.memory.buffer, pRm, N).slice();
                const edtSqOut = new Int32Array(ex.memory.buffer, pEdt, N).slice();
                return { regionMap, edtSqOut, nRegions };
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
        computeCoarseFlow(edtA, edtB, W, H, initDx4, initDy4) {
            if (!cfDimsOk(W, H)) {
                throw new RangeError(`computeCoarseFlow invalid dimensions: ${W}x${H}`);
            }
            const N = W * H;
            if (edtA.length < N || edtB.length < N) {
                throw new RangeError(`computeCoarseFlow buffer length < ${N}`);
            }
            const W4 = (W + 3) >> 2;
            const H4 = (H + 3) >> 2;
            const N4 = W4 * H4;
            const mark = ex.cf_wasm_mark();
            try {
                const pA = ex.cf_wasm_alloc(N * 4);
                const pB = ex.cf_wasm_alloc(N * 4);
                const pFx = ex.cf_wasm_alloc(N4 * 4);
                const pFy = ex.cf_wasm_alloc(N4 * 4);
                new Int32Array(ex.memory.buffer, pA, N).set(edtA.subarray(0, N));
                new Int32Array(ex.memory.buffer, pB, N).set(edtB.subarray(0, N));
                ex.cf_compute_coarse_flow(pA, pB, pFx, pFy, W, H, initDx4, initDy4);
                const flowX = new Float32Array(ex.memory.buffer, pFx, N4).slice();
                const flowY = new Float32Array(ex.memory.buffer, pFy, N4).slice();
                return { flowX, flowY, W4, H4 };
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
        regionStatsAndRag(regionMap, W, H, nRegions) {
            if (!cfDimsOk(W, H)) {
                throw new RangeError(`regionStatsAndRag invalid dimensions: ${W}x${H}`);
            }
            assertMatrixBound(nRegions, nRegions, "RAG");
            const N = W * H;
            if (regionMap.length < N) {
                throw new RangeError(`regionStatsAndRag buffer length < ${N}`);
            }
            const mark = ex.cf_wasm_mark();
            try {
                const pRm = ex.cf_wasm_alloc(N * 4);
                const pArea = ex.cf_wasm_alloc(nRegions * 4);
                const pSx = ex.cf_wasm_alloc(nRegions * 8);
                const pSy = ex.cf_wasm_alloc(nRegions * 8);
                const pBbox = ex.cf_wasm_alloc(nRegions * 16);
                const pPerim = ex.cf_wasm_alloc(nRegions * 4);
                const pRag = ex.cf_wasm_alloc(nRegions * nRegions * 4);
                new Int32Array(ex.memory.buffer, pRm, N).set(regionMap.subarray(0, N));
                ex.cf_region_stats_and_rag(pRm, W, H, nRegions, pArea, pSx, pSy, pBbox, pPerim, pRag);
                const area = new Int32Array(ex.memory.buffer, pArea, nRegions).slice();
                const sumX = new Float64Array(ex.memory.buffer, pSx, nRegions).slice();
                const sumY = new Float64Array(ex.memory.buffer, pSy, nRegions).slice();
                const bbox = new Int32Array(ex.memory.buffer, pBbox, nRegions * 4).slice();
                const perim = new Int32Array(ex.memory.buffer, pPerim, nRegions).slice();
                const ragCounts = new Int32Array(ex.memory.buffer, pRag, nRegions * nRegions).slice();
                return { area, sumX, sumY, bbox, perim, ragCounts };
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
        warpedOverlap(rmA, rmB, flowX, flowY, W, H, nA, nB) {
            if (!cfDimsOk(W, H)) {
                throw new RangeError(`warpedOverlap invalid dimensions: ${W}x${H}`);
            }
            assertMatrixBound(nA, nB, "warpedOverlap");
            const N = W * H;
            const N4 = ((W + 3) >> 2) * ((H + 3) >> 2);
            if (rmA.length < N || rmB.length < N || flowX.length < N4 || flowY.length < N4) {
                throw new RangeError(`warpedOverlap buffer length too small`);
            }
            const mark = ex.cf_wasm_mark();
            try {
                const pA = ex.cf_wasm_alloc(N * 4);
                const pB = ex.cf_wasm_alloc(N * 4);
                const pFx = ex.cf_wasm_alloc(N4 * 4);
                const pFy = ex.cf_wasm_alloc(N4 * 4);
                const pOv = ex.cf_wasm_alloc(nA * nB * 4);
                new Int32Array(ex.memory.buffer, pA, N).set(rmA.subarray(0, N));
                new Int32Array(ex.memory.buffer, pB, N).set(rmB.subarray(0, N));
                new Float32Array(ex.memory.buffer, pFx, N4).set(flowX.subarray(0, N4));
                new Float32Array(ex.memory.buffer, pFy, N4).set(flowY.subarray(0, N4));
                ex.cf_warped_overlap(pA, pB, pFx, pFy, W, H, nA, nB, pOv);
                return new Int32Array(ex.memory.buffer, pOv, nA * nB).slice();
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
        computeCelShadow(labels, W, H, lightX = -0.70710678, lightY = -0.70710678, widthPx = 12.0, softness = 0.15) {
            if (!cfDimsOk(W, H))
                return new Uint8Array(0);
            const N = W * H;
            if (labels.length < N)
                return new Uint8Array(0);
            const mark = ex.cf_wasm_mark();
            try {
                const pLbl = ex.cf_wasm_alloc(N * 4);
                const pOut = ex.cf_wasm_alloc(N);
                new Int32Array(ex.memory.buffer, pLbl, N).set(labels.subarray(0, N));
                ex.cf_compute_cel_shadow(pLbl, W, H, lightX, lightY, widthPx, softness, pOut);
                return new Uint8Array(ex.memory.buffer, pOut, N).slice();
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
        analyzeShotResident(inputs, params, onFrame, getInitFlow, onPair) {
            const { W, H, isRgba, maxGapPx, inkThreshold, denoiseMode, sliverMaxArea, chromaThresh, kageMaskFlags, barrierMasks } = params;
            if (!Number.isInteger(W) || !Number.isInteger(H) || !cfDimsOk(W, H)) {
                throw new RangeError(`analyzeShotResident invalid dimensions: ${W}x${H}`);
            }
            const N = W * H;
            const expectLen = isRgba ? N * 4 : N;
            const W4 = (W + 3) >> 2;
            const H4 = (H + 3) >> 2;
            const N4 = W4 * H4;
            const T = inputs.length;
            const outFrames = new Array(T);
            const mark = ex.cf_wasm_mark();
            try {
                const pIn = ex.cf_wasm_alloc(expectLen);
                const pAlpha = ex.cf_wasm_alloc(N);
                const pInk = ex.cf_wasm_alloc(N);
                const pMainAlpha = isRgba ? ex.cf_wasm_alloc(N) : pAlpha;
                const pKage = isRgba ? ex.cf_wasm_alloc(N) : 0;
                const pBar = ex.cf_wasm_alloc(N);
                let pRmCur = ex.cf_wasm_alloc(N * 4);
                const pEdtCur = ex.cf_wasm_alloc(N * 4);
                let pRmPrev = T > 1 ? ex.cf_wasm_alloc(N * 4) : 0;
                const pyrBytes = T > 1 ? ex.cf_flow_pyr_bytes(W, H) : 0;
                let pPyrCur = T > 1 ? ex.cf_wasm_alloc(pyrBytes) : 0;
                let pPyrPrev = T > 1 ? ex.cf_wasm_alloc(pyrBytes) : 0;
                const pFx = T > 1 ? ex.cf_wasm_alloc(N4 * 4) : 0;
                const pFy = T > 1 ? ex.cf_wasm_alloc(N4 * 4) : 0;
                let prevNRegions = 0;
                for (let t = 0; t < T; t++) {
                    const buf = inputs[t];
                    if (buf.length !== expectLen) {
                        throw new RangeError(`Frame ${t} length (${buf.length}) does not match expected (${expectLen})`);
                    }
                    let bm = null;
                    if (barrierMasks instanceof Map)
                        bm = barrierMasks.get(t) ?? null;
                    else if (Array.isArray(barrierMasks) && t < barrierMasks.length)
                        bm = barrierMasks[t] ?? null;
                    if (bm != null && bm.length !== N) {
                        throw new RangeError(`barrierMask length (${bm.length}) does not match frame (${N})`);
                    }
                    new Uint8Array(ex.memory.buffer, pIn, expectLen).set(buf);
                    if (bm != null)
                        new Uint8Array(ex.memory.buffer, pBar, N).set(bm);
                    if (isRgba) {
                        ex.cf_extract_kage_sen(pIn, pMainAlpha, pAlpha, pInk, pKage, W, H, inkThreshold, chromaThresh, kageMaskFlags);
                    }
                    else {
                        ex.cf_extract_ink(pIn, pAlpha, pInk, W, H, inkThreshold, denoiseMode);
                    }
                    const nRegions = ex.cf_segment_frame_barrier(pInk, pAlpha, bm != null ? pBar : 0, pRmCur, pEdtCur, W, H, maxGapPx, sliverMaxArea);
                    assertMatrixBound(nRegions, nRegions, "RAG");
                    if (T > 1)
                        ex.cf_build_flow_pyr(pEdtCur, W, H, pPyrCur);
                    const stepMark = ex.cf_wasm_mark();
                    let frameObj;
                    try {
                        const pArea = ex.cf_wasm_alloc(nRegions * 4);
                        const pSx = ex.cf_wasm_alloc(nRegions * 8);
                        const pSy = ex.cf_wasm_alloc(nRegions * 8);
                        const pBbox = ex.cf_wasm_alloc(nRegions * 16);
                        const pPerim = ex.cf_wasm_alloc(nRegions * 4);
                        const pRag = ex.cf_wasm_alloc(nRegions * nRegions * 4);
                        const pOpen = ex.cf_wasm_alloc(nRegions * 4);
                        ex.cf_region_stats_and_rag(pRmCur, W, H, nRegions, pArea, pSx, pSy, pBbox, pPerim, pRag);
                        ex.cf_open_areas(pRmCur, pMainAlpha, pArea, W, H, nRegions, inkThreshold, pOpen);
                        const mem = ex.memory.buffer;
                        const inkAlpha = new Uint8Array(mem, pMainAlpha, N).slice();
                        const regionMap = new Int32Array(mem, pRmCur, N).slice();
                        const edtSqOut = new Int32Array(mem, pEdtCur, N).slice();
                        const area = new Int32Array(mem, pArea, nRegions);
                        const sumX = new Float64Array(mem, pSx, nRegions);
                        const sumY = new Float64Array(mem, pSy, nRegions);
                        const bbox = new Int32Array(mem, pBbox, nRegions * 4);
                        const perim = new Int32Array(mem, pPerim, nRegions);
                        const ragCounts = new Int32Array(mem, pRag, nRegions * nRegions);
                        const openAreas = new Int32Array(mem, pOpen, nRegions).slice();
                        const kageType = isRgba ? new Uint8Array(mem, pKage, N).slice() : null;
                        frameObj = onFrame(t, {
                            inkAlpha,
                            regionMap,
                            edtSqOut,
                            nRegions,
                            area,
                            sumX,
                            sumY,
                            bbox,
                            perim,
                            ragCounts,
                            openAreas,
                            kageType,
                        });
                        outFrames[t] = frameObj;
                    }
                    finally {
                        ex.cf_wasm_reset(stepMark);
                    }
                    if (t > 0) {
                        assertMatrixBound(prevNRegions, nRegions, "warpedOverlap");
                        const [initDx4, initDy4] = getInitFlow(t - 1, outFrames[t - 1], frameObj);
                        const pairMark = ex.cf_wasm_mark();
                        try {
                            const ovLen = prevNRegions * nRegions;
                            const pOvFwd = ex.cf_wasm_alloc(ovLen * 4);
                            const pOvBwd = ex.cf_wasm_alloc(ovLen * 4);
                            ex.cf_compute_coarse_flow_pyr(pPyrPrev, pPyrCur, pFx, pFy, W, H, initDx4, initDy4);
                            ex.cf_warped_overlap(pRmPrev, pRmCur, pFx, pFy, W, H, prevNRegions, nRegions, pOvFwd);
                            ex.cf_compute_coarse_flow_pyr(pPyrCur, pPyrPrev, pFx, pFy, W, H, -initDx4, -initDy4);
                            ex.cf_warped_overlap(pRmCur, pRmPrev, pFx, pFy, W, H, nRegions, prevNRegions, pOvBwd);
                            const memPair = ex.memory.buffer;
                            const fwdOv = new Int32Array(memPair, pOvFwd, ovLen);
                            const bwdOv = new Int32Array(memPair, pOvBwd, ovLen);
                            onPair(t - 1, fwdOv, bwdOv);
                        }
                        finally {
                            ex.cf_wasm_reset(pairMark);
                        }
                    }
                    const tmpRm = pRmPrev;
                    pRmPrev = pRmCur;
                    pRmCur = tmpRm;
                    const tmpPyr = pPyrPrev;
                    pPyrPrev = pPyrCur;
                    pPyrCur = tmpPyr;
                    prevNRegions = nRegions;
                }
                return outFrames;
            }
            finally {
                ex.cf_wasm_reset(mark);
            }
        },
    };
}
let activeWasmBackend = null;
export function getWasmBackend() {
    return activeWasmBackend;
}
export function getActiveBackend(pref = "auto") {
    if (pref === "ts")
        return pureTsBackend;
    if (pref === "wasm") {
        if (!activeWasmBackend) {
            throw new Error("cel-fill WASM backend requested before initWasm() completed");
        }
        return activeWasmBackend;
    }
    return activeWasmBackend ?? pureTsBackend;
}
export async function initWasm(wasmSource) {
    let bytes;
    if (wasmSource instanceof ArrayBuffer) {
        bytes = wasmSource;
    }
    else if (wasmSource instanceof Uint8Array) {
        bytes = wasmSource.buffer.slice(wasmSource.byteOffset, wasmSource.byteOffset + wasmSource.byteLength);
    }
    else if (typeof wasmSource === "object" && wasmSource !== null && "arrayBuffer" in wasmSource) {
        const resp = wasmSource;
        if (!resp.ok)
            throw new Error(`Failed to fetch cel-fill WASM: HTTP ${resp.status}`);
        bytes = await resp.arrayBuffer();
    }
    else {
        const url = wasmSource ?? new URL("./cel_fill_accel.wasm", import.meta.url);
        const urlStr = url instanceof URL ? url.href : String(url);
        if (urlStr.startsWith("file://")) {
            const fsSpec = "node:fs";
            const fsMod = (await import(__rewriteRelativeImportExtension(fsSpec)));
            const buf = fsMod.readFileSync(new URL(urlStr));
            bytes = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
        }
        else {
            const resp = await fetch(urlStr);
            if (!resp.ok)
                throw new Error(`Failed to fetch cel-fill WASM (${urlStr}): HTTP ${resp.status}`);
            bytes = await resp.arrayBuffer();
        }
    }
    const { instance } = await WebAssembly.instantiate(bytes, {});
    activeWasmBackend = createWasmBackend(instance.exports);
    return activeWasmBackend;
}
