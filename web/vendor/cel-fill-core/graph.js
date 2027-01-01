// Zero-dependency bit-exact TypeScript mirror of python/cel_fill/core.py.
// Separates one-time analyzeShot() caching from <10ms propagateLabels() artist ripple!
import { getActiveBackend } from "./wasm.js";
function hungarianFlat(costIn, nIn, mIn) {
    if (nIn === 0)
        return [];
    if (mIn === 0)
        return new Array(nIn).fill(-1);
    let n = nIn;
    let m = mIn;
    let transposed = false;
    if (n > m) {
        n = mIn;
        m = nIn;
        transposed = true;
    }
    const u = new Float64Array(n + 1);
    const v = new Float64Array(m + 1);
    const p = new Int32Array(m + 1);
    const way = new Int32Array(m + 1);
    const minv = new Float64Array(m + 1);
    const used = new Uint8Array(m + 1);
    for (let i = 1; i <= n; i++) {
        p[0] = i;
        let j0 = 0;
        minv.fill(1e18);
        used.fill(0);
        while (true) {
            used[j0] = 1;
            const i0 = p[j0];
            let delta = 1e18;
            let j1 = 0;
            if (!transposed) {
                const off = (i0 - 1) * mIn;
                for (let j = 1; j <= m; j++) {
                    if (!used[j]) {
                        const cur = costIn[off + j - 1] - u[i0] - v[j];
                        if (cur < minv[j]) {
                            minv[j] = cur;
                            way[j] = j0;
                        }
                        if (minv[j] < delta) {
                            delta = minv[j];
                            j1 = j;
                        }
                    }
                }
            }
            else {
                for (let j = 1; j <= m; j++) {
                    if (!used[j]) {
                        const cur = costIn[(j - 1) * mIn + (i0 - 1)] - u[i0] - v[j];
                        if (cur < minv[j]) {
                            minv[j] = cur;
                            way[j] = j0;
                        }
                        if (minv[j] < delta) {
                            delta = minv[j];
                            j1 = j;
                        }
                    }
                }
            }
            for (let j = 0; j <= m; j++) {
                if (used[j]) {
                    u[p[j]] += delta;
                    v[j] -= delta;
                }
                else {
                    minv[j] -= delta;
                }
            }
            j0 = j1;
            if (p[j0] === 0)
                break;
        }
        while (true) {
            const j1 = way[j0];
            p[j0] = p[j1];
            j0 = j1;
            if (j0 === 0)
                break;
        }
    }
    const ans = new Array(nIn).fill(-1);
    if (!transposed) {
        for (let j = 1; j <= m; j++) {
            if (p[j] > 0)
                ans[p[j] - 1] = j - 1;
        }
    }
    else {
        for (let j = 1; j <= m; j++) {
            if (p[j] > 0)
                ans[j - 1] = p[j] - 1;
        }
    }
    return ans;
}
function hungarian(costIn) {
    const n = costIn.length;
    if (n === 0)
        return [];
    const m = costIn[0].length;
    const flat = new Float64Array(n * m);
    for (let i = 0; i < n; i++) {
        const row = costIn[i];
        for (let j = 0; j < m; j++)
            flat[i * m + j] = row[j];
    }
    return hungarianFlat(flat, n, m);
}
function computeDominatorTree(nRegions, neighborsList) {
    if (nRegions <= 1) {
        return { idom: new Int32Array([-1]), depth: new Int32Array([0]) };
    }
    const order = [0];
    const visited = new Uint8Array(nRegions);
    visited[0] = 1;
    let head = 0;
    while (head < order.length) {
        const u = order[head++];
        for (const v of neighborsList[u]) {
            if (!visited[v]) {
                visited[v] = 1;
                order.push(v);
            }
        }
    }
    const rank = new Int32Array(nRegions).fill(-1);
    for (let idx = 0; idx < order.length; idx++)
        rank[order[idx]] = idx;
    const idom = new Int32Array(nRegions).fill(-1);
    idom[0] = 0;
    const intersect = (b1, b2) => {
        let f1 = b1;
        let f2 = b2;
        while (f1 !== f2) {
            while (rank[f1] > rank[f2])
                f1 = idom[f1];
            while (rank[f2] > rank[f1])
                f2 = idom[f2];
        }
        return f1;
    };
    let changed = true;
    while (changed) {
        changed = false;
        for (let idx = 1; idx < order.length; idx++) {
            const b = order[idx];
            let newIdom = -1;
            for (const p of neighborsList[b]) {
                if (rank[p] >= 0 && idom[p] !== -1) {
                    newIdom = newIdom === -1 ? p : intersect(p, newIdom);
                }
            }
            if (newIdom !== -1 && idom[b] !== newIdom) {
                idom[b] = newIdom;
                changed = true;
            }
        }
    }
    const depth = new Int32Array(nRegions);
    for (let idx = 1; idx < order.length; idx++) {
        const b = order[idx];
        const p = idom[b];
        depth[b] = p >= 0 ? depth[p] + 1 : 1;
    }
    for (let r = 1; r < nRegions; r++) {
        if (idom[r] === -1) {
            idom[r] = 0;
            depth[r] = 1;
        }
    }
    idom[0] = -1;
    return { idom, depth };
}
function fgConnectedObjects(nRegions, adjLists) {
    const comp = new Int32Array(nRegions);
    let cid = 0;
    for (let r = 1; r < nRegions; r++) {
        if (comp[r] !== 0)
            continue;
        cid++;
        const stack = [r];
        comp[r] = cid;
        while (stack.length > 0) {
            const u = stack.pop();
            for (const v of adjLists[u]) {
                if (v > 0 && comp[v] === 0) {
                    comp[v] = cid;
                    stack.push(v);
                }
            }
        }
    }
    return { comp, nComps: cid };
}
export function computeCelShadow(labels, width, height, opts = {}) {
    const backend = getActiveBackend(opts.backend ?? "auto");
    return backend.computeCelShadow(labels, width, height, opts.lightX ?? -0.70710678, opts.lightY ?? -0.70710678, opts.widthPx ?? 12.0, opts.softness ?? 0.15);
}
export function extractKageSen(rgba, width, height, opts = {}) {
    const backend = getActiveBackend(opts.backend ?? "auto");
    return backend.extractKageSen(rgba, width, height, opts.inkThreshold ?? 96, opts.chromaThresh ?? 42, opts.kageMaskFlags ?? 7);
}
function computeKageBorderChannels(regionMap, kageType, W, H) {
    // [totalContacts, ch1Votes, ch2Votes, ch3Votes, kageContacts]
    const stats = new Map();
    const addEdge = (r0, r1, k0, k1) => {
        const a = r0 < r1 ? r0 : r1;
        const b = r0 < r1 ? r1 : r0;
        const key = `${a},${b}`;
        let v = stats.get(key);
        if (!v) {
            v = [0, 0, 0, 0, 0];
            stats.set(key, v);
        }
        v[0]++;
        if (k0 > 0 || k1 > 0) {
            v[4]++;
            if (k0 > 0)
                v[k0]++;
            if (k1 > 0 && k1 !== k0)
                v[k1]++;
        }
    };
    for (let y = 0; y < H; y++) {
        const row = y * W;
        for (let x = 0; x < W - 1; x++) {
            const i = row + x;
            const r0 = regionMap[i];
            const r1 = regionMap[i + 1];
            if (r0 !== r1 && r0 > 0 && r1 > 0) {
                addEdge(r0, r1, kageType[i], kageType[i + 1]);
            }
        }
    }
    for (let y = 0; y < H - 1; y++) {
        const row = y * W;
        for (let x = 0; x < W; x++) {
            const i = row + x;
            const r0 = regionMap[i];
            const r1 = regionMap[i + W];
            if (r0 !== r1 && r0 > 0 && r1 > 0) {
                addEdge(r0, r1, kageType[i], kageType[i + W]);
            }
        }
    }
    const out = new Map();
    for (const [key, v] of stats) {
        const tot = v[0];
        const kc = v[4];
        if (kc < 2 || (kc * 4 < tot && kc < 16))
            continue;
        let bestCh = 1;
        let bestV = v[1];
        if (v[2] > bestV) {
            bestV = v[2];
            bestCh = 2;
        }
        if (v[3] > bestV) {
            bestV = v[3];
            bestCh = 3;
        }
        if (bestV > 0) {
            const sep = key.indexOf(",");
            const a = key.slice(0, sep);
            const b = key.slice(sep + 1);
            out.set(key, bestCh);
            out.set(`${b},${a}`, bestCh);
        }
    }
    return out;
}
function buildFrameAnalysisFromStats(displayInkAlpha, regionMap, edtSqOut, nRegions, area, sumX, sumY, bbox, perim, ragCounts, width, height, inkThr, kageMap = null, precomputedOpenAreas = null) {
    const adjLists = Array.from({ length: nRegions }, () => []);
    const nbMaps = Array.from({ length: nRegions }, () => new Map());
    for (let r = 0; r < nRegions; r++) {
        let tot = 0;
        const base = r * nRegions;
        for (let j = 0; j < nRegions; j++) {
            const c = ragCounts[base + j];
            if (c > 0) {
                adjLists[r].push(j);
                tot += c;
            }
        }
        if (tot > 0) {
            for (const j of adjLists[r]) {
                nbMaps[r].set(j, ragCounts[base + j] / tot);
            }
        }
    }
    const { idom, depth } = computeDominatorTree(nRegions, adjLists);
    const { comp: compIds, nComps } = fgConnectedObjects(nRegions, adjLists);
    const compBbox = Array.from({ length: nComps + 1 }, () => [width, height, 0, 0]);
    const compArea = new Float64Array(nComps + 1);
    const compSx = new Float64Array(nComps + 1);
    const compSy = new Float64Array(nComps + 1);
    const compRids = Array.from({ length: nComps + 1 }, () => []);
    for (let r = 1; r < nRegions; r++) {
        const c = compIds[r];
        compRids[c].push(r);
        compArea[c] += area[r];
        compSx[c] += sumX[r];
        compSy[c] += sumY[r];
        const cb = compBbox[c];
        const x0 = bbox[r * 4 + 0];
        const y0 = bbox[r * 4 + 1];
        const x1 = bbox[r * 4 + 2];
        const y1 = bbox[r * 4 + 3];
        if (x0 < cb[0])
            cb[0] = x0;
        if (y0 < cb[1])
            cb[1] = y0;
        if (x1 > cb[2])
            cb[2] = x1;
        if (y1 > cb[3])
            cb[3] = y1;
    }
    const objects = [];
    for (let c = 1; c <= nComps; c++) {
        const ca = compArea[c];
        if (ca <= 0)
            continue;
        const cb = compBbox[c];
        objects.push({
            compId: c,
            regionIds: compRids[c],
            area: ca,
            cx: compSx[c] / ca,
            cy: compSy[c] / ca,
            bbox: [cb[0], cb[1], cb[2], cb[3]],
        });
    }
    let fgX0 = 0;
    let fgY0 = 0;
    let fgX1 = width;
    let fgY1 = height;
    let fgArea = 1;
    if (nRegions > 1) {
        fgX0 = width;
        fgY0 = height;
        fgX1 = 0;
        fgY1 = 0;
        fgArea = 0;
        for (let r = 1; r < nRegions; r++) {
            fgArea += area[r];
            if (bbox[r * 4 + 0] < fgX0)
                fgX0 = bbox[r * 4 + 0];
            if (bbox[r * 4 + 1] < fgY0)
                fgY0 = bbox[r * 4 + 1];
            if (bbox[r * 4 + 2] > fgX1)
                fgX1 = bbox[r * 4 + 2];
            if (bbox[r * 4 + 3] > fgY1)
                fgY1 = bbox[r * 4 + 3];
        }
    }
    let majorObjs = 0;
    for (let c = 1; c <= nComps; c++) {
        if (compArea[c] > 0.05 * fgArea)
            majorObjs++;
    }
    const canvasArea = width * height;
    const regions = [];
    for (let r = 0; r < nRegions; r++) {
        const a = area[r];
        const cx = a > 0 ? sumX[r] / a : 0.0;
        const cy = a > 0 ? sumY[r] / a : 0.0;
        const x0 = bbox[r * 4 + 0];
        const y0 = bbox[r * 4 + 1];
        const x1 = bbox[r * 4 + 2];
        const y1 = bbox[r * 4 + 3];
        const bw = Math.max(1.0, x1 - x0 + 1);
        const bh = Math.max(1.0, y1 - y0 + 1);
        const p = Math.max(1, perim[r]);
        const comp = Math.min(1.0, (4.0 * Math.PI * a) / (p * p));
        const aspect = Math.log(bw / bh);
        const c = compIds[r];
        let relX = 0.5;
        let relY = 0.5;
        let relArea = 1.0;
        if (r > 0 && compArea[c] > 0.0) {
            const cb = compBbox[c];
            relX = (cx - cb[0]) / Math.max(1.0, cb[2] - cb[0]);
            relY = (cy - cb[1]) / Math.max(1.0, cb[3] - cb[1]);
            relArea = a / compArea[c];
        }
        const logArea = Math.log(Math.max(1e-6, a / canvasArea));
        regions.push({
            rid: r,
            area: a,
            cx,
            cy,
            bbox: [x0, y0, x1, y1],
            perimeter: p,
            compactness: comp,
            aspect,
            relX,
            relY,
            relArea,
            logArea,
            compId: c,
            depth: depth[r],
            parentId: idom[r],
            neighbors: nbMaps[r],
        });
    }
    let openAreas;
    if (precomputedOpenAreas) {
        openAreas = precomputedOpenAreas;
    }
    else {
        openAreas = new Int32Array(area);
        const totalPx = width * height;
        for (let i = 0; i < totalPx; i++) {
            if (displayInkAlpha[i] >= inkThr) {
                const r = regionMap[i];
                if (r >= 0 && r < nRegions)
                    openAreas[r]--;
            }
        }
    }
    return {
        width,
        height,
        nRegions,
        regionMap,
        inkAlpha: displayInkAlpha,
        edtSq: edtSqOut,
        fgBbox: [fgX0, fgY0, fgX1, fgY1],
        fgArea,
        nFgObjects: Math.max(1, majorObjs),
        objects,
        regions,
        kageMap,
        kageBorderChannels: kageMap ? computeKageBorderChannels(regionMap, kageMap, width, height) : new Map(),
        openAreas,
    };
}
function finishFrameAnalysis(isInk, segAlpha, displayInkAlpha, width, height, opts, backend, kageMap = null) {
    const maxGapPx = opts.maxGapPx ?? 8;
    const sliverMaxArea = opts.sliverMaxArea ?? 24;
    const { regionMap, edtSqOut, nRegions } = backend.segmentFrame(isInk, segAlpha, width, height, maxGapPx, sliverMaxArea, opts.barrierMask ?? null);
    const { area, sumX, sumY, bbox, perim, ragCounts } = backend.regionStatsAndRag(regionMap, width, height, nRegions);
    return buildFrameAnalysisFromStats(displayInkAlpha, regionMap, edtSqOut, nRegions, area, sumX, sumY, bbox, perim, ragCounts, width, height, opts.inkThreshold ?? 96, kageMap);
}
export function analyzeFrame(lineGray, width, height, opts = {}) {
    if (width <= 0 || height <= 0) {
        throw new RangeError(`analyzeFrame expects positive dimensions, got ${width}x${height}`);
    }
    if (lineGray.length !== width * height) {
        throw new RangeError(`lineGray length (${lineGray.length}) does not match ${width}x${height}`);
    }
    const inkThreshold = opts.inkThreshold ?? 96;
    const denoiseMode = opts.denoiseMode ?? 1;
    const backend = getActiveBackend(opts.backend ?? "auto");
    const { inkAlpha, isInk } = backend.extractInk(lineGray, width, height, inkThreshold, denoiseMode);
    return finishFrameAnalysis(isInk, inkAlpha, inkAlpha, width, height, opts, backend, null);
}
export function analyzeFrameRgba(lineRgba, width, height, opts = {}) {
    if (width <= 0 || height <= 0) {
        throw new RangeError(`analyzeFrameRgba expects positive dimensions, got ${width}x${height}`);
    }
    if (lineRgba.length !== width * height * 4) {
        throw new RangeError(`lineRgba length (${lineRgba.length}) does not match ${width}x${height}x4`);
    }
    const absorb = opts.absorbKageSen !== false;
    if (!absorb) {
        const N = width * height;
        const gray = new Uint8Array(N);
        for (let i = 0; i < N; i++) {
            const a = lineRgba[i * 4 + 3];
            const inv = 255 - a;
            const r = ((lineRgba[i * 4] * a + 255 * inv + 127) / 255) | 0;
            const g = ((lineRgba[i * 4 + 1] * a + 255 * inv + 127) / 255) | 0;
            const b = ((lineRgba[i * 4 + 2] * a + 255 * inv + 127) / 255) | 0;
            gray[i] = (77 * r + 150 * g + 29 * b + 128) >> 8;
        }
        return analyzeFrame(gray, width, height, opts);
    }
    const inkThreshold = opts.inkThreshold ?? 96;
    const chromaThresh = opts.chromaThresh ?? 42;
    const kageMaskFlags = opts.kageMaskFlags ?? 7;
    const backend = getActiveBackend(opts.backend ?? "auto");
    const { mainInkAlpha, wallAlpha, isWall, kageType } = backend.extractKageSen(lineRgba, width, height, inkThreshold, chromaThresh, kageMaskFlags);
    return finishFrameAnalysis(isWall, wallAlpha, mainInkAlpha, width, height, opts, backend, kageType);
}
function buildPairTransitionsFromOverlap(fa, fb, overlap) {
    const na = fa.nRegions;
    const nb = fb.nRegions;
    const intactMain = new Map();
    for (let r = 1; r < na; r++) {
        const raS = Math.max(1.0, fa.regions[r].area * 0.25);
        let bestS = -1;
        let bestIou = 0.0;
        const base = r * nb;
        for (let s = 1; s < nb; s++) {
            const ov = overlap[base + s];
            if (ov === 0)
                continue;
            const rbS = Math.max(1.0, fb.regions[s].area * 0.25);
            const iou = ov / Math.max(1.0, raS + rbS - ov);
            if (iou > bestIou) {
                bestIou = iou;
                bestS = s;
            }
        }
        if (bestS > 0 && bestIou >= 0.45 && fb.regions[bestS].area >= 0.78 * fa.regions[r].area) {
            intactMain.set(r, bestS);
        }
    }
    const rowSums = new Int32Array(na);
    const colSums = new Int32Array(nb);
    for (let r = 0; r < na; r++) {
        let rs = 0;
        const base = r * nb;
        for (let s = 0; s < nb; s++) {
            const ov = overlap[base + s];
            rs += ov;
            colSums[s] += ov;
        }
        rowSums[r] = rs > 0 ? rs : 1;
    }
    for (let s = 0; s < nb; s++) {
        if (colSums[s] <= 0)
            colSums[s] = 1;
    }
    const diag = Math.hypot(fa.width, fa.height);
    const edgesOut = Array.from({ length: na }, () => []);
    const bgEdges = [];
    const kbcB = fb.kageBorderChannels;
    for (let s = 1; s < nb; s++) {
        const bgOv = overlap[s];
        if (bgOv < 8.0)
            continue;
        let hasKageB = false;
        if (kbcB && kbcB.size > 0) {
            for (const nbR of fb.regions[s].neighbors.keys()) {
                if (kbcB.has(`${s},${nbR}`)) {
                    hasKageB = true;
                    break;
                }
            }
        }
        if (hasKageB)
            continue;
        const fgOv = colSums[s] > bgOv ? colSums[s] - bgOv : 0.0;
        const rbS = Math.max(1.0, fb.regions[s].area * 0.25);
        const denom = Math.max(rbS, bgOv + fgOv);
        const bgFrac = bgOv / denom;
        const fgFrac = fgOv / denom;
        if (bgFrac >= 0.52 && fgFrac < 0.28) {
            const sc = Math.min(0.92, 0.75 * bgFrac + 0.17);
            bgEdges.push({ src: 0, dst: s, score: sc, iou: bgFrac, recallDst: bgFrac, isDisocclusion: false, recallSrc: bgFrac });
        }
    }
    bgEdges.sort((a, b) => b.score - a.score);
    edgesOut[0] = bgEdges;
    const kbcA = fa.kageBorderChannels;
    const nzList = [];
    for (let r = 1; r < na; r++) {
        const ra = fa.regions[r];
        const raS = Math.max(1.0, ra.area * 0.25);
        nzList.length = 0;
        let maxOv = 0;
        const base = r * nb;
        for (let s = 1; s < nb; s++) {
            const ov = overlap[base + s];
            if (ov > 0) {
                nzList.push(s);
                if (ov > maxOv)
                    maxOv = ov;
            }
        }
        if (maxOv < 0.2 * raS) {
            nzList.length = 0;
            const raD = ra.depth, raRx = ra.relX, raRy = ra.relY;
            for (let s = 1; s < nb; s++) {
                if (overlap[base + s] > 0) {
                    nzList.push(s);
                }
                else {
                    const rb = fb.regions[s];
                    const dd = raD - rb.depth;
                    if (dd >= -1 && dd <= 1) {
                        const dx = raRx - rb.relX;
                        if (dx > -0.18 && dx < 0.18) {
                            const dy = raRy - rb.relY;
                            if (dy > -0.18 && dy < 0.18 && Math.hypot(dx, dy) < 0.18) {
                                nzList.push(s);
                            }
                        }
                    }
                }
            }
        }
        const rMain = intactMain.get(r) ?? -1;
        const cand = [];
        for (let ni = 0; ni < nzList.length; ni++) {
            const s = nzList[ni];
            const rb = fb.regions[s];
            const ov = overlap[base + s];
            const rbS = Math.max(1.0, rb.area * 0.25);
            const iou = ov / Math.max(1.0, raS + rbS - ov);
            const recallSrc = ov / rowSums[r];
            const recallDst = ov / Math.max(1.0, Math.min(rbS, colSums[s]));
            const areaRatio = rb.area / Math.max(1.0, ra.area);
            const areaSim = Math.exp(-Math.abs(Math.log(Math.max(1e-4, areaRatio))) / 0.8);
            const compSim = Math.exp(-Math.abs(ra.compactness - rb.compactness) / 0.28);
            const aspSim = Math.exp(-Math.abs(ra.aspect - rb.aspect) / 0.8);
            const relDist = Math.hypot(ra.relX - rb.relX, ra.relY - rb.relY);
            const relSim = Math.exp(-relDist / 0.15);
            const depthSim = ra.depth === rb.depth ? 1.0 : Math.abs(ra.depth - rb.depth) === 1 ? 0.7 : 0.35;
            let isDisocc = rMain > 0 && s !== rMain;
            if (isDisocc) {
                const shrink = ra.area - fb.regions[rMain].area;
                if (shrink >= 0.45 * rb.area && recallDst >= 0.80 && ov / rbS >= 0.78 && ov >= 16.0) {
                    isDisocc = false;
                }
            }
            let splitBonus = 0.0;
            if (!isDisocc) {
                if (recallDst > 0.58 &&
                    ov >= 8.0 &&
                    Math.abs(ra.depth - rb.depth) <= 1 &&
                    areaRatio >= 0.08) {
                    splitBonus = 0.58 * recallDst;
                }
                if (recallSrc > 0.62 && ov >= 8.0 && areaRatio > 1.15 && ra.depth === rb.depth) {
                    splitBonus = Math.max(splitBonus, 0.52 * recallSrc);
                }
            }
            const geomSim = 0.42 * relSim + 0.28 * areaSim + 0.15 * compSim + 0.15 * aspSim;
            const flowTerm = Math.max(iou, splitBonus);
            let score = (0.72 * flowTerm + 0.28 * geomSim * (0.35 + 0.65 * Math.min(1.0, flowTerm * 2.5))) *
                depthSim;
            if (isDisocc)
                score *= 0.08;
            if (ov === 0) {
                const absD = Math.hypot(ra.cx - rb.cx, ra.cy - rb.cy) / Math.max(1.0, diag);
                score =
                    0.34 *
                        relSim *
                        areaSim *
                        (0.5 + 0.5 * compSim) *
                        depthSim *
                        Math.exp(-absD / 0.2);
                if (isDisocc)
                    score *= 0.08;
            }
            if (score >= 0.05) {
                cand.push({ src: r, dst: s, score, iou, recallDst, isDisocclusion: isDisocc, recallSrc });
            }
        }
        const bgOvR = overlap[base];
        if (bgOvR >= 8.0) {
            let hasKageA = false;
            if (kbcA && kbcA.size > 0) {
                for (const nbR of ra.neighbors.keys()) {
                    if (kbcA.has(`${r},${nbR}`)) {
                        hasKageA = true;
                        break;
                    }
                }
            }
            if (!hasKageA) {
                const fgOvR = rowSums[r] > bgOvR ? rowSums[r] - bgOvR : 0.0;
                const denomR = Math.max(raS, bgOvR + fgOvR);
                const bgFracR = bgOvR / denomR;
                const fgFracR = fgOvR / denomR;
                if (bgFracR >= 0.52 && fgFracR < 0.28) {
                    const scR = Math.min(0.92, 0.75 * bgFracR + 0.17);
                    cand.push({ src: r, dst: 0, score: scR, iou: bgFracR, recallDst: bgFracR, isDisocclusion: false, recallSrc: bgFracR });
                }
            }
        }
        cand.sort((a, b) => b.score - a.score);
        edgesOut[r] = cand.slice(0, 6);
    }
    return edgesOut;
}
function precomputeObjectRelockGeom(frames, width, height) {
    const T = frames.length;
    const diag = Math.hypot(width, height);
    const fr0 = frames[0];
    const kf0Objs = fr0.objects.filter((o) => o.area >= 0.04 * fr0.fgArea && o.regionIds.length >= 1);
    const kf0Multi = [];
    for (let idx = 0; idx < fr0.objects.length; idx++) {
        const o = fr0.objects[idx];
        if (o.area >= 0.04 * fr0.fgArea && o.regionIds.length >= 3)
            kf0Multi.push([idx, o]);
    }
    const out = Array.from({ length: T }, () => []);
    if (kf0Multi.length === 0)
        return out;
    const obj0Vel = new Map();
    const obj0Last = new Map();
    for (const o of kf0Objs) {
        obj0Vel.set(o.compId, [0, 0]);
        obj0Last.set(o.compId, [0, o.cx, o.cy]);
    }
    for (let t = 1; t < Math.min(6, T); t++) {
        const ft = frames[t];
        if (ft.objects.length < kf0Objs.length)
            break;
        for (const o0 of kf0Objs) {
            const [lt, lcx, lcy] = obj0Last.get(o0.compId);
            let bestOt = null;
            let bestD = 1e9;
            for (const ot of ft.objects) {
                if (Math.abs(Math.log(Math.max(1.0, ot.area) / Math.max(1.0, o0.area))) > 0.55)
                    continue;
                const d = Math.hypot(ot.cx - lcx, ot.cy - lcy);
                if (d < bestD && d < 0.25 * diag) {
                    bestD = d;
                    bestOt = ot;
                }
            }
            if (bestOt !== null) {
                const dt = Math.max(1, t - lt);
                const vx = (bestOt.cx - lcx) / dt;
                const vy = (bestOt.cy - lcy) / dt;
                if (lt === 0) {
                    obj0Vel.set(o0.compId, [vx, vy]);
                }
                else {
                    const [pvx, pvy] = obj0Vel.get(o0.compId);
                    obj0Vel.set(o0.compId, [0.5 * vx + 0.5 * pvx, 0.5 * vy + 0.5 * pvy]);
                }
                obj0Last.set(o0.compId, [t, bestOt.cx, bestOt.cy]);
            }
        }
    }
    const kf0Precomp = kf0Multi.map(([, o0]) => {
        const r0s = o0.regionIds;
        const nR0 = r0s.length;
        const logRbArr = new Float64Array(nR0);
        const rxB = new Float64Array(nR0);
        const ryB = new Float64Array(nR0);
        const cpB = new Float64Array(nR0);
        const asB = new Float64Array(nR0);
        const dpB = new Int32Array(nR0);
        const p0Arr = new Int32Array(nR0);
        const r0NbInv = new Map();
        for (let rjJ = 0; rjJ < nR0; rjJ++) {
            const b = fr0.regions[r0s[rjJ]];
            logRbArr[rjJ] = Math.log(Math.max(1e-5, b.relArea));
            rxB[rjJ] = b.relX;
            ryB[rjJ] = b.relY;
            cpB[rjJ] = b.compactness;
            asB[rjJ] = b.aspect;
            dpB[rjJ] = b.depth;
            p0Arr[rjJ] = b.parentId <= 0 ? 0 : b.parentId;
            for (const [knb, ev] of b.neighbors) {
                if (ev > 0) {
                    let arr = r0NbInv.get(knb);
                    if (!arr) {
                        arr = [];
                        r0NbInv.set(knb, arr);
                    }
                    arr.push([rjJ, ev]);
                }
            }
        }
        return { r0s, nR0, logRbArr, rxB, ryB, cpB, asB, dpB, p0Arr, r0NbInv };
    });
    for (let t = 1; t < T; t++) {
        const ft = frames[t];
        const candObjs = [];
        for (let idx = 0; idx < ft.objects.length; idx++) {
            const o = ft.objects[idx];
            if (o.area >= 0.04 * ft.fgArea && o.regionIds.length >= 3)
                candObjs.push([idx, o]);
        }
        if (candObjs.length === 0)
            continue;
        const objCost = Array.from({ length: candObjs.length }, () => new Array(kf0Multi.length).fill(0));
        const objMaps = new Map();
        for (let i = 0; i < candObjs.length; i++) {
            const ot = candObjs[i][1];
            for (let j = 0; j < kf0Multi.length; j++) {
                const o0 = kf0Multi[j][1];
                const cntRatio = ot.regionIds.length / Math.max(1.0, o0.regionIds.length);
                const areaDiff = Math.abs(Math.log(Math.max(1.0, ot.area) / Math.max(1.0, o0.area)));
                if (cntRatio < 0.55 || cntRatio > 1.75 || areaDiff > 1.15) {
                    objCost[i][j] = 10.0;
                    continue;
                }
                const [vx0, vy0] = obj0Vel.get(o0.compId);
                const predX = o0.cx + vx0 * t;
                const predY = o0.cy + vy0 * t;
                const dBall = Math.hypot(ot.cx - predX, ot.cy - predY) / diag;
                const { r0s, nR0, logRbArr, rxB, ryB, cpB, asB, dpB, p0Arr, r0NbInv } = kf0Precomp[j];
                const rts = ot.regionIds;
                const nRt = rts.length;
                const cost = new Float64Array(nRt * nR0);
                for (let riI = 0; riI < nRt; riI++) {
                    const a = ft.regions[rts[riI]];
                    const logRa = Math.log(Math.max(1e-5, a.relArea));
                    const arx = a.relX, ary = a.relY, acp = a.compactness, aas = a.aspect, adp = a.depth;
                    const off = riI * nR0;
                    for (let rjJ = 0; rjJ < nR0; rjJ++) {
                        const dx = arx - rxB[rjJ];
                        const dy = ary - ryB[rjJ];
                        const dPos = Math.hypot(dx, dy);
                        const dArea = Math.abs(logRa - logRbArr[rjJ]);
                        const dComp = Math.abs(acp - cpB[rjJ]);
                        const dAsp = Math.abs(aas - asB[rjJ]);
                        const dd = Math.abs(adp - dpB[rjJ]);
                        const dDep = dd === 0 ? 0.0 : dd === 1 ? 0.55 : 1.6;
                        cost[off + rjJ] = 2.6 * dPos + 0.7 * dArea + 0.9 * dComp + 0.35 * dAsp + dDep;
                    }
                }
                const assign = hungarianFlat(cost, nRt, nR0);
                const initR0 = new Map();
                for (let riI = 0; riI < nRt; riI++) {
                    const rjJ = assign[riI];
                    if (rjJ >= 0 && cost[riI * nR0 + rjJ] < 1.35)
                        initR0.set(rts[riI], r0s[rjJ]);
                }
                const interM = new Float64Array(nRt * nR0);
                const cost2 = new Float64Array(nRt * nR0);
                for (let riI = 0; riI < nRt; riI++) {
                    const a = ft.regions[rts[riI]];
                    const nbMapped = new Map();
                    for (const [nb, frac] of a.neighbors) {
                        const m0 = nb === 0 ? 0 : (initR0.get(nb) ?? -1);
                        if (m0 >= 0)
                            nbMapped.set(m0, (nbMapped.get(m0) ?? 0) + frac);
                    }
                    const off = riI * nR0;
                    for (const [kR0, fv] of nbMapped) {
                        const hits = r0NbInv.get(kR0);
                        if (hits) {
                            for (let h = 0; h < hits.length; h++) {
                                const pair = hits[h];
                                const ev = pair[1];
                                interM[off + pair[0]] += fv < ev ? fv : ev;
                            }
                        }
                    }
                    const pM0 = a.parentId <= 0 ? 0 : (initR0.get(a.parentId) ?? -1);
                    for (let rjJ = 0; rjJ < nR0; rjJ++) {
                        const parentPen = pM0 < 0 || pM0 === p0Arr[rjJ] ? 0.0 : 0.7;
                        cost2[off + rjJ] = cost[off + rjJ] + 0.85 * (1.0 - interM[off + rjJ]) + parentPen;
                    }
                }
                const assign2 = hungarianFlat(cost2, nRt, nR0);
                const rmap = new Map();
                let qualSum = 0.0;
                for (let riI = 0; riI < nRt; riI++) {
                    const rjJ = assign2[riI];
                    const off = riI * nR0;
                    if (rjJ >= 0 && cost[off + rjJ] < 1.55) {
                        rmap.set(rts[riI], r0s[rjJ]);
                        qualSum += Math.exp(-cost[off + rjJ] * 0.75);
                    }
                    else {
                        let bestJ = 0;
                        let bestV = cost2[off];
                        for (let jj = 1; jj < nR0; jj++) {
                            if (cost2[off + jj] < bestV) {
                                bestV = cost2[off + jj];
                                bestJ = jj;
                            }
                        }
                        if (cost[off + bestJ] < 1.65) {
                            rmap.set(rts[riI], r0s[bestJ]);
                            qualSum += Math.exp(-cost[off + bestJ] * 0.75) * 0.8;
                        }
                    }
                }
                const qual = qualSum / Math.max(1, rts.length);
                objMaps.set(`${i},${j}`, [rmap, qual]);
                const multiCharW = kf0Multi.length >= 2 ? 2.6 : 0.35;
                const areaW = kf0Multi.length >= 2 ? 1.4 : 0.3;
                objCost[i][j] =
                    (1.0 - qual) * 2.5 +
                        multiCharW * dBall +
                        areaW * areaDiff +
                        0.35 * Math.abs(Math.log(cntRatio));
            }
        }
        const oAssign = hungarian(objCost);
        for (let i = 0; i < oAssign.length; i++) {
            const j = oAssign[i];
            if (j < 0)
                continue;
            const entry = objMaps.get(`${i},${j}`);
            if (!entry)
                continue;
            const [rmap, qual] = entry;
            if (qual >= 0.55 && objCost[i][j] <= 2.3) {
                out[t].push({
                    otIdx: candObjs[i][0],
                    o0Idx: kf0Multi[j][0],
                    rmap,
                    qual,
                    objCost: objCost[i][j],
                });
            }
        }
    }
    return out;
}
function computePairInitFlow(fa, fb) {
    if (fa.nFgObjects === 1 && fb.nFgObjects === 1) {
        const cax = 0.5 * (fa.fgBbox[0] + fa.fgBbox[2]);
        const cay = 0.5 * (fa.fgBbox[1] + fa.fgBbox[3]);
        const cbx = 0.5 * (fb.fgBbox[0] + fb.fgBbox[2]);
        const cby = 0.5 * (fb.fgBbox[1] + fb.fgBbox[3]);
        return [Math.floor((cbx - cax) * 0.25 + 0.5), Math.floor((cby - cay) * 0.25 + 0.5)];
    }
    return [0, 0];
}
function assemblePairGraphFromOverlaps(fa, fb, fwdOv, bwdOv) {
    const fe = buildPairTransitionsFromOverlap(fa, fb, fwdOv);
    const be = buildPairTransitionsFromOverlap(fb, fa, bwdOv);
    const nA = fa.nRegions;
    const nB = fb.nRegions;
    const fwdInB = Array.from({ length: nB }, () => []);
    const bwdInA = Array.from({ length: nA }, () => []);
    const fwdW = new Map();
    const bwdW = new Map();
    const fwdIou = new Map();
    const bwdIou = new Map();
    const feDisocc = new Set();
    const beDisocc = new Set();
    for (let r = 0; r < fe.length; r++) {
        for (const e of fe[r]) {
            if (e.isDisocclusion)
                feDisocc.add(r * nB + e.dst);
        }
    }
    for (let s = 0; s < be.length; s++) {
        for (const e of be[s]) {
            if (e.isDisocclusion)
                beDisocc.add(e.dst * nB + s);
        }
    }
    for (let r = 0; r < fe.length; r++) {
        const rBase = r * nB;
        for (const e of fe[r]) {
            const k = rBase + e.dst;
            const covS = Math.min(1.0, Math.max(e.iou, e.recallDst) / 0.15);
            const bDamp = beDisocc.has(k) ? 0.08 : 1.0;
            fwdW.set(k, (fwdW.get(k) ?? 0) + 0.55 * e.score * covS);
            bwdW.set(k, (bwdW.get(k) ?? 0) + 0.55 * e.score * bDamp);
            const curIou = Math.max(e.iou, e.isDisocclusion ? 0.0 : 0.65 * e.recallDst);
            fwdIou.set(k, Math.max(fwdIou.get(k) ?? 0, curIou * covS));
            bwdIou.set(k, Math.max(bwdIou.get(k) ?? 0, curIou * bDamp));
        }
    }
    for (let s = 0; s < be.length; s++) {
        for (const e of be[s]) {
            const k = e.dst * nB + s;
            const covR = Math.min(1.0, Math.max(e.iou, e.recallDst) / 0.15);
            const fDamp = feDisocc.has(k) ? 0.08 : 1.0;
            fwdW.set(k, (fwdW.get(k) ?? 0) + 0.55 * e.score * fDamp);
            bwdW.set(k, (bwdW.get(k) ?? 0) + 0.55 * e.score * covR);
            const curIou = Math.max(e.iou, e.isDisocclusion ? 0.0 : 0.65 * e.recallDst);
            fwdIou.set(k, Math.max(fwdIou.get(k) ?? 0, curIou * fDamp));
            bwdIou.set(k, Math.max(bwdIou.get(k) ?? 0, curIou * covR));
        }
    }
    for (const [k, w] of fwdW) {
        if (w < 0.02)
            continue;
        const s = k % nB;
        const r = (k - s) / nB;
        fwdInB[s].push([r, w, fwdIou.get(k)]);
    }
    for (const [k, w] of bwdW) {
        if (w < 0.02)
            continue;
        const s = k % nB;
        const r = (k - s) / nB;
        bwdInA[r].push([s, w, bwdIou.get(k)]);
    }
    return { fe, be, fwdInB, bwdInA };
}
function computePairGraph(fa, fb, width, height, backend) {
    const [initDx4, initDy4] = computePairInitFlow(fa, fb);
    const fwdFlow = backend.computeCoarseFlow(fa.edtSq, fb.edtSq, width, height, initDx4, initDy4);
    const fwdOv = backend.warpedOverlap(fa.regionMap, fb.regionMap, fwdFlow.flowX, fwdFlow.flowY, width, height, fa.nRegions, fb.nRegions);
    const bwdFlow = backend.computeCoarseFlow(fb.edtSq, fa.edtSq, width, height, -initDx4, -initDy4);
    const bwdOv = backend.warpedOverlap(fb.regionMap, fa.regionMap, bwdFlow.flowX, bwdFlow.flowY, width, height, fb.nRegions, fa.nRegions);
    return assemblePairGraphFromOverlaps(fa, fb, fwdOv, bwdOv);
}
export function analyzeShot(lineGrays, width, height, opts = {}) {
    if (!lineGrays || lineGrays.length === 0) {
        throw new RangeError("analyzeShot requires at least one frame");
    }
    const maxGapPx = opts.maxGapPx ?? 8;
    const inkThreshold = opts.inkThreshold ?? 96;
    const denoiseMode = opts.denoiseMode ?? 1;
    const sliverMaxArea = opts.sliverMaxArea ?? 24;
    const backend = getActiveBackend(opts.backend ?? "auto");
    const T = lineGrays.length;
    const fwdEdges = Array.from({ length: T }, () => []);
    const bwdEdges = Array.from({ length: T }, () => []);
    let fwdIn;
    let bwdIn;
    let frames;
    if (backend.analyzeShotResident) {
        fwdIn = new Array(T);
        bwdIn = new Array(T);
        frames = new Array(T);
        backend.analyzeShotResident(lineGrays, {
            W: width,
            H: height,
            isRgba: false,
            maxGapPx,
            inkThreshold,
            denoiseMode,
            sliverMaxArea,
            chromaThresh: 42,
            kageMaskFlags: 7,
            barrierMasks: opts.barrierMasks,
        }, (t, d) => {
            const f = buildFrameAnalysisFromStats(d.inkAlpha, d.regionMap, d.edtSqOut, d.nRegions, d.area, d.sumX, d.sumY, d.bbox, d.perim, d.ragCounts, width, height, inkThreshold, null, d.openAreas);
            frames[t] = f;
            fwdIn[t] = Array.from({ length: f.nRegions }, () => []);
            bwdIn[t] = Array.from({ length: f.nRegions }, () => []);
            return f;
        }, (_t, prev, cur) => computePairInitFlow(prev, cur), (t, fwdOv, bwdOv) => {
            const { fe, be, fwdInB, bwdInA } = assemblePairGraphFromOverlaps(frames[t], frames[t + 1], fwdOv, bwdOv);
            fwdEdges[t] = fe;
            bwdEdges[t + 1] = be;
            fwdIn[t + 1] = fwdInB;
            bwdIn[t] = bwdInA;
        });
    }
    else {
        const bms = opts.barrierMasks;
        frames = lineGrays.map((g, idx) => {
            let barrierMask = null;
            if (bms instanceof Map) {
                barrierMask = bms.get(idx) ?? null;
            }
            else if (Array.isArray(bms) && idx < bms.length) {
                barrierMask = bms[idx] ?? null;
            }
            return analyzeFrame(g, width, height, { ...opts, barrierMask });
        });
        fwdIn = frames.map((f) => Array.from({ length: f.nRegions }, () => []));
        bwdIn = frames.map((f) => Array.from({ length: f.nRegions }, () => []));
        for (let t = 0; t < T - 1; t++) {
            const { fe, be, fwdInB, bwdInA } = computePairGraph(frames[t], frames[t + 1], width, height, backend);
            fwdEdges[t] = fe;
            bwdEdges[t + 1] = be;
            fwdIn[t + 1] = fwdInB;
            bwdIn[t] = bwdInA;
        }
    }
    const objRelockGeom = precomputeObjectRelockGeom(frames, width, height);
    return {
        width,
        height,
        frames,
        fwdEdges,
        bwdEdges,
        fwdIn,
        bwdIn,
        objRelockGeom,
        maxGapPx,
        inkThreshold,
        denoiseMode,
        sliverMaxArea,
    };
}
export function analyzeShotRgba(lineRgbas, width, height, opts = {}) {
    if (!lineRgbas || lineRgbas.length === 0) {
        throw new RangeError("analyzeShotRgba requires at least one frame");
    }
    const maxGapPx = opts.maxGapPx ?? 8;
    const inkThreshold = opts.inkThreshold ?? 96;
    const denoiseMode = opts.denoiseMode ?? 1;
    const sliverMaxArea = opts.sliverMaxArea ?? 24;
    const absorb = opts.absorbKageSen !== false;
    const chromaThresh = opts.chromaThresh ?? 42;
    const kageMaskFlags = opts.kageMaskFlags ?? 7;
    const backend = getActiveBackend(opts.backend ?? "auto");
    const T = lineRgbas.length;
    const fwdEdges = Array.from({ length: T }, () => []);
    const bwdEdges = Array.from({ length: T }, () => []);
    let fwdIn;
    let bwdIn;
    let frames;
    if (absorb && backend.analyzeShotResident) {
        fwdIn = new Array(T);
        bwdIn = new Array(T);
        frames = new Array(T);
        backend.analyzeShotResident(lineRgbas, {
            W: width,
            H: height,
            isRgba: true,
            maxGapPx,
            inkThreshold,
            denoiseMode,
            sliverMaxArea,
            chromaThresh,
            kageMaskFlags,
            barrierMasks: opts.barrierMasks,
        }, (t, d) => {
            const f = buildFrameAnalysisFromStats(d.inkAlpha, d.regionMap, d.edtSqOut, d.nRegions, d.area, d.sumX, d.sumY, d.bbox, d.perim, d.ragCounts, width, height, inkThreshold, d.kageType, d.openAreas);
            frames[t] = f;
            fwdIn[t] = Array.from({ length: f.nRegions }, () => []);
            bwdIn[t] = Array.from({ length: f.nRegions }, () => []);
            return f;
        }, (_t, prev, cur) => computePairInitFlow(prev, cur), (t, fwdOv, bwdOv) => {
            const { fe, be, fwdInB, bwdInA } = assemblePairGraphFromOverlaps(frames[t], frames[t + 1], fwdOv, bwdOv);
            fwdEdges[t] = fe;
            bwdEdges[t + 1] = be;
            fwdIn[t + 1] = fwdInB;
            bwdIn[t] = bwdInA;
        });
    }
    else {
        const bms = opts.barrierMasks;
        frames = lineRgbas.map((rgba, idx) => {
            let barrierMask = null;
            if (bms instanceof Map) {
                barrierMask = bms.get(idx) ?? null;
            }
            else if (Array.isArray(bms) && idx < bms.length) {
                barrierMask = bms[idx] ?? null;
            }
            return analyzeFrameRgba(rgba, width, height, { ...opts, barrierMask });
        });
        fwdIn = frames.map((f) => Array.from({ length: f.nRegions }, () => []));
        bwdIn = frames.map((f) => Array.from({ length: f.nRegions }, () => []));
        for (let t = 0; t < T - 1; t++) {
            const { fe, be, fwdInB, bwdInA } = computePairGraph(frames[t], frames[t + 1], width, height, backend);
            fwdEdges[t] = fe;
            bwdEdges[t + 1] = be;
            fwdIn[t + 1] = fwdInB;
            bwdIn[t] = bwdInA;
        }
    }
    const objRelockGeom = precomputeObjectRelockGeom(frames, width, height);
    return {
        width,
        height,
        frames,
        fwdEdges,
        bwdEdges,
        fwdIn,
        bwdIn,
        objRelockGeom,
        maxGapPx,
        inkThreshold,
        denoiseMode,
        sliverMaxArea,
        absorbKageSen: absorb,
        chromaThresh,
        kageMaskFlags,
    };
}
function deriveAnimeShadeHex(baseHex, role) {
    const s = baseHex.trim().replace(/^#/, "");
    let r = 180;
    let g = 180;
    let b = 180;
    if (/^[0-9a-fA-F]{3}$/.test(s)) {
        r = parseInt(s[0] + s[0], 16);
        g = parseInt(s[1] + s[1], 16);
        b = parseInt(s[2] + s[2], 16);
    }
    else if (/^[0-9a-fA-F]{6}$/.test(s)) {
        r = parseInt(s.slice(0, 2), 16);
        g = parseInt(s.slice(2, 4), 16);
        b = parseInt(s.slice(4, 6), 16);
    }
    let nr = r;
    let ng = g;
    let nb = b;
    if (role === "highlight") {
        nr = Math.min(255, Math.floor(r + (255 - r) * 0.36 + 0.5));
        ng = Math.min(255, Math.floor(g + (252 - g) * 0.34 + 0.5));
        nb = Math.min(255, Math.floor(b + (240 - b) * 0.24 + 0.5));
    }
    else if (role === "deep_shadow") {
        nr = Math.max(0, Math.floor(r * 0.56 + 0.5));
        ng = Math.max(0, Math.floor(g * 0.52 + 0.5));
        nb = Math.max(0, Math.floor(b * 0.64 + 0.5));
    }
    else {
        nr = Math.max(0, Math.floor(r * 0.74 + 0.5));
        ng = Math.max(0, Math.floor(g * 0.70 + 0.5));
        nb = Math.max(0, Math.floor(b * 0.80 + 0.5));
    }
    return `#${nr.toString(16).padStart(2, "0")}${ng.toString(16).padStart(2, "0")}${nb.toString(16).padStart(2, "0")}`;
}
export function autoSeedKageRegions(frame, seedEdits, swatches, channelRoles = { 1: "highlight", 2: "shadow", 3: "deep_shadow" }) {
    const roleSuffix = {
        highlight: "Highlight",
        shadow: "Shadow",
        deep_shadow: "Deep Shadow",
    };
    const baseEdits = { ...seedEdits };
    const edits = { ...seedEdits };
    const outSwatches = swatches.slice();
    const kbc = frame.kageBorderChannels;
    if (!kbc || kbc.size === 0)
        return { edits, swatches: outSwatches };
    const swById = new Map(outSwatches.map((s) => [s.id, s]));
    const regionRootBase = new Map();
    for (const [k, v] of Object.entries(baseEdits))
        regionRootBase.set(Number(k), v);
    const derived = new Map();
    let nextId = outSwatches.reduce((m, s) => (s.id > m ? s.id : m), 0) + 1;
    const getOrCreate = (baseLbl, role) => {
        const key = `${baseLbl}:${role}`;
        let sid = derived.get(key);
        if (sid === undefined) {
            const baseSw = swById.get(baseLbl);
            sid = nextId++;
            const newSw = {
                ...baseSw,
                id: sid,
                name: `${baseSw.name} ${roleSuffix[role] ?? "Shadow"}`,
                hex: deriveAnimeShadeHex(baseSw.hex, role),
            };
            outSwatches.push(newSw);
            swById.set(sid, newSw);
            derived.set(key, sid);
        }
        return sid;
    };
    for (let passIdx = 0; passIdx < 2; passIdx++) {
        const sourceMap = passIdx === 0 ? baseEdits : { ...edits };
        const newAssigns = [];
        for (let r = 1; r < frame.nRegions; r++) {
            if (edits[r] !== undefined)
                continue;
            const ri = frame.regions[r];
            let bestRoot = 0;
            let bestCh = 0;
            let bestFrac = 0;
            for (const [nbR, frac] of ri.neighbors) {
                if (nbR <= 0 || sourceMap[nbR] === undefined)
                    continue;
                const ch = kbc.get(`${r},${nbR}`) ?? 0;
                if (ch > 0 && frac > bestFrac) {
                    const rootLbl = regionRootBase.get(nbR) ?? sourceMap[nbR];
                    if (swById.has(rootLbl)) {
                        bestFrac = frac;
                        bestRoot = rootLbl;
                        bestCh = ch;
                    }
                }
            }
            if (passIdx === 0 && bestRoot > 0) {
                let defer = false;
                for (const [nbR, frac] of ri.neighbors) {
                    if (nbR > 0 && sourceMap[nbR] === undefined && (kbc.get(`${r},${nbR}`) ?? 0) > 0) {
                        if (frame.regions[nbR].area > ri.area && frac > bestFrac) {
                            defer = true;
                            break;
                        }
                    }
                }
                if (defer)
                    continue;
            }
            if (bestRoot > 0 && bestCh > 0)
                newAssigns.push([r, bestRoot, bestCh]);
        }
        for (const [r, rootLbl, ch] of newAssigns) {
            const role = channelRoles[ch] ?? "shadow";
            edits[r] = getOrCreate(rootLbl, role);
            regionRootBase.set(r, rootLbl);
        }
    }
    return { edits, swatches: outSwatches };
}
export function updateFrameInShot(cache, frameIdx, lineFrame, opts = {}) {
    const T = cache.frames.length;
    if (frameIdx < 0 || frameIdx >= T) {
        throw new RangeError(`frameIdx ${frameIdx} out of bounds for ${T} frames`);
    }
    const maxGapPx = opts.maxGapPx ?? cache.maxGapPx;
    const inkThreshold = opts.inkThreshold ?? cache.inkThreshold ?? 96;
    const denoiseMode = opts.denoiseMode ?? cache.denoiseMode ?? 1;
    const sliverMaxArea = opts.sliverMaxArea ?? cache.sliverMaxArea ?? 24;
    const backend = getActiveBackend(opts.backend ?? "auto");
    const isRgba = lineFrame.length === cache.width * cache.height * 4;
    const newF = isRgba
        ? analyzeFrameRgba(lineFrame, cache.width, cache.height, {
            maxGapPx,
            inkThreshold,
            denoiseMode,
            sliverMaxArea,
            absorbKageSen: opts.absorbKageSen ?? cache.absorbKageSen ?? true,
            chromaThresh: opts.chromaThresh ?? cache.chromaThresh ?? 42,
            kageMaskFlags: opts.kageMaskFlags ?? cache.kageMaskFlags ?? 7,
            barrierMask: opts.barrierMask ?? null,
            backend: opts.backend ?? "auto",
        })
        : analyzeFrame(lineFrame, cache.width, cache.height, {
            maxGapPx,
            inkThreshold,
            denoiseMode,
            sliverMaxArea,
            barrierMask: opts.barrierMask ?? null,
            backend: opts.backend ?? "auto",
        });
    const frames = cache.frames.slice();
    frames[frameIdx] = newF;
    const fwdEdges = cache.fwdEdges.slice();
    const bwdEdges = cache.bwdEdges.slice();
    const fwdIn = cache.fwdIn.slice();
    const bwdIn = cache.bwdIn.slice();
    fwdIn[frameIdx] = Array.from({ length: newF.nRegions }, () => []);
    bwdIn[frameIdx] = Array.from({ length: newF.nRegions }, () => []);
    if (frameIdx > 0) {
        const { fe, be, fwdInB, bwdInA } = computePairGraph(frames[frameIdx - 1], frames[frameIdx], cache.width, cache.height, backend);
        fwdEdges[frameIdx - 1] = fe;
        bwdEdges[frameIdx] = be;
        fwdIn[frameIdx] = fwdInB;
        bwdIn[frameIdx - 1] = bwdInA;
    }
    if (frameIdx < T - 1) {
        const { fe, be, fwdInB, bwdInA } = computePairGraph(frames[frameIdx], frames[frameIdx + 1], cache.width, cache.height, backend);
        fwdEdges[frameIdx] = fe;
        bwdEdges[frameIdx + 1] = be;
        fwdIn[frameIdx + 1] = fwdInB;
        bwdIn[frameIdx] = bwdInA;
    }
    const objRelockGeom = precomputeObjectRelockGeom(frames, cache.width, cache.height);
    return {
        width: cache.width,
        height: cache.height,
        frames,
        fwdEdges,
        bwdEdges,
        fwdIn,
        bwdIn,
        objRelockGeom,
        maxGapPx: T === 1 ? maxGapPx : cache.maxGapPx,
        inkThreshold: T === 1 ? inkThreshold : (cache.inkThreshold ?? 96),
        denoiseMode: T === 1 ? denoiseMode : (cache.denoiseMode ?? 1),
        sliverMaxArea: T === 1 ? sliverMaxArea : (cache.sliverMaxArea ?? 24),
        absorbKageSen: cache.absorbKageSen,
        chromaThresh: cache.chromaThresh,
        kageMaskFlags: cache.kageMaskFlags,
    };
}
function argmaxRow(probs, rowOffset, C) {
    let bestIdx = 0;
    let bestVal = probs[rowOffset];
    for (let c = 1; c < C; c++) {
        const v = probs[rowOffset + c];
        if (v > bestVal) {
            bestVal = v;
            bestIdx = c;
        }
    }
    return bestIdx;
}
export function propagateLabels(cache, keyframeEdits) {
    const T = cache.frames.length;
    const editsMap = new Map();
    const labelSet = new Set([0]);
    if (keyframeEdits instanceof Map) {
        for (const [t, m] of keyframeEdits) {
            const inner = new Map();
            for (const [rid, lbl] of m) {
                inner.set(rid, lbl);
                labelSet.add(lbl);
            }
            editsMap.set(t, inner);
        }
    }
    else {
        for (const [tStr, rec] of Object.entries(keyframeEdits)) {
            const t = Number(tStr);
            const inner = new Map();
            for (const [rStr, lbl] of Object.entries(rec)) {
                inner.set(Number(rStr), lbl);
                labelSet.add(lbl);
            }
            editsMap.set(t, inner);
        }
    }
    const labelsSorted = Array.from(labelSet).sort((a, b) => a - b);
    const lblToIdx = new Map();
    labelsSorted.forEach((lbl, idx) => lblToIdx.set(lbl, idx));
    const C = labelsSorted.length;
    const bgIdx = lblToIdx.get(0);
    const probs = cache.frames.map((f) => new Float32Array(f.nRegions * C));
    const conf = cache.frames.map((f) => new Float32Array(f.nRegions));
    const locked = cache.frames.map((f) => new Uint8Array(f.nRegions));
    for (let t = 0; t < T; t++) {
        probs[t][bgIdx] = 1.0;
        conf[t][0] = 1.0;
        locked[t][0] = 1;
    }
    const laterClicks = [];
    for (const [t, edits] of editsMap) {
        if (t < 0 || t >= T)
            continue;
        const nr = cache.frames[t].nRegions;
        for (const [rid, lbl] of edits) {
            if (rid >= 0 && rid < nr) {
                const li = lblToIdx.get(lbl);
                const p = probs[t];
                const off = rid * C;
                for (let c = 0; c < C; c++)
                    p[off + c] = 0.0;
                p[off + li] = 1.0;
                conf[t][rid] = 1.0;
                locked[t][rid] = 1;
                if (t > 0)
                    laterClicks.push([t, rid, li]);
            }
        }
    }
    const acc = new Float32Array(C);
    const sweepStep = (targetT, srcT, inEdges, minEdge) => {
        const nr = cache.frames[targetT].nRegions;
        const srcP = probs[srcT];
        const srcC = conf[srcT];
        const dstP = probs[targetT];
        const dstC = conf[targetT];
        const dstLock = locked[targetT];
        for (let s = 1; s < nr; s++) {
            if (dstLock[s])
                continue;
            const elist = inEdges[s];
            if (elist.length === 0)
                continue;
            let bestW = 0.0;
            let bestMi = 0.0;
            let bestSrcC = 0.0;
            for (let ei = 0; ei < elist.length; ei++) {
                const [r, w, mi] = elist[ei];
                const sc = srcC[r];
                if (sc <= 0.05)
                    continue;
                if (w > bestW) {
                    bestW = w;
                    bestMi = mi;
                    bestSrcC = sc;
                }
            }
            if (bestW < minEdge && bestMi < minEdge)
                continue;
            const newC = bestW >= 0.42 || bestMi >= 0.45
                ? Math.min(0.98, bestSrcC * 0.996)
                : Math.min(bestSrcC * 0.85, bestSrcC * (0.25 + 1.05 * bestW));
            if (newC <= dstC[s] + 0.02)
                continue;
            acc.fill(0);
            const minVoteW = bestW >= 0.45 ? 0.28 * bestW : 0.0;
            for (let ei = 0; ei < elist.length; ei++) {
                const [r, w] = elist[ei];
                if (w < minVoteW)
                    continue;
                const sc = srcC[r];
                if (sc <= 0.05)
                    continue;
                const wsc = Math.fround(w * w * sc);
                const roff = r * C;
                for (let c = 0; c < C; c++) {
                    acc[c] = Math.fround(acc[c] + Math.fround(wsc * srcP[roff + c]));
                }
            }
            let rawTot = 0.0;
            for (let c = 0; c < C; c++)
                rawTot += acc[c];
            if (rawTot <= 1e-6)
                continue;
            if (acc[bgIdx] < 0.55 * rawTot) {
                acc[bgIdx] = Math.fround(acc[bgIdx] * Math.fround(0.02));
            }
            let tot = 0.0;
            for (let c = 0; c < C; c++)
                tot += acc[c];
            if (tot <= 1e-6)
                continue;
            const soff = s * C;
            for (let c = 0; c < C; c++)
                dstP[soff + c] = Math.fround(acc[c] / tot);
            dstC[s] = Math.fround(newC);
        }
    };
    // PHASE 1: Unbroken-lineage forward tracking (+ empty-merge return to original Key-0 empty shape)
    const fr0 = cache.frames[0];
    const lbl0 = new Int32Array(fr0.nRegions);
    for (let r = 0; r < fr0.nRegions; r++)
        lbl0[r] = argmaxRow(probs[0], r * C, C);
    const relockedBg = Array.from({ length: T }, () => new Set());
    for (let t = 1; t < T; t++) {
        sweepStep(t, t - 1, cache.fwdIn[t], 0.26);
        const ftP1 = cache.frames[t];
        for (const rel of cache.objRelockGeom[t]) {
            if (rel.qual < 0.70)
                continue;
            const otP1 = ftP1.objects[rel.otIdx];
            for (const r of otP1.regionIds) {
                if (locked[t][r])
                    continue;
                const r0 = rel.rmap.get(r);
                if (r0 === undefined)
                    continue;
                if (lbl0[r0] !== bgIdx)
                    continue;
                const rtInfo = ftP1.regions[r];
                const r0Info = fr0.regions[r0];
                if (rtInfo.depth !== r0Info.depth)
                    continue;
                if (Math.abs(Math.log(Math.max(1.0, rtInfo.area) / Math.max(1.0, r0Info.area))) > 0.35)
                    continue;
                if (Math.hypot(rtInfo.relX - r0Info.relX, rtInfo.relY - r0Info.relY) > 0.08)
                    continue;
                let hasBgPred = false;
                let hasLargeFgPred = false;
                for (const [pr, pw, pmi] of cache.fwdIn[t][r]) {
                    if (pw < 0.20 && pmi < 0.25)
                        continue;
                    const pl = argmaxRow(probs[t - 1], pr * C, C);
                    if (pl === bgIdx) {
                        if (pr === 0 || conf[t - 1][pr] >= 0.50)
                            hasBgPred = true;
                    }
                    else if (cache.frames[t - 1].regions[pr].area >= 0.60 * rtInfo.area) {
                        hasLargeFgPred = true;
                    }
                }
                if (hasBgPred && !hasLargeFgPred) {
                    if (argmaxRow(probs[t], r * C, C) !== bgIdx) {
                        const off = r * C;
                        for (let c = 0; c < C; c++)
                            probs[t][off + c] = 0.0;
                        probs[t][off + bgIdx] = 1.0;
                        conf[t][r] = Math.fround(0.98);
                    }
                    relockedBg[t].add(r);
                }
            }
        }
    }
    // PHASE 2: O(N) cached Whole-Object Keyframe-0 Hungarian Re-Lock
    const kf0AdjPairs = new Set();
    for (let r = 1; r < fr0.nRegions; r++) {
        const la = lbl0[r];
        for (const nb of fr0.regions[r].neighbors.keys()) {
            const lb = lbl0[nb];
            kf0AdjPairs.add((la << 16) | lb);
            kf0AdjPairs.add((lb << 16) | la);
        }
    }
    for (let t = 1; t < T; t++) {
        const ft = cache.frames[t];
        const rels = cache.objRelockGeom[t];
        if (rels.length === 0)
            continue;
        const curL = new Int32Array(ft.nRegions);
        for (let r = 0; r < ft.nRegions; r++)
            curL[r] = argmaxRow(probs[t], r * C, C);
        for (const rel of rels) {
            const ot = ft.objects[rel.otIdx];
            let totA = 0;
            let lowA = 0;
            for (const r of ot.regionIds) {
                const a = ft.regions[r].area;
                totA += a;
                if (conf[t][r] < 0.72)
                    lowA += a;
            }
            if (totA < 1)
                totA = 1;
            let hasIllegalAdj = false;
            for (const r of ot.regionIds) {
                if (conf[t][r] < 0.5)
                    continue;
                const lr = curL[r];
                if (lr === bgIdx)
                    continue;
                for (const [nb, frac] of ft.regions[r].neighbors) {
                    if (nb > 0 && frac >= 0.12 && conf[t][nb] >= 0.5) {
                        const ln = curL[nb];
                        if (ln !== bgIdx && lr !== ln && !kf0AdjPairs.has((lr << 16) | ln)) {
                            hasIllegalAdj = true;
                            break;
                        }
                    }
                }
                if (hasIllegalAdj)
                    break;
            }
            let disagreeA = 0;
            for (const r of ot.regionIds) {
                const m0 = rel.rmap.get(r);
                if (m0 !== undefined &&
                    !(curL[r] === bgIdx && conf[t][r] >= 0.6) &&
                    (conf[t][r] < 0.5 || curL[r] !== lbl0[m0])) {
                    disagreeA += ft.regions[r].area;
                }
            }
            const needsObjRelock = lowA > 0.1 * totA ||
                (hasIllegalAdj && rel.qual >= 0.62 && disagreeA > 0.08 * totA) ||
                (rel.qual >= 0.7 && disagreeA > 0.14 * totA);
            if (!needsObjRelock)
                continue;
            const relockAll = lowA > 0.25 * totA ||
                (hasIllegalAdj && disagreeA > 0.08 * totA) ||
                (rel.qual >= 0.7 && disagreeA > 0.14 * totA);
            const relockC = Math.fround(Math.min(0.95, 0.78 + 0.2 * rel.qual));
            for (const r of ot.regionIds) {
                if (locked[t][r])
                    continue;
                const m0 = rel.rmap.get(r);
                if (m0 === undefined)
                    continue;
                if (curL[r] === bgIdx && conf[t][r] >= 0.6)
                    continue;
                if (relockAll || conf[t][r] < 0.72) {
                    const li = lbl0[m0];
                    if (li !== bgIdx) {
                        const off = r * C;
                        for (let c = 0; c < C; c++)
                            probs[t][off + c] = 0.0;
                        probs[t][off + li] = 1.0;
                        conf[t][r] = relockC;
                        curL[r] = li;
                    }
                }
            }
        }
    }
    // PHASE 3: Bidirectional sandwich propagation
    for (let pass = 0; pass < 2; pass++) {
        for (let t = T - 2; t >= 1; t--)
            sweepStep(t, t + 1, cache.bwdIn[t], 0.26);
        for (let t = 1; t < T; t++)
            sweepStep(t, t - 1, cache.fwdIn[t], 0.26);
    }
    // PHASE 3B: Surgical 1-to-1 Track Ripple for Artist Correction Clicks on t > 0
    const maxByW = (elist) => {
        let best = elist[0];
        for (let i = 1; i < elist.length; i++) {
            if (elist[i][1] > best[1])
                best = elist[i];
        }
        return best;
    };
    for (const [ct, crid, cli] of laterClicks) {
        let curT = ct;
        let curR = crid;
        while (curT > 1) {
            const elist = cache.fwdIn[curT][curR];
            if (elist.length === 0)
                break;
            const [br, bw, bmi] = maxByW(elist);
            if ((bw < 0.45 && bmi < 0.48) || locked[curT - 1][br] || relockedBg[curT - 1].has(br))
                break;
            const curA = Math.max(1, cache.frames[curT].regions[curR].area);
            const brA = Math.max(1, cache.frames[curT - 1].regions[br].area);
            if (brA > 2.2 * curA || curA > 2.2 * brA)
                break;
            const outE = cache.bwdIn[curT - 1][br];
            if (outE.length === 0 || maxByW(outE)[0] !== curR)
                break;
            if (argmaxRow(probs[curT - 1], br * C, C) === cli)
                break;
            const off = br * C;
            for (let c = 0; c < C; c++)
                probs[curT - 1][off + c] = 0.0;
            probs[curT - 1][off + cli] = 1.0;
            conf[curT - 1][br] = Math.fround(0.99);
            curT--;
            curR = br;
        }
        curT = ct;
        curR = crid;
        while (curT < T - 1) {
            const elist = cache.bwdIn[curT][curR];
            if (elist.length === 0)
                break;
            const [bs, bw, bmi] = maxByW(elist);
            if ((bw < 0.45 && bmi < 0.48) || locked[curT + 1][bs] || relockedBg[curT + 1].has(bs))
                break;
            const curA = Math.max(1, cache.frames[curT].regions[curR].area);
            const bsA = Math.max(1, cache.frames[curT + 1].regions[bs].area);
            if (bsA > 2.2 * curA || curA > 2.2 * bsA)
                break;
            const inE = cache.fwdIn[curT + 1][bs];
            if (inE.length === 0 || maxByW(inE)[0] !== curR)
                break;
            if (argmaxRow(probs[curT + 1], bs * C, C) === cli)
                break;
            const off = bs * C;
            for (let c = 0; c < C; c++)
                probs[curT + 1][off + c] = 0.0;
            probs[curT + 1][off + cli] = 1.0;
            conf[curT + 1][bs] = Math.fround(0.99);
            curT++;
            curR = bs;
        }
    }
    const instProtos = [];
    for (let r = 1; r < fr0.nRegions; r++) {
        const li = lbl0[r];
        if (li === bgIdx)
            continue;
        const ri = fr0.regions[r];
        const pLi = ri.parentId >= 0 ? lbl0[ri.parentId] : bgIdx;
        const nbH = new Map();
        for (const [nbR, frac] of ri.neighbors) {
            const nl = lbl0[nbR];
            nbH.set(nl, (nbH.get(nl) ?? 0) + frac);
        }
        instProtos.push({
            li,
            dep: ri.depth,
            pLi,
            rx: ri.relX,
            ry: ri.relY,
            logA: ri.logArea,
            comp: ri.compactness,
            asp: ri.aspect,
            nbH,
        });
    }
    const bestPerLbl = new Float32Array(C);
    for (let t = 1; t < T; t++) {
        const fr = cache.frames[t];
        for (let micro = 0; micro < 2; micro++) {
            const curL = new Int32Array(fr.nRegions);
            for (let r = 0; r < fr.nRegions; r++)
                curL[r] = argmaxRow(probs[t], r * C, C);
            let anyC = false;
            for (let r = 1; r < fr.nRegions; r++) {
                if (locked[t][r] || conf[t][r] >= 0.45)
                    continue;
                const ri = fr.regions[r];
                const pLi = ri.parentId >= 0 && conf[t][ri.parentId] >= 0.5 ? curL[ri.parentId] : -1;
                const nbH = new Map();
                for (const [nbR, frac] of ri.neighbors) {
                    if (conf[t][nbR] >= 0.5) {
                        const nl = curL[nbR];
                        nbH.set(nl, (nbH.get(nl) ?? 0) + frac);
                    }
                }
                bestPerLbl.fill(0);
                for (const pr of instProtos) {
                    const posS = Math.exp(-Math.hypot(ri.relX - pr.rx, ri.relY - pr.ry) / 0.25);
                    const areaS = Math.exp(-Math.abs(ri.logArea - pr.logA) / 0.95);
                    const shapeS = Math.exp(-Math.abs(ri.compactness - pr.comp) / 0.32) *
                        Math.exp(-Math.abs(ri.aspect - pr.asp) / 0.95);
                    const depthS = ri.depth === pr.dep ? 1.0 : Math.abs(ri.depth - pr.dep) === 1 ? 0.6 : 0.25;
                    const parentS = pLi < 0 || pLi === pr.pLi ? 1.0 : 0.3;
                    let nbSim = 0.45;
                    if (nbH.size > 0 && pr.nbH.size > 0) {
                        let inter = 0.0;
                        for (const [kL, fv] of nbH) {
                            const ev = pr.nbH.get(kL) ?? 0.0;
                            if (ev > 0)
                                inter += fv < ev ? fv : ev;
                        }
                        nbSim = 0.12 + 0.88 * inter;
                    }
                    const sv = Math.fround((0.44 * nbSim + 0.22 * posS + 0.2 * areaS + 0.14 * shapeS) * depthS * parentS);
                    if (sv > bestPerLbl[pr.li])
                        bestPerLbl[pr.li] = sv;
                }
                for (const [prR, pw] of cache.fwdIn[t][r]) {
                    const sc = conf[t - 1][prR];
                    if (pw >= 0.14 && sc >= 0.5) {
                        const wsc = Math.fround(0.45 * pw * sc);
                        const po = prR * C;
                        for (let c = 0; c < C; c++) {
                            bestPerLbl[c] = Math.fround(bestPerLbl[c] + Math.fround(wsc * probs[t - 1][po + c]));
                        }
                    }
                }
                if (t + 1 < T) {
                    for (const [nxR, nw] of cache.bwdIn[t][r]) {
                        const sc = conf[t + 1][nxR];
                        if (nw >= 0.14 && sc >= 0.5) {
                            const wsc = Math.fround(0.45 * nw * sc);
                            const po = nxR * C;
                            for (let c = 0; c < C; c++) {
                                bestPerLbl[c] = Math.fround(bestPerLbl[c] + Math.fround(wsc * probs[t + 1][po + c]));
                            }
                        }
                    }
                }
                bestPerLbl[bgIdx] = 0.0;
                let maxS = 0.0;
                for (let c = 0; c < C; c++) {
                    if (bestPerLbl[c] > maxS)
                        maxS = bestPerLbl[c];
                }
                if (maxS > 0.05) {
                    let psum = 0.0;
                    const off = r * C;
                    for (let c = 0; c < C; c++) {
                        const v = bestPerLbl[c];
                        const cube = Math.fround(v * v * v);
                        probs[t][off + c] = cube;
                        psum += cube;
                    }
                    for (let c = 0; c < C; c++)
                        probs[t][off + c] = Math.fround(probs[t][off + c] / psum);
                    conf[t][r] = Math.fround(Math.min(0.75, 0.45 + 0.3 * maxS));
                    anyC = true;
                }
            }
            if (!anyC)
                break;
        }
    }
    // Final 1-frame temporal flicker suppression
    const hardIdx = cache.frames.map((f, t) => {
        const arr = new Int32Array(f.nRegions);
        for (let r = 0; r < f.nRegions; r++)
            arr[r] = argmaxRow(probs[t], r * C, C);
        return arr;
    });
    for (let t = 1; t < T - 1; t++) {
        const nr = cache.frames[t].nRegions;
        for (let r = 1; r < nr; r++) {
            if (locked[t][r])
                continue;
            const fi = cache.fwdIn[t][r];
            const bi = cache.bwdIn[t][r];
            if (fi.length === 0 || bi.length === 0)
                continue;
            const [prevR, prevW] = maxByW(fi);
            const [nextR, nextW] = maxByW(bi);
            if (prevW >= 0.42 && nextW >= 0.42) {
                const lp = hardIdx[t - 1][prevR];
                const ln = hardIdx[t + 1][nextR];
                if (lp === ln && lp !== bgIdx && hardIdx[t][r] !== lp) {
                    hardIdx[t][r] = lp;
                }
            }
        }
    }
    const outLabels = [];
    const outConf = [];
    const minOpenU2 = Math.max(16, Math.floor(cache.width * cache.height * 0.00034 + 0.5));
    for (let t = 0; t < T; t++) {
        const fr = cache.frames[t];
        const nr = fr.nRegions;
        const rl = new Int32Array(nr);
        const rc = new Float32Array(nr);
        const p = probs[t];
        const u2Lost = new Set();
        if (t > 0) {
            const prevFr = cache.frames[t - 1];
            const prevOa = prevFr.openAreas;
            const prevFe = cache.fwdEdges[t - 1];
            for (let rPrev = 1; rPrev < prevFr.nRegions; rPrev++) {
                if (hardIdx[t - 1][rPrev] === bgIdx)
                    continue;
                const oaPrev = prevOa ? prevOa[rPrev] : prevFr.regions[rPrev].area;
                if (oaPrev < minOpenU2)
                    continue;
                const elist = prevFe[rPrev];
                if (elist.length > 0 && elist[0].dst > 0 && elist[0].recallSrc >= 0.55) {
                    u2Lost.add(elist[0].dst);
                }
            }
        }
        const kbc = fr.kageBorderChannels;
        for (let r = 0; r < nr; r++) {
            rl[r] = labelsSorted[hardIdx[t][r]];
            if (locked[t][r]) {
                rc[r] = 1.0;
                continue;
            }
            let margin = 1.0;
            if (C >= 2) {
                let top1 = -1;
                let top2 = -1;
                const off = r * C;
                for (let c = 0; c < C; c++) {
                    const v = p[off + c];
                    if (v > top1) {
                        top2 = top1;
                        top1 = v;
                    }
                    else if (v > top2) {
                        top2 = v;
                    }
                }
                margin = top1 - top2;
            }
            const baseC = margin * conf[t][r];
            const li = hardIdx[t][r];
            if (li === bgIdx) {
                let hasKage = false;
                if (kbc && kbc.size > 0) {
                    for (const nb of fr.regions[r].neighbors.keys()) {
                        if (kbc.has(`${r},${nb}`)) {
                            hasKage = true;
                            break;
                        }
                    }
                }
                if (hasKage) {
                    rc[r] = Math.fround(0.15);
                }
                else if (t === 0) {
                    rc[r] = Math.fround(0.20);
                }
                else if (u2Lost.has(r) && !relockedBg[t].has(r)) {
                    rc[r] = Math.fround(0.25);
                }
                else {
                    let hasInteriorEmpty = false;
                    let hasExtAir = false;
                    for (const [pr, pw, pmi] of cache.fwdIn[t][r]) {
                        if (hardIdx[t - 1][pr] === bgIdx && (pw >= 0.35 || pmi >= 0.35)) {
                            if (pr === 0) {
                                hasExtAir = true;
                            }
                            else if (outConf[t - 1][pr] >= 0.50 &&
                                (pmi >= 0.45 || fr.regions[r].area >= 0.55 * cache.frames[t - 1].regions[pr].area)) {
                                hasInteriorEmpty = true;
                                break;
                            }
                        }
                    }
                    rc[r] = Math.fround(hasInteriorEmpty ? Math.max(0.75, baseC) : hasExtAir ? 0.55 : 0.20);
                }
                continue;
            }
            let bestPr = -1;
            let bestPw = -1.0;
            let bestPmi = 0.0;
            let bestRefT = -1;
            let mergeConflict = false;
            let sameLblCnt = 0;
            let sameLblArea = 0;
            let sameLblMi = 0.0;
            let sameLblMaxC = -1.0;
            if (t > 0) {
                const lblMaxA = new Map();
                for (const [pr, pw, pmi] of cache.fwdIn[t][r]) {
                    if (pr <= 0)
                        continue;
                    const pli = hardIdx[t - 1][pr];
                    if (pli === li) {
                        if (pw > bestPw) {
                            bestPw = pw;
                            bestPr = pr;
                            bestPmi = pmi;
                            bestRefT = t - 1;
                        }
                        if (pw >= 0.15) {
                            sameLblCnt += 1;
                            sameLblArea += cache.frames[t - 1].regions[pr].area;
                            sameLblMi += pmi;
                            const pcVal = outConf[t - 1][pr];
                            if (pcVal > sameLblMaxC)
                                sameLblMaxC = pcVal;
                        }
                    }
                    if (pw >= 0.25 && pli !== bgIdx) {
                        const pa = cache.frames[t - 1].regions[pr].area;
                        if (pa > (lblMaxA.get(pli) ?? 0))
                            lblMaxA.set(pli, pa);
                    }
                }
                if (lblMaxA.size >= 2) {
                    let aWin = lblMaxA.get(li) ?? 0;
                    if (aWin === 0) {
                        for (const a of lblMaxA.values())
                            if (a > aWin)
                                aWin = a;
                    }
                    let aOther = 0;
                    for (const [k, a] of lblMaxA) {
                        if (k !== li && a > aOther)
                            aOther = a;
                    }
                    if (aOther >= 0.30 * Math.max(1, aWin))
                        mergeConflict = true;
                }
            }
            if (bestPr < 0 && t + 1 < T) {
                for (const [nrId, nw, nmi] of cache.bwdIn[t][r]) {
                    if (nrId > 0 && (t === 0 || locked[t + 1][nrId]) && hardIdx[t + 1][nrId] === li && nw > bestPw) {
                        bestPw = nw;
                        bestPr = nrId;
                        bestPmi = nmi;
                        bestRefT = t + 1;
                    }
                }
            }
            if (bestPr < 0) {
                rc[r] = Math.fround(Math.min(baseC, 0.35));
            }
            else if (mergeConflict) {
                rc[r] = Math.fround(Math.min(baseC, 0.42));
            }
            else {
                const ra = cache.frames[bestRefT].regions[bestPr];
                const rb = fr.regions[r];
                const isSameMerge = bestRefT === t - 1 && sameLblCnt >= 2;
                const geomIou = isSameMerge ? Math.min(1.0, sameLblMi) : bestPmi;
                const refArea = isSameMerge ? sameLblArea : ra.area;
                const areaFit = Math.exp(-Math.abs(Math.log(Math.max(1.0, rb.area) / Math.max(1.0, refArea))) / 0.65);
                const effAreaFit = rb.area <= refArea ? Math.max(areaFit, Math.min(1.0, geomIou / 0.65)) : areaFit;
                const shiftFit = Math.exp(-Math.hypot(rb.relX - ra.relX, rb.relY - ra.relY) / 0.14);
                const geomScore = 0.45 * Math.min(1.0, geomIou) + 0.30 * effAreaFit + 0.25 * shiftFit;
                const prevC = isSameMerge && sameLblMaxC >= 0.0
                    ? sameLblMaxC
                    : bestRefT === t - 1
                        ? outConf[bestRefT][bestPr]
                        : 1.0;
                const effBase = isSameMerge ? Math.max(baseC, margin * Math.min(0.98, prevC * 0.996)) : baseC;
                if (prevC <= 0.361) {
                    rc[r] = Math.fround(Math.min(effBase, 0.36));
                }
                else if (geomIou >= 0.72 && effAreaFit >= 0.75 && shiftFit >= 0.75 && margin >= 0.85) {
                    rc[r] = Math.fround(Math.max(effBase, Math.min(0.95, 0.75 + 0.20 * geomScore)));
                }
                else if (geomScore < 0.55) {
                    rc[r] = Math.fround(Math.min(effBase, 0.15 + 0.75 * geomScore));
                }
                else {
                    rc[r] = Math.fround(Math.min(effBase, 0.30 + 0.70 * geomScore));
                }
            }
        }
        outLabels.push(rl);
        outConf.push(rc);
    }
    const renderFrame = (t) => {
        const rm = cache.frames[t].regionMap;
        const rl = outLabels[t];
        const out = new Int32Array(rm.length);
        for (let i = 0; i < rm.length; i++)
            out[i] = rl[rm[i]];
        return out;
    };
    const flaggedRegions = (threshold = 0.65, minOpenArea = null) => {
        const out = new Map();
        if (cache.frames.length === 0)
            return out;
        const minOpen = minOpenArea === null
            ? Math.max(16, Math.floor(cache.width * cache.height * 0.00034 + 0.5))
            : Math.max(0, Math.floor(minOpenArea));
        for (let t = 0; t < T; t++) {
            const fr = cache.frames[t];
            const rc = outConf[t];
            const lk = locked[t];
            const oa = fr.openAreas;
            const rids = [];
            for (let r = 1; r < rc.length; r++) {
                if (lk[r])
                    continue;
                const openA = oa ? oa[r] : fr.regions[r].area;
                if (rc[r] < threshold && openA >= minOpen)
                    rids.push(r);
            }
            if (rids.length > 0)
                out.set(t, rids);
        }
        return out;
    };
    const lowConfidenceFrames = (threshold = 0.65, minOpenArea = null) => {
        const flagged = flaggedRegions(threshold, minOpenArea);
        const out = [];
        for (const [t, rids] of flagged) {
            let mn = 1.0;
            for (const r of rids) {
                const c = outConf[t][r];
                if (c < mn)
                    mn = c;
            }
            out.push([t, mn, rids.length]);
        }
        out.sort((a, b) => a[1] - b[1] || b[2] - a[2] || a[0] - b[0]);
        return out;
    };
    return {
        regionLabels: outLabels,
        regionConf: outConf,
        frames: cache.frames,
        locked,
        renderFrame,
        renderAll: () => Array.from({ length: T }, (_, t) => renderFrame(t)),
        flaggedRegions,
        lowConfidenceFrames,
    };
}
