// Zero-dependency browser & Node exporters for cel-fill:
// PNG encoder (Web CompressionStream deflate + stored fallback), PKZIP writer,
// transparent flat PNG sequence ZIP, per-color alpha-matte ZIP, OpenRaster (.ora),
// and animated spritesheet + JSON manifest.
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
function writeU32BE(buf, off, val) {
    buf[off] = (val >>> 24) & 0xff;
    buf[off + 1] = (val >>> 16) & 0xff;
    buf[off + 2] = (val >>> 8) & 0xff;
    buf[off + 3] = val & 0xff;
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
    return s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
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
export function rasterizeCompositedRgba(labels, inkAlpha, palLookup, transparentBg) {
    const n = labels.length;
    const rgba = new Uint8Array(n * 4);
    for (let i = 0; i < n; i++) {
        const lbl = labels[i];
        const ia = inkAlpha[i];
        const off = i * 4;
        const rgb = lbl > 0 ? palLookup.get(lbl) : undefined;
        if (rgb) {
            const a = ia / 255.0;
            const inv = 1.0 - a;
            rgba[off] = Math.round(rgb[0] * inv + 18 * a);
            rgba[off + 1] = Math.round(rgb[1] * inv + 18 * a);
            rgba[off + 2] = Math.round(rgb[2] * inv + 18 * a);
            rgba[off + 3] = 255;
        }
        else if (transparentBg) {
            rgba[off] = 18;
            rgba[off + 1] = 18;
            rgba[off + 2] = 24;
            rgba[off + 3] = ia;
        }
        else {
            const a = ia / 255.0;
            const inv = 1.0 - a;
            rgba[off] = Math.round(255 * inv + 18 * a);
            rgba[off + 1] = Math.round(255 * inv + 18 * a);
            rgba[off + 2] = Math.round(255 * inv + 18 * a);
            rgba[off + 3] = 255;
        }
    }
    return rgba;
}
export async function exportFlatPngSequenceZip(cache, result, palette, includeComposite = false) {
    const pal = buildPaletteLookup(palette);
    const entries = [];
    for (let t = 0; t < cache.frames.length; t++) {
        const labels = result.renderFrame(t);
        const rgba = includeComposite
            ? rasterizeCompositedRgba(labels, cache.frames[t].inkAlpha, pal, true)
            : rasterizeFlatRgba(labels, pal);
        const png = await encodePngRgba(rgba, cache.width, cache.height);
        entries.push({ name: `flat_${pad4(t + 1)}.png`, data: png });
    }
    const meta = {
        width: cache.width,
        height: cache.height,
        frames: cache.frames.length,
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
export async function exportLayeredOra(cache, result, palette, frameIdx = 0) {
    const t = Math.max(0, Math.min(cache.frames.length - 1, frameIdx));
    const W = cache.width;
    const H = cache.height;
    const N = W * H;
    const pal = buildPaletteLookup(palette);
    const labels = result.renderFrame(t);
    const inkAlpha = cache.frames[t].inkAlpha;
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
    const mergedRgba = rasterizeCompositedRgba(labels, inkAlpha, pal, false);
    entries.push({ name: "mergedimage.png", data: await encodePngRgba(mergedRgba, W, H) });
    const thumb = downsampleRgba(mergedRgba, W, H, 256);
    entries.push({ name: "Thumbnails/thumbnail.png", data: await encodePngRgba(thumb.rgba, thumb.w, thumb.h) });
    return buildZip(entries);
}
export async function exportSpritesheetBundle(cache, result, palette, fps = 12) {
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
        const frameRgba = rasterizeCompositedRgba(labels, cache.frames[t].inkAlpha, pal, true);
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
