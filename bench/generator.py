from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

PALETTE: dict[int, tuple[int, int, int]] = {
    0: (255, 255, 255),   # background (transparent in cel flat export)
    1: (246, 204, 174),   # skin
    2: (58, 44, 92),      # hair
    3: (48, 108, 172),    # jacket / torso
    4: (236, 240, 246),   # shirt / collar
    5: (218, 62, 72),     # scarf / ribbon
    6: (234, 184, 52),    # belt buckle / brooch
    7: (56, 66, 84),      # pants
    8: (122, 68, 48),     # boots
    9: (250, 252, 255),   # eye sclera
    10: (32, 134, 146),   # pupil / iris
    11: (132, 54, 118),   # cape / prop
    12: (72, 158, 106),   # second character tunic
    13: (224, 128, 56),   # second character hair
    14: (178, 132, 96),   # occluder pillar / foreground prop
}


@dataclass
class ShotData:
    name: str
    category: str
    width: int
    height: int
    line_rgba: list[np.ndarray]    # (H, W, 4) uint8 RGBA line art (or opaque scanned paper)
    line_gray: list[np.ndarray]    # (H, W) uint8 grayscale on white background
    ink_alpha: list[np.ndarray]    # (H, W) uint8 true ink alpha 0..255
    gt_labels: list[np.ndarray]    # (H, W) int32 exact semantic part IDs (incl. under AA edges)
    meta: dict = field(default_factory=dict)


@dataclass
class ShapeSpec:
    kind: str  # "poly" | "ellipse" | "ribbon"
    part_id: int
    pts: list[tuple[float, float]]
    stroke_w: float = 3.0
    gaps: list[tuple[float, float]] = field(default_factory=list)  # (t_pos 0..1, gap_px)
    no_fill: bool = False


def _rot(px: float, py: float, cx: float, cy: float, deg: float) -> tuple[float, float]:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    dx, dy = px - cx, py - cy
    return (cx + dx * c - dy * s, cy + dx * s + dy * c)


def _ellipse_poly(cx: float, cy: float, rx: float, ry: float, n: int = 36, deg: float = 0.0) -> list[tuple[float, float]]:
    pts = []
    for i in range(n):
        a = 2.0 * math.pi * i / n
        x = cx + rx * math.cos(a)
        y = cy + ry * math.sin(a)
        pts.append(_rot(x, y, cx, cy, deg) if deg != 0.0 else (x, y))
    return pts


def _capsule_poly(
    x0: float, y0: float, x1: float, y1: float, r0: float, r1: float | None = None, cap_steps: int = 8
) -> list[tuple[float, float]]:
    if r1 is None:
        r1 = r0
    dx, dy = x1 - x0, y1 - y0
    ang = math.atan2(dy, dx)
    pts = []
    for i in range(cap_steps + 1):
        a = ang + math.pi * 0.5 + math.pi * i / cap_steps
        pts.append((x0 + r0 * math.cos(a), y0 + r0 * math.sin(a)))
    for i in range(cap_steps + 1):
        a = ang - math.pi * 0.5 + math.pi * i / cap_steps
        pts.append((x1 + r1 * math.cos(a), y1 + r1 * math.sin(a)))
    return pts


def _taper_strand(
    pts_center: list[tuple[float, float]], widths: list[float]
) -> list[tuple[float, float]]:
    left, right = [], []
    n = len(pts_center)
    for i, (x, y) in enumerate(pts_center):
        if i == 0:
            tx, ty = pts_center[1][0] - x, pts_center[1][1] - y
        elif i == n - 1:
            tx, ty = x - pts_center[i - 1][0], y - pts_center[i - 1][1]
        else:
            tx, ty = pts_center[i + 1][0] - pts_center[i - 1][0], pts_center[i + 1][1] - pts_center[i - 1][1]
        ln = math.hypot(tx, ty) + 1e-6
        nx, ny = -ty / ln, tx / ln
        w = widths[i] * 0.5
        left.append((x + nx * w, y + ny * w))
        right.append((x - nx * w, y - ny * w))
    return left + list(reversed(right))


def _poly_perimeter_segments(pts: list[tuple[float, float]]) -> tuple[list[float], float]:
    cum = [0.0]
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        cum.append(cum[-1] + math.hypot(x1 - x0, y1 - y0))
    return cum, cum[-1]


def _draw_poly_outline_with_gaps(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    stroke_w: int,
    gaps: list[tuple[float, float]],
    fill: int = 255,
    overshoot: float = 0.0,
    double_stroke_rng: np.random.Generator | None = None,
) -> None:
    if len(pts) < 2:
        return
    cum, total = _poly_perimeter_segments(pts)
    if total < 1e-3:
        return
    gap_intervals: list[tuple[float, float]] = []
    for t_pos, gpx in gaps:
        if gpx <= 0:
            continue
        c = (t_pos % 1.0) * total
        lo = c - gpx * 0.5
        hi = c + gpx * 0.5
        if lo < 0:
            gap_intervals.append((0.0, hi))
            gap_intervals.append((total + lo, total))
        elif hi > total:
            gap_intervals.append((lo, total))
            gap_intervals.append((0.0, hi - total))
        else:
            gap_intervals.append((lo, hi))

    def _in_gap(s: float) -> bool:
        for lo, hi in gap_intervals:
            if lo <= s <= hi:
                return True
        return False

    def _sample(s: float) -> tuple[float, float]:
        s = max(0.0, min(total, s))
        lo, hi = 0, len(pts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if cum[mid] <= s:
                lo = mid
            else:
                hi = mid - 1
        seg_len = cum[lo + 1] - cum[lo]
        t = 0.0 if seg_len < 1e-6 else (s - cum[lo]) / seg_len
        p0 = pts[lo]
        p1 = pts[(lo + 1) % len(pts)]
        return (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)

    step = max(1.0, stroke_w * 0.5)
    n_steps = max(4, int(math.ceil(total / step)))
    cur_chain: list[tuple[float, float]] = []
    chains: list[list[tuple[float, float]]] = []
    for i in range(n_steps + 1):
        s = total * i / n_steps
        if _in_gap(s):
            if len(cur_chain) >= 2:
                chains.append(cur_chain)
            cur_chain = []
        else:
            cur_chain.append(_sample(s))
    if len(cur_chain) >= 2:
        chains.append(cur_chain)

    def _paint_chain(chain: list[tuple[float, float]], w: int, ox: float = 0.0, oy: float = 0.0) -> None:
        shifted = [(x + ox, y + oy) for x, y in chain]
        draw.line(shifted, fill=fill, width=w, joint="curve")
        r = max(1, w // 2)
        for ex, ey in (shifted[0], shifted[-1]):
            draw.ellipse((ex - r, ey - r, ex + r, ey + r), fill=fill)

    for ch in chains:
        _paint_chain(ch, stroke_w)
        if overshoot > 0.0 and len(ch) >= 2:
            for end_idx, prev_idx in ((0, 1), (-1, -2)):
                ex, ey = ch[end_idx]
                px, py = ch[prev_idx]
                dx, dy = ex - px, ey - py
                ln = math.hypot(dx, dy) + 1e-6
                ox_pt = (ex + dx / ln * overshoot, ey + dy / ln * overshoot)
                draw.line([ch[end_idx], ox_pt], fill=fill, width=max(1, stroke_w - 1))
        if double_stroke_rng is not None and len(ch) >= 4:
            dx = float(double_stroke_rng.uniform(-3.0, 3.0))
            dy = float(double_stroke_rng.uniform(-3.0, 3.0))
            _paint_chain(ch, max(1, stroke_w - 1), dx, dy)


def render_frame_from_shapes(
    width: int,
    height: int,
    shapes: list[ShapeSpec],
    *,
    aa_scale: int = 2,
    sketchy_rng: np.random.Generator | None = None,
    stray_ticks: list[tuple[tuple[float, float], tuple[float, float], float]] | None = None,
    scan_noise_std: float = 0.0,
    brush_roughness: float = 0.0,
    noise_rng: np.random.Generator | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Render exact ground-truth part IDs + supersampled AA line art with optional traps."""
    W, H = width, height
    SW, SH = W * aa_scale, H * aa_scale

    gt_img = Image.new("I", (W, H), 0)
    gt_draw = ImageDraw.Draw(gt_img)

    ink_hi = Image.new("L", (SW, SH), 0)
    ink_draw = ImageDraw.Draw(ink_hi)

    # Render back-to-front: each later shape occludes earlier GT AND earlier interior ink!
    for sh in shapes:
        pts_1x = sh.pts
        pts_hi = [(x * aa_scale, y * aa_scale) for x, y in pts_1x]
        if not sh.no_fill:
            gt_draw.polygon(pts_1x, fill=int(sh.part_id))
            # Occlude lines underneath this foreground cel shape
            ink_draw.polygon(pts_hi, fill=0)
        sw_hi = max(2, int(round(sh.stroke_w * aa_scale)))
        gaps_hi = [(t, g * aa_scale) for t, g in sh.gaps]
        overshoot_hi = 0.0
        ds_rng = None
        if sketchy_rng is not None:
            overshoot_hi = float(sketchy_rng.uniform(3.0, 6.0)) * aa_scale
            ds_rng = sketchy_rng
        _draw_poly_outline_with_gaps(
            ink_draw,
            pts_hi,
            sw_hi,
            gaps_hi,
            fill=255,
            overshoot=overshoot_hi,
            double_stroke_rng=ds_rng,
        )

    if stray_ticks:
        for p0, p1, w in stray_ticks:
            ink_draw.line(
                [(p0[0] * aa_scale, p0[1] * aa_scale), (p1[0] * aa_scale, p1[1] * aa_scale)],
                fill=235,
                width=max(2, int(round(w * aa_scale))),
            )

    if brush_roughness > 0.0 and noise_rng is not None:
        arr_hi = np.asarray(ink_hi, dtype=np.float32)
        tex = noise_rng.normal(1.0, brush_roughness, size=arr_hi.shape).astype(np.float32)
        arr_hi = np.clip(arr_hi * tex, 0, 255).astype(np.uint8)
        ink_hi = Image.fromarray(arr_hi, mode="L").filter(ImageFilter.GaussianBlur(radius=0.5))

    ink_1x = ink_hi.resize((W, H), resample=Image.Resampling.BOX)
    ink_alpha = np.asarray(ink_1x, dtype=np.uint8)
    gt_labels = np.asarray(gt_img, dtype=np.int32)

    # Expand GT labels under the outer half of outer silhouette AA stroke so GT reflects cel-under-line truth
    # (interior boundaries already belong to one of the two shapes; outer strokes on bg keep bg outside)
    gray = (255 - ink_alpha).astype(np.float32)
    if scan_noise_std > 0.0 and noise_rng is not None:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        vignette = 10.0 * (((xx / W - 0.5) ** 2 + (yy / H - 0.5) ** 2) * 2.0)
        grain = noise_rng.normal(0.0, scan_noise_std, size=(H, W)).astype(np.float32)
        gray = np.clip(gray - vignette + grain, 0, 255)
    line_gray = gray.astype(np.uint8)

    line_rgba = np.zeros((H, W, 4), dtype=np.uint8)
    if scan_noise_std > 0.0:
        line_rgba[:, :, 0] = line_gray
        line_rgba[:, :, 1] = np.clip(line_gray.astype(np.int32) - 3, 0, 255).astype(np.uint8)
        line_rgba[:, :, 2] = np.clip(line_gray.astype(np.int32) - 8, 0, 255).astype(np.uint8)
        line_rgba[:, :, 3] = 255
    else:
        line_rgba[:, :, 0] = 20
        line_rgba[:, :, 1] = 20
        line_rgba[:, :, 2] = 24
        line_rgba[:, :, 3] = ink_alpha

    return line_rgba, line_gray, ink_alpha, gt_labels


def _build_humanoid(
    cx: float,
    cy: float,
    scale: float,
    phase: float,
    *,
    gap_px: float = 0.0,
    thin_fingers: bool = False,
    thin_hair_strands: bool = False,
    wave_arm_across: bool = False,
    blink_closed: bool = False,
    head_turn: float = 0.0,  # -1..1
    smear_x: float = 1.0,
    show_cape: bool = False,
    show_brooch: bool = True,
    show_scarf: bool = True,
    palette_shift: int = 0,  # 0 = main char, 1 = second char
    stroke_scale: float = 1.0,
) -> list[ShapeSpec]:
    s = scale
    sw = max(2.2, 3.0 * stroke_scale * max(0.75, min(1.3, s)))
    sx = smear_x

    p_skin = 1
    p_hair = 13 if palette_shift else 2
    p_jacket = 12 if palette_shift else 3
    p_shirt = 4
    p_scarf = 5
    p_brooch = 6
    p_pants = 7
    p_boots = 8
    p_sclera = 9
    p_pupil = 10
    p_cape = 11

    def P(x: float, y: float) -> tuple[float, float]:
        return (cx + x * s * sx, cy + y * s)

    def _g(t_positions: list[float]) -> list[tuple[float, float]]:
        if gap_px <= 0.0:
            return []
        return [(tp, gap_px) for tp in t_positions]

    shapes: list[ShapeSpec] = []

    walk_swing = math.sin(phase)
    walk_cos = math.cos(phase)
    bob = abs(walk_cos) * 8.0

    # Back cape (optional)
    if show_cape:
        billow = math.sin(phase * 1.2) * 28.0
        cape_pts = [
            P(-42, -52 - bob),
            P(42, -52 - bob),
            P(85 + billow, 130 - bob * 0.5),
            P(25 + billow * 0.6, 155),
            P(-75 + billow * 0.4, 145),
        ]
        shapes.append(ShapeSpec("poly", p_cape, cape_pts, sw, _g([0.35, 0.78])))

    # Back hair silhouette + optional thin hair strands (Trap a)
    hair_sway = math.sin(phase + 0.5) * 14.0
    back_hair = _ellipse_poly(*P(-8 * head_turn, -122 - bob), 58 * s * sx, 64 * s, n=32)
    shapes.append(ShapeSpec("poly", p_hair, back_hair, sw, _g([0.15, 0.62])))

    if thin_hair_strands:
        # 5 distinct thin hair strands whose interior widths are ~5-8 px at 1080p!
        for k, (bx, by, dx_end, dy_end, w_base, w_tip) in enumerate([
            (-48, -110, -82, -28, 12.0, 5.5),
            (-36, -98, -62, -14, 11.0, 5.0),
            (46, -108, 78, -24, 12.0, 5.5),
            (38, -94, 60, -10, 10.5, 5.0),
            (-16, -172, 18, -206, 10.5, 5.0),
        ]):
            sway_k = hair_sway * (0.6 + 0.15 * k)
            mid = ((bx + dx_end) * 0.5 + sway_k * 0.5, (by + dy_end) * 0.5 - bob)
            cpts = [P(bx, by - bob), P(*mid), P(dx_end + sway_k, dy_end - bob)]
            # Keep physical width in pixels independent of excessive widening so Trap (a) is genuinely narrow!
            ws = [w_base * s, (w_base + w_tip) * 0.5 * s, w_tip * s]
            strand = _taper_strand(cpts, ws)
            shapes.append(ShapeSpec("poly", p_hair, strand, max(2.0, sw * 0.85), _g([0.48]) if k % 2 == 0 else []))

    # Legs & boots
    hip_y = 48 - bob
    l_knee = (-18 + walk_swing * 22, 106 - bob * 0.5)
    l_foot = (-22 + walk_swing * 40, 166)
    r_knee = (18 - walk_swing * 22, 106 - bob * 0.5)
    r_foot = (22 - walk_swing * 40, 166)

    for (hx, hy), (kx, ky), (fx, fy), gpos in [
        ((-18, hip_y), l_knee, l_foot, [0.22]),
        ((18, hip_y), r_knee, r_foot, [0.72]),
    ]:
        leg = _capsule_poly(*P(hx, hy), *P(kx, ky), 18 * s, 15 * s)
        shapes.append(ShapeSpec("poly", p_pants, leg, sw, _g(gpos)))
        shin = _capsule_poly(*P(kx, ky), *P(fx, fy), 14 * s, 12 * s)
        shapes.append(ShapeSpec("poly", p_pants, shin, sw))
        boot = _capsule_poly(*P(fx - 4, fy - 4), *P(fx + 22, fy + 8), 13 * s, 11 * s)
        shapes.append(ShapeSpec("poly", p_boots, boot, sw, _g([0.55])))

    # Back arm (left side)
    sh_l = (-44, -46 - bob)
    el_l = (-64 - walk_swing * 20, 6 - bob)
    ha_l = (-70 - walk_swing * 34, 48 - bob)
    arm_l = _capsule_poly(*P(*sh_l), *P(*ha_l), 14 * s, 12 * s)
    shapes.append(ShapeSpec("poly", p_jacket, arm_l, sw, _g([0.45])))
    hand_l = _ellipse_poly(*P(*ha_l), 13 * s, 11 * s, n=20)
    shapes.append(ShapeSpec("poly", p_skin, hand_l, sw))

    # Torso / Jacket
    torso = [
        P(-44, -56 - bob),
        P(44, -56 - bob),
        P(38, 52 - bob),
        P(-38, 52 - bob),
    ]
    shapes.append(ShapeSpec("poly", p_jacket, torso, sw, _g([0.12, 0.64])))

    # Inner shirt V-collar (nested inside torso!)
    collar = [
        P(-20, -56 - bob),
        P(20, -56 - bob),
        P(0, -14 - bob),
    ]
    shapes.append(ShapeSpec("poly", p_shirt, collar, sw, _g([0.52])))

    # Belt buckle (depth-2 nested inside torso!)
    if show_brooch:
        buckle = [
            P(-13, 24 - bob),
            P(13, 24 - bob),
            P(13, 44 - bob),
            P(-13, 44 - bob),
        ]
        shapes.append(ShapeSpec("poly", p_brooch, buckle, sw, _g([0.25])))

    # Scarf tail
    if show_scarf:
        sc_sway = math.sin(phase + 1.0) * 18.0
        scarf_band = _capsule_poly(*P(-30, -58 - bob), *P(30, -58 - bob), 10 * s, 10 * s)
        shapes.append(ShapeSpec("poly", p_scarf, scarf_band, sw, _g([0.32])))
        scarf_tail = [
            P(16, -54 - bob),
            P(34, -50 - bob),
            P(46 + sc_sway, 16 - bob),
            P(24 + sc_sway * 0.8, 22 - bob),
        ]
        shapes.append(ShapeSpec("poly", p_scarf, scarf_tail, sw, _g([0.66])))

    # Neck & Head
    neck = _capsule_poly(*P(0, -56 - bob), *P(0, -82 - bob), 14 * s, 13 * s)
    shapes.append(ShapeSpec("poly", p_skin, neck, sw))

    hx_off = head_turn * 10.0
    head = _ellipse_poly(*P(hx_off, -118 - bob), 46 * s * sx, 50 * s, n=36)
    shapes.append(ShapeSpec("poly", p_skin, head, sw, _g([0.28, 0.78])))

    # Eyes (inclusion depth 2: sclera inside head; depth 3: pupil inside sclera!)
    eye_shift = head_turn * 16.0
    for ex_base in (-17.0, 17.0):
        ex = hx_off + ex_base + eye_shift * 0.5
        ey = -118 - bob
        if blink_closed:
            # Closed eyelid crease (no sclera/pupil region!)
            lid = [P(ex - 11, ey), P(ex + 11, ey + 1), P(ex + 11, ey + 3), P(ex - 11, ey + 2)]
            shapes.append(ShapeSpec("poly", p_hair, lid, max(2.0, sw * 0.8), no_fill=True))
        else:
            scl = _ellipse_poly(*P(ex, ey), 11.5 * s * sx, 13.5 * s, n=22)
            shapes.append(ShapeSpec("poly", p_sclera, scl, max(2.0, sw * 0.85)))
            pup = _ellipse_poly(*P(ex + eye_shift * 0.12, ey + 1.0), 5.5 * s * sx, 6.8 * s, n=18)
            shapes.append(ShapeSpec("poly", p_pupil, pup, max(1.8, sw * 0.75)))

    # Front hair bangs
    bangs = [
        P(-44 + hx_off * 0.4, -138 - bob),
        P(-20 + hx_off * 0.4, -170 - bob),
        P(22 + hx_off * 0.4, -168 - bob),
        P(44 + hx_off * 0.4, -136 - bob),
        P(24 + hx_off * 0.4, -132 - bob),
        P(8 + hx_off * 0.4, -148 - bob),
        P(-6 + hx_off * 0.4, -130 - bob),
        P(-24 + hx_off * 0.4, -144 - bob),
    ]
    shapes.append(ShapeSpec("poly", p_hair, bangs, sw, _g([0.42])))

    # Front arm (right side) — either waving across torso, holding 5 thin fingers, or swinging
    sh_r = (44, -44 - bob)
    if wave_arm_across:
        # Sweeps directly across the torso & brooch, splitting torso into upper/lower regions!
        ang_w = math.sin(phase)
        ha_r = (-58 + ang_w * 52, 8 + math.cos(phase) * 26 - bob)
        arm_r = _capsule_poly(*P(*sh_r), *P(*ha_r), 16 * s, 14 * s)
        shapes.append(ShapeSpec("poly", p_jacket, arm_r, sw, _g([0.33])))
        hand_r = _ellipse_poly(*P(*ha_r), 15 * s, 13 * s, n=20)
        shapes.append(ShapeSpec("poly", p_skin, hand_r, sw, _g([0.5])))
    elif thin_fingers:
        # Raised waving open hand with 5 narrow articulated fingers (~5-7 px interior width!)
        wave = math.sin(phase * 1.5) * 22.0
        el_r = (76, -24 - bob)
        wr_r = (92 + wave * 0.6, -72 - bob)
        arm_r = _capsule_poly(*P(*sh_r), *P(*el_r), 14 * s, 12 * s)
        shapes.append(ShapeSpec("poly", p_jacket, arm_r, sw, _g([0.42])))
        fore_r = _capsule_poly(*P(*el_r), *P(*wr_r), 12 * s, 10 * s)
        shapes.append(ShapeSpec("poly", p_jacket, fore_r, sw))
        palm = _ellipse_poly(*P(wr_r[0], wr_r[1] - 12), 18 * s, 16 * s, n=22)
        shapes.append(ShapeSpec("poly", p_skin, palm, sw, _g([0.65])))
        # 5 distinct thin fingers radiating from palm (interior width 5-7 px!)
        for fk, (ang_deg, flen, fw) in enumerate([
            (-145, 24, 9.0),
            (-112, 34, 8.5),
            (-90, 38, 8.5),
            (-68, 34, 8.5),
            (-42, 26, 8.0),
        ]):
            rad = math.radians(ang_deg + wave * 0.45)
            bx = wr_r[0] + math.cos(rad) * 14.0
            by = (wr_r[1] - 12.0) + math.sin(rad) * 12.0
            tx = bx + math.cos(rad) * flen
            ty = by + math.sin(rad) * flen
            fpoly = _capsule_poly(*P(bx, by), *P(tx, ty), fw * 0.5 * s, fw * 0.42 * s, cap_steps=6)
            # Put deliberate gap on alternating fingers!
            fgap = _g([0.52]) if fk in (1, 3) else []
            shapes.append(ShapeSpec("poly", p_skin, fpoly, max(2.0, sw * 0.8), fgap))
    else:
        ha_r = (66 + walk_swing * 34, 46 - bob)
        arm_r = _capsule_poly(*P(*sh_r), *P(*ha_r), 14 * s, 12 * s)
        shapes.append(ShapeSpec("poly", p_jacket, arm_r, sw, _g([0.58])))
        hand_r = _ellipse_poly(*P(*ha_r), 13 * s, 11 * s, n=20)
        shapes.append(ShapeSpec("poly", p_skin, hand_r, sw))

    return shapes


def generate_shot(shot_name: str, width: int = 960, height: int = 540) -> ShotData:
    """Deterministically generate one of the 14 Gate-1 articulated cel animation benchmark shots."""
    base_scale = height / 540.0
    line_rgba_list: list[np.ndarray] = []
    line_gray_list: list[np.ndarray] = []
    ink_alpha_list: list[np.ndarray] = []
    gt_labels_list: list[np.ndarray] = []
    meta: dict = {"shot_name": shot_name, "width": width, "height": height}

    if shot_name == "01_walk_clean":
        n_frames, cat = 16, "clean"
        for t in range(n_frames):
            cx = width * (0.34 + 0.32 * t / (n_frames - 1))
            cy = height * 0.56
            sh = _build_humanoid(cx, cy, base_scale, t * 0.45)
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "02_walk_gaps_4px":
        n_frames, cat = 16, "gapped"
        gap = 4.0 * base_scale
        for t in range(n_frames):
            cx = width * (0.34 + 0.32 * t / (n_frames - 1))
            cy = height * 0.56
            sh = _build_humanoid(cx, cy, base_scale, t * 0.45, gap_px=gap)
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name in ("03_thin_hair_fingers_6px", "04_thin_hair_fingers_8px"):
        n_frames, cat = 12, "trap_a_thin_geom"
        gap_nominal = 6.0 if "6px" in shot_name else 8.0
        gap = gap_nominal * base_scale
        for t in range(n_frames):
            cx = width * (0.44 + 0.08 * math.sin(t * 0.4))
            cy = height * 0.58
            sh = _build_humanoid(
                cx, cy, base_scale * 1.05, t * 0.5,
                gap_px=gap, thin_fingers=True, thin_hair_strands=True,
            )
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)
        meta["gap_px"] = gap

    elif shot_name == "05_smear_jump_45px":
        n_frames, cat = 12, "trap_b_smear_jump"
        # Big 35-60 px jumps + motion smear frames at t=4, 5, 8!
        jumps_x = [0.22, 0.24, 0.27, 0.31, 0.41, 0.52, 0.58, 0.62, 0.72, 0.76, 0.78, 0.79]
        jumps_y = [0.58, 0.57, 0.54, 0.46, 0.38, 0.40, 0.52, 0.58, 0.48, 0.44, 0.55, 0.58]
        smears = [1.0, 1.0, 1.05, 1.15, 1.38, 1.32, 1.05, 1.0, 1.35, 1.12, 1.0, 1.0]
        for t in range(n_frames):
            sh = _build_humanoid(
                width * jumps_x[t], height * jumps_y[t], base_scale * 0.92, t * 0.7,
                gap_px=3.0 * base_scale, smear_x=smears[t], show_cape=True,
            )
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "06_full_occlusion_reentry":
        n_frames, cat = 18, "trap_c_occlusion_reentry"
        # Foreground pillar starts at left edge on t=0 (so Keyframe 0 sees its label)
        # and sweeps across the character on frames 6..11, hiding brooch/scarf/left hand for 3+ frames!
        for t in range(n_frames):
            cx = width * (0.44 + 0.12 * t / (n_frames - 1))
            cy = height * 0.56
            sh = _build_humanoid(cx, cy, base_scale, t * 0.35, gap_px=3.0 * base_scale, show_brooch=True, show_scarf=True)
            px = width * (0.08 + 0.84 * t / (n_frames - 1))
            pw = 58 * base_scale
            pillar = [
                (px - pw, height * 0.08),
                (px + pw, height * 0.08),
                (px + pw, height * 0.94),
                (px - pw, height * 0.94),
            ]
            sh.append(ShapeSpec("poly", 14, pillar, 3.2 * base_scale))
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "07_sketchy_double_strokes":
        n_frames, cat = 14, "trap_d_sketchy"
        rng = np.random.default_rng(20261224)
        for t in range(n_frames):
            cx = width * (0.38 + 0.24 * t / (n_frames - 1))
            cy = height * 0.56
            sh = _build_humanoid(cx, cy, base_scale, t * 0.42, gap_px=4.0 * base_scale)
            # Stray dangling pencil hatch ticks inside torso and cheek!
            ticks = [
                ((cx - 18 * base_scale, cy - 10 * base_scale), (cx - 6 * base_scale, cy + 2 * base_scale), 1.8 * base_scale),
                ((cx + 12 * base_scale, cy - 22 * base_scale), (cx + 22 * base_scale, cy - 12 * base_scale), 1.8 * base_scale),
                ((cx - 24 * base_scale, cy - 106 * base_scale), (cx - 14 * base_scale, cy - 100 * base_scale), 1.6 * base_scale),
                ((cx + 18 * base_scale, cy - 104 * base_scale), (cx + 28 * base_scale, cy - 98 * base_scale), 1.6 * base_scale),
            ]
            rgba, gray, ink, gt = render_frame_from_shapes(
                width, height, sh, sketchy_rng=rng, stray_ticks=ticks,
            )
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "08_arm_splits_torso":
        n_frames, cat = 16, "split_merge"
        for t in range(n_frames):
            cx = width * 0.50
            cy = height * 0.56
            sh = _build_humanoid(cx, cy, base_scale, t * 0.42, gap_px=3.0 * base_scale, wave_arm_across=True)
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "09_head_turn_blink":
        n_frames, cat = 16, "occlusion_blink"
        for t in range(n_frames):
            turn = math.sin(2.0 * math.pi * t / n_frames) * 0.85
            blink = 6 <= t <= 9
            sh = _build_humanoid(
                width * 0.50, height * 0.60, base_scale * 1.15, t * 0.25,
                gap_px=3.0 * base_scale, head_turn=turn, blink_closed=blink, thin_hair_strands=True,
            )
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "10_scan_grain_aa_brush":
        n_frames, cat = 14, "scan_grain"
        rng = np.random.default_rng(771224)
        for t in range(n_frames):
            cx = width * (0.36 + 0.26 * t / (n_frames - 1))
            cy = height * 0.56
            sh = _build_humanoid(cx, cy, base_scale, t * 0.42, gap_px=4.0 * base_scale, stroke_scale=1.15)
            rgba, gray, ink, gt = render_frame_from_shapes(
                width, height, sh, scan_noise_std=14.0, brush_roughness=0.22, noise_rng=rng,
            )
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "11_cape_billow_scale":
        n_frames, cat = 16, "scale_zoom"
        for t in range(n_frames):
            sc = base_scale * (0.72 + 0.48 * t / (n_frames - 1))
            cx = width * (0.46 + 0.08 * math.sin(t * 0.35))
            cy = height * (0.52 + 0.08 * t / (n_frames - 1))
            sh = _build_humanoid(cx, cy, sc, t * 0.55, gap_px=3.0 * base_scale, show_cape=True)
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "12_two_char_crossing":
        n_frames, cat = 16, "multi_char_occlusion"
        for t in range(n_frames):
            # Rear character moves left -> right; front character moves right -> left and crosses in front!
            c1x = width * (0.30 + 0.40 * t / (n_frames - 1))
            c2x = width * (0.72 - 0.42 * t / (n_frames - 1))
            sh1 = _build_humanoid(c1x, height * 0.54, base_scale * 0.88, t * 0.45, gap_px=3.0 * base_scale, palette_shift=0)
            sh2 = _build_humanoid(c2x, height * 0.58, base_scale * 0.96, t * 0.45 + 1.4, gap_px=3.0 * base_scale, palette_shift=1, show_scarf=False)
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh1 + sh2)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    elif shot_name == "13_full_24f_1080p_stress":
        # Full studio stress test combining ALL traps at requested resolution (default 1920x1080 when called with 1920x1080!)
        n_frames, cat = 24, "combined_stress"
        rng = np.random.default_rng(992026)
        gap = 6.0 * base_scale
        for t in range(n_frames):
            # Walk + big 45px jump at t=11..12 + blink at t=16..18 + pillar occlusion at t=6..9
            base_x = 0.28 + 0.44 * t / (n_frames - 1)
            smear = 1.0
            if t == 11:
                base_x += 0.035
                smear = 1.28
            elif t == 12:
                base_x += 0.05
                smear = 1.18
            elif t > 12:
                base_x += 0.05
            cx = width * min(0.82, base_x)
            cy = height * (0.56 - (0.06 if t in (11, 12) else 0.0))
            sh = _build_humanoid(
                cx, cy, base_scale, t * 0.45,
                gap_px=gap, thin_fingers=True, thin_hair_strands=True,
                blink_closed=(16 <= t <= 18), smear_x=smear, show_cape=True,
            )
            px = width * (0.07 + 0.86 * t / (n_frames - 1))
            pw = 44 * base_scale
            sh.append(ShapeSpec("poly", 14, [(px - pw, height * 0.1), (px + pw, height * 0.1), (px + pw, height * 0.92), (px - pw, height * 0.92)], 3.2 * base_scale))
            ticks = [
                ((cx - 16 * base_scale, cy - 8 * base_scale), (cx - 5 * base_scale, cy + 2 * base_scale), 1.8 * base_scale),
                ((cx + 12 * base_scale, cy - 106 * base_scale), (cx + 22 * base_scale, cy - 100 * base_scale), 1.6 * base_scale),
            ]
            rgba, gray, ink, gt = render_frame_from_shapes(width, height, sh, stray_ticks=ticks, noise_rng=rng)
            line_rgba_list.append(rgba); line_gray_list.append(gray); ink_alpha_list.append(ink); gt_labels_list.append(gt)

    else:
        raise ValueError(f"Unknown shot_name: {shot_name}")

    return ShotData(
        name=shot_name,
        category=cat,
        width=width,
        height=height,
        line_rgba=line_rgba_list,
        line_gray=line_gray_list,
        ink_alpha=ink_alpha_list,
        gt_labels=gt_labels_list,
        meta=meta,
    )


ALL_SHOTS = [
    "01_walk_clean",
    "02_walk_gaps_4px",
    "03_thin_hair_fingers_6px",
    "04_thin_hair_fingers_8px",
    "05_smear_jump_45px",
    "06_full_occlusion_reentry",
    "07_sketchy_double_strokes",
    "08_arm_splits_torso",
    "09_head_turn_blink",
    "10_scan_grain_aa_brush",
    "11_cape_billow_scale",
    "12_two_char_crossing",
    "13_full_24f_1080p_stress",
]


def generate_single_frame_gap_suite(width: int = 1920, height: int = 1080) -> list[tuple[str, float, np.ndarray, np.ndarray, np.ndarray]]:
    """Return list of (case_name, gap_px, line_gray, ink_alpha, gt_labels) at 1080p for 2, 4, 6, 8 px gaps."""
    s = height / 540.0
    cases = []
    for gap_px in (2.0, 4.0, 6.0, 8.0):
        # Standard articulated pose + thin hair/fingers pose at each gap size!
        for variant, thin in (("std", False), ("thin_fingers_hair", True)):
            sh = _build_humanoid(
                width * 0.50, height * 0.56, s * (1.05 if thin else 1.0), 0.75,
                gap_px=gap_px, thin_fingers=thin, thin_hair_strands=thin, show_cape=not thin,
            )
            _, gray, ink, gt = render_frame_from_shapes(width, height, sh)
            cases.append((f"gap_{int(gap_px)}px_{variant}", gap_px, gray, ink, gt))
    return cases
