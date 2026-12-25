from __future__ import annotations

import io
import json
import math
import re
import struct
import zipfile
from dataclasses import dataclass
from xml.sax.saxutils import escape as xml_escape

import numpy as np
from PIL import Image

from .core import PropagationResult, ShotGraphCache, compute_cel_shadow


@dataclass(frozen=True)
class Swatch:
    id: int
    name: str
    hex: str


@dataclass(frozen=True)
class CelShadowOptions:
    enabled: bool = False
    light_x: float = -0.70710678
    light_y: float = -0.70710678
    width_px: float = 12.0
    softness: float = 0.15
    opacity: float = 0.42
    tint_hex: str = "#584c7a"


def _hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    s = str(hex_str or "").strip().lstrip("#")
    try:
        if len(s) == 3:
            return (int(s[0] * 2, 16), int(s[1] * 2, 16), int(s[2] * 2, 16))
        if len(s) >= 6:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        pass
    return (0, 0, 0)


def _xml_escape(s: str) -> str:
    return xml_escape(s, {'"': "&quot;", "'": "&apos;"})


def _clamp_opacity(val: float, default: float = 0.42) -> float:
    f = float(val)
    if not math.isfinite(f):
        return 0.0
    return min(1.0, max(0.0, f))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "swatch"


def _png_bytes(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def rasterize_flat_rgba(labels: np.ndarray, palette: list[Swatch]) -> np.ndarray:
    H, W = labels.shape
    out = np.zeros((H, W, 4), dtype=np.uint8)
    for sw in palette:
        m = labels == sw.id
        if np.any(m):
            r, g, b = _hex_to_rgb(sw.hex)
            out[m, 0] = r
            out[m, 1] = g
            out[m, 2] = b
            out[m, 3] = 255
    return out


def rasterize_shadow_layer_rgba(
    shadow_alpha: np.ndarray,
    tint_hex: str = "#584c7a",
) -> np.ndarray:
    H, W = shadow_alpha.shape
    out = np.zeros((H, W, 4), dtype=np.uint8)
    m = shadow_alpha > 0
    if np.any(m):
        tr, tg, tb = _hex_to_rgb(tint_hex)
        out[m, 0] = tr
        out[m, 1] = tg
        out[m, 2] = tb
        out[m, 3] = shadow_alpha[m]
    return out


def rasterize_composited_rgba(
    labels: np.ndarray,
    ink_alpha: np.ndarray,
    palette: list[Swatch],
    transparent_bg: bool = False,
    shadow_alpha: np.ndarray | None = None,
    shadow_tint_hex: str = "#584c7a",
    shadow_opacity: float = 0.42,
) -> np.ndarray:
    H, W = labels.shape
    flat = rasterize_flat_rgba(labels, palette)
    out = np.zeros((H, W, 4), dtype=np.uint8)
    fg = flat[:, :, 3] > 0
    a = ink_alpha.astype(np.float64) / 255.0
    inv = 1.0 - a
    op = _clamp_opacity(shadow_opacity)

    if np.any(fg):
        base = flat[fg, :3].astype(np.float64)
        if shadow_alpha is not None and op > 0.0:
            sa = shadow_alpha[fg].astype(np.float64)
            m = (sa / 255.0) * op
            inv_m = 1.0 - m
            tr, tg, tb = _hex_to_rgb(shadow_tint_hex)
            tint = np.array([float(tr), float(tg), float(tb)], dtype=np.float64)
            base = base * inv_m[:, None] + (base * tint[None, :] / 255.0) * m[:, None]
        for c in range(3):
            out[fg, c] = np.clip(np.floor(base[:, c] * inv[fg] + 18.0 * a[fg] + 0.5), 0, 255).astype(np.uint8)
        out[fg, 3] = 255

    bg = ~fg
    if np.any(bg):
        if transparent_bg:
            has_ink = bg & (ink_alpha > 0)
            if np.any(has_ink):
                out[has_ink, 0] = 18
                out[has_ink, 1] = 18
                out[has_ink, 2] = 24
                out[has_ink, 3] = ink_alpha[has_ink]
        else:
            v = np.clip(np.floor(255.0 * inv[bg] + 18.0 * a[bg] + 0.5), 0, 255).astype(np.uint8)
            out[bg, 0] = v
            out[bg, 1] = v
            out[bg, 2] = v
            out[bg, 3] = 255
    return out


def _maybe_shadow_alpha(lbl: np.ndarray, cel_shadow: CelShadowOptions | None) -> np.ndarray | None:
    if cel_shadow is None or not cel_shadow.enabled:
        return None
    return compute_cel_shadow(
        lbl,
        light_x=cel_shadow.light_x,
        light_y=cel_shadow.light_y,
        width_px=cel_shadow.width_px,
        softness=cel_shadow.softness,
    )


def _packbits_encode_row(row: bytes | memoryview) -> bytes:
    out = bytearray()
    n = len(row)
    i = 0
    while i < n:
        b0 = row[i]
        run_len = 1
        while i + run_len < n and run_len < 128 and row[i + run_len] == b0:
            run_len += 1
        if run_len >= 3:
            out.append((257 - run_len) & 0xFF)
            out.append(b0)
            i += run_len
        else:
            lit_start = i
            lit_len = 0
            while i < n and lit_len < 128:
                if i + 2 < n and row[i] == row[i + 1] and row[i] == row[i + 2]:
                    break
                i += 1
                lit_len += 1
            out.append(lit_len - 1)
            out.extend(row[lit_start : lit_start + lit_len])
    return bytes(out)


def _psd_pascal_name_padded4(name: str) -> bytes:
    ascii_bytes = bytes(ord(ch) if ord(ch) < 128 else 63 for ch in name)[:255]
    raw = bytes([len(ascii_bytes)]) + ascii_bytes
    pad = (4 - (len(raw) % 4)) % 4
    return raw + (b"\x00" * pad)


def _psd_luni_block(name: str) -> bytes:
    u16 = name.encode("utf-16-be")
    code_units = len(u16) // 2
    payload = struct.pack(">I", code_units) + u16
    pad = (4 - (len(payload) % 4)) % 4
    payload += b"\x00" * pad
    return b"8BIMluni" + struct.pack(">I", len(payload)) + payload


def _psd_encode_channel_rle(plane: np.ndarray) -> bytes:
    H = plane.shape[0]
    row_chunks: list[bytes] = []
    lengths = bytearray()
    for y in range(H):
        enc = _packbits_encode_row(memoryview(plane[y]))
        row_chunks.append(enc)
        lengths.extend(struct.pack(">H", len(enc)))
    return struct.pack(">H", 1) + bytes(lengths) + b"".join(row_chunks)


def _psd_encode_masked_layer_channels(
    alpha_2d: np.ndarray,
    rgb: tuple[int, int, int],
) -> tuple[tuple[int, int, int, int], list[bytes]]:
    """Compute tight non-zero alpha bbox and PackBits-RLE encode (-1=A, 0=R, 1=G, 2=B)
    directly from a 1-channel alpha plane + flat RGB color (zero full-frame RGBA allocation).
    """
    nz = np.nonzero(alpha_2d)
    if nz[0].size == 0:
        return (0, 0, 0, 0), [b"\x00\x00", b"\x00\x00", b"\x00\x00", b"\x00\x00"]
    top = int(nz[0].min())
    bottom = int(nz[0].max()) + 1
    left = int(nz[1].min())
    right = int(nz[1].max()) + 1
    sub_a = np.ascontiguousarray(alpha_2d[top:bottom, left:right], dtype=np.uint8)
    bh, bw = sub_a.shape
    mask = sub_a > 0

    ch_datas: list[bytes] = [_psd_encode_channel_rle(sub_a)]
    row_buf = np.empty(bw, dtype=np.uint8)
    for c_val in rgb:
        row_chunks: list[bytes] = []
        lengths = bytearray()
        for y in range(bh):
            row_buf.fill(0)
            row_buf[mask[y]] = c_val
            enc = _packbits_encode_row(memoryview(row_buf))
            row_chunks.append(enc)
            lengths.extend(struct.pack(">H", len(enc)))
        ch_datas.append(struct.pack(">H", 1) + bytes(lengths) + b"".join(row_chunks))
    return (top, left, bottom, right), ch_datas


def export_layered_psd(
    cache: ShotGraphCache,
    result: PropagationResult,
    palette: list[Swatch],
    frame_idx: int = 0,
    cel_shadow: CelShadowOptions | None = None,
) -> bytes:
    """Zero-dependency PackBits-RLE layered Adobe Photoshop (.psd v1) writer.
    Byte-for-byte identical to TypeScript exportLayeredPsd().
    Opens natively in Clip Studio Paint, Photoshop, Procreate, After Effects, Krita, and Pillow.
    """
    t = max(0, min(len(cache.frames) - 1, frame_idx))
    W, H = cache.width, cache.height
    if W <= 0 or H <= 0 or W > 30000 or H > 30000:
        raise ValueError(f"PSD v1 dimensions must be within 1..30000, got {W}x{H}")

    lbl = result.render_frame(t)
    ink = cache.frames[t].ink_alpha
    shadow_alpha = _maybe_shadow_alpha(lbl, cel_shadow)

    # Bottom-to-top layer descriptors (streamed one layer at a time to avoid peak RAM spikes)
    layer_specs: list[tuple[str, str, int, tuple[int, int, int], bytes, int]] = []
    used = {int(v) for v in np.unique(lbl) if int(v) > 0}
    active_swatches = [sw for sw in palette if sw.id in used]
    for sw in reversed(active_swatches):
        layer_specs.append((sw.name, "swatch", sw.id, _hex_to_rgb(sw.hex), b"norm", 255))

    if shadow_alpha is not None and cel_shadow is not None:
        sh_op_norm = _clamp_opacity(cel_shadow.opacity)
        sh_op = int(max(0, min(255, math.floor(sh_op_norm * 255.0 + 0.5))))
        layer_specs.append(("Cel Shadows", "shadow", 0, _hex_to_rgb(cel_shadow.tint_hex), b"mul ", sh_op))

    layer_specs.append(("Line Art", "line", 0, (18, 18, 24), b"norm", 255))
    if len(layer_specs) > 32767:
        raise ValueError(f"PSD v1 layer count ({len(layer_specs)}) exceeds int16 maximum (32767)")

    layer_records = bytearray()
    channel_blobs = bytearray()
    chan_ids = (-1, 0, 1, 2)

    for name, kind, sw_id, rgb, blend_key, opacity in layer_specs:
        if kind == "swatch":
            a2d = np.where(lbl == sw_id, np.uint8(255), np.uint8(0))
        elif kind == "shadow":
            assert shadow_alpha is not None
            a2d = shadow_alpha
        else:
            a2d = ink
        (top, left, bottom, right), ch_datas = _psd_encode_masked_layer_channels(a2d, rgb)

        layer_records.extend(struct.pack(">iiiiH", top, left, bottom, right, 4))
        for cid, cdata in zip(chan_ids, ch_datas):
            layer_records.extend(struct.pack(">hI", cid, len(cdata)))
        layer_records.extend(b"8BIM")
        layer_records.extend(blend_key)
        layer_records.extend(struct.pack(">BBBB", opacity, 0, 0, 0))
        extra = struct.pack(">II", 0, 0) + _psd_pascal_name_padded4(name) + _psd_luni_block(name)
        layer_records.extend(struct.pack(">I", len(extra)))
        layer_records.extend(extra)
        for cdata in ch_datas:
            channel_blobs.extend(cdata)

    layer_info_body = bytearray(struct.pack(">h", -len(layer_specs)))
    layer_info_body.extend(layer_records)
    layer_info_body.extend(channel_blobs)
    if len(layer_info_body) % 2 == 1:
        layer_info_body.append(0)

    layer_and_mask = struct.pack(">I", len(layer_info_body)) + bytes(layer_info_body) + struct.pack(">I", 0)

    # Merged Composite RGBA (PackBits-RLE, planar R, G, B, A)
    merged = rasterize_composited_rgba(
        lbl,
        ink,
        palette,
        transparent_bg=True,
        shadow_alpha=shadow_alpha,
        shadow_tint_hex=cel_shadow.tint_hex if cel_shadow is not None else "#584c7a",
        shadow_opacity=cel_shadow.opacity if cel_shadow is not None else 0.42,
    )
    merged_lengths = bytearray()
    merged_rows: list[bytes] = []
    for c in range(4):
        plane = np.ascontiguousarray(merged[:, :, c])
        for y in range(H):
            enc = _packbits_encode_row(memoryview(plane[y]))
            merged_rows.append(enc)
            merged_lengths.extend(struct.pack(">H", len(enc)))
    image_data = struct.pack(">H", 1) + bytes(merged_lengths) + b"".join(merged_rows)

    # Header (26B) + ColorMode (4B) + ImageResources (72 DPI 0x03ED) + LayerMask + ImageData
    header = struct.pack(">4sH6sHIIHH", b"8BPS", 1, b"\x00" * 6, 4, H, W, 8, 3)
    color_mode = struct.pack(">I", 0)
    res_data = struct.pack(">IHHIHH", 72 << 16, 1, 1, 72 << 16, 1, 1)
    res_block = b"8BIM" + struct.pack(">H2sI", 0x03ED, b"\x00\x00", len(res_data)) + res_data
    image_resources = struct.pack(">I", len(res_block)) + res_block

    return header + color_mode + image_resources + struct.pack(">I", len(layer_and_mask)) + layer_and_mask + image_data


def export_psd_sequence_zip(
    cache: ShotGraphCache,
    result: PropagationResult,
    palette: list[Swatch],
    cel_shadow: CelShadowOptions | None = None,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for t in range(len(cache.frames)):
            psd = export_layered_psd(cache, result, palette, frame_idx=t, cel_shadow=cel_shadow)
            zf.writestr(f"frame_{t + 1:04d}.psd", psd)
        meta: dict[str, object] = {
            "width": cache.width,
            "height": cache.height,
            "frames": len(cache.frames),
            "format": "psd",
            "palette": [{"id": s.id, "name": s.name, "hex": s.hex} for s in palette],
        }
        if cel_shadow is not None and cel_shadow.enabled:
            meta["celShadow"] = {
                "lightX": cel_shadow.light_x,
                "lightY": cel_shadow.light_y,
                "widthPx": cel_shadow.width_px,
                "softness": cel_shadow.softness,
                "opacity": cel_shadow.opacity,
                "tintHex": cel_shadow.tint_hex,
            }
        zf.writestr("palette.json", json.dumps(meta, indent=2) + "\n")
    return buf.getvalue()


def export_flat_png_sequence_zip(
    cache: ShotGraphCache,
    result: PropagationResult,
    palette: list[Swatch],
    include_composite: bool = False,
    cel_shadow: CelShadowOptions | None = None,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for t in range(len(cache.frames)):
            lbl = result.render_frame(t)
            sh = _maybe_shadow_alpha(lbl, cel_shadow)
            rgba = (
                rasterize_composited_rgba(
                    lbl,
                    cache.frames[t].ink_alpha,
                    palette,
                    transparent_bg=True,
                    shadow_alpha=sh,
                    shadow_tint_hex=cel_shadow.tint_hex if cel_shadow is not None else "#584c7a",
                    shadow_opacity=cel_shadow.opacity if cel_shadow is not None else 0.42,
                )
                if include_composite
                else rasterize_flat_rgba(lbl, palette)
            )
            zf.writestr(f"flat_{t + 1:04d}.png", _png_bytes(rgba))
            if sh is not None and cel_shadow is not None:
                sh_rgba = rasterize_shadow_layer_rgba(sh, cel_shadow.tint_hex)
                zf.writestr(f"shadows/shadow_{t + 1:04d}.png", _png_bytes(sh_rgba))
        meta = {
            "width": cache.width,
            "height": cache.height,
            "frames": len(cache.frames),
            "celShadowEnabled": bool(cel_shadow is not None and cel_shadow.enabled),
            "palette": [{"id": s.id, "name": s.name, "hex": s.hex} for s in palette],
        }
        zf.writestr("palette.json", json.dumps(meta, indent=2) + "\n")
    return buf.getvalue()


def export_color_mattes_zip(
    cache: ShotGraphCache,
    result: PropagationResult,
    palette: list[Swatch],
) -> bytes:
    used = {int(v) for rl in result.region_labels for v in rl if int(v) > 0}
    active = [sw for sw in palette if sw.id in used]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for t in range(len(cache.frames)):
            lbl = result.render_frame(t)
            for sw in active:
                rgba = np.zeros((cache.height, cache.width, 4), dtype=np.uint8)
                m = lbl == sw.id
                if np.any(m):
                    rgba[m] = (255, 255, 255, 255)
                zf.writestr(f"mattes/{sw.id}_{_slug(sw.name)}/matte_{t + 1:04d}.png", _png_bytes(rgba))
        meta = {
            "width": cache.width,
            "height": cache.height,
            "swatches": [{"id": s.id, "name": s.name, "hex": s.hex} for s in active],
        }
        zf.writestr("mattes/palette.json", json.dumps(meta, indent=2) + "\n")
    return buf.getvalue()


def export_layered_ora(
    cache: ShotGraphCache,
    result: PropagationResult,
    palette: list[Swatch],
    frame_idx: int = 0,
    cel_shadow: CelShadowOptions | None = None,
) -> bytes:
    t = max(0, min(len(cache.frames) - 1, frame_idx))
    W, H = cache.width, cache.height
    lbl = result.render_frame(t)
    ink = cache.frames[t].ink_alpha
    sh = _maybe_shadow_alpha(lbl, cel_shadow)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("mimetype", b"image/openraster")

        line_rgba = np.zeros((H, W, 4), dtype=np.uint8)
        line_rgba[:, :, 0] = 18
        line_rgba[:, :, 1] = 18
        line_rgba[:, :, 2] = 24
        line_rgba[:, :, 3] = ink
        zf.writestr("data/lineart.png", _png_bytes(line_rgba))

        layers_xml = [
            '    <layer name="Line Art" src="data/lineart.png" x="0" y="0" opacity="1.0" visibility="visible" composite-op="svg:src-over" />'
        ]
        if sh is not None and cel_shadow is not None:
            sh_rgba = rasterize_shadow_layer_rgba(sh, cel_shadow.tint_hex)
            zf.writestr("data/cel_shadows.png", _png_bytes(sh_rgba))
            sh_op = _clamp_opacity(cel_shadow.opacity)
            layers_xml.append(
                f'    <layer name="Cel Shadows" src="data/cel_shadows.png" x="0" y="0" opacity="{sh_op:.3f}" visibility="visible" composite-op="svg:multiply" />'
            )

        used = {int(v) for v in np.unique(lbl) if int(v) > 0}
        for sw in palette:
            if sw.id not in used:
                continue
            r, g, b = _hex_to_rgb(sw.hex)
            rgba = np.zeros((H, W, 4), dtype=np.uint8)
            m = lbl == sw.id
            rgba[m] = (r, g, b, 255)
            path = f"data/color_{sw.id}_{_slug(sw.name)}.png"
            zf.writestr(path, _png_bytes(rgba))
            layers_xml.append(
                f'    <layer name="{_xml_escape(sw.name)}" src="{path}" x="0" y="0" opacity="1.0" visibility="visible" composite-op="svg:src-over" />'
            )

        stack_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<image version="0.0.3" w="{W}" h="{H}" xres="72" yres="72">\n'
            "  <stack>\n"
            + "\n".join(layers_xml)
            + "\n  </stack>\n</image>\n"
        )
        zf.writestr("stack.xml", stack_xml.encode("utf-8"))

        merged = rasterize_composited_rgba(
            lbl,
            ink,
            palette,
            transparent_bg=False,
            shadow_alpha=sh,
            shadow_tint_hex=cel_shadow.tint_hex if cel_shadow is not None else "#584c7a",
            shadow_opacity=cel_shadow.opacity if cel_shadow is not None else 0.42,
        )
        zf.writestr("mergedimage.png", _png_bytes(merged))

        thumb_img = Image.fromarray(merged, mode="RGBA")
        thumb_img.thumbnail((256, 256), Image.Resampling.BILINEAR)
        tbuf = io.BytesIO()
        thumb_img.save(tbuf, format="PNG", optimize=True)
        zf.writestr("Thumbnails/thumbnail.png", tbuf.getvalue())

    return buf.getvalue()


def export_spritesheet_zip(
    cache: ShotGraphCache,
    result: PropagationResult,
    palette: list[Swatch],
    fps: int = 12,
    cel_shadow: CelShadowOptions | None = None,
) -> bytes:
    T = len(cache.frames)
    W, H = cache.width, cache.height
    cols = min(T, max(1, math.ceil(math.sqrt(T))))
    rows = math.ceil(T / cols)
    sheet = np.zeros((rows * H, cols * W, 4), dtype=np.uint8)

    frame_meta = []
    for t in range(T):
        c, r = t % cols, t // cols
        lbl = result.render_frame(t)
        sh = _maybe_shadow_alpha(lbl, cel_shadow)
        rgba = rasterize_composited_rgba(
            lbl,
            cache.frames[t].ink_alpha,
            palette,
            transparent_bg=True,
            shadow_alpha=sh,
            shadow_tint_hex=cel_shadow.tint_hex if cel_shadow is not None else "#584c7a",
            shadow_opacity=cel_shadow.opacity if cel_shadow is not None else 0.42,
        )
        sheet[r * H : (r + 1) * H, c * W : (c + 1) * W] = rgba
        confs = result.region_conf[t]
        regs = cache.frames[t].regions
        sig = [float(confs[r]) for r in range(1, len(confs)) if regs[r].area >= 300]
        min_c = min(sig) if sig else 1.0
        frame_meta.append({
            "frame": t,
            "x": c * W,
            "y": r * H,
            "w": W,
            "h": H,
            "nRegions": cache.frames[t].n_regions,
            "minConfidence": round(min_c, 4),
        })

    manifest = {
        "schema": "cel-fill-spritesheet/v1",
        "sheetWidth": cols * W,
        "sheetHeight": rows * H,
        "frameWidth": W,
        "frameHeight": H,
        "columns": cols,
        "rows": rows,
        "fps": fps,
        "celShadowEnabled": bool(cel_shadow is not None and cel_shadow.enabled),
        "palette": [{"id": s.id, "name": s.name, "hex": s.hex} for s in palette],
        "frames": frame_meta,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("spritesheet.png", _png_bytes(sheet))
        zf.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
    return buf.getvalue()
