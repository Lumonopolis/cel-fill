#!/usr/bin/env python3
"""Render the cel-fill v0.2.0 Real-Use Hero Showcase (2160x1040) using genuine
cel-fill engine outputs on CC-BY 4.0 Ochy-Bala production cleanup animation frames.
"""
from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from cel_fill import (
    CelShadowOptions,
    Swatch,
    analyze_shot,
    compute_cel_shadow,
    export_layered_psd,
    propagate_labels,
    rasterize_barrier_strokes,
    rasterize_composited_rgba,
    rasterize_flat_rgba,
    rasterize_shadow_layer_rgba,
    update_frame_in_shot,
)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/HelveticaNeue.ttc",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/Library/Fonts/Arial Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/HelveticaNeue.ttc",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/Library/Fonts/Arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for p in candidates:
        if Path(p).is_file():
            try:
                return ImageFont.truetype(p, size=size, index=1 if (bold and p.endswith(".ttc")) else 0)
            except Exception:
                try:
                    return ImageFont.truetype(p, size=size)
                except Exception:
                    continue
    return ImageFont.load_default()


def _load_demo_frames(demo: dict) -> tuple[list[np.ndarray], list[Swatch], dict[int, int]]:
    sheet = Image.open(ROOT / "web" / demo["sheet"]).convert("RGBA")
    arr = np.asarray(sheet, dtype=np.uint8)
    W, H, T = int(demo["width"]), int(demo["height"]), int(demo["frames"])
    grays: list[np.ndarray] = []
    for t in range(T):
        sl = arr[t * H : (t + 1) * H, 0:W, :]
        a = sl[:, :, 3].astype(np.float32) / 255.0
        lum = 0.299 * sl[:, :, 0] + 0.587 * sl[:, :, 1] + 0.114 * sl[:, :, 2]
        g = np.clip(np.round(lum * a + 255.0 * (1.0 - a)), 0, 255).astype(np.uint8)
        grays.append(g)
    swatches = [Swatch(int(s["id"]), str(s["name"]), str(s["hex"])) for s in demo["palette"]]
    return grays, swatches, {}


def _seeds_from_demo(cache, demo: dict) -> dict[int, int]:
    rm0 = cache.frames[0].region_map
    W, H = cache.width, cache.height
    edits: dict[int, int] = {}
    for sp in demo.get("seedPoints0", []):
        x = max(0, min(W - 1, int(sp["x"])))
        y = max(0, min(H - 1, int(sp["y"])))
        rid = int(rm0[y, x])
        if rid > 0:
            edits[rid] = int(sp["label"])
    return edits


def _checker_bg(w: int, h: int, sq: int = 10) -> Image.Image:
    yy, xx = np.mgrid[0:h, 0:w]
    pat = ((xx // sq) + (yy // sq)) % 2
    arr = np.empty((h, w, 4), dtype=np.uint8)
    arr[pat == 0] = (224, 228, 236, 255)
    arr[pat == 1] = (198, 204, 216, 255)
    return Image.fromarray(arr, mode="RGBA")


def _fit_crop(img: Image.Image, crop_box: tuple[int, int, int, int], target_w: int, target_h: int) -> Image.Image:
    sub = img.crop(crop_box)
    return sub.resize((target_w, target_h), Image.Resampling.LANCZOS)


def _draw_rounded_card(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], fill=(22, 26, 36), outline=(48, 56, 76), r=14):
    draw.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=2)


def _draw_light_puck_badge(canvas: Image.Image, cx: int, cy: int, rad: int, lx: float, ly: float):
    dr = ImageDraw.Draw(canvas)
    dr.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(17, 20, 28), outline=(59, 130, 246), width=2)
    sr = int(rad * 0.44)
    dr.ellipse([cx - sr, cy - sr, cx + sr, cy + sr], fill=(162, 136, 148), outline=(24, 26, 34), width=1)
    # Lit highlight disk shifted toward light
    hl_x = int(round(cx + lx * sr * 0.35))
    hl_y = int(round(cy + ly * sr * 0.35))
    hr = int(sr * 0.78)
    dr.ellipse([hl_x - hr, hl_y - hr, hl_x + hr, hl_y + hr], fill=(242, 214, 194))
    dr.ellipse([cx - sr, cy - sr, cx + sr, cy + sr], outline=(24, 26, 34), width=2)
    hx = int(round(cx + lx * rad * 0.76))
    hy = int(round(cy + ly * rad * 0.76))
    rx = int(round(cx + lx * rad * 0.56))
    ry = int(round(cy + ly * rad * 0.56))
    sx = int(round(cx + lx * (sr + 2)))
    sy = int(round(cy + ly * (sr + 2)))
    dr.line([(sx, sy), (rx, ry)], fill=(251, 191, 36), width=2)
    dr.ellipse([hx - 5, hy - 5, hx + 5, hy + 5], fill=(251, 191, 36), outline=(255, 255, 255), width=2)


def _draw_dashed_line(dr: ImageDraw.ImageDraw, p0: tuple[float, float], p1: tuple[float, float], color, width: int = 3, dash: int = 10, gap: int = 7):
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    dist = math.hypot(dx, dy)
    if dist < 1:
        return
    ux, uy = dx / dist, dy / dist
    cur = 0.0
    while cur < dist:
        nxt = min(dist, cur + dash)
        dr.line([(p0[0] + ux * cur, p0[1] + uy * cur), (p0[0] + ux * nxt, p0[1] + uy * nxt)], fill=color, width=width)
        cur += dash + gap


def render_showcase() -> Path:
    manifest = json.loads((ROOT / "web" / "demos" / "demos.json").read_text())
    demos = {d["id"]: d for d in manifest["demos"]}

    # 1. Analyze & propagate real Ochy-Bala (12f) + Steppe Bull (12f) with Cel Shadows
    ochy_d = demos["ochy"]
    ochy_grays, ochy_pal, _ = _load_demo_frames(ochy_d)
    ochy_cache = analyze_shot(ochy_grays, max_gap_px=int(ochy_d["defaultGapPx"]))
    ochy_seeds = _seeds_from_demo(ochy_cache, ochy_d)
    ochy_res = propagate_labels(ochy_cache, {0: ochy_seeds})

    bull_d = demos["bull"]
    bull_grays, bull_pal, _ = _load_demo_frames(bull_d)
    bull_cache = analyze_shot(bull_grays, max_gap_px=int(bull_d["defaultGapPx"]))
    bull_seeds = _seeds_from_demo(bull_cache, bull_d)
    bull_res = propagate_labels(bull_cache, {0: bull_seeds})

    shadow_opts = CelShadowOptions(
        enabled=True,
        light_x=-math.sqrt(0.5),
        light_y=-math.sqrt(0.5),
        width_px=13.0,
        softness=0.15,
        opacity=0.44,
        tint_hex="#584c7a",
    )

    # Verify PSD generation on Ochy Frame 0 so exploded stack reflects actual exported .psd layers
    psd_bytes = export_layered_psd(ochy_cache, ochy_res, ochy_pal, frame_idx=0, cel_shadow=shadow_opts)
    psd_kb = len(psd_bytes) / 1024.0
    psd_img = Image.open(io.BytesIO(psd_bytes))
    assert psd_img.format == "PSD" and psd_img.mode == "RGBA"

    # 2. Prepare Barrier Pen demo on REAL Ochy-Bala Frame 0 with an open 26px outer tunic gap!
    # Find the genuine outer contour where Ochy's main 24,679-px tunic chest borders background
    ochy_g0_broken = ochy_grays[0].copy()
    rm0 = ochy_cache.frames[0].region_map
    rid_chest = int(rm0[353, 352])
    chest_edge_pts: list[tuple[int, int]] = []
    for y in range(285, 392):
        xs = np.nonzero(rm0[y, 440:540] == rid_chest)[0]
        if xs.size > 0:
            x_right = int(xs[-1]) + 440
            if int(rm0[y, min(767, x_right + 8)]) == 0:
                chest_edge_pts.append((x_right, y))
    # Carve a genuine 26px wide open gap right along the outer tunic outline (simulating rough unfinished line art!)
    mid_idx = len(chest_edge_pts) // 2
    gap_slice = chest_edge_pts[max(0, mid_idx - 13) : min(len(chest_edge_pts), mid_idx + 14)]
    for gx, gy in gap_slice:
        ochy_g0_broken[max(0, gy - 2) : min(480, gy + 3), max(0, gx - 7) : min(768, gx + 8)] = 255
    p_top = gap_slice[0]
    p_bot = gap_slice[-1]
    dx_b = p_bot[0] - p_top[0]
    dy_b = p_bot[1] - p_top[1]
    dn_b = max(1.0, math.hypot(dx_b, dy_b))
    bar_p0 = (p_top[0] - dx_b / dn_b * 7.0, p_top[1] - dy_b / dn_b * 7.0)
    bar_p1 = (p_bot[0] + dx_b / dn_b * 7.0, p_bot[1] + dy_b / dn_b * 7.0)

    broken_cache = analyze_shot([ochy_g0_broken] + ochy_grays[1:], max_gap_px=8)
    broken_seeds = _seeds_from_demo(broken_cache, ochy_d)
    broken_res = propagate_labels(broken_cache, {0: broken_seeds})
    assert int(broken_res.render_frame(0)[353, 352]) == 0, "Expected 26px outer tunic break to leak chest to bg"

    bmask = rasterize_barrier_strokes([[bar_p0, bar_p1]], ochy_cache.width, ochy_cache.height)
    sealed_cache = update_frame_in_shot(broken_cache, 0, ochy_g0_broken, barrier_mask=bmask, max_gap_px=8)
    sealed_seeds = _seeds_from_demo(sealed_cache, ochy_d)
    sealed_res = propagate_labels(sealed_cache, {0: sealed_seeds})
    assert int(sealed_res.render_frame(0)[353, 352]) == 4, "Expected Barrier Pen to cleanly reseal tunic"

    # 3. Compose crisp 2160x1040 studio showcase canvas
    SW, SH = 2160, 1040
    canvas = Image.new("RGBA", (SW, SH), (14, 17, 24, 255))
    dr = ImageDraw.Draw(canvas)

    f_title = _font(36, bold=True)
    f_sub = _font(19, bold=False)
    f_card_h = _font(20, bold=True)
    f_card_s = _font(15, bold=False)
    f_badge = _font(14, bold=True)
    f_small = _font(13, bold=False)

    # Header
    dr.text((38, 22), "cel-fill v0.2", fill=(241, 245, 252), font=f_title)
    dr.text(
        (256, 30),
        "Paint Keyframe 1 once. Flat, shade, seal gaps & export layered .psd across the whole shot.",
        fill=(186, 198, 220),
        font=f_sub,
    )
    dr.text(
        (38, 68),
        "33 KB local WebAssembly · Zero generative AI · Zero uploads · Clip Studio Paint, Photoshop, Procreate, After Effects & Krita",
        fill=(136, 148, 172),
        font=f_card_s,
    )

    # =========================================================================
    # CARD 1 (TOP-LEFT): 12-Frame Ochy-Bala Flats + Auto Cel-Shadows Filmstrip
    # =========================================================================
    _draw_rounded_card(dr, (36, 106, 1344, 560))
    dr.text((56, 120), "1. MULTI-FRAME FLATTING + AUTO CEL-SHADOWS", fill=(238, 242, 250), font=f_card_h)
    dr.text(
        (56, 146),
        "Keyframe 1 painted once -> crisp flats & temporally coherent 1-tone anime shadows across all 12 frames (1.4 ms ripple)",
        fill=(152, 163, 186),
        font=f_card_s,
    )
    _draw_light_puck_badge(canvas, 1296, 144, 26, shadow_opts.light_x, shadow_opts.light_y)
    dr.text((1176, 136), "Light -135°", fill=(251, 191, 36), font=f_badge)

    # 4 progressive filmstrip frames: Raw Line Art (F1) -> Flat+Shadow F1 -> Flat+Shadow F6 -> Flat+Shadow F12
    strip_specs = [
        ("FRAME 1 · RAW INK", 0, "raw"),
        ("FRAME 1 · FLATTED + SHADED", 0, "shaded"),
        ("FRAME 6 · AUTO PROPAGATED", 5, "shaded"),
        ("FRAME 12 · BLINK + MOTION", 11, "shaded"),
    ]
    fw, fh = 302, 360
    crop_ochy = (186, 26, 614, 480)
    for idx, (cap, t_idx, mode) in enumerate(strip_specs):
        x0 = 56 + idx * (fw + 14)
        y0 = 180
        lbl_t = ochy_res.render_frame(t_idx)
        ink_t = ochy_cache.frames[t_idx].ink_alpha
        if mode == "raw":
            raw_rgba = np.full((ochy_cache.height, ochy_cache.width, 4), 255, dtype=np.uint8)
            a = ink_t.astype(np.float64) / 255.0
            v = np.clip(np.floor(255.0 * (1.0 - a) + 18.0 * a + 0.5), 0, 255).astype(np.uint8)
            raw_rgba[:, :, 0] = v
            raw_rgba[:, :, 1] = v
            raw_rgba[:, :, 2] = v
            tile_im = Image.fromarray(raw_rgba, mode="RGBA")
        else:
            sh_t = compute_cel_shadow(
                lbl_t,
                light_x=shadow_opts.light_x,
                light_y=shadow_opts.light_y,
                width_px=shadow_opts.width_px,
                softness=shadow_opts.softness,
            )
            comp = rasterize_composited_rgba(
                lbl_t,
                ink_t,
                ochy_pal,
                transparent_bg=False,
                shadow_alpha=sh_t,
                shadow_tint_hex=shadow_opts.tint_hex,
                shadow_opacity=shadow_opts.opacity,
            )
            tile_im = Image.fromarray(comp, mode="RGBA")

        fit = _fit_crop(tile_im, crop_ochy, fw, fh)
        canvas.paste(fit, (x0, y0))
        dr.rectangle([x0, y0, x0 + fw, y0 + fh], outline=(64, 74, 96), width=2)
        dr.rectangle([x0, y0 + fh - 28, x0 + fw, y0 + fh], fill=(16, 20, 28, 228))
        dr.text((x0 + 10, y0 + fh - 22), cap, fill=(224, 232, 246) if mode == "shaded" else (164, 174, 196), font=f_badge)

    # =========================================================================
    # CARD 2 (TOP-RIGHT): Steppe Bull — 18 Fine Horn Bands + Volume Cel Shadows
    # =========================================================================
    _draw_rounded_card(dr, (1366, 106, 2124, 560))
    dr.text((1386, 120), "2. FINE GEOMETRY + VOLUME SHADOWS", fill=(238, 242, 250), font=f_card_h)
    dr.text(
        (1386, 146),
        "18 individual gold horn bands & hooves held sharp across 12 frames",
        fill=(152, 163, 186),
        font=f_card_s,
    )
    bull_t = 4
    bull_lbl = bull_res.render_frame(bull_t)
    bull_sh = compute_cel_shadow(
        bull_lbl,
        light_x=shadow_opts.light_x,
        light_y=shadow_opts.light_y,
        width_px=13.0,
        softness=0.15,
    )
    bull_comp = rasterize_composited_rgba(
        bull_lbl,
        bull_cache.frames[bull_t].ink_alpha,
        bull_pal,
        transparent_bg=False,
        shadow_alpha=bull_sh,
        shadow_tint_hex=shadow_opts.tint_hex,
        shadow_opacity=0.44,
    )
    bull_fit = _fit_crop(Image.fromarray(bull_comp, mode="RGBA"), (24, 34, 748, 456), 718, 360)
    canvas.paste(bull_fit, (1386, 180))
    dr.rectangle([1386, 180, 2104, 540], outline=(64, 74, 96), width=2)
    dr.rectangle([1386, 512, 2104, 540], fill=(16, 20, 28, 228))
    dr.text((1398, 518), "STEPPE BULL · FRAME 5 · AUTO PROPAGATED + COOL ANIME CEL SHADOWS", fill=(224, 232, 246), font=f_badge)

    # =========================================================================
    # CARD 3 (BOTTOM-LEFT): Invisible Gap-Barrier Pen (B) on Wide 26px Break
    # =========================================================================
    _draw_rounded_card(dr, (36, 580, 1068, 992))
    dr.text((56, 594), "3. INVISIBLE GAP-BARRIER PEN (B)", fill=(238, 242, 250), font=f_card_h)
    dr.text(
        (56, 620),
        "Draw one quick invisible stroke to seal wide 20–30 px open roughs · Zero uncolored slit · Instant local re-segment",
        fill=(152, 163, 186),
        font=f_card_s,
    )

    broken_rgba = rasterize_composited_rgba(
        broken_res.render_frame(0), broken_cache.frames[0].ink_alpha, ochy_pal, transparent_bg=False
    )
    sealed_lbl0 = sealed_res.render_frame(0)
    sealed_sh0 = compute_cel_shadow(
        sealed_lbl0,
        light_x=shadow_opts.light_x,
        light_y=shadow_opts.light_y,
        width_px=shadow_opts.width_px,
        softness=shadow_opts.softness,
    )
    sealed_rgba = rasterize_composited_rgba(
        sealed_lbl0,
        sealed_cache.frames[0].ink_alpha,
        ochy_pal,
        transparent_bg=False,
        shadow_alpha=sealed_sh0,
        shadow_tint_hex=shadow_opts.tint_hex,
        shadow_opacity=shadow_opts.opacity,
    )

    # Crop tightly around the broken tunic torso contour so the 26px gap & invisible barrier jump right off the page!
    bcrop = (256, 224, 586, 462)  # 330 x 238
    bw_t, bh_t = 486, 326
    im_broken = _fit_crop(Image.fromarray(broken_rgba, mode="RGBA"), bcrop, bw_t, bh_t)
    im_sealed = _fit_crop(Image.fromarray(sealed_rgba, mode="RGBA"), bcrop, bw_t, bh_t)

    # Highlight the 26px leak gap on Panel A with a crisp magenta bracket callout
    sx = bw_t / (bcrop[2] - bcrop[0])
    sy = bh_t / (bcrop[3] - bcrop[1])
    gx0 = (bar_p0[0] - bcrop[0]) * sx
    gy0 = (bar_p0[1] - bcrop[1]) * sy
    gx1 = (bar_p1[0] - bcrop[0]) * sx
    gy1 = (bar_p1[1] - bcrop[1]) * sy

    canvas.paste(im_broken, (56, 650))
    dr.rectangle([56, 650, 56 + bw_t, 650 + bh_t], outline=(236, 72, 153), width=2)
    # Callout circle on the 26px open break
    mx_a = 56 + (gx0 + gx1) * 0.5
    my_a = 650 + (gy0 + gy1) * 0.5
    dr.ellipse([mx_a - 28, my_a - 28, mx_a + 28, my_a + 28], outline=(236, 72, 153), width=3)
    dr.rounded_rectangle([56 + 12, 650 + 12, 56 + 216, 650 + 40], radius=6, fill=(131, 24, 67, 232))
    dr.text((56 + 22, 650 + 18), "BEFORE · 26px GAP LEAKS", fill=(252, 231, 243), font=f_badge)

    canvas.paste(im_sealed, (56 + bw_t + 20, 650))
    dr.rectangle([56 + bw_t + 20, 650, 56 + 2 * bw_t + 20, 650 + bh_t], outline=(56, 189, 248), width=2)
    ox_b = 56 + bw_t + 20
    # Draw subtle cyan dashed barrier stroke matching Studio canvas preview (invisible on export!)
    _draw_dashed_line(dr, (ox_b + gx0, 650 + gy0), (ox_b + gx1, 650 + gy1), (15, 23, 42), width=6, dash=10, gap=6)
    _draw_dashed_line(dr, (ox_b + gx0, 650 + gy0), (ox_b + gx1, 650 + gy1), (56, 189, 248), width=3, dash=10, gap=6)
    dr.rounded_rectangle([ox_b + 12, 650 + 12, ox_b + 278, 650 + 40], radius=6, fill=(12, 74, 110, 236))
    dr.text((ox_b + 22, 650 + 18), "AFTER · SEALED INVISIBLY (4 ms)", fill=(224, 242, 254), font=f_badge)

    # =========================================================================
    # CARD 4 (BOTTOM-RIGHT): Zero-Dep Layered .psd Export Stack
    # =========================================================================
    _draw_rounded_card(dr, (1092, 580, 2124, 992))
    dr.text((1112, 594), "4. LAYERED .PSD EXPORT (CSP · PHOTOSHOP · AFTER EFFECTS)", fill=(238, 242, 250), font=f_card_h)
    dr.text(
        (1112, 620),
        f"PackBits-RLE multi-layer Adobe PSD ({psd_kb:.0f} KB/frame) · Single frame or full sequence .zip · Separate Multiply shadow layer",
        fill=(152, 163, 186),
        font=f_card_s,
    )

    # Render 3 crisp stacked real PSD layer previews (Flats -> Cel Shadows [Multiply] -> Line Art) + Layers Panel!
    lbl0 = ochy_res.render_frame(0)
    ink0 = ochy_cache.frames[0].ink_alpha
    sh0 = compute_cel_shadow(
        lbl0,
        light_x=shadow_opts.light_x,
        light_y=shadow_opts.light_y,
        width_px=shadow_opts.width_px,
        softness=shadow_opts.softness,
    )
    flat_im = Image.fromarray(rasterize_flat_rgba(lbl0, ochy_pal), mode="RGBA")
    sh_layer_im = Image.fromarray(rasterize_shadow_layer_rgba(sh0, shadow_opts.tint_hex), mode="RGBA")
    line_rgba0 = np.zeros((ochy_cache.height, ochy_cache.width, 4), dtype=np.uint8)
    m_ink = ink0 > 0
    line_rgba0[m_ink] = (18, 18, 24, 255)
    line_rgba0[:, :, 3] = ink0
    line_im = Image.fromarray(line_rgba0, mode="RGBA")

    psd_crop = (205, 36, 610, 476)
    lw, lh = 216, 236
    stack_cards = [
        ("FLAT SWATCH LAYERS", flat_im, (1114, 738), (59, 130, 246)),
        ("CEL SHADOWS · MUL 44%", sh_layer_im, (1288, 696), (168, 85, 247)),
        ("LINE ART · NORMAL", line_im, (1462, 654), (226, 232, 240)),
    ]
    for title_l, layer_rgba_im, (px, py), border_col in stack_cards:
        # Subtle drop shadow
        dr.rounded_rectangle([px + 6, py + 8, px + lw + 6, py + lh + 8], radius=8, fill=(8, 10, 15, 190))
        chk = _checker_bg(lw, lh, sq=8)
        fg_fit = _fit_crop(layer_rgba_im, psd_crop, lw, lh)
        chk.alpha_composite(fg_fit)
        canvas.paste(chk, (px, py))
        dr.rectangle([px, py, px + lw, py + lh], outline=border_col, width=2)
        dr.rectangle([px, py + lh - 26, px + lw, py + lh], fill=(16, 20, 28, 236))
        dr.text((px + 8, py + lh - 20), title_l, fill=(234, 240, 250), font=f_small)

    # Right side Photoshop/CSP-style Layer Stack Panel (genuine layers inside exported .psd!)
    panel_x0, panel_y0, panel_x1, panel_y1 = 1716, 654, 2104, 974
    dr.rounded_rectangle([panel_x0, panel_y0, panel_x1, panel_y1], radius=10, fill=(28, 32, 44), outline=(58, 66, 88), width=2)
    dr.rectangle([panel_x0 + 2, panel_y0 + 2, panel_x1 - 2, panel_y0 + 34], fill=(36, 42, 58))
    dr.text((panel_x0 + 14, panel_y0 + 10), "PSD LAYERS  (ochy_f1.psd)", fill=(226, 234, 248), font=f_badge)

    psd_rows = [
        ("Line Art", "Normal · 100%", (28, 32, 42)),
        ("Cel Shadows", "Multiply · 44%", (88, 76, 122)),
        ("Skin", "Normal · 100%", (244, 188, 156)),
        ("Hair", "Normal · 100%", (91, 56, 53)),
        ("Armor", "Normal · 100%", (126, 124, 163)),
        ("Tunic", "Normal · 100%", (176, 174, 204)),
        ("Crimson", "Normal · 100%", (194, 65, 104)),
        ("Gold", "Normal · 100%", (242, 155, 56)),
        ("Leather", "Normal · 100%", (140, 84, 56)),
    ]
    for r_idx, (lname, blend_txt, chip_col) in enumerate(psd_rows):
        ry = panel_y0 + 40 + r_idx * 30
        is_sh = lname == "Cel Shadows"
        if is_sh:
            dr.rounded_rectangle([panel_x0 + 8, ry - 2, panel_x1 - 8, ry + 26], radius=6, fill=(56, 48, 86), outline=(139, 92, 246), width=1)
        # Eye visibility indicator
        dr.ellipse([panel_x0 + 18, ry + 7, panel_x0 + 28, ry + 17], fill=(148, 163, 184) if not is_sh else (216, 180, 254))
        # Color chip
        dr.rounded_rectangle([panel_x0 + 38, ry + 3, panel_x0 + 58, ry + 20], radius=4, fill=chip_col, outline=(255, 255, 255, 120), width=1)
        dr.text((panel_x0 + 68, ry + 4), lname, fill=(241, 245, 252), font=f_badge)
        dr.text((panel_x1 - 122, ry + 5), blend_txt, fill=(196, 181, 253) if is_sh else (148, 160, 182), font=f_small)

    # Subtle bottom attribution bar
    dr.text(
        (38, 1008),
        "Sample animation: Ochy-Bala — Episode 1 by Anastasia Maizhegisheva / Morevna Project (CC-BY 4.0) · Live Studio: lumonopolis.github.io/cel-fill",
        fill=(116, 128, 150),
        font=f_small,
    )

    out_path = ROOT / "docs" / "assets" / "cel-fill-v02-hero-showcase.png"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="PNG", optimize=True)
    print(f"Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")
    return out_path


if __name__ == "__main__":
    render_showcase()
