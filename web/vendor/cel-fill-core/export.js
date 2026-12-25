// Zero-dependency browser & Node exporters for cel-fill:
// PNG encoder (Web CompressionStream deflate + stored fallback), PKZIP writer,
// PackBits-RLE layered Adobe Photoshop (.psd v1) writer (0-diff Python <-> TS),
// transparent flat PNG sequence ZIP, per-color alpha-matte ZIP, OpenRaster (.ora),
// and animated spritesheet + JSON manifest.
import { computeCelShadow } from "./graph.js";
const CRC_TABLE = (() => {
    const t = new Uint32Array(256);
    for (let i = 0; i < 256; i++) {
        let c = i;
        for (let k = 0; k < 8; k++)
            c = (c & 1) ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
        t[i] = c >>> 0;
    }
    return t;
})();
function crc32(data) {
    let c = 0xffffffff;
    for (let i = 0; i < data.length; i++) {
        c = CRC_TABLE[(c ^ data[i]) & 0xff] ^ (c >>> 8);
    }
    return (c ^ 0xffffffff) >>> 0;
}
function adler32(data) {
    let a = 1;
    let b = 0;
    for (let i = 0; i < data.length; i++) {
        a = (a + data[i]) % 65521;
        b = (b + a) % 65521;
    }
    return ((b << 16) | a) >>> 0;
}
function writeU16BE(buf, off, val) {
    buf[off] = (val >>> 8) & 0xff;
    buf[off + 1] = val & 0xff;
}
function writeI16BE(buf, off, val) {
    const v = val & 0xffff;
    buf[off] = (v >>> 8) & 0xff;
    buf[off + 1] = v & 0xff;
}
function writeU32BE(buf, off, val) {
    buf[off] = (val >>> 24) & 0xff;
    buf[off + 1] = (val >>> 16) & 0xff;
    buf[off + 2] = (val >>> 8) & 0xff;
    buf[off + 3] = val & 0xff;
}
function writeI32BE(buf, off, val) {
    buf[off] = (val >>> 24) & 0xff;
    buf[off + 1] = (val >>> 16) & 0xff;
    buf[off + 2] = (val >>> 8) & 0xff;
    buf[off + 3] = val & 0xff;
}
function concatBytes(parts) {
    let total = 0;
    for (const p of parts)
        total += p.byteLength;
    const out = new Uint8Array(total);
    let off = 0;
    for (const p of parts) {
        out.set(p, off);
        off += p.byteLength;
    }
    return out;
}
function asciiBytes(s) {
    const out = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++)
        out[i] = s.charCodeAt(i) & 0x7f;
    return out;
}
function writeU16LE(buf, off, val) {
    buf[off] = val & 0xff;
    buf[off + 1] = (val >>> 8) & 0xff;
}
function writeU32LE(buf, off, val) {
    buf[off] = val & 0xff;
    buf[off + 1] = (val >>> 8) & 0xff;
    buf[off + 2] = (val >>> 16) & 0xff;
    buf[off + 3] = (val >>> 24) & 0xff;
}
function zlibStored(raw) {
    const maxBlock = 65535;
    const nBlocks = Math.max(1, Math.ceil(raw.length / maxBlock));
    const out = new Uint8Array(2 + raw.length + nBlocks * 5 + 4);
    out[0] = 0x78;
    out[1] = 0x01;
    let pos = 2;
    let src = 0;
    for (let b = 0; b < nBlocks; b++) {
        const len = Math.min(maxBlock, raw.length - src);
        const isFinal = b === nBlocks - 1 ? 1 : 0;
        out[pos++] = isFinal;
        out[pos++] = len & 0xff;
        out[pos++] = (len >>> 8) & 0xff;
        const nlen = (~len) & 0xffff;
        out[pos++] = nlen & 0xff;
        out[pos++] = (nlen >>> 8) & 0xff;
        out.set(raw.subarray(src, src + len), pos);
        pos += len;
        src += len;
    }
    writeU32BE(out, pos, adler32(raw));
    return out;
}
async function zlibDeflate(raw) {
    if (typeof CompressionStream === "undefined") {
        return zlibStored(raw);
    }
    const cs = new CompressionStream("deflate");
    const writer = cs.writable.getWriter();
    const copy = new Uint8Array(raw.byteLength);
    copy.set(raw);
    const writePromise = writer.write(copy).then(() => writer.close());
    const chunks = [];
    let total = 0;
    const reader = cs.readable.getReader();
    while (true) {
        const { done, value } = await reader.read();
        if (done)
            break;
        chunks.push(value);
        total += value.byteLength;
    }
    await writePromise;
    const out = new Uint8Array(total);
    let off = 0;
    for (const ch of chunks) {
        out.set(ch, off);
        off += ch.byteLength;
    }
    return out;
}
function pngChunk(type, data) {
    const out = new Uint8Array(12 + data.length);
    writeU32BE(out, 0, data.length);
    out[4] = type.charCodeAt(0);
    out[5] = type.charCodeAt(1);
    out[6] = type.charCodeAt(2);
    out[7] = type.charCodeAt(3);
    out.set(data, 8);
    writeU32BE(out, 8 + data.length, crc32(out.subarray(4, 8 + data.length)));
    return out;
}
export async function encodePngRgba(rgba, width, height) {
    const stride = width * 4;
    const raw = new Uint8Array((stride + 1) * height);
    for (let y = 0; y < height; y++) {
        const dstOff = y * (stride + 1);
        raw[dstOff] = 0; // filter None
        raw.set(rgba.subarray(y * stride, y * stride + stride), dstOff + 1);
    }
    const compressed = await zlibDeflate(raw);
    const ihdr = new Uint8Array(13);
    writeU32BE(ihdr, 0, width);
    writeU32BE(ihdr, 4, height);
    ihdr[8] = 8; // bit depth
    ihdr[9] = 6; // RGBA
    ihdr[10] = 0;
    ihdr[11] = 0;
    ihdr[12] = 0;
    const sig = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);
    const cIhdr = pngChunk("IHDR", ihdr);
    const cIdat = pngChunk("IDAT", compressed);
    const cIend = pngChunk("IEND", new Uint8Array(0));
    const out = new Uint8Array(sig.length + cIhdr.length + cIdat.length + cIend.length);
    let off = 0;
    for (const part of [sig, cIhdr, cIdat, cIend]) {
        out.set(part, off);
        off += part.length;
    }
    return out;
}
const UTF8_ENC = new TextEncoder();
export function buildZip(entries) {
    const locals = [];
    const centrals = [];
    let offset = 0;
    for (const entry of entries) {
        const nameBytes = UTF8_ENC.encode(entry.name);
        const crc = crc32(entry.data);
        const sz = entry.data.length;
        const local = new Uint8Array(30 + nameBytes.length + sz);
        writeU32LE(local, 0, 0x04034b50);
        writeU16LE(local, 4, 20);
        writeU16LE(local, 6, 0x0800); // UTF-8
        writeU16LE(local, 8, 0); // Store (required for .ora mimetype; PNGs are already deflated)
        writeU16LE(local, 10, 0);
        writeU16LE(local, 12, 0);
        writeU32LE(local, 14, crc);
        writeU32LE(local, 18, sz);
        writeU32LE(local, 22, sz);
        writeU16LE(local, 26, nameBytes.length);
        writeU16LE(local, 28, 0);
        local.set(nameBytes, 30);
        local.set(entry.data, 30 + nameBytes.length);
        locals.push(local);
        const central = new Uint8Array(46 + nameBytes.length);
        writeU32LE(central, 0, 0x02014b50);
        writeU16LE(central, 4, 20);
        writeU16LE(central, 6, 20);
        writeU16LE(central, 8, 0x0800);
        writeU16LE(central, 10, 0);
        writeU16LE(central, 12, 0);
        writeU16LE(central, 14, 0);
        writeU32LE(central, 16, crc);
        writeU32LE(central, 20, sz);
        writeU32LE(central, 24, sz);
        writeU16LE(central, 28, nameBytes.length);
        writeU16LE(central, 30, 0);
        writeU16LE(central, 32, 0);
        writeU16LE(central, 34, 0);
        writeU16LE(central, 36, 0);
        writeU32LE(central, 38, 0);
        writeU32LE(central, 42, offset);
        central.set(nameBytes, 46);
        centrals.push(central);
        offset += local.length;
    }
    let cdSize = 0;
    for (const c of centrals)
        cdSize += c.length;
    const eocd = new Uint8Array(22);
    writeU32LE(eocd, 0, 0x06054b50);
    writeU16LE(eocd, 4, 0);
    writeU16LE(eocd, 6, 0);
    writeU16LE(eocd, 8, entries.length);
    writeU16LE(eocd, 10, entries.length);
    writeU32LE(eocd, 12, cdSize);
    writeU32LE(eocd, 16, offset);
    writeU16LE(eocd, 20, 0);
    const total = offset + cdSize + eocd.length;
    const out = new Uint8Array(total);
    let pos = 0;
    for (const l of locals) {
        out.set(l, pos);
        pos += l.length;
    }
    for (const c of centrals) {
        out.set(c, pos);
        pos += c.length;
    }
    out.set(eocd, pos);
    return out;
}
export function hexToRgb(hex) {
    const s = hex.trim().replace(/^#/, "");
    if (s.length === 3) {
        const r = parseInt(s[0] + s[0], 16);
        const g = parseInt(s[1] + s[1], 16);
        const b = parseInt(s[2] + s[2], 16);
        return [Number.isNaN(r) ? 0 : r, Number.isNaN(g) ? 0 : g, Number.isNaN(b) ? 0 : b];
    }
    const r = parseInt(s.slice(0, 2), 16);
    const g = parseInt(s.slice(2, 4), 16);
    const b = parseInt(s.slice(4, 6), 16);
    return [Number.isNaN(r) ? 0 : r, Number.isNaN(g) ? 0 : g, Number.isNaN(b) ? 0 : b];
}
function buildPaletteLookup(palette) {
    const m = new Map();
    for (const sw of palette)
        m.set(sw.id, hexToRgb(sw.hex));
    return m;
}
function pad4(n) {
    return String(n).padStart(4, "0");
}
function slugify(s) {
    return s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "swatch";
}
function xmlEscape(s) {
    return s
        .replace(/&/g, "&amp;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&apos;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}
function clampOpacity(val, def = 0.42) {
    const v = val === undefined ? def : val;
    if (!Number.isFinite(v))
        return 0.0;
    return v < 0.0 ? 0.0 : v > 1.0 ? 1.0 : v;
}
export function rasterizeFlatRgba(labels, palLookup) {
    const n = labels.length;
    const rgba = new Uint8Array(n * 4);
    for (let i = 0; i < n; i++) {
        const lbl = labels[i];
        if (lbl <= 0)
            continue;
        const rgb = palLookup.get(lbl);
        if (!rgb)
            continue;
        const off = i * 4;
        rgba[off] = rgb[0];
        rgba[off + 1] = rgb[1];
        rgba[off + 2] = rgb[2];
        rgba[off + 3] = 255;
    }
    return rgba;
}
export function rasterizeShadowLayerRgba(shadowAlpha, tintHex = "#584c7a") {
    const n = shadowAlpha.length;
    const rgba = new Uint8Array(n * 4);
    const [tr, tg, tb] = hexToRgb(tintHex);
    for (let i = 0; i < n; i++) {
        const sa = shadowAlpha[i];
        if (sa === 0)
            continue;
        const off = i * 4;
        rgba[off] = tr;
        rgba[off + 1] = tg;
        rgba[off + 2] = tb;
        rgba[off + 3] = sa;
    }
    return rgba;
}
export function rasterizeCompositedRgba(labels, inkAlpha, palLookup, transparentBg, shadowAlpha, shadowTintHex = "#584c7a", shadowOpacity = 0.42) {
    const n = labels.length;
    const rgba = new Uint8Array(n * 4);
    const op = clampOpacity(shadowOpacity);
    const useShadow = shadowAlpha != null && shadowAlpha.length >= n && op > 0.0;
    const [tr, tg, tb] = useShadow ? hexToRgb(shadowTintHex) : [0, 0, 0];
    for (let i = 0; i < n; i++) {
        const lbl = labels[i];
        const ia = inkAlpha[i];
        const off = i * 4;
        const rgb = lbl > 0 ? palLookup.get(lbl) : undefined;
        if (rgb) {
            let fr = rgb[0];
            let fg = rgb[1];
            let fb = rgb[2];
            if (useShadow) {
                const sa = shadowAlpha[i];
                if (sa > 0) {
                    const m = (sa / 255.0) * op;
                    const invM = 1.0 - m;
                    fr = fr * invM + ((fr * tr) / 255.0) * m;
                    fg = fg * invM + ((fg * tg) / 255.0) * m;
                    fb = fb * invM + ((fb * tb) / 255.0) * m;
                }
            }
            const a = ia / 255.0;
            const inv = 1.0 - a;
            const rr = Math.floor(fr * inv + 18.0 * a + 0.5);
            const gg = Math.floor(fg * inv + 18.0 * a + 0.5);
            const bb = Math.floor(fb * inv + 18.0 * a + 0.5);
            rgba[off] = rr < 0 ? 0 : rr > 255 ? 255 : rr;
            rgba[off + 1] = gg < 0 ? 0 : gg > 255 ? 255 : gg;
            rgba[off + 2] = bb < 0 ? 0 : bb > 255 ? 255 : bb;
            rgba[off + 3] = 255;
        }
        else if (transparentBg) {
            if (ia > 0) {
                rgba[off] = 18;
                rgba[off + 1] = 18;
                rgba[off + 2] = 24;
                rgba[off + 3] = ia;
            }
        }
        else {
            const a = ia / 255.0;
            const inv = 1.0 - a;
            const v = Math.floor(255.0 * inv + 18.0 * a + 0.5);
            const vc = v < 0 ? 0 : v > 255 ? 255 : v;
            rgba[off] = vc;
            rgba[off + 1] = vc;
            rgba[off + 2] = vc;
            rgba[off + 3] = 255;
        }
    }
    return rgba;
}
function maybeShadowAlpha(labels, W, H, celShadow) {
    if (!celShadow || !celShadow.enabled)
        return null;
    return computeCelShadow(labels, W, H, {
        lightX: celShadow.lightX ?? -0.70710678,
        lightY: celShadow.lightY ?? -0.70710678,
        widthPx: celShadow.widthPx ?? 12.0,
        softness: celShadow.softness ?? 0.15,
        backend: celShadow.backend ?? "auto",
    });
}
function packbitsEncodeRow(row, start, len) {
    const out = [];
    let i = 0;
    while (i < len) {
        const b0 = row[start + i];
        let runLen = 1;
        while (i + runLen < len && runLen < 128 && row[start + i + runLen] === b0) {
            runLen++;
        }
        if (runLen >= 3) {
            out.push((257 - runLen) & 0xff);
            out.push(b0);
            i += runLen;
        }
        else {
            const litStart = i;
            let litLen = 0;
            while (i < len && litLen < 128) {
                if (i + 2 < len &&
                    row[start + i] === row[start + i + 1] &&
                    row[start + i] === row[start + i + 2]) {
                    break;
                }
                i++;
                litLen++;
            }
            out.push(litLen - 1);
            for (let k = 0; k < litLen; k++)
                out.push(row[start + litStart + k]);
        }
    }
    return Uint8Array.from(out);
}
function psdPascalNamePadded4(name) {
    // Iterate Unicode code points (matching Python `for ch in name`) so non-BMP emoji emit identical '?' bytes!
    const bytes = [];
    for (const ch of name) {
        if (bytes.length >= 255)
            break;
        const cp = ch.codePointAt(0);
        bytes.push(cp < 128 ? cp : 63);
    }
    const len = bytes.length;
    const rawLen = 1 + len;
    const pad = (4 - (rawLen % 4)) % 4;
    const out = new Uint8Array(rawLen + pad);
    out[0] = len;
    for (let i = 0; i < len; i++)
        out[1 + i] = bytes[i];
    return out;
}
function psdLuniBlock(name) {
    const cu = name.length;
    const rawPayloadLen = 4 + cu * 2;
    const pad = (4 - (rawPayloadLen % 4)) % 4;
    const payloadLen = rawPayloadLen + pad;
    const out = new Uint8Array(12 + payloadLen);
    out.set(asciiBytes("8BIMluni"), 0);
    writeU32BE(out, 8, payloadLen);
    writeU32BE(out, 12, cu);
    for (let i = 0; i < cu; i++) {
        writeU16BE(out, 16 + i * 2, name.charCodeAt(i));
    }
    return out;
}
function psdEncodeMaskedLayerChannels(W, H, getAlpha, rgb) {
    let minX = W;
    let minY = H;
    let maxX = -1;
    let maxY = -1;
    for (let y = 0; y < H; y++) {
        const rowOff = y * W;
        for (let x = 0; x < W; x++) {
            if (getAlpha(rowOff + x) > 0) {
                if (x < minX)
                    minX = x;
                if (x > maxX)
                    maxX = x;
                if (y < minY)
                    minY = y;
                if (y > maxY)
                    maxY = y;
            }
        }
    }
    if (maxX < minX) {
        return {
            rect: [0, 0, 0, 0],
            chDatas: [
                new Uint8Array([0, 0]),
                new Uint8Array([0, 0]),
                new Uint8Array([0, 0]),
                new Uint8Array([0, 0]),
            ],
        };
    }
    const top = minY;
    const left = minX;
    const bottom = maxY + 1;
    const right = maxX + 1;
    const bw = right - left;
    const bh = bottom - top;
    const rowBuf = new Uint8Array(bw);
    const hdr = new Uint8Array(2);
    writeU16BE(hdr, 0, 1);
    const encodePlane = (chVal) => {
        const lengths = new Uint8Array(bh * 2);
        const chunks = [];
        for (let y = 0; y < bh; y++) {
            const rowOff = (top + y) * W + left;
            if (chVal === null) {
                for (let x = 0; x < bw; x++)
                    rowBuf[x] = getAlpha(rowOff + x);
            }
            else {
                for (let x = 0; x < bw; x++)
                    rowBuf[x] = getAlpha(rowOff + x) > 0 ? chVal : 0;
            }
            const enc = packbitsEncodeRow(rowBuf, 0, bw);
            chunks.push(enc);
            writeU16BE(lengths, y * 2, enc.byteLength);
        }
        return concatBytes([hdr, lengths, ...chunks]);
    };
    return {
        rect: [top, left, bottom, right],
        chDatas: [encodePlane(null), encodePlane(rgb[0]), encodePlane(rgb[1]), encodePlane(rgb[2])],
    };
}
/**
 * Zero-dependency PackBits-RLE layered Adobe Photoshop (.psd v1) writer.
 * Streams one layer at a time (zero per-layer RGBA frame allocations).
 * Byte-for-byte identical to Python export_layered_psd().
 */
export function exportLayeredPsd(cache, result, palette, frameIdx = 0, celShadow) {
    const t = Math.max(0, Math.min(cache.frames.length - 1, frameIdx));
    const W = cache.width;
    const H = cache.height;
    if (W <= 0 || H <= 0 || W > 30000 || H > 30000) {
        throw new RangeError(`PSD v1 dimensions must be within 1..30000, got ${W}x${H}`);
    }
    const N = W * H;
    const pal = buildPaletteLookup(palette);
    const labels = result.renderFrame(t);
    const inkAlpha = cache.frames[t].inkAlpha;
    const shadowAlpha = maybeShadowAlpha(labels, W, H, celShadow);
    const usedIds = new Set();
    for (let i = 0; i < N; i++) {
        if (labels[i] > 0)
            usedIds.add(labels[i]);
    }
    const activeSwatches = palette.filter((sw) => usedIds.has(sw.id));
    // Bottom-to-top layer stack (Photoshop displays last record at top)
    const layers = [];
    for (let si = activeSwatches.length - 1; si >= 0; si--) {
        const sw = activeSwatches[si];
        const swId = sw.id;
        layers.push({
            name: sw.name,
            getAlpha: (idx) => (labels[idx] === swId ? 255 : 0),
            rgb: pal.get(swId),
            blendKey: "norm",
            opacity: 255,
        });
    }
    if (shadowAlpha && celShadow) {
        const opNorm = clampOpacity(celShadow.opacity, 0.42);
        const shOp = Math.min(255, Math.max(0, Math.floor(opNorm * 255.0 + 0.5)));
        layers.push({
            name: "Cel Shadows",
            getAlpha: (idx) => shadowAlpha[idx],
            rgb: hexToRgb(celShadow.tintHex ?? "#584c7a"),
            blendKey: "mul ",
            opacity: shOp,
        });
    }
    layers.push({
        name: "Line Art",
        getAlpha: (idx) => inkAlpha[idx],
        rgb: [18, 18, 24],
        blendKey: "norm",
        opacity: 255,
    });
    if (layers.length > 32767) {
        throw new RangeError(`PSD v1 layer count (${layers.length}) exceeds int16 maximum (32767)`);
    }
    const chanIds = [-1, 0, 1, 2];
    const recordParts = [];
    const channelParts = [];
    for (const lyr of layers) {
        const { rect, chDatas } = psdEncodeMaskedLayerChannels(W, H, lyr.getAlpha, lyr.rgb);
        const [top, left, bottom, right] = rect;
        const maskAndRange = new Uint8Array(8);
        const pascal = psdPascalNamePadded4(lyr.name);
        const luni = psdLuniBlock(lyr.name);
        const extra = concatBytes([maskAndRange, pascal, luni]);
        const recHead = new Uint8Array(18 + 24 + 12 + 4);
        writeI32BE(recHead, 0, top);
        writeI32BE(recHead, 4, left);
        writeI32BE(recHead, 8, bottom);
        writeI32BE(recHead, 12, right);
        writeU16BE(recHead, 16, 4);
        for (let c = 0; c < 4; c++) {
            writeI16BE(recHead, 18 + c * 6, chanIds[c]);
            writeU32BE(recHead, 18 + c * 6 + 2, chDatas[c].byteLength);
        }
        recHead.set(asciiBytes("8BIM"), 42);
        recHead.set(asciiBytes(lyr.blendKey), 46);
        recHead[50] = lyr.opacity & 0xff;
        recHead[51] = 0;
        recHead[52] = 0;
        recHead[53] = 0;
        writeU32BE(recHead, 54, extra.byteLength);
        recordParts.push(recHead, extra);
        for (const cd of chDatas)
            channelParts.push(cd);
    }
    const countBuf = new Uint8Array(2);
    writeI16BE(countBuf, 0, -layers.length);
    const rawLayerInfo = concatBytes([countBuf, ...recordParts, ...channelParts]);
    const layerInfoBody = rawLayerInfo.byteLength % 2 === 1 ? concatBytes([rawLayerInfo, new Uint8Array([0])]) : rawLayerInfo;
    const layerInfoLenBuf = new Uint8Array(4);
    writeU32BE(layerInfoLenBuf, 0, layerInfoBody.byteLength);
    const globalMaskBuf = new Uint8Array(4);
    const layerAndMask = concatBytes([layerInfoLenBuf, layerInfoBody, globalMaskBuf]);
    const layerAndMaskLenBuf = new Uint8Array(4);
    writeU32BE(layerAndMaskLenBuf, 0, layerAndMask.byteLength);
    // Merged Composite RGBA (PackBits-RLE, planar R, G, B, A)
    const merged = rasterizeCompositedRgba(labels, inkAlpha, pal, true, shadowAlpha, celShadow?.tintHex ?? "#584c7a", celShadow?.opacity ?? 0.42);
    const mergedRowBuf = new Uint8Array(W);
    const mergedLengths = new Uint8Array(4 * H * 2);
    const mergedChunks = [];
    let rowIdx = 0;
    for (let c = 0; c < 4; c++) {
        for (let y = 0; y < H; y++) {
            const base = y * W * 4 + c;
            for (let x = 0; x < W; x++)
                mergedRowBuf[x] = merged[base + x * 4];
            const enc = packbitsEncodeRow(mergedRowBuf, 0, W);
            mergedChunks.push(enc);
            writeU16BE(mergedLengths, rowIdx * 2, enc.byteLength);
            rowIdx++;
        }
    }
    const compHdr = new Uint8Array(2);
    writeU16BE(compHdr, 0, 1);
    const imageData = concatBytes([compHdr, mergedLengths, ...mergedChunks]);
    // Header (26 bytes)
    const header = new Uint8Array(26);
    header.set(asciiBytes("8BPS"), 0);
    writeU16BE(header, 4, 1);
    writeU16BE(header, 12, 4); // RGBA
    writeU32BE(header, 14, H);
    writeU32BE(header, 18, W);
    writeU16BE(header, 22, 8);
    writeU16BE(header, 24, 3); // RGB
    const colorMode = new Uint8Array(4);
    // Image Resources (72 DPI 0x03ED)
    const resBlock = new Uint8Array(28);
    resBlock.set(asciiBytes("8BIM"), 0);
    writeU16BE(resBlock, 4, 0x03ed);
    resBlock[6] = 0;
    resBlock[7] = 0;
    writeU32BE(resBlock, 8, 16);
    writeU32BE(resBlock, 12, 72 << 16);
    writeU16BE(resBlock, 16, 1);
    writeU16BE(resBlock, 18, 1);
    writeU32BE(resBlock, 20, 72 << 16);
    writeU16BE(resBlock, 24, 1);
    writeU16BE(resBlock, 26, 1);
    const resLen = new Uint8Array(4);
    writeU32BE(resLen, 0, resBlock.byteLength);
    return concatBytes([header, colorMode, resLen, resBlock, layerAndMaskLenBuf, layerAndMask, imageData]);
}
export function exportPsdSequenceZip(cache, result, palette, celShadow) {
    const entries = [];
    for (let t = 0; t < cache.frames.length; t++) {
        const psd = exportLayeredPsd(cache, result, palette, t, celShadow);
        entries.push({ name: `frame_${pad4(t + 1)}.psd`, data: psd });
    }
    const meta = {
        width: cache.width,
        height: cache.height,
        frames: cache.frames.length,
        format: "psd",
        palette,
    };
    if (celShadow?.enabled) {
        meta.celShadow = {
            lightX: celShadow.lightX ?? -0.70710678,
            lightY: celShadow.lightY ?? -0.70710678,
            widthPx: celShadow.widthPx ?? 12.0,
            softness: celShadow.softness ?? 0.15,
            opacity: celShadow.opacity ?? 0.42,
            tintHex: celShadow.tintHex ?? "#584c7a",
        };
    }
    entries.push({ name: "palette.json", data: UTF8_ENC.encode(JSON.stringify(meta, null, 2) + "\n") });
    return buildZip(entries);
}
export async function exportFlatPngSequenceZip(cache, result, palette, includeComposite = false, celShadow) {
    const pal = buildPaletteLookup(palette);
    const entries = [];
    for (let t = 0; t < cache.frames.length; t++) {
        const labels = result.renderFrame(t);
        const sh = maybeShadowAlpha(labels, cache.width, cache.height, celShadow);
        const rgba = includeComposite
            ? rasterizeCompositedRgba(labels, cache.frames[t].inkAlpha, pal, true, sh, celShadow?.tintHex ?? "#584c7a", celShadow?.opacity ?? 0.42)
            : rasterizeFlatRgba(labels, pal);
        const png = await encodePngRgba(rgba, cache.width, cache.height);
        entries.push({ name: `flat_${pad4(t + 1)}.png`, data: png });
        if (sh && celShadow) {
            const shRgba = rasterizeShadowLayerRgba(sh, celShadow.tintHex ?? "#584c7a");
            entries.push({ name: `shadows/shadow_${pad4(t + 1)}.png`, data: await encodePngRgba(shRgba, cache.width, cache.height) });
        }
    }
    const meta = {
        width: cache.width,
        height: cache.height,
        frames: cache.frames.length,
        celShadowEnabled: Boolean(celShadow?.enabled),
        palette,
    };
    entries.push({ name: "palette.json", data: UTF8_ENC.encode(JSON.stringify(meta, null, 2) + "\n") });
    return buildZip(entries);
}
export async function exportColorMattesZip(cache, result, palette) {
    const usedIds = new Set();
    for (const rl of result.regionLabels) {
        for (let i = 0; i < rl.length; i++) {
            if (rl[i] > 0)
                usedIds.add(rl[i]);
        }
    }
    const activeSwatches = palette.filter((sw) => usedIds.has(sw.id));
    const entries = [];
    const N = cache.width * cache.height;
    for (let t = 0; t < cache.frames.length; t++) {
        const labels = result.renderFrame(t);
        for (const sw of activeSwatches) {
            const rgba = new Uint8Array(N * 4);
            for (let i = 0; i < N; i++) {
                if (labels[i] === sw.id) {
                    const off = i * 4;
                    rgba[off] = 255;
                    rgba[off + 1] = 255;
                    rgba[off + 2] = 255;
                    rgba[off + 3] = 255;
                }
            }
            const png = await encodePngRgba(rgba, cache.width, cache.height);
            entries.push({
                name: `mattes/${sw.id}_${slugify(sw.name)}/matte_${pad4(t + 1)}.png`,
                data: png,
            });
        }
    }
    entries.push({
        name: "mattes/palette.json",
        data: UTF8_ENC.encode(JSON.stringify({ width: cache.width, height: cache.height, swatches: activeSwatches }, null, 2) + "\n"),
    });
    return buildZip(entries);
}
function downsampleRgba(src, sw, sh, maxDim) {
    const scale = Math.min(1.0, maxDim / Math.max(sw, sh));
    const dw = Math.max(1, Math.round(sw * scale));
    const dh = Math.max(1, Math.round(sh * scale));
    const dst = new Uint8Array(dw * dh * 4);
    for (let y = 0; y < dh; y++) {
        const sy = Math.min(sh - 1, Math.floor((y + 0.5) / scale));
        for (let x = 0; x < dw; x++) {
            const sx = Math.min(sw - 1, Math.floor((x + 0.5) / scale));
            const si = (sy * sw + sx) * 4;
            const di = (y * dw + x) * 4;
            dst[di] = src[si];
            dst[di + 1] = src[si + 1];
            dst[di + 2] = src[si + 2];
            dst[di + 3] = src[si + 3];
        }
    }
    return { rgba: dst, w: dw, h: dh };
}
export async function exportLayeredOra(cache, result, palette, frameIdx = 0, celShadow) {
    const t = Math.max(0, Math.min(cache.frames.length - 1, frameIdx));
    const W = cache.width;
    const H = cache.height;
    const N = W * H;
    const pal = buildPaletteLookup(palette);
    const labels = result.renderFrame(t);
    const inkAlpha = cache.frames[t].inkAlpha;
    const sh = maybeShadowAlpha(labels, W, H, celShadow);
    const entries = [
        // OpenRaster spec: entry 0 MUST be uncompressed 'mimetype'
        { name: "mimetype", data: UTF8_ENC.encode("image/openraster") },
    ];
    // Transparent line-art layer
    const lineRgba = new Uint8Array(N * 4);
    for (let i = 0; i < N; i++) {
        const off = i * 4;
        lineRgba[off] = 18;
        lineRgba[off + 1] = 18;
        lineRgba[off + 2] = 24;
        lineRgba[off + 3] = inkAlpha[i];
    }
    entries.push({ name: "data/lineart.png", data: await encodePngRgba(lineRgba, W, H) });
    const layerXml = [
        '    <layer name="Line Art" src="data/lineart.png" x="0" y="0" opacity="1.0" visibility="visible" composite-op="svg:src-over" />',
    ];
    if (sh && celShadow) {
        const shRgba = rasterizeShadowLayerRgba(sh, celShadow.tintHex ?? "#584c7a");
        entries.push({ name: "data/cel_shadows.png", data: await encodePngRgba(shRgba, W, H) });
        const shOp = clampOpacity(celShadow.opacity, 0.42);
        layerXml.push(`    <layer name="Cel Shadows" src="data/cel_shadows.png" x="0" y="0" opacity="${shOp.toFixed(3)}" visibility="visible" composite-op="svg:multiply" />`);
    }
    const usedIds = new Set();
    for (let i = 0; i < N; i++) {
        if (labels[i] > 0)
            usedIds.add(labels[i]);
    }
    for (const sw of palette) {
        if (!usedIds.has(sw.id))
            continue;
        const rgb = pal.get(sw.id);
        const rgba = new Uint8Array(N * 4);
        for (let i = 0; i < N; i++) {
            if (labels[i] === sw.id) {
                const off = i * 4;
                rgba[off] = rgb[0];
                rgba[off + 1] = rgb[1];
                rgba[off + 2] = rgb[2];
                rgba[off + 3] = 255;
            }
        }
        const path = `data/color_${sw.id}_${slugify(sw.name)}.png`;
        entries.push({ name: path, data: await encodePngRgba(rgba, W, H) });
        layerXml.push(`    <layer name="${xmlEscape(sw.name)}" src="${path}" x="0" y="0" opacity="1.0" visibility="visible" composite-op="svg:src-over" />`);
    }
    const stackXml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        `<image version="0.0.3" w="${W}" h="${H}" xres="72" yres="72">`,
        "  <stack>",
        ...layerXml,
        "  </stack>",
        "</image>",
        "",
    ].join("\n");
    entries.push({ name: "stack.xml", data: UTF8_ENC.encode(stackXml) });
    const mergedRgba = rasterizeCompositedRgba(labels, inkAlpha, pal, false, sh, celShadow?.tintHex ?? "#584c7a", celShadow?.opacity ?? 0.42);
    entries.push({ name: "mergedimage.png", data: await encodePngRgba(mergedRgba, W, H) });
    const thumb = downsampleRgba(mergedRgba, W, H, 256);
    entries.push({ name: "Thumbnails/thumbnail.png", data: await encodePngRgba(thumb.rgba, thumb.w, thumb.h) });
    return buildZip(entries);
}
export async function exportSpritesheetBundle(cache, result, palette, fps = 12, celShadow) {
    const T = cache.frames.length;
    const W = cache.width;
    const H = cache.height;
    const cols = Math.min(T, Math.max(1, Math.ceil(Math.sqrt(T))));
    const rows = Math.ceil(T / cols);
    const sheetW = cols * W;
    const sheetH = rows * H;
    const sheetRgba = new Uint8Array(sheetW * sheetH * 4);
    const pal = buildPaletteLookup(palette);
    const frameMeta = [];
    for (let t = 0; t < T; t++) {
        const col = t % cols;
        const row = Math.floor(t / cols);
        const ox = col * W;
        const oy = row * H;
        const labels = result.renderFrame(t);
        const sh = maybeShadowAlpha(labels, W, H, celShadow);
        const frameRgba = rasterizeCompositedRgba(labels, cache.frames[t].inkAlpha, pal, true, sh, celShadow?.tintHex ?? "#584c7a", celShadow?.opacity ?? 0.42);
        for (let y = 0; y < H; y++) {
            const srcOff = y * W * 4;
            const dstOff = ((oy + y) * sheetW + ox) * 4;
            sheetRgba.set(frameRgba.subarray(srcOff, srcOff + W * 4), dstOff);
        }
        const confs = result.regionConf[t];
        const regs = cache.frames[t].regions;
        let minConf = 1.0;
        for (let r = 1; r < confs.length; r++) {
            if (regs[r].area >= 300 && confs[r] < minConf)
                minConf = confs[r];
        }
        frameMeta.push({
            frame: t,
            x: ox,
            y: oy,
            w: W,
            h: H,
            nRegions: cache.frames[t].nRegions,
            minConfidence: Number(minConf.toFixed(4)),
        });
    }
    const sheetPng = await encodePngRgba(sheetRgba, sheetW, sheetH);
    const manifest = {
        schema: "cel-fill-spritesheet/v1",
        sheetWidth: sheetW,
        sheetHeight: sheetH,
        frameWidth: W,
        frameHeight: H,
        columns: cols,
        rows,
        fps,
        celShadowEnabled: Boolean(celShadow?.enabled),
        palette,
        frames: frameMeta,
    };
    const manifestJson = JSON.stringify(manifest, null, 2) + "\n";
    const zipBytes = buildZip([
        { name: "spritesheet.png", data: sheetPng },
        { name: "manifest.json", data: UTF8_ENC.encode(manifestJson) },
    ]);
    return { sheetPng, manifestJson, zipBytes };
}
