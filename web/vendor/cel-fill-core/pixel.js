// Zero-dependency bit-exact TypeScript mirror of python/cel_fill/_accel.c.
// Uses exact integer / float32 math so Browser/Node WASM/TS and Python/C99 produce 0 pixel diffs.
const INF_DIST = 1073741823;
function lroundf(x) {
    const f = Math.fround(x);
    return f >= 0 ? Math.floor(f + 0.5) : -Math.floor(-f + 0.5);
}
function edt1dInt(f, d, v, z, n) {
    let k = 0;
    v[0] = 0;
    z[0] = -1e18;
    z[1] = 1e18;
    for (let q = 1; q < n; q++) {
        const fq = f[q];
        let s = 0;
        while (true) {
            const vk = v[k];
            const fvk = f[vk];
            s = (fq + q * q - (fvk + vk * vk)) / (2.0 * (q - vk));
            if (s <= z[k]) {
                k--;
                if (k < 0) {
                    k = 0;
                    break;
                }
            }
            else {
                break;
            }
        }
        k++;
        v[k] = q;
        z[k] = s;
        z[k + 1] = 1e18;
    }
    k = 0;
    for (let q = 0; q < n; q++) {
        while (z[k + 1] < q)
            k++;
        const vk = v[k];
        const dq = q - vk;
        const val = dq * dq + f[vk];
        d[q] = val > INF_DIST ? INF_DIST : val;
    }
}
export function edtSq(wall, W, H) {
    const maxDim = W > H ? W : H;
    const f = new Int32Array(maxDim);
    const d = new Int32Array(maxDim);
    const v = new Int32Array(maxDim);
    const z = new Float64Array(maxDim + 1);
    const tmp = new Int32Array(W * H);
    const out = new Int32Array(W * H);
    for (let x = 0; x < W; x++) {
        for (let y = 0; y < H; y++) {
            f[y] = wall[y * W + x] ? 0 : INF_DIST;
        }
        edt1dInt(f, d, v, z, H);
        for (let y = 0; y < H; y++) {
            tmp[y * W + x] = d[y];
        }
    }
    for (let y = 0; y < H; y++) {
        const base = y * W;
        for (let x = 0; x < W; x++)
            f[x] = tmp[base + x];
        edt1dInt(f, d, v, z, W);
        for (let x = 0; x < W; x++)
            out[base + x] = d[x];
    }
    return out;
}
function applyRidgeHysteresis(inkAlpha, isInk, W, H, inkThreshold) {
    let weakThresh = ((inkThreshold * 3) / 8) | 0;
    if (weakThresh < 28)
        weakThresh = 28;
    if (weakThresh >= inkThreshold || W < 5 || H < 5)
        return;
    const N = W * H;
    const ridge = new Uint8Array(N);
    const d4x = [1, 0, 1, 1];
    const d4y = [0, 1, 1, -1];
    for (let y = 2; y < H - 2; y++) {
        const row = y * W;
        for (let x = 2; x < W - 2; x++) {
            const i = row + x;
            if (isInk[i])
                continue;
            const c = inkAlpha[i];
            if (c < weakThresh)
                continue;
            for (let a = 0; a < 4; a++) {
                const off = d4y[a] * W + d4x[a];
                const p1 = inkAlpha[i + off];
                const m1 = inkAlpha[i - off];
                if (c > p1 + 8 && c > m1 + 8) {
                    ridge[i] = 1;
                    break;
                }
                const p2 = inkAlpha[i + 2 * off];
                const m2 = inkAlpha[i - 2 * off];
                if ((c > m1 + 8 && c + 10 >= p1 && c > p2 + 8) ||
                    (c > p1 + 8 && c + 10 >= m1 && c > m2 + 8)) {
                    ridge[i] = 1;
                    break;
                }
            }
        }
    }
    const q = new Int32Array(N);
    let qh = 0;
    let qt = 0;
    for (let i = 0; i < N; i++) {
        if (isInk[i])
            q[qt++] = i;
    }
    const d8x = [0, 1, 1, 1, 0, -1, -1, -1];
    const d8y = [-1, -1, 0, 1, 1, 1, 0, -1];
    while (qh < qt) {
        const cur = q[qh++];
        const cx = cur % W;
        const cy = (cur / W) | 0;
        for (let k = 0; k < 8; k++) {
            const nx = cx + d8x[k];
            const ny = cy + d8y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H)
                continue;
            const ni = ny * W + nx;
            if (ridge[ni] && !isInk[ni]) {
                isInk[ni] = 1;
                q[qt++] = ni;
            }
        }
    }
}
export function extractInk(gray, W, H, inkThreshold = 96, denoiseMode = 1) {
    const N = W * H;
    const inkAlpha = new Uint8Array(N);
    const isInk = new Uint8Array(N);
    let useDenoise = denoiseMode === 2;
    if (denoiseMode === 1) {
        let sum = 0.0;
        let sum2 = 0.0;
        let cnt = 0;
        for (let y = 0; y < H; y++) {
            if (y >= 4 && y < H - 4)
                continue;
            for (let x = 0; x < W; x++) {
                const val = gray[y * W + x];
                if (val > 170) {
                    sum += val;
                    sum2 += val * val;
                    cnt++;
                }
            }
        }
        if (cnt > 64) {
            const mean = sum / cnt;
            const variance = sum2 / cnt - mean * mean;
            if (variance > 25.0)
                useDenoise = true;
        }
    }
    if (!useDenoise) {
        for (let i = 0; i < N; i++) {
            const a = 255 - gray[i];
            inkAlpha[i] = a;
            isInk[i] = a >= inkThreshold ? 1 : 0;
        }
        applyRidgeHysteresis(inkAlpha, isInk, W, H, inkThreshold);
        return { inkAlpha, isInk };
    }
    const bw = (W + 7) >> 3;
    const bh = (H + 7) >> 3;
    const bgGrid = new Uint8Array(bw * bh);
    for (let by = 0; by < bh; by++) {
        const y0 = by << 3;
        const y1 = y0 + 8 > H ? H : y0 + 8;
        for (let bx = 0; bx < bw; bx++) {
            const x0 = bx << 3;
            const x1 = x0 + 8 > W ? W : x0 + 8;
            let sum = 0;
            let cnt = 0;
            let mx = 0;
            for (let y = y0; y < y1; y++) {
                for (let x = x0; x < x1; x++) {
                    const v = gray[y * W + x];
                    if (v > mx)
                        mx = v;
                    if (v > 180) {
                        sum += v;
                        cnt++;
                    }
                }
            }
            bgGrid[by * bw + bx] = cnt > 8 ? (sum / cnt) | 0 : mx > 180 ? mx : 240;
        }
    }
    const bgSm = new Uint8Array(bw * bh);
    for (let by = 0; by < bh; by++) {
        for (let bx = 0; bx < bw; bx++) {
            let acc = 0;
            let cnt = 0;
            for (let dy = -1; dy <= 1; dy++) {
                const ny = by + dy;
                if (ny < 0 || ny >= bh)
                    continue;
                for (let dx = -1; dx <= 1; dx++) {
                    const nx = bx + dx;
                    if (nx < 0 || nx >= bw)
                        continue;
                    acc += bgGrid[ny * bw + nx];
                    cnt++;
                }
            }
            bgSm[by * bw + bx] = (acc / cnt) | 0;
        }
    }
    const raw = new Uint8Array(N);
    for (let y = 0; y < H; y++) {
        let by = y >> 3;
        if (by >= bh)
            by = bh - 1;
        for (let x = 0; x < W; x++) {
            let bx = x >> 3;
            if (bx >= bw)
                bx = bw - 1;
            const bg = bgSm[by * bw + bx];
            const g = gray[y * W + x];
            const diff = bg - g;
            if (diff <= 18) {
                raw[y * W + x] = 0;
            }
            else {
                const v = ((diff * 255) / (bg > 32 ? bg : 32)) | 0;
                raw[y * W + x] = v > 255 ? 255 : v;
            }
        }
    }
    for (let y = 0; y < H; y++) {
        for (let x = 0; x < W; x++) {
            const idx = y * W + x;
            const v = raw[idx];
            if (v < 35) {
                inkAlpha[idx] = 0;
                isInk[idx] = 0;
                continue;
            }
            let nbStrong = 0;
            for (let dy = -1; dy <= 1; dy++) {
                const ny = y + dy;
                if (ny < 0 || ny >= H)
                    continue;
                for (let dx = -1; dx <= 1; dx++) {
                    if (dx === 0 && dy === 0)
                        continue;
                    const nx = x + dx;
                    if (nx < 0 || nx >= W)
                        continue;
                    if (raw[ny * W + nx] >= 48)
                        nbStrong++;
                }
            }
            if (nbStrong < 2 && v < 180) {
                inkAlpha[idx] = 0;
                isInk[idx] = 0;
            }
            else {
                inkAlpha[idx] = v;
                isInk[idx] = v >= inkThreshold ? 1 : 0;
            }
        }
    }
    applyRidgeHysteresis(inkAlpha, isInk, W, H, inkThreshold);
    return { inkAlpha, isInk };
}
function zhangSuenThinFast(src, W, H, maxIters) {
    const N = W * H;
    const skel = new Uint8Array(src);
    let active = new Int32Array(N);
    let nextAct = new Int32Array(N);
    const remIdx = new Int32Array(N);
    let nAct = 0;
    for (let y = 1; y < H - 1; y++) {
        const row = y * W;
        for (let x = 1; x < W - 1; x++) {
            if (skel[row + x])
                active[nAct++] = row + x;
        }
    }
    for (let it = 0; it < maxIters && nAct > 0; it++) {
        let changed = false;
        for (let step = 0; step < 2; step++) {
            let nRem = 0;
            let nNext = 0;
            for (let k = 0; k < nAct; k++) {
                const i = active[k];
                if (!skel[i])
                    continue;
                const p2 = skel[i - W];
                const p3 = skel[i - W + 1];
                const p4 = skel[i + 1];
                const p5 = skel[i + W + 1];
                const p6 = skel[i + W];
                const p7 = skel[i + W - 1];
                const p8 = skel[i - 1];
                const p9 = skel[i - W - 1];
                const B = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9;
                if (B >= 2 && B <= 6) {
                    const A = (!p2 && p3 ? 1 : 0) +
                        (!p3 && p4 ? 1 : 0) +
                        (!p4 && p5 ? 1 : 0) +
                        (!p5 && p6 ? 1 : 0) +
                        (!p6 && p7 ? 1 : 0) +
                        (!p7 && p8 ? 1 : 0) +
                        (!p8 && p9 ? 1 : 0) +
                        (!p9 && p2 ? 1 : 0);
                    if (A === 1) {
                        const cond = step === 0
                            ? p2 * p4 * p6 === 0 && p4 * p6 * p8 === 0
                            : p2 * p4 * p8 === 0 && p2 * p6 * p8 === 0;
                        if (cond) {
                            remIdx[nRem++] = i;
                            changed = true;
                            continue;
                        }
                    }
                }
                nextAct[nNext++] = i;
            }
            for (let k = 0; k < nRem; k++)
                skel[remIdx[k]] = 0;
            const tmp = active;
            active = nextAct;
            nextAct = tmp;
            nAct = nNext;
        }
        if (!changed)
            break;
    }
    return skel;
}
function drawBarrierLine(barrier, W, H, x0, y0, x1, y1) {
    const dx = Math.abs(x1 - x0);
    const sx = x0 < x1 ? 1 : -1;
    const dy = -Math.abs(y1 - y0);
    const sy = y0 < y1 ? 1 : -1;
    let err = dx + dy;
    while (true) {
        if (x0 >= 0 && x0 < W && y0 >= 0 && y0 < H)
            barrier[y0 * W + x0] = 1;
        if (x0 === x1 && y0 === y1)
            break;
        const e2 = 2 * err;
        const prevX = x0;
        if (e2 >= dy) {
            err += dy;
            x0 += sx;
        }
        if (e2 <= dx) {
            err += dx;
            y0 += sy;
        }
        if (e2 >= dy && e2 <= dx) {
            if (prevX >= 0 && prevX < W && y0 >= 0 && y0 < H)
                barrier[y0 * W + prevX] = 1;
        }
    }
}
function bridgeGapsInternal(isInk, W, H, maxGapPx) {
    const N = W * H;
    const barrier = new Uint8Array(N);
    if (maxGapPx <= 0)
        return barrier;
    const skel = zhangSuenThinFast(isInk, W, H, 8);
    const eps = [];
    const d8x = [0, 1, 1, 1, 0, -1, -1, -1];
    const d8y = [-1, -1, 0, 1, 1, 1, 0, -1];
    const traceX = new Int32Array(12);
    const traceY = new Int32Array(12);
    for (let y = 1; y < H - 1; y++) {
        const row = y * W;
        for (let x = 1; x < W - 1; x++) {
            const idx = row + x;
            if (!skel[idx])
                continue;
            const nb = skel[idx - W] +
                skel[idx - W + 1] +
                skel[idx + 1] +
                skel[idx + W + 1] +
                skel[idx + W] +
                skel[idx + W - 1] +
                skel[idx - 1] +
                skel[idx - W - 1];
            if (nb === 1) {
                let cx = x;
                let cy = y;
                let px = -1;
                let py = -1;
                let sxSkip = -1;
                let sySkip = -1;
                let tlen = 0;
                traceX[tlen] = cx;
                traceY[tlen] = cy;
                tlen++;
                for (let s = 0; s < 10; s++) {
                    let c0x = -1;
                    let c0y = -1;
                    let c1x = -1;
                    let c1y = -1;
                    let cnt = 0;
                    for (let k = 0; k < 8; k++) {
                        const tx = cx + d8x[k];
                        const ty = cy + d8y[k];
                        if ((tx === px && ty === py) || (tx === sxSkip && ty === sySkip))
                            continue;
                        if (tx < 0 || tx >= W || ty < 0 || ty >= H)
                            continue;
                        if (skel[ty * W + tx]) {
                            if (cnt === 0) {
                                c0x = tx;
                                c0y = ty;
                            }
                            else if (cnt === 1) {
                                c1x = tx;
                                c1y = ty;
                            }
                            cnt++;
                        }
                    }
                    if (cnt === 0)
                        break;
                    let nx = c0x;
                    let ny = c0y;
                    let isBranch = false;
                    if (cnt === 1) {
                        sxSkip = -1;
                        sySkip = -1;
                    }
                    else if (cnt === 2 && Math.abs(c0x - c1x) + Math.abs(c0y - c1y) === 1) {
                        const d0 = Math.abs(c0x - cx) + Math.abs(c0y - cy);
                        const d1 = Math.abs(c1x - cx) + Math.abs(c1y - cy);
                        if (d0 >= d1) {
                            nx = c0x;
                            ny = c0y;
                            sxSkip = c1x;
                            sySkip = c1y;
                        }
                        else {
                            nx = c1x;
                            ny = c1y;
                            sxSkip = c0x;
                            sySkip = c0y;
                        }
                    }
                    else {
                        isBranch = true;
                        if (tlen >= 2)
                            break;
                        sxSkip = -1;
                        sySkip = -1;
                    }
                    px = cx;
                    py = cy;
                    cx = nx;
                    cy = ny;
                    traceX[tlen] = cx;
                    traceY[tlen] = cy;
                    tlen++;
                    if (isBranch)
                        break;
                }
                const ref = tlen > 1 ? tlen - 1 : 0;
                const dx = Math.fround(x - traceX[ref]);
                const dy = Math.fround(y - traceY[ref]);
                const ln = Math.fround(Math.sqrt(Math.fround(Math.fround(dx * dx) + Math.fround(dy * dy))));
                if (ln < Math.fround(1e-4))
                    continue;
                eps.push({
                    x,
                    y,
                    tx: Math.fround(dx / ln),
                    ty: Math.fround(dy / ln),
                    compLen: tlen,
                    used: false,
                });
            }
        }
    }
    const maxSearchF = Math.fround(maxGapPx + 6);
    for (let i = 0; i < eps.length; i++) {
        const ei = eps[i];
        if (ei.used)
            continue;
        let bestJ = -1;
        let bestScore = Math.fround(1e9);
        for (let j = i + 1; j < eps.length; j++) {
            const ej = eps[j];
            if (ej.used)
                continue;
            const dx = Math.fround(ej.x - ei.x);
            const dy = Math.fround(ej.y - ei.y);
            const dist = Math.fround(Math.sqrt(Math.fround(Math.fround(dx * dx) + Math.fround(dy * dy))));
            if (dist < 2.0 || dist > maxSearchF)
                continue;
            const ux = Math.fround(dx / dist);
            const uy = Math.fround(dy / dist);
            const alignI = Math.fround(Math.fround(ei.tx * ux) + Math.fround(ei.ty * uy));
            const alignJ = Math.fround(-Math.fround(Math.fround(ej.tx * ux) + Math.fround(ej.ty * uy)));
            if (alignI < Math.fround(0.25) || alignJ < Math.fround(0.25))
                continue;
            const steps = dist | 0;
            let openCnt = 0;
            for (let s = 1; s < steps; s++) {
                const mx = lroundf(Math.fround(ei.x + Math.fround(ux * s)));
                const my = lroundf(Math.fround(ei.y + Math.fround(uy * s)));
                if (mx >= 0 && mx < W && my >= 0 && my < H && !isInk[my * W + mx])
                    openCnt++;
            }
            if (openCnt < 1)
                continue;
            if (ei.compLen <= 4 && ej.compLen <= 4 && dist < 8.0)
                continue;
            const score = Math.fround(dist * Math.fround(Math.fround(2.2) - Math.fround(0.5 * Math.fround(alignI + alignJ))));
            if (score < bestScore) {
                bestScore = score;
                bestJ = j;
            }
        }
        if (bestJ >= 0) {
            const ej = eps[bestJ];
            drawBarrierLine(barrier, W, H, ei.x, ei.y, ej.x, ej.y);
            ei.used = true;
            ej.used = true;
        }
    }
    const rayMax = maxGapPx + 4;
    const interiorRayMax = rayMax < 10 ? rayMax : 10;
    for (let i = 0; i < eps.length; i++) {
        const ei = eps[i];
        if (ei.used || ei.compLen <= 5)
            continue;
        let hitX = -1;
        let hitY = -1;
        let leftInk = false;
        for (let step = 2; step <= rayMax; step++) {
            const fx = Math.fround(ei.x + Math.fround(ei.tx * step));
            const fy = Math.fround(ei.y + Math.fround(ei.ty * step));
            const rx = lroundf(fx);
            const ry = lroundf(fy);
            if (rx < 0 || rx >= W || ry < 0 || ry >= H) {
                let outDot = Math.fround(0.0);
                if (rx < 0)
                    outDot = Math.fround(-ei.tx);
                else if (rx >= W)
                    outDot = ei.tx;
                if (ry < 0 && Math.fround(-ei.ty) > outDot)
                    outDot = Math.fround(-ei.ty);
                else if (ry >= H && ei.ty > outDot)
                    outDot = ei.ty;
                if (outDot >= Math.fround(0.45)) {
                    hitX = rx < 0 ? 0 : rx >= W ? W - 1 : rx;
                    hitY = ry < 0 ? 0 : ry >= H ? H - 1 : ry;
                }
                break;
            }
            if (!isInk[ry * W + rx]) {
                leftInk = true;
            }
            else if (leftInk) {
                if (step <= interiorRayMax) {
                    hitX = rx;
                    hitY = ry;
                }
                break;
            }
            if (leftInk && step <= interiorRayMax) {
                const px = Math.fround(-ei.ty);
                const py = ei.tx;
                const latMax = Math.fround(Math.fround(0.38) * step) | 0;
                for (let lat = 1; lat <= latMax; lat++) {
                    for (let sgn = -1; sgn <= 1; sgn += 2) {
                        const sx = lroundf(Math.fround(fx + Math.fround(px * (lat * sgn))));
                        const sy = lroundf(Math.fround(fy + Math.fround(py * (lat * sgn))));
                        if (sx >= 0 && sx < W && sy >= 0 && sy < H && isInk[sy * W + sx]) {
                            hitX = sx;
                            hitY = sy;
                            break;
                        }
                    }
                    if (hitX >= 0)
                        break;
                }
                if (hitX >= 0)
                    break;
            }
        }
        if (hitX >= 0) {
            drawBarrierLine(barrier, W, H, ei.x, ei.y, hitX, hitY);
            ei.used = true;
        }
    }
    return barrier;
}
export function segmentFrame(isInk, inkAlpha, W, H, maxGapPx = 8, sliverMaxArea = 24, userBarrier) {
    if (W <= 0 || H <= 0) {
        return { regionMap: new Int32Array(0), edtSqOut: new Int32Array(0), nRegions: 1 };
    }
    maxGapPx = Math.max(0, Math.min(64, maxGapPx | 0));
    const N = W * H;
    if (userBarrier != null && userBarrier.length !== N) {
        throw new RangeError(`userBarrier length (${userBarrier.length}) does not match frame (${N})`);
    }
    const barrier = bridgeGapsInternal(isInk, W, H, maxGapPx);
    const wall = new Uint8Array(N);
    const regionMap = new Int32Array(N);
    const hasUb = userBarrier != null;
    for (let i = 0; i < N; i++) {
        wall[i] = isInk[i] || barrier[i] || (hasUb && userBarrier[i]) ? 1 : 0;
        regionMap[i] = -1;
    }
    const edtSqOut = edtSq(wall, W, H);
    const rGuard = maxGapPx > 2 ? ((maxGapPx + 1) >> 1) : 1;
    const rGuardSq = rGuard * rGuard;
    const bgCore = new Uint8Array(N);
    const queue = new Int32Array(N);
    let qh = 0;
    let qt = 0;
    const corners = [0, W - 1, (H - 1) * W, (H - 1) * W + (W - 1)];
    for (let c = 0; c < 4; c++) {
        const ci = corners[c];
        if (!wall[ci] && edtSqOut[ci] >= rGuardSq && !bgCore[ci]) {
            bgCore[ci] = 1;
            queue[qt++] = ci;
        }
    }
    if (qt === 0) {
        for (let x = 0; x < W; x++) {
            const i0 = x;
            const i1 = (H - 1) * W + x;
            if (!wall[i0] && edtSqOut[i0] >= rGuardSq && !bgCore[i0]) {
                bgCore[i0] = 1;
                queue[qt++] = i0;
            }
            if (!wall[i1] && edtSqOut[i1] >= rGuardSq && !bgCore[i1]) {
                bgCore[i1] = 1;
                queue[qt++] = i1;
            }
        }
        for (let y = 0; y < H; y++) {
            const i0 = y * W;
            const i1 = y * W + (W - 1);
            if (!wall[i0] && edtSqOut[i0] >= rGuardSq && !bgCore[i0]) {
                bgCore[i0] = 1;
                queue[qt++] = i0;
            }
            if (!wall[i1] && edtSqOut[i1] >= rGuardSq && !bgCore[i1]) {
                bgCore[i1] = 1;
                queue[qt++] = i1;
            }
        }
    }
    const d4x = [1, -1, 0, 0];
    const d4y = [0, 0, 1, -1];
    const Wm1 = W - 1;
    const Hm1 = H - 1;
    while (qh < qt) {
        const cur = queue[qh++];
        const cy = (cur / W) | 0;
        const cx = cur - cy * W;
        if (cx < Wm1) {
            const ni = cur + 1;
            if (!wall[ni] && !bgCore[ni] && edtSqOut[ni] >= rGuardSq) {
                bgCore[ni] = 1;
                queue[qt++] = ni;
            }
        }
        if (cx > 0) {
            const ni = cur - 1;
            if (!wall[ni] && !bgCore[ni] && edtSqOut[ni] >= rGuardSq) {
                bgCore[ni] = 1;
                queue[qt++] = ni;
            }
        }
        if (cy < Hm1) {
            const ni = cur + W;
            if (!wall[ni] && !bgCore[ni] && edtSqOut[ni] >= rGuardSq) {
                bgCore[ni] = 1;
                queue[qt++] = ni;
            }
        }
        if (cy > 0) {
            const ni = cur - W;
            if (!wall[ni] && !bgCore[ni] && edtSqOut[ni] >= rGuardSq) {
                bgCore[ni] = 1;
                queue[qt++] = ni;
            }
        }
    }
    qh = 0;
    qt = 0;
    for (let i = 0; i < N; i++) {
        if (bgCore[i]) {
            regionMap[i] = 0;
            queue[qt++] = i;
        }
    }
    while (qh < qt) {
        const cur = queue[qh++];
        const cy = (cur / W) | 0;
        const cx = cur - cy * W;
        const ce = edtSqOut[cur];
        if (cx < Wm1) {
            const ni = cur + 1;
            if (!wall[ni] && regionMap[ni] === -1 && edtSqOut[ni] <= ce) {
                regionMap[ni] = 0;
                queue[qt++] = ni;
            }
        }
        if (cx > 0) {
            const ni = cur - 1;
            if (!wall[ni] && regionMap[ni] === -1 && edtSqOut[ni] <= ce) {
                regionMap[ni] = 0;
                queue[qt++] = ni;
            }
        }
        if (cy < Hm1) {
            const ni = cur + W;
            if (!wall[ni] && regionMap[ni] === -1 && edtSqOut[ni] <= ce) {
                regionMap[ni] = 0;
                queue[qt++] = ni;
            }
        }
        if (cy > 0) {
            const ni = cur - W;
            if (!wall[ni] && regionMap[ni] === -1 && edtSqOut[ni] <= ce) {
                regionMap[ni] = 0;
                queue[qt++] = ni;
            }
        }
    }
    // Step 3a: Core interior region labeling (edt_sq >= 2) splits 1-px grazing pinholes
    let nextId = 1;
    for (let i = 0; i < N; i++) {
        if (wall[i] || regionMap[i] !== -1 || edtSqOut[i] < 2)
            continue;
        const rid = nextId++;
        qh = 0;
        qt = 0;
        regionMap[i] = rid;
        queue[qt++] = i;
        while (qh < qt) {
            const cur = queue[qh++];
            const cy = (cur / W) | 0;
            const cx = cur - cy * W;
            for (let k = 0; k < 4; k++) {
                const nx = cx + d4x[k];
                const ny = cy + d4y[k];
                if (nx < 0 || nx >= W || ny < 0 || ny >= H)
                    continue;
                const ni = ny * W + nx;
                if (!wall[ni] && regionMap[ni] === -1 && edtSqOut[ni] >= 2) {
                    regionMap[ni] = rid;
                    queue[qt++] = ni;
                }
            }
        }
    }
    // Step 3b: Geodesic watershed from core regions into adjacent edt_sq == 1 rims & pinch throats
    qh = 0;
    qt = 0;
    for (let i = 0; i < N; i++) {
        if (regionMap[i] <= 0)
            continue;
        const cy = (i / W) | 0;
        const cx = i - cy * W;
        for (let k = 0; k < 4; k++) {
            const nx = cx + d4x[k];
            const ny = cy + d4y[k];
            if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                const ni = ny * W + nx;
                if (!wall[ni] && regionMap[ni] === -1) {
                    queue[qt++] = i;
                    break;
                }
            }
        }
    }
    while (qh < qt) {
        const cur = queue[qh++];
        const r = regionMap[cur];
        const cy = (cur / W) | 0;
        const cx = cur - cy * W;
        for (let k = 0; k < 4; k++) {
            const nx = cx + d4x[k];
            const ny = cy + d4y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H)
                continue;
            const ni = ny * W + nx;
            if (!wall[ni] && regionMap[ni] === -1) {
                regionMap[ni] = r;
                queue[qt++] = ni;
            }
        }
    }
    // Merge narrow-ribbon splits across !wall pinholes (only split substantial rooms)
    if (nextId > 1) {
        const rCnt = new Int32Array(nextId);
        const rMaxE = new Int32Array(nextId);
        const rBdr = new Uint8Array(nextId);
        const uf = new Int32Array(nextId);
        const remap = new Int32Array(nextId);
        for (let r = 0; r < nextId; r++)
            uf[r] = r;
        for (let i = 0; i < N; i++) {
            const r = regionMap[i];
            if (r <= 0)
                continue;
            rCnt[r]++;
            if (edtSqOut[i] > rMaxE[r])
                rMaxE[r] = edtSqOut[i];
            const cy = (i / W) | 0;
            const cx = i - cy * W;
            if (cx === 0 || cx === Wm1 || cy === 0 || cy === Hm1)
                rBdr[r] = 1;
        }
        for (let y = 0; y < H; y++) {
            const row = y * W;
            for (let x = 0; x < W; x++) {
                const i = row + x;
                if (wall[i])
                    continue;
                const r1 = regionMap[i];
                if (r1 <= 0)
                    continue;
                for (let k = 0; k < 2; k++) {
                    const ni = k === 0 ? (x + 1 < W ? i + 1 : -1) : y + 1 < H ? i + W : -1;
                    if (ni < 0 || wall[ni])
                        continue;
                    const r2 = regionMap[ni];
                    if (r2 <= 0 || r2 === r1)
                        continue;
                    let a = r1;
                    while (uf[a] !== a)
                        a = uf[a];
                    let b = r2;
                    while (uf[b] !== b)
                        b = uf[b];
                    if (a === b)
                        continue;
                    const minE = rMaxE[a] < rMaxE[b] ? rMaxE[a] : rMaxE[b];
                    const minC = rCnt[a] < rCnt[b] ? rCnt[a] : rCnt[b];
                    if (minE < 9 || minC < 160) {
                        if (a > b) {
                            const t = a;
                            a = b;
                            b = t;
                        }
                        uf[b] = a;
                        rCnt[a] = rCnt[a] + rCnt[b];
                        if (rMaxE[b] > rMaxE[a])
                            rMaxE[a] = rMaxE[b];
                        rBdr[a] = rBdr[a] | rBdr[b];
                    }
                }
            }
        }
        for (let r = 1; r < nextId; r++) {
            let root = r;
            while (uf[root] !== root)
                root = uf[root];
            uf[r] = root;
        }
        for (let i = 0; i < N; i++) {
            const r = regionMap[i];
            if (r > 0)
                regionMap[i] = uf[r];
        }
        for (let r = 1; r < nextId; r++) {
            if (uf[r] !== r) {
                rCnt[r] = 0;
                rMaxE[r] = 0;
            }
        }
        remap[0] = 0;
        let kept = 1;
        for (let r = 1; r < nextId; r++) {
            if (rCnt[r] === 0 ||
                (rCnt[r] <= sliverMaxArea && rMaxE[r] <= 2) ||
                (rBdr[r] && rCnt[r] <= 16)) {
                remap[r] = -1;
            }
            else {
                remap[r] = kept++;
            }
        }
        if (kept < nextId) {
            for (let i = 0; i < N; i++) {
                const r = regionMap[i];
                if (r > 0)
                    regionMap[i] = remap[r];
            }
            nextId = kept;
        }
    }
    // Step 3c: Detached thin strands (max_edt == 1 everywhere) + micro-sliver absorption
    for (let i = 0; i < N; i++) {
        if (wall[i] || regionMap[i] !== -1)
            continue;
        const rid = nextId++;
        qh = 0;
        qt = 0;
        regionMap[i] = rid;
        queue[qt++] = i;
        let maxE = edtSqOut[i];
        let touchesBorder = false;
        while (qh < qt) {
            const cur = queue[qh++];
            const cx = cur % W;
            const cy = (cur / W) | 0;
            if (cx === 0 || cx === W - 1 || cy === 0 || cy === H - 1)
                touchesBorder = true;
            if (edtSqOut[cur] > maxE)
                maxE = edtSqOut[cur];
            for (let k = 0; k < 4; k++) {
                const nx = cx + d4x[k];
                const ny = cy + d4y[k];
                if (nx < 0 || nx >= W || ny < 0 || ny >= H)
                    continue;
                const ni = ny * W + nx;
                if (!wall[ni] && regionMap[ni] === -1) {
                    regionMap[ni] = rid;
                    queue[qt++] = ni;
                }
            }
        }
        if ((qt <= sliverMaxArea && maxE <= 2) || (touchesBorder && qt <= 16)) {
            for (let k = 0; k < qt; k++)
                regionMap[queue[k]] = -1;
            nextId--;
        }
    }
    // Step 4a: Exterior-facing non-ink user barriers stay transparent (r == 0) while preserving 1-px inner seams
    if (hasUb) {
        const ubDist = new Int32Array(N);
        qh = 0;
        qt = 0;
        for (let i = 0; i < N; i++) {
            if (regionMap[i] !== -1 || !userBarrier[i] || isInk[i])
                continue;
            const cy = (i / W) | 0;
            const cx = i - cy * W;
            let adjBg = false;
            let adjFg = false;
            for (let k = 0; k < 4; k++) {
                const nx = cx + d4x[k];
                const ny = cy + d4y[k];
                if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                    const nr = regionMap[ny * W + nx];
                    if (nr === 0)
                        adjBg = true;
                    else if (nr > 0)
                        adjFg = true;
                }
            }
            if (adjBg && !adjFg) {
                regionMap[i] = 0;
                ubDist[i] = 1;
                queue[qt++] = i;
            }
        }
        while (qh < qt) {
            const cur = queue[qh++];
            const cd = ubDist[cur];
            if (cd >= 8)
                continue;
            const cy = (cur / W) | 0;
            const cx = cur - cy * W;
            for (let k = 0; k < 4; k++) {
                const nx = cx + d4x[k];
                const ny = cy + d4y[k];
                if (nx < 0 || nx >= W || ny < 0 || ny >= H)
                    continue;
                const ni = ny * W + nx;
                if (regionMap[ni] !== -1 || !userBarrier[ni] || isInk[ni])
                    continue;
                let adjFg = false;
                for (let m = 0; m < 4; m++) {
                    const mx = nx + d4x[m];
                    const my = ny + d4y[m];
                    if (mx >= 0 && mx < W && my >= 0 && my < H && regionMap[my * W + mx] > 0) {
                        adjFg = true;
                        break;
                    }
                }
                if (!adjFg) {
                    regionMap[ni] = 0;
                    ubDist[ni] = cd + 1;
                    queue[qt++] = ni;
                }
            }
        }
    }
    qh = 0;
    qt = 0;
    for (let pass = 0; pass < 2; pass++) {
        for (let i = 0; i < N; i++) {
            const r = regionMap[i];
            if (r < 0)
                continue;
            if ((pass === 0 && r === 0) || (pass === 1 && r > 0))
                continue;
            const cx = i % W;
            const cy = (i / W) | 0;
            let onBoundary = false;
            for (let k = 0; k < 4; k++) {
                const nx = cx + d4x[k];
                const ny = cy + d4y[k];
                if (nx >= 0 && nx < W && ny >= 0 && ny < H && regionMap[ny * W + nx] === -1) {
                    onBoundary = true;
                    break;
                }
            }
            if (onBoundary)
                queue[qt++] = i;
        }
    }
    while (qh < qt) {
        const cur = queue[qh++];
        const r = regionMap[cur];
        const cy = (cur / W) | 0;
        const cx = cur - cy * W;
        if (cx < Wm1) {
            const ni = cur + 1;
            if (regionMap[ni] === -1) {
                regionMap[ni] = r;
                queue[qt++] = ni;
            }
        }
        if (cx > 0) {
            const ni = cur - 1;
            if (regionMap[ni] === -1) {
                regionMap[ni] = r;
                queue[qt++] = ni;
            }
        }
        if (cy < Hm1) {
            const ni = cur + W;
            if (regionMap[ni] === -1) {
                regionMap[ni] = r;
                queue[qt++] = ni;
            }
        }
        if (cy > 0) {
            const ni = cur - W;
            if (regionMap[ni] === -1) {
                regionMap[ni] = r;
                queue[qt++] = ni;
            }
        }
    }
    for (let i = 0; i < N; i++) {
        if (regionMap[i] < 0)
            regionMap[i] = 0;
    }
    // Step 5: 1-px AA-fringe cleanup (identical order to _accel.c)
    let nFix = 0;
    for (let y = 0; y < H; y++) {
        const row = y * W;
        for (let x = 0; x < W; x++) {
            const i = row + x;
            if (regionMap[i] !== 0 || inkAlpha[i] < 32)
                continue;
            let found = 0;
            for (let k = 0; k < 4; k++) {
                const nx = x + d4x[k];
                const ny = y + d4y[k];
                if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                    const nr = regionMap[ny * W + nx];
                    if (nr > 0) {
                        found = nr;
                        break;
                    }
                }
            }
            if (found > 0)
                queue[nFix++] = i;
        }
    }
    if (nFix > 0) {
        const newR = new Int32Array(nFix);
        for (let idx = 0; idx < nFix; idx++) {
            const i = queue[idx];
            const x = i % W;
            const y = (i / W) | 0;
            let found = 0;
            for (let k = 0; k < 4; k++) {
                const nx = x + d4x[k];
                const ny = y + d4y[k];
                if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                    const nr = regionMap[ny * W + nx];
                    if (nr > 0) {
                        found = nr;
                        break;
                    }
                }
            }
            newR[idx] = found;
        }
        for (let idx = 0; idx < nFix; idx++) {
            if (newR[idx] > 0)
                regionMap[queue[idx]] = newR[idx];
        }
    }
    return { regionMap, edtSqOut, nRegions: nextId };
}
export function computeCoarseFlow(edtA, edtB, W, H, initDx4, initDy4) {
    const W4 = (W + 3) >> 2;
    const H4 = (H + 3) >> 2;
    const W8 = (W4 + 1) >> 1;
    const H8 = (H4 + 1) >> 1;
    const W16 = (W8 + 1) >> 1;
    const H16 = (H8 + 1) >> 1;
    const d4a = new Uint8Array(W4 * H4);
    const d4b = new Uint8Array(W4 * H4);
    for (let y = 0; y < H4; y++) {
        const sy = y << 2 >= H ? H - 1 : y << 2;
        for (let x = 0; x < W4; x++) {
            const sx = x << 2 >= W ? W - 1 : x << 2;
            const va = Math.fround(Math.fround(Math.sqrt(Math.fround(edtA[sy * W + sx]))) + 0.5) | 0;
            const vb = Math.fround(Math.fround(Math.sqrt(Math.fround(edtB[sy * W + sx]))) + 0.5) | 0;
            d4a[y * W4 + x] = va > 48 ? 48 : va;
            d4b[y * W4 + x] = vb > 48 ? 48 : vb;
        }
    }
    const d8a = new Uint8Array(W8 * H8);
    const d8b = new Uint8Array(W8 * H8);
    for (let y = 0; y < H8; y++) {
        const y0 = y << 1;
        const y1 = y0 + 1 < H4 ? y0 + 1 : y0;
        for (let x = 0; x < W8; x++) {
            const x0 = x << 1;
            const x1 = x0 + 1 < W4 ? x0 + 1 : x0;
            d8a[y * W8 + x] = (d4a[y0 * W4 + x0] + d4a[y0 * W4 + x1] + d4a[y1 * W4 + x0] + d4a[y1 * W4 + x1]) >> 2;
            d8b[y * W8 + x] = (d4b[y0 * W4 + x0] + d4b[y0 * W4 + x1] + d4b[y1 * W4 + x0] + d4b[y1 * W4 + x1]) >> 2;
        }
    }
    const d16a = new Uint8Array(W16 * H16);
    const d16b = new Uint8Array(W16 * H16);
    for (let y = 0; y < H16; y++) {
        const y0 = y << 1;
        const y1 = y0 + 1 < H8 ? y0 + 1 : y0;
        for (let x = 0; x < W16; x++) {
            const x0 = x << 1;
            const x1 = x0 + 1 < W8 ? x0 + 1 : x0;
            d16a[y * W16 + x] = (d8a[y0 * W8 + x0] + d8a[y0 * W8 + x1] + d8a[y1 * W8 + x0] + d8a[y1 * W8 + x1]) >> 2;
            d16b[y * W16 + x] = (d8b[y0 * W8 + x0] + d8b[y0 * W8 + x1] + d8b[y1 * W8 + x0] + d8b[y1 * W8 + x1]) >> 2;
        }
    }
    const fx16 = new Int16Array(W16 * H16);
    const fy16 = new Int16Array(W16 * H16);
    const c16x = (initDx4 / 4) | 0;
    const c16y = (initDy4 / 4) | 0;
    for (let y = 0; y < H16; y++) {
        for (let x = 0; x < W16; x++) {
            if (d16a[y * W16 + x] >= 44) {
                fx16[y * W16 + x] = c16x;
                fy16[y * W16 + x] = c16y;
                continue;
            }
            let bestSad = 1000000000;
            let bx = c16x;
            let by = c16y;
            for (let dy = c16y - 6; dy <= c16y + 6; dy++) {
                for (let dx = c16x - 6; dx <= c16x + 6; dx++) {
                    let sad = (Math.abs(dx - c16x) + Math.abs(dy - c16y)) * 2;
                    for (let py = -2; py <= 2; py++) {
                        let ay = y + py;
                        if (ay < 0)
                            ay = 0;
                        if (ay >= H16)
                            ay = H16 - 1;
                        let qy = ay + dy;
                        if (qy < 0)
                            qy = 0;
                        if (qy >= H16)
                            qy = H16 - 1;
                        for (let px = -2; px <= 2; px++) {
                            let ax = x + px;
                            if (ax < 0)
                                ax = 0;
                            if (ax >= W16)
                                ax = W16 - 1;
                            let qx = ax + dx;
                            if (qx < 0)
                                qx = 0;
                            if (qx >= W16)
                                qx = W16 - 1;
                            sad += Math.abs(d16a[ay * W16 + ax] - d16b[qy * W16 + qx]);
                        }
                    }
                    if (sad < bestSad) {
                        bestSad = sad;
                        bx = dx;
                        by = dy;
                    }
                }
            }
            fx16[y * W16 + x] = bx;
            fy16[y * W16 + x] = by;
        }
    }
    const fx8 = new Int16Array(W8 * H8);
    const fy8 = new Int16Array(W8 * H8);
    for (let y = 0; y < H8; y++) {
        const py16 = y >> 1 >= H16 ? H16 - 1 : y >> 1;
        for (let x = 0; x < W8; x++) {
            const px16 = x >> 1 >= W16 ? W16 - 1 : x >> 1;
            const gx = fx16[py16 * W16 + px16] * 2;
            const gy = fy16[py16 * W16 + px16] * 2;
            if (d8a[y * W8 + x] >= 44) {
                fx8[y * W8 + x] = gx;
                fy8[y * W8 + x] = gy;
                continue;
            }
            let bestSad = 1000000000;
            let bx = gx;
            let by = gy;
            for (let dy = gy - 2; dy <= gy + 2; dy++) {
                for (let dx = gx - 2; dx <= gx + 2; dx++) {
                    let sad = (Math.abs(dx - gx) + Math.abs(dy - gy)) * 2;
                    for (let py = -2; py <= 2; py++) {
                        let ay = y + py;
                        if (ay < 0)
                            ay = 0;
                        if (ay >= H8)
                            ay = H8 - 1;
                        let qy = ay + dy;
                        if (qy < 0)
                            qy = 0;
                        if (qy >= H8)
                            qy = H8 - 1;
                        for (let px = -2; px <= 2; px++) {
                            let ax = x + px;
                            if (ax < 0)
                                ax = 0;
                            if (ax >= W8)
                                ax = W8 - 1;
                            let qx = ax + dx;
                            if (qx < 0)
                                qx = 0;
                            if (qx >= W8)
                                qx = W8 - 1;
                            sad += Math.abs(d8a[ay * W8 + ax] - d8b[qy * W8 + qx]);
                        }
                    }
                    if (sad < bestSad) {
                        bestSad = sad;
                        bx = dx;
                        by = dy;
                    }
                }
            }
            fx8[y * W8 + x] = bx;
            fy8[y * W8 + x] = by;
        }
    }
    const fx4 = new Int16Array(W4 * H4);
    const fy4 = new Int16Array(W4 * H4);
    for (let y = 0; y < H4; y++) {
        const py8 = y >> 1 >= H8 ? H8 - 1 : y >> 1;
        for (let x = 0; x < W4; x++) {
            const px8 = x >> 1 >= W8 ? W8 - 1 : x >> 1;
            const gx = fx8[py8 * W8 + px8] * 2;
            const gy = fy8[py8 * W8 + px8] * 2;
            if (d4a[y * W4 + x] >= 44) {
                fx4[y * W4 + x] = gx;
                fy4[y * W4 + x] = gy;
                continue;
            }
            let bestSad = 1000000000;
            let bx = gx;
            let by = gy;
            for (let dy = gy - 2; dy <= gy + 2; dy++) {
                for (let dx = gx - 2; dx <= gx + 2; dx++) {
                    let sad = Math.abs(dx - gx) + Math.abs(dy - gy);
                    for (let py = -1; py <= 1; py++) {
                        let ay = y + py;
                        if (ay < 0)
                            ay = 0;
                        if (ay >= H4)
                            ay = H4 - 1;
                        let qy = ay + dy;
                        if (qy < 0)
                            qy = 0;
                        if (qy >= H4)
                            qy = H4 - 1;
                        for (let px = -1; px <= 1; px++) {
                            let ax = x + px;
                            if (ax < 0)
                                ax = 0;
                            if (ax >= W4)
                                ax = W4 - 1;
                            let qx = ax + dx;
                            if (qx < 0)
                                qx = 0;
                            if (qx >= W4)
                                qx = W4 - 1;
                            sad += Math.abs(d4a[ay * W4 + ax] - d4b[qy * W4 + qx]);
                        }
                    }
                    if (sad < bestSad) {
                        bestSad = sad;
                        bx = dx;
                        by = dy;
                    }
                }
            }
            fx4[y * W4 + x] = bx;
            fy4[y * W4 + x] = by;
        }
    }
    const flowX = new Float32Array(W4 * H4);
    const flowY = new Float32Array(W4 * H4);
    for (let y = 0; y < H4; y++) {
        for (let x = 0; x < W4; x++) {
            let sx = 0;
            let sy = 0;
            let cnt = 0;
            for (let dy = -1; dy <= 1; dy++) {
                const ny = y + dy;
                if (ny < 0 || ny >= H4)
                    continue;
                for (let dx = -1; dx <= 1; dx++) {
                    const nx = x + dx;
                    if (nx < 0 || nx >= W4)
                        continue;
                    sx += fx4[ny * W4 + nx];
                    sy += fy4[ny * W4 + nx];
                    cnt++;
                }
            }
            flowX[y * W4 + x] = Math.fround(sx / cnt);
            flowY[y * W4 + x] = Math.fround(sy / cnt);
        }
    }
    return { flowX, flowY, W4, H4 };
}
export function regionStatsAndRag(regionMap, W, H, nRegions) {
    const area = new Int32Array(nRegions);
    const sumX = new Float64Array(nRegions);
    const sumY = new Float64Array(nRegions);
    const bbox = new Int32Array(nRegions * 4);
    const perim = new Int32Array(nRegions);
    const ragCounts = new Int32Array(nRegions * nRegions);
    for (let r = 0; r < nRegions; r++) {
        bbox[r * 4 + 0] = W;
        bbox[r * 4 + 1] = H;
        bbox[r * 4 + 2] = 0;
        bbox[r * 4 + 3] = 0;
    }
    for (let y = 0; y < H; y++) {
        const row = y * W;
        for (let x = 0; x < W; x++) {
            const r = regionMap[row + x];
            if (r < 0 || r >= nRegions)
                continue;
            area[r]++;
            sumX[r] += x;
            sumY[r] += y;
            if (x < bbox[r * 4 + 0])
                bbox[r * 4 + 0] = x;
            if (y < bbox[r * 4 + 1])
                bbox[r * 4 + 1] = y;
            if (x > bbox[r * 4 + 2])
                bbox[r * 4 + 2] = x;
            if (y > bbox[r * 4 + 3])
                bbox[r * 4 + 3] = y;
            if (x + 1 < W) {
                const r2 = regionMap[row + x + 1];
                if (r2 !== r && r2 >= 0 && r2 < nRegions) {
                    perim[r]++;
                    perim[r2]++;
                    ragCounts[r * nRegions + r2]++;
                    ragCounts[r2 * nRegions + r]++;
                }
            }
            if (y + 1 < H) {
                const r2 = regionMap[row + W + x];
                if (r2 !== r && r2 >= 0 && r2 < nRegions) {
                    perim[r]++;
                    perim[r2]++;
                    ragCounts[r * nRegions + r2]++;
                    ragCounts[r2 * nRegions + r]++;
                }
            }
        }
    }
    return { area, sumX, sumY, bbox, perim, ragCounts };
}
export function warpedOverlap(rmA, rmB, flowX, flowY, W, H, nA, nB) {
    const overlap = new Int32Array(nA * nB);
    const W4 = (W + 3) >> 2;
    const H4 = (H + 3) >> 2;
    for (let y = 0; y < H; y += 2) {
        const y4 = y >> 2 >= H4 ? H4 - 1 : y >> 2;
        for (let x = 0; x < W; x += 2) {
            const r = rmA[y * W + x];
            if (r < 0 || r >= nA)
                continue;
            const x4 = x >> 2 >= W4 ? W4 - 1 : x >> 2;
            const idx4 = y4 * W4 + x4;
            const tx = lroundf(Math.fround(x + Math.fround(flowX[idx4] * 4.0)));
            const ty = lroundf(Math.fround(y + Math.fround(flowY[idx4] * 4.0)));
            if (tx >= 0 && tx < W && ty >= 0 && ty < H) {
                const s = rmB[ty * W + tx];
                if (s >= 0 && s < nB && (r > 0 || s > 0))
                    overlap[r * nB + s]++;
            }
        }
    }
    return overlap;
}
/** Deterministic 4-connected integer Bresenham barrier rasterizer (0-diff Python <-> TS). */
export function rasterizeBarrierStrokes(strokes, W, H) {
    const mask = new Uint8Array(W > 0 && H > 0 ? W * H : 0);
    if (W <= 0 || H <= 0 || !strokes || strokes.length === 0)
        return mask;
    for (const st of strokes) {
        const pts = st.points;
        if (!pts || pts.length === 0)
            continue;
        const valid = [];
        for (let i = 0; i < pts.length; i++) {
            const px = pts[i][0];
            const py = pts[i][1];
            if (!Number.isFinite(px) || !Number.isFinite(py))
                continue;
            valid.push([Math.floor(px + 0.5), Math.floor(py + 0.5)]);
        }
        if (valid.length === 0)
            continue;
        if (valid.length === 1) {
            const [x0, y0] = valid[0];
            if (x0 >= 0 && x0 < W && y0 >= 0 && y0 < H)
                mask[y0 * W + x0] = 1;
            continue;
        }
        for (let i = 0; i < valid.length - 1; i++) {
            const [x0, y0] = valid[i];
            const [x1, y1] = valid[i + 1];
            drawBarrierLine(mask, W, H, x0, y0, x1, y1);
        }
    }
    return mask;
}
function cleanf(x, def, lo, hi) {
    const f = Math.fround(x);
    if (!Number.isFinite(f))
        return Math.fround(def);
    return f < lo ? Math.fround(lo) : f > hi ? Math.fround(hi) : f;
}
function clampf(x, lo, hi) {
    const f = Math.fround(x);
    return f < lo ? Math.fround(lo) : f > hi ? Math.fround(hi) : f;
}
function boxBlurI32PassTs(src, tmp, dst, W, H, rad) {
    if (rad < 1) {
        dst.set(src);
        return;
    }
    for (let y = 0; y < H; y++) {
        const row = y * W;
        let acc = 0;
        let cnt = 0;
        const xInit = rad < W ? rad : W - 1;
        for (let xx = 0; xx <= xInit; xx++) {
            acc += src[row + xx];
            cnt++;
        }
        for (let x = 0; x < W; x++) {
            tmp[row + x] = Math.trunc((acc + (cnt >> 1)) / cnt);
            const rem = x - rad;
            const add = x + rad + 1;
            if (rem >= 0) {
                acc -= src[row + rem];
                cnt--;
            }
            if (add < W) {
                acc += src[row + add];
                cnt++;
            }
        }
    }
    for (let x = 0; x < W; x++) {
        let acc = 0;
        let cnt = 0;
        const yInit = rad < H ? rad : H - 1;
        for (let yy = 0; yy <= yInit; yy++) {
            acc += tmp[yy * W + x];
            cnt++;
        }
        for (let y = 0; y < H; y++) {
            dst[y * W + x] = Math.trunc((acc + (cnt >> 1)) / cnt);
            const rem = y - rad;
            const add = y + rad + 1;
            if (rem >= 0) {
                acc -= tmp[rem * W + x];
                cnt--;
            }
            if (add < H) {
                acc += tmp[add * W + x];
                cnt++;
            }
        }
    }
}
export function computeCelShadowTs(labels, W, H, lightX = -0.70710678, lightY = -0.70710678, widthPxIn = 12.0, softnessIn = 0.15) {
    const N = W > 0 && H > 0 ? W * H : 0;
    const shadowOut = new Uint8Array(N);
    if (N === 0 || labels.length < N)
        return shadowOut;
    const f32 = Math.fround;
    const widthPx = cleanf(widthPxIn, 12.0, 2.0, 48.0);
    const softness = cleanf(softnessIn, 0.15, 0.0, 1.0);
    let lx = cleanf(lightX, -0.70710678, -10.0, 10.0);
    let ly = cleanf(lightY, -0.70710678, -10.0, 10.0);
    const ln = f32(Math.sqrt(f32(f32(lx * lx) + f32(ly * ly))));
    if (ln < f32(1e-4)) {
        lx = f32(-0.70710678);
        ly = f32(-0.70710678);
    }
    else {
        lx = f32(lx / ln);
        ly = f32(ly / ln);
    }
    const bmask = new Uint8Array(N);
    let anyFg = false;
    for (let y = 0; y < H; y++) {
        const row = y * W;
        for (let x = 0; x < W; x++) {
            const i = row + x;
            const lbl = labels[i];
            if (lbl <= 0) {
                bmask[i] = 1;
                continue;
            }
            anyFg = true;
            let isB = 0;
            if (x === 0 || x === W - 1 || y === 0 || y === H - 1)
                isB = 1;
            else if (labels[i - 1] !== lbl ||
                labels[i + 1] !== lbl ||
                labels[i - W] !== lbl ||
                labels[i + W] !== lbl) {
                isB = 1;
            }
            bmask[i] = isB;
        }
    }
    if (!anyFg)
        return shadowOut;
    const dSq = edtSq(bmask, W, H);
    const phiA = new Int32Array(N);
    const phiB = new Int32Array(N);
    const tmpI32 = new Int32Array(N);
    const locMax = new Int32Array(N);
    const maxD = f32(widthPx * f32(1.6));
    for (let i = 0; i < N; i++) {
        if (labels[i] <= 0) {
            phiA[i] = 0;
        }
        else {
            let d = f32(Math.sqrt(f32(dSq[i])));
            if (d > maxD)
                d = maxD;
            phiA[i] = Math.floor(f32(f32(d * f32(256.0)) + f32(0.5))) | 0;
        }
    }
    let rSm = Math.floor(f32(f32(widthPx * f32(0.4)) + f32(0.5))) | 0;
    if (rSm < 2)
        rSm = 2;
    if (rSm > 10)
        rSm = 10;
    boxBlurI32PassTs(phiA, tmpI32, phiB, W, H, rSm);
    boxBlurI32PassTs(phiB, tmpI32, phiA, W, H, rSm);
    let rLoc = Math.floor(f32(widthPx + f32(0.5))) | 0;
    if (rLoc < 4)
        rLoc = 4;
    if (rLoc > 18)
        rLoc = 18;
    const maxDim = W > H ? W : H;
    const dqPos = new Int32Array(maxDim);
    const dqVal = new Int32Array(maxDim);
    for (let y = 0; y < H; y++) {
        const row = y * W;
        let qh = 0;
        let qt = 0;
        let prevLbl = 0;
        for (let x = 0; x < W; x++) {
            const i = row + x;
            const lbl = labels[i];
            if (lbl <= 0) {
                tmpI32[i] = 0;
                qh = qt = 0;
                prevLbl = 0;
                continue;
            }
            if (lbl !== prevLbl) {
                qh = qt = 0;
                prevLbl = lbl;
            }
            const v = dSq[i];
            while (qh < qt && x - dqPos[qh] > rLoc)
                qh++;
            while (qh < qt && dqVal[qt - 1] <= v)
                qt--;
            dqPos[qt] = x;
            dqVal[qt] = v;
            qt++;
            tmpI32[i] = dqVal[qh];
        }
        qh = qt = 0;
        prevLbl = 0;
        for (let x = W - 1; x >= 0; x--) {
            const i = row + x;
            const lbl = labels[i];
            if (lbl <= 0) {
                qh = qt = 0;
                prevLbl = 0;
                continue;
            }
            if (lbl !== prevLbl) {
                qh = qt = 0;
                prevLbl = lbl;
            }
            const v = dSq[i];
            while (qh < qt && dqPos[qh] - x > rLoc)
                qh++;
            while (qh < qt && dqVal[qt - 1] <= v)
                qt--;
            dqPos[qt] = x;
            dqVal[qt] = v;
            qt++;
            if (dqVal[qh] > tmpI32[i])
                tmpI32[i] = dqVal[qh];
        }
    }
    for (let x = 0; x < W; x++) {
        let qh = 0;
        let qt = 0;
        let prevLbl = 0;
        for (let y = 0; y < H; y++) {
            const i = y * W + x;
            const lbl = labels[i];
            if (lbl <= 0) {
                locMax[i] = 0;
                qh = qt = 0;
                prevLbl = 0;
                continue;
            }
            if (lbl !== prevLbl) {
                qh = qt = 0;
                prevLbl = lbl;
            }
            const v = tmpI32[i];
            while (qh < qt && y - dqPos[qh] > rLoc)
                qh++;
            while (qh < qt && dqVal[qt - 1] <= v)
                qt--;
            dqPos[qt] = y;
            dqVal[qt] = v;
            qt++;
            locMax[i] = dqVal[qh];
        }
        qh = qt = 0;
        prevLbl = 0;
        for (let y = H - 1; y >= 0; y--) {
            const i = y * W + x;
            const lbl = labels[i];
            if (lbl <= 0) {
                qh = qt = 0;
                prevLbl = 0;
                continue;
            }
            if (lbl !== prevLbl) {
                qh = qt = 0;
                prevLbl = lbl;
            }
            const v = tmpI32[i];
            while (qh < qt && dqPos[qh] - y > rLoc)
                qh++;
            while (qh < qt && dqVal[qt - 1] <= v)
                qt--;
            dqPos[qt] = y;
            dqVal[qt] = v;
            qt++;
            if (dqVal[qh] > locMax[i])
                locMax[i] = dqVal[qh];
        }
    }
    const l3x = f32(lx * f32(0.8660254));
    const l3y = f32(ly * f32(0.8660254));
    const l3z = f32(0.5);
    const thresh = f32(0.36);
    const eps = f32(f32(0.015) + f32(f32(0.14) * softness));
    const inv2Eps = f32(f32(1.0) / f32(f32(2.0) * eps));
    const wCap = f32(widthPx * f32(1.45));
    for (let y = 0; y < H; y++) {
        const row = y * W;
        const ym = y > 0 ? y - 1 : 0;
        const yp = y + 1 < H ? y + 1 : H - 1;
        for (let x = 0; x < W; x++) {
            const i = row + x;
            if (labels[i] <= 0) {
                shadowOut[i] = 0;
                continue;
            }
            const xm = x > 0 ? x - 1 : 0;
            const xp = x + 1 < W ? x + 1 : W - 1;
            const gx = f32(phiA[row + xp] - phiA[row + xm]);
            const gy = f32(phiA[yp * W + x] - phiA[ym * W + x]);
            const gn = f32(Math.sqrt(f32(f32(gx * gx) + f32(gy * gy))));
            let nx = f32(0.0);
            let ny = f32(0.0);
            if (gn > f32(1e-3)) {
                nx = f32(-gx / gn);
                ny = f32(-gy / gn);
            }
            const localR = f32(Math.sqrt(f32(locMax[i])));
            let rEff = f32(localR * f32(0.95));
            if (rEff < f32(2.5))
                rEff = f32(2.5);
            if (rEff > wCap)
                rEff = wCap;
            const dIn = f32(Math.sqrt(f32(dSq[i])));
            const s = clampf(f32(f32(1.0) - f32(dIn / rEff)), 0.0, 1.0);
            const nzSq = f32(f32(1.0) - f32(s * s));
            const nz = nzSq > f32(0.0) ? f32(Math.sqrt(nzSq)) : f32(0.0);
            const ndotl = f32(f32(f32(f32(nx * s) * l3x) + f32(f32(ny * s) * l3y)) + f32(nz * l3z));
            const u = clampf(f32(f32(f32(thresh - ndotl) + eps) * inv2Eps), 0.0, 1.0);
            const sm = f32(f32(u * u) * f32(f32(3.0) - f32(f32(2.0) * u)));
            const a = Math.floor(f32(f32(sm * f32(255.0)) + f32(0.5))) | 0;
            shadowOut[i] = a < 0 ? 0 : a > 255 ? 255 : a;
        }
    }
    return shadowOut;
}
export function extractKageSenTs(rgba, W, H, inkThreshold = 96, chromaThresh = 42, kageMaskFlags = 7) {
    const validDims = W > 0 && H > 0 && W <= 30000 && H <= 30000 && W * H <= 67108864;
    const N = validDims ? W * H : 0;
    const mainInkAlpha = new Uint8Array(N);
    const wallAlpha = new Uint8Array(N);
    const isWall = new Uint8Array(N);
    const kageType = new Uint8Array(N);
    if (!validDims || rgba.length < N * 4) {
        return { mainInkAlpha, wallAlpha, isWall, kageType };
    }
    let ct = chromaThresh | 0;
    if (ct < 12)
        ct = 12;
    if (ct > 220)
        ct = 220;
    let it = inkThreshold | 0;
    if (it < 8)
        it = 8;
    if (it > 250)
        it = 250;
    const chromaBuf = new Uint8Array(N);
    const blackBuf = new Uint8Array(N);
    const hueBuf = new Uint8Array(N);
    const kageSeed = new Uint8Array(N);
    for (let i = 0; i < N; i++) {
        const a = rgba[i * 4 + 3];
        const invA = 255 - a;
        const r = ((rgba[i * 4 + 0] * a + 255 * invA + 127) / 255) | 0;
        const g = ((rgba[i * 4 + 1] * a + 255 * invA + 127) / 255) | 0;
        const b = ((rgba[i * 4 + 2] * a + 255 * invA + 127) / 255) | 0;
        const cmax = r > g ? (r > b ? r : b) : g > b ? g : b;
        const cmin = r < g ? (r < b ? r : b) : g < b ? g : b;
        const chroma = cmax - cmin;
        const blackDen = 255 - cmax;
        const lum = (77 * r + 150 * g + 29 * b + 128) >> 8;
        let achrom = 255 - lum;
        if (achrom < 0)
            achrom = 0;
        if (achrom > 255)
            achrom = 255;
        chromaBuf[i] = chroma;
        blackBuf[i] = blackDen;
        let rawCh = 0;
        if (chroma >= 12) {
            if (r > g && r >= b)
                rawCh = 1;
            else if (b >= r && b >= g)
                rawCh = 2;
            else
                rawCh = 3;
            hueBuf[i] = rawCh;
        }
        const ch = chroma >= ct ? rawCh : 0;
        const enabled = ch > 0 && (kageMaskFlags & (1 << (ch - 1))) !== 0;
        if (enabled && chroma * 2 >= blackDen) {
            const wa = chroma > achrom ? chroma : achrom;
            kageType[i] = ch;
            kageSeed[i] = 1;
            mainInkAlpha[i] = 0;
            wallAlpha[i] = wa;
            isWall[i] = wa >= it || chroma >= ct + 24 ? 1 : 0;
        }
        else if (enabled && chroma * 2 < blackDen) {
            kageType[i] = 0;
            mainInkAlpha[i] = blackDen;
            wallAlpha[i] = achrom;
            isWall[i] = blackDen >= it || achrom >= it ? 1 : 0;
        }
        else {
            kageType[i] = 0;
            mainInkAlpha[i] = achrom;
            wallAlpha[i] = achrom;
            isWall[i] = achrom >= it ? 1 : 0;
        }
    }
    const d8x = [0, 1, 1, 1, 0, -1, -1, -1];
    const d8y = [-1, -1, 0, 1, 1, 1, 0, -1];
    const ringNext = new Uint8Array(N);
    for (let pass = 0; pass < 2; pass++) {
        ringNext.set(kageSeed);
        for (let y = 0; y < H; y++) {
            const row = y * W;
            for (let x = 0; x < W; x++) {
                const i = row + x;
                if (kageSeed[i])
                    continue;
                const chv = chromaBuf[i];
                if (chv < 12)
                    continue;
                const hch = hueBuf[i];
                if (hch <= 0 || (kageMaskFlags & (1 << (hch - 1))) === 0)
                    continue;
                if (blackBuf[i] > chv * 2)
                    continue;
                let adj = 0;
                for (let k = 0; k < 8; k++) {
                    const nx = x + d8x[k];
                    const ny = y + d8y[k];
                    if (nx >= 0 && nx < W && ny >= 0 && ny < H && kageSeed[ny * W + nx]) {
                        adj = 1;
                        break;
                    }
                }
                if (adj) {
                    mainInkAlpha[i] = 0;
                    ringNext[i] = 1;
                }
            }
        }
        kageSeed.set(ringNext);
    }
    applyRidgeHysteresis(wallAlpha, isWall, W, H, it);
    return { mainInkAlpha, wallAlpha, isWall, kageType };
}
