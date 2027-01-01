from __future__ import annotations

"""Vector-to-raster-to-GPv3 cross-frame cel-fill pipeline for Blender 4.3+ / 5.x.

Zero pip dependencies: uses Blender's built-in Python + bundled _engine/standalone.py
(auto-compiling _accel.c via ctypes when a C compiler exists, else pure-Python stdlib).
"""

from array import array
import ctypes
from dataclasses import dataclass, field
import math
from typing import Any

try:
    from ._engine import standalone as _st
except ImportError:
    from cel_fill import standalone as _st  # type: ignore[no-redef]

Swatch = _st.Swatch


@dataclass
class Stroke2D:
    points: list[tuple[float, float]]
    radii: list[float]
    color_srgb: tuple[int, int, int, int]
    is_filled: bool = False
    fill_color_srgb: tuple[int, int, int, int] | None = None
    cyclic: bool = False
    fill_id: int = 0
    hide_stroke: bool = False


@dataclass
class GPFrameInput:
    frame_number: int
    line_strokes: list[Stroke2D]
    seed_strokes: list[Stroke2D] = field(default_factory=list)
    barrier_strokes: list[Stroke2D] = field(default_factory=list)


@dataclass
class GPFillPolygon:
    swatch_id: int
    points_2d: list[tuple[float, float]]
    depth: int


@dataclass
class GPPropagationOutput:
    frame_numbers: list[int]
    swatches: list[Swatch]
    fill_polygons: dict[int, list[GPFillPolygon]]
    shadow_polygons: dict[int, list[list[tuple[float, float]]]]
    low_conf_frames: list[tuple[int, float, int]]
    kage_pixels_total: int
    raster_size: tuple[int, int]
    backend_used: str
    low_conf_regions: dict[int, list[int]] = field(default_factory=dict)
    flagged_loops_2d: dict[int, list[list[tuple[float, float]]]] = field(default_factory=dict)
    flagged_loops_3d: dict[int, list[list[tuple[float, float, float]]]] = field(default_factory=dict)
    flagged_region_loops_2d: dict[int, list[tuple[int, list[list[tuple[float, float]]]]]] = field(default_factory=dict)
    flagged_region_loops_3d: dict[int, list[tuple[int, list[list[tuple[float, float, float]]]]]] = field(default_factory=dict)


@dataclass
class DrawingPlane3D:
    origin: tuple[float, float, float]
    u_vec: tuple[float, float, float]
    v_vec: tuple[float, float, float]
    n_vec: tuple[float, float, float]

    def project(self, p: tuple[float, float, float]) -> tuple[float, float]:
        dx = p[0] - self.origin[0]
        dy = p[1] - self.origin[1]
        dz = p[2] - self.origin[2]
        return (
            dx * self.u_vec[0] + dy * self.u_vec[1] + dz * self.u_vec[2],
            dx * self.v_vec[0] + dy * self.v_vec[1] + dz * self.v_vec[2],
        )

    def unproject(self, u: float, v: float) -> tuple[float, float, float]:
        return (
            self.origin[0] + u * self.u_vec[0] + v * self.v_vec[0],
            self.origin[1] + u * self.u_vec[1] + v * self.v_vec[1],
            self.origin[2] + u * self.u_vec[2] + v * self.v_vec[2],
        )


def linear_to_srgb_u8(c: float) -> int:
    v = max(0.0, min(1.0, float(c)))
    s = 12.92 * v if v <= 0.0031308 else 1.055 * (v ** (1.0 / 2.4)) - 0.055
    return max(0, min(255, int(round(s * 255.0))))


def srgb_u8_to_linear(u: int) -> float:
    s = max(0.0, min(1.0, float(u) / 255.0))
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def hex_to_linear_rgba(hex_str: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    r, g, b = _st.hex_to_rgb(hex_str)
    return (srgb_u8_to_linear(r), srgb_u8_to_linear(g), srgb_u8_to_linear(b), float(alpha))


def _blend_pixel_over(buf: bytearray, off: int, r: int, g: int, b: int, a: int, dark_dominant: bool) -> None:
    if a <= 0:
        return
    if dark_dominant:
        if a >= 255:
            buf[off], buf[off + 1], buf[off + 2], buf[off + 3] = r, g, b, 255
        else:
            inv = 255 - a
            buf[off] = (r * a + buf[off] * inv + 127) // 255
            buf[off + 1] = (g * a + buf[off + 1] * inv + 127) // 255
            buf[off + 2] = (b * a + buf[off + 2] * inv + 127) // 255
            buf[off + 3] = min(255, a + (buf[off + 3] * inv + 127) // 255)
    else:
        # Non-dark chromatic/seed stroke: never overwrite already-drawn dark main ink
        if buf[off + 3] == 0 or (buf[off] > 235 and buf[off + 1] > 235 and buf[off + 2] > 235):
            if a >= 255 or buf[off + 3] == 0:
                buf[off], buf[off + 1], buf[off + 2], buf[off + 3] = r, g, b, a
            else:
                inv = 255 - a
                buf[off] = (r * a + buf[off] * inv + 127) // 255
                buf[off + 1] = (g * a + buf[off + 1] * inv + 127) // 255
                buf[off + 2] = (b * a + buf[off + 2] * inv + 127) // 255
                buf[off + 3] = min(255, a + (buf[off + 3] * inv + 127) // 255)


def _draw_disk_rgba(
    buf: bytearray, W: int, H: int, cx: int, cy: int, rad: int, rgba: tuple[int, int, int, int]
) -> None:
    r, g, b, a = rgba
    if a <= 0:
        return
    dark_dom = r < 64 and g < 64 and b < 64
    r2 = rad * rad
    y0 = max(0, cy - rad)
    y1 = min(H - 1, cy + rad)
    x0 = max(0, cx - rad)
    x1 = min(W - 1, cx + rad)
    for y in range(y0, y1 + 1):
        dy = y - cy
        dy2 = dy * dy
        row = y * W
        for x in range(x0, x1 + 1):
            dx = x - cx
            if dx * dx + dy2 <= r2:
                _blend_pixel_over(buf, (row + x) * 4, r, g, b, a, dark_dom)


def _draw_polyline_rgba(
    buf: bytearray,
    W: int,
    H: int,
    pts_px: list[tuple[float, float]],
    radii_px: list[float],
    rgba: tuple[int, int, int, int],
    cyclic: bool = False,
    *,
    backend: str = "auto",
) -> None:
    n = len(pts_px)
    if n == 0 or rgba[3] <= 0:
        return
    lib = None if backend == "python" else _st._try_load_c_accel()
    if lib is not None:
        xy = array("d")
        for x, y in pts_px:
            xy.append(float(x))
            xy.append(float(y))
        if radii_px and len(radii_px) >= n:
            rads = array("d", (float(radii_px[i]) for i in range(n)))
        elif radii_px:
            last_r = float(radii_px[-1])
            rads = array("d", (float(radii_px[i]) if i < len(radii_px) else last_r for i in range(n)))
        else:
            rads = array("d", [1.5]) * n
        lib.cf_raster_polyline_rgba(
            _st._u8_ptr(buf), W, H, _st._f64_ptr(xy), _st._f64_ptr(rads), n,
            rgba[0], rgba[1], rgba[2], rgba[3], 1 if cyclic else 0,
        )
        return
    if n == 1:
        rad = max(1, int(round(radii_px[0] if radii_px else 1.5)))
        _draw_disk_rgba(buf, W, H, int(round(pts_px[0][0])), int(round(pts_px[0][1])), rad, rgba)
        return
    segs = n if (cyclic and n > 2) else n - 1
    for i in range(segs):
        x0, y0 = pts_px[i]
        x1, y1 = pts_px[(i + 1) % n]
        r0 = radii_px[i] if i < len(radii_px) else 1.5
        r1 = radii_px[(i + 1) % n] if ((i + 1) % n) < len(radii_px) else r0
        dist = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(math.ceil(dist * 1.25)))
        for s in range(steps + 1):
            t = s / steps
            px = int(round(x0 + (x1 - x0) * t))
            py = int(round(y0 + (y1 - y0) * t))
            rad = max(1, int(round(r0 + (r1 - r0) * t)))
            _draw_disk_rgba(buf, W, H, px, py, rad, rgba)


def _fill_compound_polygons_rgba(
    buf: bytearray,
    W: int,
    H: int,
    polys_px: list[list[tuple[float, float]]],
    rgba: tuple[int, int, int, int],
    *,
    overwrite: bool = True,
    backend: str = "auto",
) -> None:
    """Fast scanline-bucketed even-odd compound polygon fill (2x2/3x3 AA for ink, 1x exact for seeds)."""
    r, g, b, a = rgba
    if a <= 0:
        return
    valid = [p for p in polys_px if len(p) >= 3]
    if not valid:
        return
    lib = None if backend == "python" else _st._try_load_c_accel()
    if lib is not None:
        xy = array("d")
        offs = array("i", [0])
        for pts_px in valid:
            for x, y in pts_px:
                xy.append(float(x))
                xy.append(float(y))
            offs.append(len(xy) >> 1)
        lib.cf_raster_compound_polys_rgba(
            _st._u8_ptr(buf), W, H, _st._f64_ptr(xy), _st._i32_ptr(offs), len(valid),
            r, g, b, a, 1 if overwrite else 0,
        )
        return
    dark_dom = r < 64 and g < 64 and b < 64

    if not overwrite:
        # Fast span-level supersampled AA: 2x2 at >=1000 px, 3x3 at lower res to prevent thin-stroke pinholes without bloat.
        ss = 2 if max(W, H) >= 1000 else 3
        Ws = W * ss
        Hs = H * ss
        buckets_aa: dict[int, list[tuple[float, float, float]]] = {}
        y_lo_aa = Hs
        y_hi_aa = -1
        ssf = float(ss)
        for pts_px in valid:
            n = len(pts_px)
            for i in range(n):
                x0 = pts_px[i][0] * ssf
                y0 = pts_px[i][1] * ssf
                x1 = pts_px[(i + 1) % n][0] * ssf
                y1 = pts_px[(i + 1) % n][1] * ssf
                if y0 == y1:
                    continue
                if y0 > y1:
                    x0, y0, x1, y1 = x1, y1, x0, y0
                ys0 = max(0, int(math.ceil(y0 - 0.5)))
                ys1 = min(Hs - 1, int(math.ceil(y1 - 0.5)) - 1)
                if ys0 > ys1:
                    continue
                inv_m = (x1 - x0) / (y1 - y0)
                if ys0 < y_lo_aa:
                    y_lo_aa = ys0
                if ys1 > y_hi_aa:
                    y_hi_aa = ys1
                edge = (x0, y0, inv_m)
                for sy in range(ys0, ys1 + 1):
                    lst = buckets_aa.get(sy)
                    if lst is None:
                        buckets_aa[sy] = [edge]
                    else:
                        lst.append(edge)
        if y_lo_aa > y_hi_aa:
            return
        cov = bytearray(W * H)
        if ss == 2:
            for sy in range(y_lo_aa, y_hi_aa + 1):
                edges = buckets_aa.get(sy)
                if not edges or len(edges) < 2:
                    continue
                yf = sy + 0.5
                xs = [x0 + (yf - y0) * inv_m for x0, y0, inv_m in edges]
                xs.sort()
                row_off = (sy >> 1) * W
                for k in range(0, len(xs) - 1, 2):
                    xa = max(0, int(math.ceil(xs[k] - 0.5)))
                    xb = min(Ws - 1, int(math.ceil(xs[k + 1] - 0.5)) - 1)
                    if xa > xb:
                        continue
                    if xa & 1:
                        cov[row_off + (xa >> 1)] += 1
                        xa += 1
                    if xa <= xb and (xb & 1) == 0:
                        cov[row_off + (xb >> 1)] += 1
                        xb -= 1
                    if xa <= xb:
                        px0 = xa >> 1
                        px1 = (xb >> 1) + 1
                        for px in range(px0, px1):
                            cov[row_off + px] += 2
            for idx, c in enumerate(cov):
                if c:
                    aa = (a * c + 2) >> 2
                    _blend_pixel_over(buf, idx * 4, r, g, b, aa, dark_dom)
        else:
            for sy in range(y_lo_aa, y_hi_aa + 1):
                edges = buckets_aa.get(sy)
                if not edges or len(edges) < 2:
                    continue
                yf = sy + 0.5
                xs = [x0 + (yf - y0) * inv_m for x0, y0, inv_m in edges]
                xs.sort()
                row_off = (sy // 3) * W
                for k in range(0, len(xs) - 1, 2):
                    xa = max(0, int(math.ceil(xs[k] - 0.5)))
                    xb = min(Ws - 1, int(math.ceil(xs[k + 1] - 0.5)) - 1)
                    if xa > xb:
                        continue
                    pa = xa // 3
                    pb = xb // 3
                    if pa == pb:
                        cov[row_off + pa] += xb - xa + 1
                    else:
                        cov[row_off + pa] += 3 - (xa % 3)
                        cov[row_off + pb] += (xb % 3) + 1
                        for px in range(pa + 1, pb):
                            cov[row_off + px] += 3
            for idx, c in enumerate(cov):
                if c:
                    aa = (a * c + 4) // 9
                    _blend_pixel_over(buf, idx * 4, r, g, b, aa, dark_dom)
        return

    buckets: dict[int, list[tuple[float, float, float]]] = {}
    y_lo_all = H
    y_hi_all = -1
    for pts_px in valid:
        n = len(pts_px)
        for i in range(n):
            x0, y0 = pts_px[i]
            x1, y1 = pts_px[(i + 1) % n]
            if y0 == y1:
                continue
            if y0 > y1:
                x0, y0, x1, y1 = x1, y1, x0, y0
            ys0 = max(0, int(math.ceil(y0 - 0.5)))
            ys1 = min(H - 1, int(math.ceil(y1 - 0.5)) - 1)
            if ys0 > ys1:
                continue
            inv_m = (x1 - x0) / (y1 - y0)
            if ys0 < y_lo_all:
                y_lo_all = ys0
            if ys1 > y_hi_all:
                y_hi_all = ys1
            edge = (x0, y0, inv_m)
            for y in range(ys0, ys1 + 1):
                lst = buckets.get(y)
                if lst is None:
                    buckets[y] = [edge]
                else:
                    lst.append(edge)

    if y_lo_all > y_hi_all:
        return

    for y in range(y_lo_all, y_hi_all + 1):
        edges = buckets.get(y)
        if not edges or len(edges) < 2:
            continue
        yf = y + 0.5
        xs = [x0 + (yf - y0) * inv_m for x0, y0, inv_m in edges]
        xs.sort()
        row = y * W
        for k in range(0, len(xs) - 1, 2):
            xa = max(0, int(math.ceil(xs[k] - 0.5)))
            xb = min(W - 1, int(math.ceil(xs[k + 1] - 0.5)) - 1)
            for x in range(xa, xb + 1):
                off = (row + x) * 4
                buf[off] = r
                buf[off + 1] = g
                buf[off + 2] = b
                buf[off + 3] = a


def _fill_polygon_rgba(
    buf: bytearray, W: int, H: int, pts_px: list[tuple[float, float]], rgba: tuple[int, int, int, int],
    *, backend: str = "auto",
) -> None:
    """Scanline even-odd polygon fill (used for filled GPv3 seed strokes)."""
    _fill_compound_polygons_rgba(buf, W, H, [pts_px], rgba, overwrite=True, backend=backend)


# ---------------------------------------------------------------------------
# Exact Pixel-Crack Contour Tracing + Chaikin Smoothing + Eberly Hole Bridging
# ---------------------------------------------------------------------------

def _signed_area_2d(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    acc = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        acc += x0 * y1 - x1 * y0
    return 0.5 * acc


def _point_in_poly(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > py) != (y1 > py):
            xi = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if px < xi:
                inside = not inside
    return inside


def _collapse_collinear(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    n = len(pts)
    if n <= 3:
        return pts
    out: list[tuple[float, float]] = []
    for i in range(n):
        p0 = pts[(i - 1) % n]
        p1 = pts[i]
        p2 = pts[(i + 1) % n]
        cross = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])
        if abs(cross) > 1e-9:
            out.append(p1)
    return out if len(out) >= 3 else pts


def _rdp_open(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    if len(pts) <= 2:
        return pts
    x0, y0 = pts[0]
    x1, y1 = pts[-1]
    dx, dy = x1 - x0, y1 - y0
    ln = math.hypot(dx, dy)
    best_i = -1
    best_d = -1.0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        if ln < 1e-9:
            d = math.hypot(px - x0, py - y0)
        else:
            d = abs(dy * (px - x0) - dx * (py - y0)) / ln
        if d > best_d:
            best_d = d
            best_i = i
    if best_d > eps and best_i > 0:
        left = _rdp_open(pts[: best_i + 1], eps)
        right = _rdp_open(pts[best_i:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def _rdp_closed(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    pts = _collapse_collinear(pts)
    if len(pts) <= 4 or eps <= 0.0:
        return pts
    p0 = pts[0]
    far_i = max(range(1, len(pts)), key=lambda i: (pts[i][0] - p0[0]) ** 2 + (pts[i][1] - p0[1]) ** 2)
    a = _rdp_open(pts[: far_i + 1], eps)
    b = _rdp_open(pts[far_i:] + [pts[0]], eps)
    merged = a[:-1] + b[:-1]
    return merged if len(merged) >= 3 else pts


def _smooth_closed_loop(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Single corner-cutting Chaikin pass removing 90-degree pixel-crack staircases cleanly."""
    n = len(pts)
    if n < 5:
        return pts
    out: list[tuple[float, float]] = []
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        # Keep sharp long edges (>16 px) crisper by tightening cut ratio on long segments
        ln = math.hypot(x1 - x0, y1 - y0)
        t = 0.25 if ln <= 12.0 else min(0.25, 3.0 / ln)
        out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
        out.append((x0 + (x1 - x0) * (1.0 - t), y0 + (y1 - y0) * (1.0 - t)))
    return out


def _unpack_c_loops(xy: array, offs: array, n_loops: int) -> list[list[tuple[float, float]]]:
    loops: list[list[tuple[float, float]]] = []
    for li in range(n_loops):
        s0 = offs[li]
        s1 = offs[li + 1]
        if s1 - s0 >= 3:
            loops.append([(float(xy[k * 2]), float(xy[k * 2 + 1])) for k in range(s0, s1)])
    return loops


def _trace_region_loops_c99(
    lib: Any,
    region_map: array,
    ink_alpha: bytearray | None,
    kage_map: bytearray | None,
    W: int,
    H: int,
    rid: int,
    bbox: tuple[int, int, int, int],
    do_tuck: bool,
) -> list[list[tuple[float, float]]] | None:
    x0, y0, x1, y1 = bbox
    if x1 < x0 or y1 < y0:
        return []
    u8_null = ctypes.POINTER(ctypes.c_uint8)()
    ink_p = _st._u8_ptr(ink_alpha) if (do_tuck and ink_alpha is not None and len(ink_alpha) == W * H) else u8_null
    kage_p = _st._u8_ptr(kage_map) if (do_tuck and kage_map is not None and len(kage_map) == W * H) else u8_null
    bw = x1 - x0 + 3
    bh = y1 - y0 + 3
    cap_pts = max(1024, (bw + bh) * 6)
    cap_loops = 256
    rm_p = _st._i32_ptr(region_map)
    while True:
        xy = array("i", [0]) * (cap_pts * 2)
        offs = array("i", [0]) * (cap_loops + 1)
        nl = ctypes.c_int(0)
        res = int(lib.cf_trace_region_loops_bbox(
            rm_p, ink_p, kage_p, W, H, int(rid), int(x0), int(y0), int(x1), int(y1),
            1 if do_tuck else 0, _st._i32_ptr(xy), cap_pts, _st._i32_ptr(offs), cap_loops + 1, ctypes.byref(nl),
        ))
        if res == -2147483648:
            return None
        if res >= 0:
            return _unpack_c_loops(xy, offs, nl.value)
        cap_pts = max(cap_pts * 2, (-res) + 64)
        cap_loops = max(cap_loops * 2, nl.value + 64)


def _trace_mask_loops(
    mask: bytearray, W: int, H: int, *, backend: str = "auto"
) -> list[list[tuple[float, float]]]:
    """Trace exact simple closed crack-boundary loops around foreground pixels (mask == 1).
    Outer boundaries have positive signed area (CW in image +y-down coords); holes have negative area.
    """
    lib = None if backend == "python" else _st._try_load_c_accel()
    if lib is not None and W > 0 and H > 0:
        cap_pts = max(2048, (W + H) * 8)
        cap_loops = 512
        mp = _st._u8_ptr(mask)
        while True:
            xy = array("i", [0]) * (cap_pts * 2)
            offs = array("i", [0]) * (cap_loops + 1)
            nl = ctypes.c_int(0)
            res = int(lib.cf_trace_mask_loops_bbox(
                mp, W, H, _st._i32_ptr(xy), cap_pts, _st._i32_ptr(offs), cap_loops + 1, ctypes.byref(nl),
            ))
            if res == -2147483648:
                break
            if res >= 0:
                return _unpack_c_loops(xy, offs, nl.value)
            cap_pts = max(cap_pts * 2, (-res) + 64)
            cap_loops = max(cap_loops * 2, nl.value + 64)

    adj: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def _add(u: tuple[int, int], v: tuple[int, int]) -> None:
        lst = adj.get(u)
        if lst is None:
            adj[u] = [v]
        else:
            lst.append(v)

    for y in range(H):
        row = y * W
        for x in range(W):
            if not mask[row + x]:
                continue
            if y == 0 or not mask[row - W + x]:
                _add((x, y), (x + 1, y))
            if x == W - 1 or not mask[row + x + 1]:
                _add((x + 1, y), (x + 1, y + 1))
            if y == H - 1 or not mask[row + W + x]:
                _add((x + 1, y + 1), (x, y + 1))
            if x == 0 or not mask[row + x - 1]:
                _add((x, y + 1), (x, y))

    loops: list[list[tuple[float, float]]] = []
    while adj:
        start_u = next(iter(adj))
        u = start_u
        v = adj[u].pop()
        if not adj[u]:
            del adj[u]
        pts: list[tuple[float, float]] = [(float(u[0]), float(u[1]))]
        prev_dx, prev_dy = v[0] - u[0], v[1] - u[1]
        cur = v
        guard = 0
        while cur != start_u and guard < (W + 1) * (H + 1) * 4:
            guard += 1
            pts.append((float(cur[0]), float(cur[1])))
            cands = adj.get(cur)
            if not cands:
                break
            if len(cands) == 1:
                nxt = cands.pop()
                del adj[cur]
            else:
                right_dx, right_dy = -prev_dy, prev_dx
                pick_idx = 0
                for ci, cand in enumerate(cands):
                    cdx, cdy = cand[0] - cur[0], cand[1] - cur[1]
                    if cdx == right_dx and cdy == right_dy:
                        pick_idx = ci
                        break
                nxt = cands.pop(pick_idx)
                if not cands:
                    del adj[cur]
            prev_dx, prev_dy = nxt[0] - cur[0], nxt[1] - cur[1]
            cur = nxt
        if len(pts) >= 3:
            loops.append(pts)
    return loops


def _orient2d(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: tuple[float, float], b: tuple[float, float], p: tuple[float, float], eps: float = 1e-9) -> bool:
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def _segments_strictly_intersect(
    a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]
) -> bool:
    """Return True if closed segments ab and cd intersect anywhere other than shared endpoints."""
    eps = 1e-9
    if (
        (abs(a[0] - c[0]) < eps and abs(a[1] - c[1]) < eps)
        or (abs(a[0] - d[0]) < eps and abs(a[1] - d[1]) < eps)
        or (abs(b[0] - c[0]) < eps and abs(b[1] - c[1]) < eps)
        or (abs(b[0] - d[0]) < eps and abs(b[1] - d[1]) < eps)
    ):
        return False
    o1 = _orient2d(a, b, c)
    o2 = _orient2d(a, b, d)
    o3 = _orient2d(c, d, a)
    o4 = _orient2d(c, d, b)
    if (o1 > eps and o2 < -eps or o1 < -eps and o2 > eps) and (o3 > eps and o4 < -eps or o3 < -eps and o4 > eps):
        return True
    if abs(o1) <= eps and _on_segment(a, b, c):
        return True
    if abs(o2) <= eps and _on_segment(a, b, d):
        return True
    if abs(o3) <= eps and _on_segment(c, d, a):
        return True
    if abs(o4) <= eps and _on_segment(c, d, b):
        return True
    return False


def _bridge_is_visible(
    outer: list[tuple[float, float]],
    hole: list[tuple[float, float]],
    bi: int,
    bj: int,
    extra_holes: list[list[tuple[float, float]]] | None = None,
) -> bool:
    """Verify segment outer[bi] <-> hole[bj] crosses zero polygon edges and stays inside outer & outside hole."""
    a = outer[bi]
    b = hole[bj]
    mx = 0.5 * (a[0] + b[0])
    my = 0.5 * (a[1] + b[1])
    if not _point_in_poly(mx, my, outer):
        return False
    if _point_in_poly(mx, my, hole):
        return False
    no = len(outer)
    for k in range(no):
        c, d = outer[k], outer[(k + 1) % no]
        if _segments_strictly_intersect(a, b, c, d):
            return False
    nh = len(hole)
    for k in range(nh):
        c, d = hole[k], hole[(k + 1) % nh]
        if _segments_strictly_intersect(a, b, c, d):
            return False
    if extra_holes:
        for eh in extra_holes:
            ne = len(eh)
            for k in range(ne):
                if _segments_strictly_intersect(a, b, eh[k], eh[(k + 1) % ne]):
                    return False
    return True


def _splice_holes_into_outer(
    outer: list[tuple[float, float]], holes: list[list[tuple[float, float]]]
) -> list[tuple[float, float]]:
    """Connect inner hole loops into outer boundary rightmost-first via visibility-verified keyhole bridges."""
    if not holes:
        return outer
    # Sort holes descending by rightmost vertex x (Eberly's algorithm: prevents bridge-crossing between multiple holes!)
    ordered = sorted(holes, key=lambda h: max(p[0] for p in h), reverse=True)
    cur_outer = outer
    for hi, hole in enumerate(ordered):
        remaining = ordered[hi + 1 :]
        # Start from rightmost vertex of hole (guaranteed convex vertex facing outer!)
        bj = max(range(len(hole)), key=lambda j: (hole[j][0], -hole[j][1]))
        hx, hy = hole[bj]

        # Candidate outer vertices sorted by distance to M=(hx, hy), preferring vertices to the right of M first
        cand_outer = sorted(
            range(len(cur_outer)),
            key=lambda i: (
                0 if cur_outer[i][0] >= hx - 1e-6 else 1,
                (cur_outer[i][0] - hx) ** 2 + (cur_outer[i][1] - hy) ** 2,
            ),
        )
        picked: tuple[int, int] | None = None
        for bi in cand_outer:
            if _bridge_is_visible(cur_outer, hole, bi, bj, remaining):
                picked = (bi, bj)
                break
        if picked is None:
            # General fallback across all pairs sorted by Euclidean distance
            pairs = sorted(
                ((i, j) for j in range(len(hole)) for i in range(len(cur_outer))),
                key=lambda ij: (cur_outer[ij[0]][0] - hole[ij[1]][0]) ** 2 + (cur_outer[ij[0]][1] - hole[ij[1]][1]) ** 2,
            )
            for bi, bj2 in pairs:
                if _bridge_is_visible(cur_outer, hole, bi, bj2, remaining):
                    picked = (bi, bj2)
                    break
        if picked is None:
            # Absolute fallback (degenerate overlapping vertex case)
            bi = cand_outer[0]
            picked = (bi, bj)
        bi, bj = picked
        rotated_hole = hole[bj:] + hole[:bj]
        cur_outer = cur_outer[: bi + 1] + rotated_hole + [rotated_hole[0], cur_outer[bi]] + cur_outer[bi + 1 :]
    return cur_outer


def _loop_has_self_intersection(pts: list[tuple[float, float]], *, backend: str = "auto") -> bool:
    """Fast bbox-pruned check ensuring simplified polygons never create bow-tie folds for GPv3 triangulation."""
    n = len(pts)
    if n < 4:
        return False
    lib = None if backend == "python" else _st._try_load_c_accel()
    if lib is not None:
        xy = array("d")
        for x, y in pts:
            xy.append(float(x))
            xy.append(float(y))
        rc = int(lib.cf_loop_has_self_intersection(_st._f64_ptr(xy), n))
        if rc >= 0:
            return bool(rc)
    # Precompute edge bounding boxes for fast rejection
    bboxes = []
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        bboxes.append((
            a[0] if a[0] < b[0] else b[0],
            a[1] if a[1] < b[1] else b[1],
            a[0] if a[0] > b[0] else b[0],
            a[1] if a[1] > b[1] else b[1],
        ))
    for i in range(n):
        ax0, ay0, ax1, ay1 = bboxes[i]
        a, b = pts[i], pts[(i + 1) % n]
        j_end = n - 1 if i == 0 else n
        for j in range(i + 2, j_end):
            bx0, by0, bx1, by1 = bboxes[j]
            if ax1 < bx0 or bx1 < ax0 or ay1 < by0 or by1 < ay0:
                continue
            c, d = pts[j], pts[(j + 1) % n]
            if _segments_strictly_intersect(a, b, c, d):
                return True
    return False


def _simplify_simple_loop(
    lp: list[tuple[float, float]], simplify_eps: float, *, backend: str = "auto"
) -> list[tuple[float, float]]:
    """Simplify + smooth a closed crack-boundary loop while guaranteeing zero self-intersections."""
    rdp = _rdp_closed(lp, simplify_eps)
    cand = _smooth_closed_loop(rdp)
    if not _loop_has_self_intersection(cand, backend=backend):
        return cand
    if not _loop_has_self_intersection(rdp, backend=backend):
        return rdp
    rdp_tight = _rdp_closed(lp, min(0.35, simplify_eps * 0.5))
    if not _loop_has_self_intersection(rdp_tight, backend=backend):
        return rdp_tight
    return _collapse_collinear(lp)


def _vectorize_loops_with_holes(
    loops: list[list[tuple[float, float]]],
    *,
    simplify_eps: float,
    min_area: float = 9.0,
    hole_filter: Any = None,
    backend: str = "auto",
) -> list[list[tuple[float, float]]]:
    outers: list[list[tuple[float, float]]] = []
    holes: list[list[tuple[float, float]]] = []
    for lp in loops:
        area = _signed_area_2d(lp)
        if abs(area) < min_area:
            continue
        simp = _simplify_simple_loop(lp, simplify_eps, backend=backend)
        if area > 0.0:
            outers.append(simp)
        elif area < 0.0:
            if hole_filter is None or hole_filter(lp):
                holes.append(simp)

    outer_holes: list[list[list[tuple[float, float]]]] = [[] for _ in outers]
    for hole in holes:
        hx, hy = hole[0]
        # Assign to smallest enclosing outer polygon (handles nested outer islands cleanly!)
        best_oi = -1
        best_area = 1e18
        for oi, outer in enumerate(outers):
            if _point_in_poly(hx, hy, outer):
                a = abs(_signed_area_2d(outer))
                if a < best_area:
                    best_area = a
                    best_oi = oi
        if best_oi >= 0:
            outer_holes[best_oi].append(hole)

    result: list[list[tuple[float, float]]] = []
    for oi, outer in enumerate(outers):
        poly = _splice_holes_into_outer(outer, outer_holes[oi])
        if len(poly) >= 3:
            result.append(poly)
    return result


def _vectorize_mask_with_holes(
    mask: bytearray,
    W: int,
    H: int,
    *,
    simplify_eps: float,
    min_area: float = 9.0,
    hole_filter: Any = None,
    backend: str = "auto",
) -> list[list[tuple[float, float]]]:
    loops = _trace_mask_loops(mask, W, H, backend=backend)
    return _vectorize_loops_with_holes(
        loops, simplify_eps=simplify_eps, min_area=min_area, hole_filter=hole_filter, backend=backend
    )


def extract_region_polygons(
    region_map: array,
    region_labels: list[int],
    depths: list[int],
    W: int,
    H: int,
    *,
    simplify_eps: float = 0.75,
    ink_alpha: bytearray | None = None,
    kage_map: bytearray | None = None,
    regions_bbox: list[tuple[int, int, int, int]] | None = None,
    regions_area: list[int] | None = None,
    backend: str = "auto",
) -> list[GPFillPolygon]:
    """Convert labeled regions into depth-ordered GPv3 polygons with visibility-safe transparent-hole bridging.

    When ink_alpha is supplied, dilates each region mask up to 2 px strictly into adjacent opaque ink pixels
    (and 1 px into absorbed kage-sen seams) before contour simplification so RDP + Chaikin smoothing never
    pulls fill boundaries out from under vector ink strokes (eliminating 1x white slivers).
    """
    rids = [r for r in range(1, len(region_labels)) if region_labels[r] > 0]
    rids.sort(key=lambda r: (depths[r], r))

    N = W * H

    def _is_transparent_hole(lp: list[tuple[float, float]]) -> bool:
        p0, p1 = lp[0], lp[1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        sx = int(math.floor(0.5 * (p0[0] + p1[0]) + 0.5 * dy))
        sy = int(math.floor(0.5 * (p0[1] + p1[1]) - 0.5 * dx))
        if 0 <= sx < W and 0 <= sy < H:
            hr = region_map[sy * W + sx]
            if hr > 0 and hr < len(region_labels) and region_labels[hr] > 0:
                return False
        return True

    lib = None if backend == "python" else _st._try_load_c_accel()
    if lib is not None and rids:
        n_regions = len(region_labels)
        if regions_bbox is None or regions_area is None:
            a_arr, _sx, _sy, bb_arr, _pm, _rg = _st._dispatch_stats_and_rag(region_map, W, H, n_regions, backend)
            bboxes = [(bb_arr[r * 4], bb_arr[r * 4 + 1], bb_arr[r * 4 + 2], bb_arr[r * 4 + 3]) for r in range(n_regions)]
            areas = [int(a_arr[r]) for r in range(n_regions)]
        else:
            bboxes = regions_bbox
            areas = regions_area
        out_polys: list[GPFillPolygon] = []
        do_tuck = (ink_alpha is not None and len(ink_alpha) == N) or (kage_map is not None and len(kage_map) == N)
        c99_oom = False
        for rid in rids:
            if areas[rid] < 4:
                continue
            loops = _trace_region_loops_c99(lib, region_map, ink_alpha, kage_map, W, H, rid, bboxes[rid], do_tuck)
            if loops is None:
                c99_oom = True
                break
            if not loops:
                continue
            polys = _vectorize_loops_with_holes(
                loops, simplify_eps=simplify_eps, min_area=9.0, hole_filter=_is_transparent_hole, backend=backend
            )
            sw_id = region_labels[rid]
            dep = depths[rid]
            for poly in polys:
                out_polys.append(GPFillPolygon(swatch_id=sw_id, points_2d=poly, depth=dep))
        if not c99_oom:
            return out_polys

    rid_pixels: dict[int, list[int]] = {}
    for i in range(N):
        r = region_map[i]
        if r > 0 and r < len(region_labels) and region_labels[r] > 0:
            lst = rid_pixels.get(r)
            if lst is None:
                rid_pixels[r] = [i]
            else:
                lst.append(i)

    d8 = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
    has_ink = ink_alpha is not None and len(ink_alpha) == N
    has_kage = kage_map is not None and len(kage_map) == N

    out_polys = []
    mask = bytearray(N)
    for rid in rids:
        pix = rid_pixels.get(rid)
        if not pix or len(pix) < 4:
            continue
        for idx in pix:
            mask[idx] = 1
        extra_idx: list[int] = []
        if has_ink or has_kage:
            # 1-px under-ink tuck covers RDP/Chaikin corner pull (zero 1x white slivers) without pinching acute folds.
            for idx in pix:
                cx = idx % W
                cy = idx // W
                for dx, dy in d8:
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < W and 0 <= ny < H:
                        ni = ny * W + nx
                        if mask[ni]:
                            continue
                        if has_ink and ink_alpha[ni] >= 32:  # type: ignore[index]
                            mask[ni] = 1
                            extra_idx.append(ni)
                        elif has_kage and kage_map[ni] > 0 and (dx == 0 or dy == 0):  # type: ignore[index]
                            mask[ni] = 1
                            extra_idx.append(ni)
        polys = _vectorize_mask_with_holes(
            mask, W, H, simplify_eps=simplify_eps, min_area=9.0, hole_filter=_is_transparent_hole, backend="python"
        )
        for idx in pix:
            mask[idx] = 0
        for idx in extra_idx:
            mask[idx] = 0

        sw_id = region_labels[rid]
        dep = depths[rid]
        for poly in polys:
            out_polys.append(GPFillPolygon(swatch_id=sw_id, points_2d=poly, depth=dep))
    return out_polys


def extract_binary_mask_polygons(
    alpha_mask: bytearray, W: int, H: int, *, thresh: int = 128, simplify_eps: float = 0.85, backend: str = "auto"
) -> list[list[tuple[float, float]]]:
    """Vectorize a binary shadow alpha mask preserving ring-shaped shadow interior holes cleanly."""
    mask = bytearray(1 if a >= thresh else 0 for a in alpha_mask)
    return _vectorize_mask_with_holes(mask, W, H, simplify_eps=simplify_eps, min_area=4.0, hole_filter=None, backend=backend)


def _is_cropped_border(
    line_pts: list[tuple[float, float]],
    target: float,
    span_axis: float,
    span_perp: float,
    *,
    is_u: bool,
) -> bool:
    """Detect whether line artwork is cropped flush against a straight frame border (e.g. cut-off skirt hem)."""
    tol = max(1e-5, span_axis * 0.003)
    if is_u:
        perp_vals = [v for u, v in line_pts if abs(u - target) <= tol]
    else:
        perp_vals = [u for u, v in line_pts if abs(v - target) <= tol]
    return len(perp_vals) >= 2 and (max(perp_vals) - min(perp_vals)) >= 0.05 * span_perp


def propagate_gp_sequence_2d(
    frames: list[GPFrameInput],
    *,
    raster_long_edge: int = 1200,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    chroma_thresh: int = 42,
    absorb_kage_sen: bool = True,
    auto_shade_kage: bool = True,
    cel_shadow_enabled: bool = False,
    light_angle_deg: float = -135.0,
    shadow_width_px: float = 12.0,
    simplify_eps: float = 0.75,
    held_barrier_frames: set[int] | None = None,
    backend: str = "auto",
) -> GPPropagationOutput:
    """Pure headless GPv3 2D shot propagation (testable both inside Blender AND via pytest!)."""
    if not frames:
        raise ValueError("No animated keyframes found on the selected Grease Pencil layer.")

    ct = max(12, min(220, int(chroma_thresh)))

    xs: list[float] = []
    ys: list[float] = []
    line_pts: list[tuple[float, float]] = []
    for fr in frames:
        for st in fr.line_strokes:
            for u, v in st.points:
                xs.append(u)
                ys.append(v)
                line_pts.append((u, v))
        for st in fr.seed_strokes + fr.barrier_strokes:
            for u, v in st.points:
                xs.append(u)
                ys.append(v)
    if not xs:
        raise ValueError("Selected Grease Pencil layer has no strokes to calibrate/fill.")

    min_u, max_u = min(xs), max(xs)
    min_v, max_v = min(ys), max(ys)
    span_u = max(1e-4, max_u - min_u)
    span_v = max(1e-4, max_v - min_v)
    pad_u_l = 0.0 if _is_cropped_border(line_pts, min_u, span_u, span_v, is_u=True) else span_u * 0.08
    pad_u_r = 0.0 if _is_cropped_border(line_pts, max_u, span_u, span_v, is_u=True) else span_u * 0.08
    pad_v_b = 0.0 if _is_cropped_border(line_pts, min_v, span_v, span_u, is_u=False) else span_v * 0.08
    pad_v_t = 0.0 if _is_cropped_border(line_pts, max_v, span_v, span_u, is_u=False) else span_v * 0.08
    min_u -= pad_u_l
    max_u += pad_u_r
    min_v -= pad_v_b
    max_v += pad_v_t
    span_u = max_u - min_u
    span_v = max_v - min_v

    long_edge = max(256, min(2048, int(raster_long_edge)))
    if span_u >= span_v:
        W = long_edge
        H = max(64, int(round(long_edge * (span_v / span_u))))
    else:
        H = long_edge
        W = max(64, int(round(long_edge * (span_u / span_v))))
    scale_x = W / span_u
    scale_y = H / span_v
    scale = 0.5 * (scale_x + scale_y)

    def _to_px(u: float, v: float) -> tuple[float, float]:
        return ((u - min_u) * scale_x, (max_v - v) * scale_y)

    def _to_world(px: float, py: float) -> tuple[float, float]:
        if pad_u_l == 0.0 and px <= 1e-6:
            px = -1.0
        elif pad_u_r == 0.0 and px >= W - 1e-6:
            px = W + 1.0
        if pad_v_t == 0.0 and py <= 1e-6:
            py = -1.0
        elif pad_v_b == 0.0 and py >= H - 1e-6:
            py = H + 1.0
        return (min_u + px / scale_x, max_v - py / scale_y)

    line_rgbas: list[bytearray] = []
    seed_bgras: dict[int, bytearray] = {}
    barrier_masks: dict[int, bytearray] = {}

    def _is_kage_col(col: tuple[int, int, int, int]) -> bool:
        r, g, b, a = col
        if a <= 0 or not absorb_kage_sen:
            return False
        chroma = max(r, g, b) - min(r, g, b)
        return chroma >= ct and (255 - max(r, g, b)) <= chroma * 2

    for t, fr in enumerate(frames):
        canvas = bytearray([255] * (W * H * 4))
        # Rasterize kage-sen strokes before dark main ink so main ink always wins at crossings.
        # Group filled strokes sharing a positive fill_id for exact compound even-odd cutout rasterization.
        for is_dark_pass in (False, True):
            fill_groups: dict[tuple[int, tuple[int, int, int, int]], list[list[tuple[float, float]]]] = {}
            single_fills: list[tuple[list[tuple[float, float]], tuple[int, int, int, int]]] = []
            polylines: list[tuple[list[tuple[float, float]], list[float], tuple[int, int, int, int], bool]] = []
            for st in fr.line_strokes:
                pts_px = [_to_px(u, v) for u, v in st.points]
                if st.is_filled and st.fill_color_srgb is not None and st.fill_color_srgb[3] > 0 and len(pts_px) >= 3:
                    f_is_kage = _is_kage_col(st.fill_color_srgb)
                    if (not f_is_kage) == is_dark_pass:
                        if st.fill_id > 0:
                            gk = (st.fill_id, st.fill_color_srgb)
                            grp = fill_groups.get(gk)
                            if grp is None:
                                fill_groups[gk] = [pts_px]
                            else:
                                grp.append(pts_px)
                        else:
                            single_fills.append((pts_px, st.fill_color_srgb))
                if (not st.hide_stroke) and st.color_srgb[3] > 0:
                    s_is_kage = _is_kage_col(st.color_srgb)
                    if (not s_is_kage) == is_dark_pass:
                        min_rad = 0.85 if s_is_kage else 1.2
                        rads_px = [min(4.5, max(min_rad, r * scale)) for r in st.radii] if st.radii else [1.6] * len(pts_px)
                        polylines.append((pts_px, rads_px, st.color_srgb, st.cyclic))
            for (_fid, fcol), grp_polys in fill_groups.items():
                _fill_compound_polygons_rgba(canvas, W, H, grp_polys, fcol, overwrite=False, backend=backend)
            for pts_px, fcol in single_fills:
                _fill_compound_polygons_rgba(canvas, W, H, [pts_px], fcol, overwrite=False, backend=backend)
            for pts_px, rads_px, scol, cyc in polylines:
                _draw_polyline_rgba(canvas, W, H, pts_px, rads_px, scol, cyclic=cyc, backend=backend)
        line_rgbas.append(canvas)

        if fr.seed_strokes:
            sbuf = bytearray(W * H * 4)
            wrote_seed = False
            seed_fill_groups: dict[tuple[int, tuple[int, int, int, int]], list[list[tuple[float, float]]]] = {}
            for st in fr.seed_strokes:
                col = st.fill_color_srgb if (st.is_filled and st.fill_color_srgb) else st.color_srgb
                if col[3] <= 0:
                    continue
                wrote_seed = True
                pts_px = [_to_px(u, v) for u, v in st.points]
                bgra_col = (col[2], col[1], col[0], col[3])
                if st.is_filled and len(pts_px) >= 3:
                    if st.fill_id > 0:
                        gk = (st.fill_id, bgra_col)
                        grp = seed_fill_groups.get(gk)
                        if grp is None:
                            seed_fill_groups[gk] = [pts_px]
                        else:
                            grp.append(pts_px)
                    else:
                        _fill_polygon_rgba(sbuf, W, H, pts_px, bgra_col, backend=backend)
                else:
                    rads_px = [max(1.0, r * scale) for r in st.radii] if st.radii else [1.5] * len(pts_px)
                    _draw_polyline_rgba(sbuf, W, H, pts_px, rads_px, bgra_col, cyclic=st.cyclic, backend=backend)
            for (_fid, bgra_col), grp_polys in seed_fill_groups.items():
                _fill_compound_polygons_rgba(sbuf, W, H, grp_polys, bgra_col, overwrite=True, backend=backend)
            if wrote_seed:
                seed_bgras[t] = sbuf

        if fr.barrier_strokes:
            bbuf = bytearray(W * H * 4)
            for st in fr.barrier_strokes:
                bcol = st.fill_color_srgb if (st.is_filled and st.fill_color_srgb and st.fill_color_srgb[3] > 0) else st.color_srgb
                if bcol[3] <= 0:
                    continue
                pts_px = [_to_px(u, v) for u, v in st.points]
                _draw_polyline_rgba(bbuf, W, H, pts_px, [1.5] * len(pts_px), (255, 0, 255, 255), cyclic=st.cyclic, backend=backend)
            barrier_masks[t] = _st.bgra_to_barrier_mask(bbuf, W, H, backend=backend)
        elif held_barrier_frames and t not in held_barrier_frames:
            barrier_masks[t] = bytearray(W * H)

    cache = _st.analyze_shot_rgba(
        line_rgbas,
        W,
        H,
        max_gap_px=max_gap_px,
        ink_threshold=ink_threshold,
        chroma_thresh=ct,
        absorb_kage_sen=absorb_kage_sen,
        barrier_masks=barrier_masks or None,
        held_barrier_frames=held_barrier_frames,
        backend=backend,
    )

    palette_map: dict[tuple[int, int, int], int] = {}
    swatches: list[Swatch] = []
    keyframe_edits: dict[int, dict[int, int]] = {}
    for t, sbuf in sorted(seed_bgras.items()):
        edits = _st.extract_seeds_from_bgra(cache.frames[t], sbuf, palette_map, swatches, backend=backend)
        if edits:
            keyframe_edits[t] = edits

    if not keyframe_edits:
        raise ValueError(
            "No visible seed strokes found on the seed layer — draw filled shapes or color dabs on Frame 0 first."
        )

    if absorb_kage_sen and auto_shade_kage and 0 in keyframe_edits:
        keyframe_edits[0], swatches = _st.auto_seed_kage_regions(
            cache.frames[0], keyframe_edits[0], swatches
        )

    # Anchor intentionally unpainted interior cutouts on Frame 0 (e.g. donut holes / arm-torso gaps)
    # as explicit transparent background (0) when not bordering an unresolved kage-sen seam.
    if 0 in keyframe_edits:
        f0 = cache.frames[0]
        ed0 = keyframe_edits[0]
        kbc = f0.kage_border_channels
        for r in range(1, f0.n_regions):
            if r in ed0:
                continue
            if any((r, nb) in kbc for nb in f0.regions[r].neighbors):
                continue
            ed0[r] = 0

    result = _st.propagate_labels(cache, keyframe_edits)
    frame_nums = [fr.frame_number for fr in frames]

    fill_polygons: dict[int, list[GPFillPolygon]] = {}
    shadow_polygons: dict[int, list[list[tuple[float, float]]]] = {}
    rad = math.radians(light_angle_deg)
    lx, ly = math.cos(rad), math.sin(rad)

    for t, fr_num in enumerate(frame_nums):
        fa = cache.frames[t]
        depths = [ri.depth for ri in fa.regions]
        bboxes = [ri.bbox for ri in fa.regions]
        areas = [ri.area for ri in fa.regions]
        polys_px = extract_region_polygons(
            fa.region_map,
            result.region_labels[t],
            depths,
            W,
            H,
            simplify_eps=simplify_eps,
            ink_alpha=fa.ink_alpha,
            kage_map=fa.kage_map,
            regions_bbox=bboxes,
            regions_area=areas,
            backend=backend,
        )
        fill_polygons[fr_num] = [
            GPFillPolygon(
                swatch_id=p.swatch_id,
                points_2d=[_to_world(x, y) for x, y in p.points_2d],
                depth=p.depth,
            )
            for p in polys_px
        ]
        if cel_shadow_enabled:
            sh_alpha = _st.compute_cel_shadow(
                result.render_frame(t, backend=backend), W, H, light_x=lx, light_y=ly, width_px=shadow_width_px, backend=backend
            )
            sh_px = extract_binary_mask_polygons(
                sh_alpha, W, H, thresh=128, simplify_eps=simplify_eps + 0.15, backend=backend
            )
            shadow_polygons[fr_num] = [[_to_world(x, y) for x, y in lp] for lp in sh_px]

    raw_flagged = result.flagged_regions(0.65)
    low_conf_regions: dict[int, list[int]] = {}
    flagged_loops_2d: dict[int, list[list[tuple[float, float]]]] = {}
    flagged_region_loops_2d: dict[int, list[tuple[int, list[list[tuple[float, float]]]]]] = {}
    lib_flag = None if backend == "python" else _st._try_load_c_accel()
    for t, rids in raw_flagged.items():
        if t >= len(frame_nums):
            continue
        fnum = frame_nums[t]
        fr_t = cache.frames[t]
        rc_t = result.region_conf[t]
        ordered_rids = sorted(
            (int(r) for r in rids),
            key=lambda rid: (float(rc_t[rid]), -int(fr_t.regions[rid].area), int(rid)),
        )
        low_conf_regions[fnum] = ordered_rids
        rm = fr_t.region_map
        all_loops_2d: list[list[tuple[float, float]]] = []
        reg_loops_list: list[tuple[int, list[list[tuple[float, float]]]]] = []
        for rid in ordered_rids:
            bb = fr_t.regions[rid].bbox
            loops_px = _trace_region_loops_c99(lib_flag, rm, None, None, W, H, rid, bb, do_tuck=False) if lib_flag is not None else None
            if loops_px is None:
                x0, y0, x1, y1 = bb
                bw, bh = x1 - x0 + 1, y1 - y0 + 1
                sub = bytearray(bw * bh)
                for ly in range(bh):
                    g_off = (y0 + ly) * W + x0
                    l_off = ly * bw
                    for lx in range(bw):
                        if rm[g_off + lx] == rid:
                            sub[l_off + lx] = 1
                raw_sub_loops = _trace_mask_loops(sub, bw, bh, backend="python")
                loops_px = [[(x + x0, y + y0) for x, y in lp] for lp in raw_sub_loops]
            r_loops_2d: list[list[tuple[float, float]]] = []
            for lp in loops_px:
                if abs(_signed_area_2d(lp)) < 9.0:
                    continue
                simp = _rdp_closed(lp, 1.5)
                if len(simp) >= 3:
                    wlp = [_to_world(x, y) for x, y in simp]
                    r_loops_2d.append(wlp)
                    all_loops_2d.append(wlp)
            reg_loops_list.append((rid, r_loops_2d))
        if all_loops_2d:
            flagged_loops_2d[fnum] = all_loops_2d
        if reg_loops_list:
            flagged_region_loops_2d[fnum] = reg_loops_list

    raw_low = result.low_confidence_frames(0.65)
    low_conf = [(frame_nums[t], mn, cnt) for t, mn, cnt in raw_low if t < len(frame_nums)]
    kage_px = sum(len(f.kage_map) - f.kage_map.count(0) for f in cache.frames if f.kage_map is not None)
    return GPPropagationOutput(
        frame_numbers=frame_nums,
        swatches=swatches,
        fill_polygons=fill_polygons,
        shadow_polygons=shadow_polygons,
        low_conf_frames=low_conf,
        kage_pixels_total=kage_px,
        raster_size=(W, H),
        backend_used=_st.active_backend_name(backend),
        low_conf_regions=low_conf_regions,
        flagged_loops_2d=flagged_loops_2d,
        flagged_region_loops_2d=flagged_region_loops_2d,
    )


# ---------------------------------------------------------------------------
# Blender 4.3+ / 5.x Grease Pencil v3 Scene Bridge (3D PCA Plane + Layer Matrix)
# ---------------------------------------------------------------------------

def _layer_local_transform(layer: Any, co: Any) -> tuple[float, float, float]:
    mat = getattr(layer, "matrix_local", None)
    if mat is not None:
        try:
            v = mat @ co
            return (float(v[0]), float(v[1]), float(v[2]))
        except Exception:
            pass
    return (float(co[0]), float(co[1]), float(co[2]))


def _jacobi_eig3(m: list[list[float]]) -> tuple[list[float], list[list[float]]]:
    """Deterministic 3x3 symmetric Jacobi eigensolver (pure stdlib, zero NumPy)."""
    a = [row[:] for row in m]
    v = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for _ in range(30):
        # Find largest off-diagonal element
        p, q = 0, 1
        max_v = abs(a[0][1])
        for i, j in ((0, 2), (1, 2)):
            if abs(a[i][j]) > max_v:
                max_v = abs(a[i][j])
                p, q = i, j
        if max_v < 1e-12:
            break
        diff = a[q][q] - a[p][p]
        if abs(a[p][q]) < 1e-18:
            t = 0.0
        else:
            phi = diff / (2.0 * a[p][q])
            t = (1.0 if phi >= 0.0 else -1.0) / (abs(phi) + math.hypot(1.0, phi))
        c = 1.0 / math.hypot(1.0, t)
        s = t * c
        tau = s / (1.0 + c)
        h = t * a[p][q]
        a[p][p] -= h
        a[q][q] += h
        a[p][q] = a[q][p] = 0.0
        for r in range(3):
            if r != p and r != q:
                arp, arq = a[r][p], a[r][q]
                a[r][p] = a[p][r] = arp - s * (arq + tau * arp)
                a[r][q] = a[q][r] = arq + s * (arp - tau * arq)
        for r in range(3):
            vrp, vrq = v[r][p], v[r][q]
            v[r][p] = vrp - s * (vrq + tau * vrp)
            v[r][q] = vrq + s * (vrp - tau * vrq)
    vals = [a[0][0], a[1][1], a[2][2]]
    vecs = [[v[r][c] for r in range(3)] for c in range(3)]
    return vals, vecs


def _layer_matrix_rows(layer: Any) -> tuple[tuple[float, float, float, float], ...] | None:
    mat = getattr(layer, "matrix_local", None)
    if mat is None:
        return None
    try:
        r0 = (float(mat[0][0]), float(mat[0][1]), float(mat[0][2]), float(mat[0][3]))
        r1 = (float(mat[1][0]), float(mat[1][1]), float(mat[1][2]), float(mat[1][3]))
        r2 = (float(mat[2][0]), float(mat[2][1]), float(mat[2][2]), float(mat[2][3]))
        if (
            abs(r0[0] - 1.0) < 1e-7 and abs(r0[1]) < 1e-7 and abs(r0[2]) < 1e-7 and abs(r0[3]) < 1e-7
            and abs(r1[0]) < 1e-7 and abs(r1[1] - 1.0) < 1e-7 and abs(r1[2]) < 1e-7 and abs(r1[3]) < 1e-7
            and abs(r2[0]) < 1e-7 and abs(r2[1]) < 1e-7 and abs(r2[2] - 1.0) < 1e-7 and abs(r2[3]) < 1e-7
        ):
            return None
        return (r0, r1, r2)
    except Exception:
        return None


def _detect_drawing_plane(line_layer: Any) -> DrawingPlane3D:
    """Fit the best 2D drawing plane in GP object space (exact axis snap for X-Z/X-Y/Y-Z, PCA for tilted planes)."""
    pts: list[tuple[float, float, float]] = []
    mrows = _layer_matrix_rows(line_layer)
    for fr in line_layer.frames:
        d = getattr(fr, "drawing", None)
        if d is None:
            continue
        attrs = getattr(d, "attributes", None)
        pos_attr = attrs.get("position") if (attrs is not None and hasattr(attrs, "get")) else None
        if pos_attr is not None and hasattr(pos_attr, "data") and hasattr(pos_attr.data, "foreach_get"):
            np_pts = len(pos_attr.data)
            if np_pts > 0:
                pbuf = array("f", [0.0]) * (np_pts * 3)
                pos_attr.data.foreach_get("vector", pbuf)
                if mrows is None:
                    for k in range(0, np_pts * 3, 3):
                        pts.append((pbuf[k], pbuf[k + 1], pbuf[k + 2]))
                else:
                    r0, r1, r2 = mrows
                    for k in range(0, np_pts * 3, 3):
                        x, y, z = pbuf[k], pbuf[k + 1], pbuf[k + 2]
                        pts.append((
                            r0[0] * x + r0[1] * y + r0[2] * z + r0[3],
                            r1[0] * x + r1[1] * y + r1[2] * z + r1[3],
                            r2[0] * x + r2[1] * y + r2[2] * z + r2[3],
                        ))
                continue
        for s in d.strokes:
            for p in s.points:
                pts.append(_layer_local_transform(line_layer, p.position))
    if not pts:
        return DrawingPlane3D((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0))

    n = float(len(pts))
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    mz = sum(p[2] for p in pts) / n
    sx = max(p[0] for p in pts) - min(p[0] for p in pts)
    sy = max(p[1] for p in pts) - min(p[1] for p in pts)
    sz = max(p[2] for p in pts) - min(p[2] for p in pts)
    span_max = max(sx, sy, sz, 1e-6)

    # Exact canonical snap for axis-aligned 2D Grease Pencil planes
    if sy <= 1e-3 * span_max:
        return DrawingPlane3D((0.0, my, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0))
    if sz <= 1e-3 * span_max:
        return DrawingPlane3D((0.0, 0.0, mz), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    if sx <= 1e-3 * span_max:
        return DrawingPlane3D((mx, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))

    # General tilted 3D plane via covariance PCA
    cov = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    for x, y, z in pts:
        dx, dy, dz = x - mx, y - my, z - mz
        cov[0][0] += dx * dx
        cov[0][1] += dx * dy
        cov[0][2] += dx * dz
        cov[1][1] += dy * dy
        cov[1][2] += dy * dz
        cov[2][2] += dz * dz
    cov[1][0], cov[2][0], cov[2][1] = cov[0][1], cov[0][2], cov[1][2]
    vals, vecs = _jacobi_eig3(cov)
    order = sorted(range(3), key=lambda i: vals[i], reverse=True)
    u = tuple(vecs[order[0]])
    v = tuple(vecs[order[1]])
    nv = tuple(vecs[order[2]])
    # Keep +v aligned upward (+Z preferred) for consistent light angle orientation
    if v[2] < 0.0:
        v = (-v[0], -v[1], -v[2])
    return DrawingPlane3D((mx, my, mz), u, v, nv)


def _is_blender_52_plus(bpy: Any) -> bool:
    ver = getattr(getattr(bpy, "app", None), "version", None)
    if ver is None:
        return False
    try:
        return (int(ver[0]), int(ver[1])) >= (5, 2)
    except Exception:
        return False


def _stroke_colors_from_material(
    gp_obj: Any, stroke: Any, layer_opacity: float = 1.0
) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int] | None, bool, int, bool]:
    slots = gp_obj.data.materials
    mat_idx = int(stroke.material_index)
    st_fill_op = float(getattr(stroke, "fill_opacity", 1.0))
    pts_op = 1.0
    if len(stroke.points) > 0:
        pts_op = max(float(getattr(p, "opacity", 1.0)) for p in stroke.points)

    has_bl52_attrs = hasattr(stroke, "fill_id")
    fill_id = int(getattr(stroke, "fill_id", 0)) if has_bl52_attrs else 0
    hide_stroke = bool(getattr(stroke, "hide_stroke", False)) if has_bl52_attrs else False

    if 0 <= mat_idx < len(slots) and slots[mat_idx] is not None and slots[mat_idx].grease_pencil is not None:
        gp_m = slots[mat_idx].grease_pencil
        if getattr(gp_m, "hide", False):
            return (0, 0, 0, 0), None, False, fill_id, hide_stroke
        sc = gp_m.color
        fc = gp_m.fill_color
        if has_bl52_attrs:
            show_stroke = not hide_stroke
            show_fill = fill_id > 0
            sfc = getattr(stroke, "fill_color", None)
            if sfc is not None and len(sfc) >= 4 and float(sfc[3]) > 0.0:
                mix_a = max(0.0, min(1.0, float(sfc[3])))
                fr = fc[0] * (1.0 - mix_a) + sfc[0] * mix_a
                fg = fc[1] * (1.0 - mix_a) + sfc[1] * mix_a
                fb = fc[2] * (1.0 - mix_a) + sfc[2] * mix_a
                fa_base = fc[3] if fc[3] > 0.0 else mix_a
            else:
                fr, fg, fb, fa_base = fc[0], fc[1], fc[2], fc[3]
            sa = linear_to_srgb_u8(sc[3] * pts_op * layer_opacity) if show_stroke else 0
            fa = linear_to_srgb_u8(fa_base * st_fill_op * layer_opacity) if show_fill else 0
            s_col = (linear_to_srgb_u8(sc[0]), linear_to_srgb_u8(sc[1]), linear_to_srgb_u8(sc[2]), sa)
            f_col = (linear_to_srgb_u8(fr), linear_to_srgb_u8(fg), linear_to_srgb_u8(fb), fa)
            is_filled = show_fill and fa > 20
            return s_col, (f_col if is_filled else None), is_filled, fill_id, hide_stroke

        show_stroke = bool(getattr(gp_m, "show_stroke", True))
        show_fill = bool(getattr(gp_m, "show_fill", False))
        sa = linear_to_srgb_u8(sc[3] * pts_op * layer_opacity) if show_stroke else 0
        fa = linear_to_srgb_u8(fc[3] * st_fill_op * layer_opacity) if show_fill else 0
        s_col = (linear_to_srgb_u8(sc[0]), linear_to_srgb_u8(sc[1]), linear_to_srgb_u8(sc[2]), sa)
        f_col = (linear_to_srgb_u8(fc[0]), linear_to_srgb_u8(fc[1]), linear_to_srgb_u8(fc[2]), fa)
        is_filled = show_fill and fa > 20
        return s_col, (f_col if is_filled else None), is_filled, fill_id, (not show_stroke)
    return (16, 16, 18, linear_to_srgb_u8(pts_op * layer_opacity)), None, False, fill_id, hide_stroke


def _cubic_bezier_3d(
    v0: tuple[float, float, float],
    h0: tuple[float, float, float],
    h1: tuple[float, float, float],
    v1: tuple[float, float, float],
    steps: int,
) -> list[tuple[float, float, float]]:
    out: list[tuple[float, float, float]] = []
    inv = 1.0 / max(1, steps - 1)
    for k in range(steps):
        t = k * inv
        mt = 1.0 - t
        b0 = mt * mt * mt
        b1 = 3.0 * mt * mt * t
        b2 = 3.0 * mt * t * t
        b3 = t * t * t
        out.append((
            b0 * v0[0] + b1 * h0[0] + b2 * h1[0] + b3 * v1[0],
            b0 * v0[1] + b1 * h0[1] + b2 * h1[1] + b3 * v1[1],
            b0 * v0[2] + b1 * h0[2] + b2 * h1[2] + b3 * v1[2],
        ))
    return out


def _catmull_rom_3d(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    steps: int,
) -> list[tuple[float, float, float]]:
    out: list[tuple[float, float, float]] = []
    inv = 1.0 / max(1, steps - 1)
    for k in range(steps):
        t = k * inv
        t2 = t * t
        t3 = t2 * t
        out.append((
            0.5 * ((2.0 * p1[0]) + (-p0[0] + p2[0]) * t + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2 + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3),
            0.5 * ((2.0 * p1[1]) + (-p0[1] + p2[1]) * t + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2 + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3),
            0.5 * ((2.0 * p1[2]) + (-p0[2] + p2[2]) * t + (2.0 * p0[2] - 5.0 * p1[2] + 4.0 * p2[2] - p3[2]) * t2 + (-p0[2] + 3.0 * p1[2] - 3.0 * p2[2] + p3[2]) * t3),
        ))
    return out


def _dist3(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _evaluate_stroke_points_3d(
    layer: Any, stroke: Any
) -> tuple[list[tuple[float, float, float]], list[float]]:
    """Evaluate GPv3 POLY (1), BEZIER (2), and CATMULL_ROM (0) strokes into dense 3D polyline samples."""
    pts_raw = stroke.points
    n = len(pts_raw)
    if n == 0:
        return [], []
    ct = int(getattr(stroke, "curve_type", 1))
    cyclic = bool(getattr(stroke, "cyclic", False))

    if ct == 2 and n >= 2 and hasattr(pts_raw[0], "handle_right") and hasattr(pts_raw[0], "handle_left"):
        pts3: list[tuple[float, float, float]] = []
        rads: list[float] = []
        segs = n if cyclic else n - 1
        for i in range(segs):
            p0 = pts_raw[i]
            p1 = pts_raw[(i + 1) % n]
            v0 = _layer_local_transform(layer, p0.position)
            hr = getattr(p0.handle_right, "position", p0.handle_right)
            hl = getattr(p1.handle_left, "position", p1.handle_left)
            h0 = _layer_local_transform(layer, hr)
            h1 = _layer_local_transform(layer, hl)
            v1 = _layer_local_transform(layer, p1.position)
            r0 = float(getattr(p0, "radius", 0.008))
            r1 = float(getattr(p1, "radius", 0.008))
            chord = _dist3(v0, v1)
            ctrl = _dist3(v0, h0) + _dist3(h0, h1) + _dist3(h1, v1)
            if ctrl - chord < 1e-5:
                seg_pts = [v0, v1]
            else:
                steps = max(4, min(16, int(math.ceil(ctrl * 180.0)) + 2))
                seg_pts = _cubic_bezier_3d(v0, h0, h1, v1, steps)
            start_k = 0 if i == 0 else 1
            denom = max(1, len(seg_pts) - 1)
            for k in range(start_k, len(seg_pts)):
                pts3.append(seg_pts[k])
                rads.append(r0 + (r1 - r0) * (k / denom))
        return pts3, rads

    if ct == 0 and n >= 3:
        base = [_layer_local_transform(layer, p.position) for p in pts_raw]
        base_r = [float(getattr(p, "radius", 0.008)) for p in pts_raw]
        pts3 = []
        rads = []
        segs = n if cyclic else n - 1
        for i in range(segs):
            i0 = (i - 1) % n if cyclic else max(0, i - 1)
            i1 = i
            i2 = (i + 1) % n
            i3 = (i + 2) % n if cyclic else min(n - 1, i + 2)
            seg_pts = _catmull_rom_3d(base[i0], base[i1], base[i2], base[i3], 6)
            r0, r1 = base_r[i1], base_r[i2]
            start_k = 0 if i == 0 else 1
            denom = max(1, len(seg_pts) - 1)
            for k in range(start_k, len(seg_pts)):
                pts3.append(seg_pts[k])
                rads.append(r0 + (r1 - r0) * (k / denom))
        return pts3, rads

    pts3 = [_layer_local_transform(layer, p.position) for p in pts_raw]
    rads = [float(getattr(p, "radius", 0.008)) for p in pts_raw]
    return pts3, rads


def _try_read_poly_strokes_bulk(
    gp_obj: Any, layer: Any, drawing: Any, plane: DrawingPlane3D, layer_op: float
) -> list[Stroke2D] | None:
    """Fast bulk attribute read for GPv3 POLY drawings (skips per-point Python RNA wrappers)."""
    attrs = getattr(drawing, "attributes", None)
    if attrs is None or not hasattr(attrs, "get") or not hasattr(drawing, "curve_offsets"):
        return None
    pos_attr = attrs.get("position")
    if pos_attr is None or not hasattr(pos_attr, "data") or not hasattr(pos_attr.data, "foreach_get"):
        return None
    n_st = len(drawing.strokes)
    if n_st == 0:
        return []
    n_pts = len(pos_attr.data)
    if n_pts == 0:
        return []
    ct_attr = attrs.get("curve_type")
    if ct_attr is not None:
        ct_buf = array("b", [1]) * n_st
        try:
            ct_attr.data.foreach_get("value", ct_buf)
        except Exception:
            return None
        for c in ct_buf:
            if c != 1:
                return None

    try:
        co = drawing.curve_offsets
        if len(co) == n_st + 1:
            offsets = [int(co[i].value) for i in range(n_st + 1)]
        else:
            return None
    except Exception:
        return None
    if offsets[0] != 0 or offsets[-1] > n_pts:
        return None
    for si in range(n_st):
        if offsets[si] < 0 or offsets[si] > offsets[si + 1] or offsets[si + 1] > n_pts:
            return None

    pos_buf = array("f", [0.0]) * (n_pts * 3)
    pos_attr.data.foreach_get("vector", pos_buf)

    rad_attr = attrs.get("radius")
    if rad_attr is not None and len(rad_attr.data) == n_pts:
        rad_buf = array("f", [0.008]) * n_pts
        rad_attr.data.foreach_get("value", rad_buf)
    else:
        rad_buf = array("f", [0.008]) * n_pts

    op_attr = attrs.get("opacity")
    if op_attr is not None and len(op_attr.data) == n_pts:
        op_buf = array("f", [1.0]) * n_pts
        op_attr.data.foreach_get("value", op_buf)
    else:
        op_buf = None

    mi_attr = attrs.get("material_index")
    if mi_attr is not None and len(mi_attr.data) == n_st:
        mi_buf = array("i", [0]) * n_st
        mi_attr.data.foreach_get("value", mi_buf)
    else:
        mi_buf = array("i", [0]) * n_st

    cyc_attr = attrs.get("cyclic")
    if cyc_attr is not None and len(cyc_attr.data) == n_st:
        cyc_buf = [False] * n_st
        cyc_attr.data.foreach_get("value", cyc_buf)
    else:
        cyc_buf = [False] * n_st

    has_bl52_attrs = hasattr(drawing.strokes[0], "fill_id")
    if has_bl52_attrs:
        fid_attr = attrs.get("fill_id")
        if fid_attr is not None and len(fid_attr.data) == n_st:
            fid_buf = array("i", [0]) * n_st
            fid_attr.data.foreach_get("value", fid_buf)
        else:
            fid_buf = array("i", [0]) * n_st
        hs_attr = attrs.get("hide_stroke")
        if hs_attr is not None and len(hs_attr.data) == n_st:
            hs_buf = [False] * n_st
            hs_attr.data.foreach_get("value", hs_buf)
        else:
            hs_buf = [False] * n_st
        fop_attr = attrs.get("fill_opacity")
        if fop_attr is not None and len(fop_attr.data) == n_st:
            fop_buf = array("f", [1.0]) * n_st
            fop_attr.data.foreach_get("value", fop_buf)
        else:
            fop_buf = None
        fcol_attr = attrs.get("fill_color")
        if fcol_attr is not None and len(fcol_attr.data) == n_st:
            fcol_buf = array("f", [0.0]) * (n_st * 4)
            try:
                fcol_attr.data.foreach_get("color", fcol_buf)
            except Exception:
                return None
        else:
            fcol_buf = None
    else:
        fid_buf = array("i", [0]) * n_st
        hs_buf = [False] * n_st
        fop_buf = None
        fcol_buf = None

    # Pre-cache material table once per frame
    slots = gp_obj.data.materials
    mat_cache: list[tuple[bool, tuple[float, float, float, float], tuple[float, float, float, float], bool, bool] | None] = []
    for m in slots:
        if m is not None and m.grease_pencil is not None:
            gp_m = m.grease_pencil
            sc = gp_m.color
            fc = gp_m.fill_color
            mat_cache.append((
                bool(getattr(gp_m, "hide", False)),
                (float(sc[0]), float(sc[1]), float(sc[2]), float(sc[3])),
                (float(fc[0]), float(fc[1]), float(fc[2]), float(fc[3])),
                bool(getattr(gp_m, "show_stroke", True)),
                bool(getattr(gp_m, "show_fill", False)),
            ))
        else:
            mat_cache.append(None)

    mrows = _layer_matrix_rows(layer)
    ox, oy, oz = plane.origin
    ux, uy, uz = plane.u_vec
    vx, vy, vz = plane.v_vec
    n_mats = len(mat_cache)
    out: list[Stroke2D] = []

    for si in range(n_st):
        p0 = offsets[si]
        p1 = offsets[si + 1]
        if p1 <= p0:
            continue
        pts_op = max(op_buf[p0:p1]) if op_buf is not None else 1.0
        mat_idx = mi_buf[si]
        fill_id = int(fid_buf[si]) if has_bl52_attrs else 0
        hide_stroke = bool(hs_buf[si]) if has_bl52_attrs else False
        st_fill_op = float(fop_buf[si]) if fop_buf is not None else 1.0

        mc = mat_cache[mat_idx] if 0 <= mat_idx < n_mats else None
        if mc is not None:
            m_hide, sc, fc, m_show_s, m_show_f = mc
            if m_hide:
                continue
            if has_bl52_attrs:
                show_stroke = not hide_stroke
                show_fill = fill_id > 0
                if fcol_buf is not None and fcol_buf[si * 4 + 3] > 0.0:
                    mix_a = max(0.0, min(1.0, float(fcol_buf[si * 4 + 3])))
                    fr_c = fc[0] * (1.0 - mix_a) + fcol_buf[si * 4 + 0] * mix_a
                    fg_c = fc[1] * (1.0 - mix_a) + fcol_buf[si * 4 + 1] * mix_a
                    fb_c = fc[2] * (1.0 - mix_a) + fcol_buf[si * 4 + 2] * mix_a
                    fa_base = fc[3] if fc[3] > 0.0 else mix_a
                else:
                    fr_c, fg_c, fb_c, fa_base = fc
                sa = linear_to_srgb_u8(sc[3] * pts_op * layer_op) if show_stroke else 0
                fa = linear_to_srgb_u8(fa_base * st_fill_op * layer_op) if show_fill else 0
                s_col = (linear_to_srgb_u8(sc[0]), linear_to_srgb_u8(sc[1]), linear_to_srgb_u8(sc[2]), sa)
                f_col = (linear_to_srgb_u8(fr_c), linear_to_srgb_u8(fg_c), linear_to_srgb_u8(fb_c), fa)
                is_filled = show_fill and fa > 20
                eff_hide = hide_stroke
            else:
                sa = linear_to_srgb_u8(sc[3] * pts_op * layer_op) if m_show_s else 0
                fa = linear_to_srgb_u8(fc[3] * st_fill_op * layer_op) if m_show_f else 0
                s_col = (linear_to_srgb_u8(sc[0]), linear_to_srgb_u8(sc[1]), linear_to_srgb_u8(sc[2]), sa)
                f_col = (linear_to_srgb_u8(fc[0]), linear_to_srgb_u8(fc[1]), linear_to_srgb_u8(fc[2]), fa)
                is_filled = m_show_f and fa > 20
                eff_hide = not m_show_s
        else:
            s_col = (16, 16, 18, linear_to_srgb_u8(pts_op * layer_op))
            f_col = None
            is_filled = False
            eff_hide = hide_stroke

        if s_col[3] <= 0 and not is_filled:
            continue

        pts: list[tuple[float, float]] = []
        if mrows is None:
            for pi in range(p0, p1):
                k = pi * 3
                dx = pos_buf[k] - ox
                dy = pos_buf[k + 1] - oy
                dz = pos_buf[k + 2] - oz
                pts.append((dx * ux + dy * uy + dz * uz, dx * vx + dy * vy + dz * vz))
        else:
            r0, r1, r2 = mrows
            for pi in range(p0, p1):
                k = pi * 3
                x, y, z = pos_buf[k], pos_buf[k + 1], pos_buf[k + 2]
                dx = (r0[0] * x + r0[1] * y + r0[2] * z + r0[3]) - ox
                dy = (r1[0] * x + r1[1] * y + r1[2] * z + r1[3]) - oy
                dz = (r2[0] * x + r2[1] * y + r2[2] * z + r2[3]) - oz
                pts.append((dx * ux + dy * uy + dz * uz, dx * vx + dy * vy + dz * vz))
        rads = list(rad_buf[p0:p1])
        out.append(
            Stroke2D(
                pts, rads, s_col,
                is_filled=is_filled,
                fill_color_srgb=(f_col if is_filled else None),
                cyclic=bool(cyc_buf[si]),
                fill_id=fill_id,
                hide_stroke=eff_hide,
            )
        )
    return out


def _read_layer_strokes_2d(gp_obj: Any, layer: Any, frame_num: int, plane: DrawingPlane3D) -> list[Stroke2D]:
    fr = layer.get_frame_at(frame_num) if hasattr(layer, "get_frame_at") else None
    if fr is None:
        # Hold lookup: find latest frame <= frame_num
        cands = [f for f in layer.frames if int(f.frame_number) <= frame_num]
        fr = max(cands, key=lambda f: int(f.frame_number)) if cands else None
    if fr is None or getattr(fr, "drawing", None) is None:
        return []
    layer_op = float(getattr(layer, "opacity", 1.0))
    if layer_op <= 0.0:
        return []
    bulk = _try_read_poly_strokes_bulk(gp_obj, layer, fr.drawing, plane, layer_op)
    if bulk is not None:
        return bulk
    out: list[Stroke2D] = []
    for st in fr.drawing.strokes:
        if len(st.points) == 0:
            continue
        pts3, rads = _evaluate_stroke_points_3d(layer, st)
        pts = [plane.project(p) for p in pts3]
        s_col, f_col, is_filled, fill_id, hide_stroke = _stroke_colors_from_material(gp_obj, st, layer_op)
        if s_col[3] <= 0 and not is_filled:
            continue
        out.append(
            Stroke2D(
                pts, rads, s_col,
                is_filled=is_filled,
                fill_color_srgb=f_col,
                cyclic=bool(st.cyclic),
                fill_id=fill_id,
                hide_stroke=hide_stroke,
            )
        )
    return out


def _ensure_gp_fill_material(bpy: Any, gp_obj: Any, name: str, hex_color: str, alpha: float = 1.0) -> int:
    """Create or update a per-object GPv3 fill material without clobbering unrelated scene materials."""
    gp = gp_obj.data
    is_bl52 = _is_blender_52_plus(bpy)
    for idx, m in enumerate(gp.materials):
        if m is not None and m.name == name:
            if m.grease_pencil is None:
                bpy.data.materials.create_gpencil_data(m)
            if not is_bl52:
                m.grease_pencil.show_stroke = False
                m.grease_pencil.show_fill = True
            m.grease_pencil.fill_color = hex_to_linear_rgba(hex_color, alpha)
            return idx
    mat = bpy.data.materials.new(name)
    bpy.data.materials.create_gpencil_data(mat)
    if not is_bl52:
        mat.grease_pencil.show_stroke = False
        mat.grease_pencil.show_fill = True
    mat.grease_pencil.fill_color = hex_to_linear_rgba(hex_color, alpha)
    gp.materials.append(mat)
    return len(gp.materials) - 1


def _write_gpv3_polygons(
    layer: Any,
    frame_num: int,
    poly_items: list[tuple[int, list[tuple[float, float]]]],
    plane: DrawingPlane3D,
) -> None:
    for f in list(layer.frames):
        if int(f.frame_number) == frame_num:
            layer.frames.remove(frame_num)
            break
    frame = layer.frames.new(frame_num)
    if not poly_items:
        return
    drawing = frame.drawing
    sizes = [len(pts) for _mat_idx, pts in poly_items]
    drawing.add_strokes(sizes)

    attrs = getattr(drawing, "attributes", None)
    if (
        attrs is not None
        and hasattr(attrs, "get")
        and hasattr(attrs, "new")
        and attrs.get("position") is not None
        and hasattr(attrs.get("position").data, "foreach_set")
    ):
        n_st = len(poly_items)
        n_pts = sum(sizes)
        ox, oy, oz = plane.origin
        ux, uy, uz = plane.u_vec
        vx, vy, vz = plane.v_vec
        pos = array("f")
        midx = array("i")
        for mat_idx, pts in poly_items:
            midx.append(int(mat_idx))
            for u, v in pts:
                pos.append(ox + u * ux + v * vx)
                pos.append(oy + u * uy + v * vy)
                pos.append(oz + u * uz + v * vz)

        def _ensure_attr(name: str, dtype: str, domain: str) -> Any:
            a = attrs.get(name)
            return a if a is not None else attrs.new(name=name, type=dtype, domain=domain)

        attrs["position"].data.foreach_set("vector", pos)
        _ensure_attr("radius", "FLOAT", "POINT").data.foreach_set("value", array("f", [0.002]) * n_pts)
        _ensure_attr("opacity", "FLOAT", "POINT").data.foreach_set("value", array("f", [1.0]) * n_pts)
        _ensure_attr("cyclic", "BOOLEAN", "CURVE").data.foreach_set("value", [True] * n_st)
        _ensure_attr("material_index", "INT", "CURVE").data.foreach_set("value", midx)

        s0 = drawing.strokes[0]
        if hasattr(s0, "fill_id"):
            _ensure_attr("fill_id", "INT", "CURVE").data.foreach_set("value", array("i", range(1, n_st + 1)))
        if hasattr(s0, "hide_stroke"):
            _ensure_attr("hide_stroke", "BOOLEAN", "CURVE").data.foreach_set("value", [True] * n_st)
        if hasattr(s0, "fill_opacity"):
            _ensure_attr("fill_opacity", "FLOAT", "CURVE").data.foreach_set("value", array("f", [1.0]) * n_st)
        if hasattr(drawing, "tag_positions_changed"):
            drawing.tag_positions_changed()
        return

    for si, (mat_idx, pts) in enumerate(poly_items):
        stroke = drawing.strokes[si]
        stroke.cyclic = True
        stroke.material_index = mat_idx
        if hasattr(stroke, "fill_id"):
            stroke.fill_id = si + 1
        if hasattr(stroke, "hide_stroke"):
            stroke.hide_stroke = True
        if hasattr(stroke, "fill_opacity"):
            stroke.fill_opacity = 1.0
        for pi, (u, v) in enumerate(pts):
            pt = stroke.points[pi]
            pt.position = plane.unproject(u, v)
            if hasattr(pt, "radius"):
                pt.radius = 0.002
            if hasattr(pt, "opacity"):
                pt.opacity = 1.0
    if hasattr(drawing, "tag_positions_changed"):
        drawing.tag_positions_changed()


def _purge_stale_frames(layer: Any, keep_fnums: set[int]) -> None:
    for f in list(layer.frames):
        fn = int(f.frame_number)
        if fn not in keep_fnums:
            layer.frames.remove(fn)


def run_on_blender_object(
    bpy: Any,
    gp_obj: Any,
    *,
    line_layer_name: str,
    seed_layer_name: str,
    output_layer_name: str = "Cel Fill Flats",
    barrier_layer_name: str = "Cel Fill Barriers",
    raster_long_edge: int = 1200,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    chroma_thresh: int = 42,
    absorb_kage_sen: bool = True,
    auto_shade_kage: bool = True,
    hide_kage_materials: bool = False,
    cel_shadow_enabled: bool = False,
    light_angle_deg: float = -135.0,
    shadow_width_px: float = 12.0,
    shadow_opacity: float = 0.42,
    shadow_tint_hex: str = "#584c7a",
    simplify_eps: float = 0.75,
    backend: str = "auto",
) -> GPPropagationOutput:
    """Execute full cel-fill propagation directly on a Blender 4.3+/5.x GREASEPENCIL object."""
    if gp_obj is None or gp_obj.type != "GREASEPENCIL":
        raise RuntimeError("Select a Grease Pencil v3 object (type == 'GREASEPENCIL') first.")
    gp = gp_obj.data
    out_name = (output_layer_name or "").strip()
    if not out_name:
        raise RuntimeError("Output layer name cannot be empty.")
    if line_layer_name == seed_layer_name:
        raise RuntimeError(
            f"Line Art and Seed Fills cannot be the same layer ('{line_layer_name}'). "
            "Use '+ Seeds' to create a dedicated 'Cel Fill Seeds' layer."
        )
    input_names = {n for n in (line_layer_name, seed_layer_name, barrier_layer_name) if n}
    if out_name in input_names:
        raise RuntimeError(
            f"Output layer '{out_name}' collides with an input artwork layer; choose a distinct output layer name."
        )
    shadow_layer_name = "Cel Fill Shadows"
    if cel_shadow_enabled and (shadow_layer_name in input_names or shadow_layer_name == out_name):
        raise RuntimeError(
            f"Shadow output layer '{shadow_layer_name}' collides with an input or flats layer; rename the conflicting layer first."
        )

    line_layer = gp.layers.get(line_layer_name)
    if line_layer is None:
        raise RuntimeError(f"Line layer '{line_layer_name}' not found on {gp_obj.name}.")
    seed_layer = gp.layers.get(seed_layer_name)
    if seed_layer is None:
        raise RuntimeError(
            f"Seed layer '{seed_layer_name}' not found. Create a layer with painted color fills/dabs on Frame 0."
        )
    barrier_layer = gp.layers.get(barrier_layer_name) if barrier_layer_name else None

    # Restore any previously hidden kage-sen materials before reading strokes so reruns see full source strokes!
    prev_hidden = list(gp.get("cel_fill_hidden_kage_mats", [])) if hasattr(gp, "get") else []
    for m in gp.materials:
        if m is not None and m.name in prev_hidden and m.grease_pencil is not None:
            m.grease_pencil.hide = False

    plane = _detect_drawing_plane(line_layer)
    frame_nums = sorted({int(f.frame_number) for f in line_layer.frames})
    if not frame_nums:
        raise RuntimeError(f"Line layer '{line_layer_name}' has no keyframes.")

    seed_key_nums = sorted({int(f.frame_number) for f in seed_layer.frames})
    barrier_key_nums = sorted({int(f.frame_number) for f in barrier_layer.frames}) if barrier_layer else []

    gp_frames: list[GPFrameInput] = []
    held_barrier_offsets: set[int] = set()
    prev_fnum = frame_nums[0] - 1
    for idx, fnum in enumerate(frame_nums):
        l_strokes = _read_layer_strokes_2d(gp_obj, line_layer, fnum, plane)
        has_seed = idx == 0 or any(prev_fnum < kf <= fnum for kf in seed_key_nums)
        s_strokes = _read_layer_strokes_2d(gp_obj, seed_layer, fnum, plane) if has_seed else []
        if barrier_layer is not None:
            has_explicit_bar = idx == 0 or any(prev_fnum < kf <= fnum for kf in barrier_key_nums)
            if has_explicit_bar:
                b_strokes = _read_layer_strokes_2d(gp_obj, barrier_layer, fnum, plane)
            else:
                b_strokes = []
                held_barrier_offsets.add(idx)
        else:
            b_strokes = []
        gp_frames.append(GPFrameInput(fnum, l_strokes, s_strokes, b_strokes))
        prev_fnum = fnum

    eff_gap = max_gap_px
    scene = getattr(getattr(bpy, "context", None), "scene", None)
    render = getattr(scene, "render", None) if scene is not None else None
    if render is not None and max_gap_px > 0:
        r_long = max(int(getattr(render, "resolution_x", 0)), int(getattr(render, "resolution_y", 0)))
        if r_long > raster_long_edge:
            eff_gap = max(1, int(round(max_gap_px * (float(raster_long_edge) / float(r_long)))))

    out = propagate_gp_sequence_2d(
        gp_frames,
        raster_long_edge=raster_long_edge,
        max_gap_px=eff_gap,
        ink_threshold=ink_threshold,
        chroma_thresh=chroma_thresh,
        absorb_kage_sen=absorb_kage_sen,
        auto_shade_kage=auto_shade_kage,
        cel_shadow_enabled=cel_shadow_enabled,
        light_angle_deg=light_angle_deg,
        shadow_width_px=shadow_width_px,
        simplify_eps=simplify_eps,
        held_barrier_frames=held_barrier_offsets or None,
        backend=backend,
    )
    out.flagged_loops_3d = {
        fnum: [[plane.unproject(u, v) for u, v in lp] for lp in loops]
        for fnum, loops in out.flagged_loops_2d.items()
    }
    out.flagged_region_loops_3d = {
        fnum: [
            (rid, [[plane.unproject(u, v) for u, v in lp] for lp in loops])
            for rid, loops in reg_entries
        ]
        for fnum, reg_entries in out.flagged_region_loops_2d.items()
    }

    mat_prefix = f"CelFill_{gp.name}_"
    sw_to_mat: dict[int, int] = {}
    for sw in out.swatches:
        mat_name = f"{mat_prefix}{sw.id:02d}_{sw.name.replace(' ', '_')}"
        sw_to_mat[sw.id] = _ensure_gp_fill_material(bpy, gp_obj, mat_name, sw.hex, alpha=1.0)

    out_layer = gp.layers.get(out_name)
    if out_layer is None:
        out_layer = gp.layers.new(out_name, set_active=False)
    if hasattr(out_layer, "use_lights"):
        out_layer.use_lights = False
    # Reset output layer transform so object-space unprojected points align 1:1 with transformed line layers
    if hasattr(out_layer, "translation"):
        out_layer.translation = (0.0, 0.0, 0.0)
    if hasattr(out_layer, "rotation"):
        out_layer.rotation = (0.0, 0.0, 0.0)
    if hasattr(out_layer, "scale"):
        out_layer.scale = (1.0, 1.0, 1.0)
    while gp.layers.find(out_layer.name) > gp.layers.find(line_layer.name):
        gp.layers.move(out_layer, type="DOWN")

    keep_set = set(out.frame_numbers)
    _purge_stale_frames(out_layer, keep_set)
    for fnum in out.frame_numbers:
        polys = out.fill_polygons.get(fnum, [])
        items = [(sw_to_mat[p.swatch_id], p.points_2d) for p in polys if p.swatch_id in sw_to_mat]
        _write_gpv3_polygons(out_layer, fnum, items, plane)

    if cel_shadow_enabled:
        sh_mat_idx = _ensure_gp_fill_material(bpy, gp_obj, f"{mat_prefix}Shadow_Multiply", shadow_tint_hex, alpha=1.0)
        sh_layer = gp.layers.get(shadow_layer_name)
        if sh_layer is None:
            sh_layer = gp.layers.new(shadow_layer_name, set_active=False)
        if hasattr(sh_layer, "use_lights"):
            sh_layer.use_lights = False
        if hasattr(sh_layer, "translation"):
            sh_layer.translation = (0.0, 0.0, 0.0)
        if hasattr(sh_layer, "rotation"):
            sh_layer.rotation = (0.0, 0.0, 0.0)
        if hasattr(sh_layer, "scale"):
            sh_layer.scale = (1.0, 1.0, 1.0)
        sh_layer.blend_mode = "MULTIPLY"
        sh_layer.opacity = max(0.0, min(1.0, float(shadow_opacity)))
        while gp.layers.find(sh_layer.name) > gp.layers.find(line_layer.name):
            gp.layers.move(sh_layer, type="DOWN")
        while gp.layers.find(sh_layer.name) < gp.layers.find(out_layer.name):
            gp.layers.move(sh_layer, type="UP")
        _purge_stale_frames(sh_layer, keep_set)
        for fnum in out.frame_numbers:
            sh_items = [(sh_mat_idx, lp) for lp in out.shadow_polygons.get(fnum, [])]
            _write_gpv3_polygons(sh_layer, fnum, sh_items, plane)

    ct_chk = max(12, min(220, int(chroma_thresh)))
    is_bl52 = _is_blender_52_plus(bpy)
    newly_hidden: list[str] = []
    if absorb_kage_sen and hide_kage_materials:
        # Scope kage-sen material hiding strictly to materials used ONLY on line_layer (never seed/barrier layers!)
        line_mat_indices: set[int] = set()
        for fr in line_layer.frames:
            d = getattr(fr, "drawing", None)
            if d is None:
                continue
            for st in d.strokes:
                line_mat_indices.add(int(st.material_index))
        other_mat_indices: set[int] = set()
        for ly in gp.layers:
            if ly == line_layer or ly.name in (out_name, shadow_layer_name):
                continue
            for fr in ly.frames:
                d = getattr(fr, "drawing", None)
                if d is None:
                    continue
                for st in d.strokes:
                    other_mat_indices.add(int(st.material_index))

        for mi, m in enumerate(gp.materials):
            if mi not in line_mat_indices or mi in other_mat_indices:
                continue
            if m is None or m.grease_pencil is None or m.name.startswith("CelFill_"):
                continue
            if getattr(m, "users", 1) > 1:
                continue
            gp_m = m.grease_pencil
            if not is_bl52 and not getattr(gp_m, "show_stroke", True):
                continue
            sc = gp_m.color
            r, g, b = linear_to_srgb_u8(sc[0]), linear_to_srgb_u8(sc[1]), linear_to_srgb_u8(sc[2])
            chroma = max(r, g, b) - min(r, g, b)
            if chroma >= ct_chk and (255 - max(r, g, b)) <= chroma * 2:
                gp_m.hide = True
                newly_hidden.append(m.name)
    try:
        gp["cel_fill_hidden_kage_mats"] = newly_hidden
    except Exception:
        pass

    # Hide Seeds layer after successful Fill shot (layer eye stays available for edits; refills still read it).
    if hasattr(seed_layer, "hide"):
        seed_layer.hide = True
    if hasattr(gp, "update_tag"):
        gp.update_tag()
    if hasattr(gp_obj, "update_tag"):
        gp_obj.update_tag()

    return out
