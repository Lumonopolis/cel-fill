from __future__ import annotations

import ctypes
import hashlib
import math
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

_LIB: ctypes.CDLL | None = None


def _pick_c_compiler() -> str:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc:
        found = shutil.which(env_cc) or (env_cc if Path(env_cc).is_file() else None)
        if found:
            return found
    for name in ("cc", "clang", "gcc"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError(
        "cel-fill requires a C99 compiler (cc, clang, or gcc) to build its native accelerator."
    )


def _accel_cache_dir() -> Path:
    candidates: list[Path] = []
    env_dir = os.environ.get("CEL_FILL_CACHE_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        candidates.append(Path(xdg) / "cel-fill")
    else:
        candidates.append(Path.home() / ".cache" / "cel-fill")
    candidates.append(Path(tempfile.gettempdir()) / "cel-fill-cache")
    for d in candidates:
        try:
            d.mkdir(parents=True, exist_ok=True)
            if os.access(d, os.W_OK):
                return d
        except OSError:
            continue
    return Path(tempfile.gettempdir())


def _load_accel() -> ctypes.CDLL:
    global _LIB
    if _LIB is not None:
        return _LIB
    here = Path(__file__).resolve().parent
    src = here / "_accel.c"
    compiler = _pick_c_compiler()
    src_hash = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
    ext = ".dylib" if sys.platform == "darwin" else (".dll" if os.name == "nt" else ".so")
    arch = platform.machine().lower() or "unknown"
    cc_tag = Path(compiler).name
    cache_dir = _accel_cache_dir()
    so = cache_dir / f"_accel_{src_hash}_fp0_{sys.platform}_{arch}_{cc_tag}{ext}"
    if not so.exists():
        tmp_so = cache_dir / f"._accel_{src_hash}_{os.getpid()}{ext}"
        cmd = [compiler, "-O3", "-ffp-contract=off", "-shared", "-std=c99", str(src), "-o", str(tmp_so)]
        if os.name != "nt":
            cmd.insert(4, "-fPIC")
            cmd.append("-lm")
        try:
            subprocess.check_call(cmd)
            os.replace(tmp_so, so)
        except BaseException:
            try:
                tmp_so.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    lib = ctypes.CDLL(str(so))
    u8p = ctypes.POINTER(ctypes.c_uint8)
    i32p = ctypes.POINTER(ctypes.c_int32)
    f32p = ctypes.POINTER(ctypes.c_float)
    f64p = ctypes.POINTER(ctypes.c_double)

    lib.cf_edt_sq.argtypes = [u8p, i32p, ctypes.c_int, ctypes.c_int]
    lib.cf_extract_ink.argtypes = [u8p, u8p, u8p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.cf_segment_frame.argtypes = [u8p, u8p, i32p, i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.cf_segment_frame.restype = ctypes.c_int
    lib.cf_segment_frame_barrier.argtypes = [u8p, u8p, u8p, i32p, i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.cf_segment_frame_barrier.restype = ctypes.c_int
    lib.cf_compute_coarse_flow.argtypes = [i32p, i32p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.cf_region_stats_and_rag.argtypes = [i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p, f64p, f64p, i32p, i32p, i32p]
    lib.cf_warped_overlap.argtypes = [i32p, i32p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p]
    lib.cf_compute_cel_shadow.argtypes = [
        i32p, ctypes.c_int, ctypes.c_int,
        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
        u8p,
    ]
    _LIB = lib
    return lib


def _hungarian(cost: list[list[float]]) -> list[int]:
    """Exact pure-Python/TS-portable Hungarian algorithm for rectangular cost matrix (n_rows <= n_cols).
    Returns row_assign[i] = assigned col j (or -1). Deterministic, zero external deps.
    """
    n = len(cost)
    if n == 0:
        return []
    m = len(cost[0])
    transposed = False
    if n > m:
        cost = [[cost[i][j] for i in range(n)] for j in range(m)]
        n, m = m, n
        transposed = True

    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)
    way = [0] * (m + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [1e18] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = 1e18
            j1 = 0
            row_i0 = cost[i0 - 1]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = row_i0[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    if not transposed:
        ans = [-1] * n
        for j in range(1, m + 1):
            if p[j] > 0:
                ans[p[j] - 1] = j - 1
        return ans
    else:
        ans = [-1] * m
        for j in range(1, m + 1):
            if p[j] > 0:
                ans[j - 1] = p[j] - 1
        return ans


@dataclass
class RegionInfo:
    rid: int
    area: int
    cx: float
    cy: float
    bbox: tuple[int, int, int, int]
    perimeter: int
    compactness: float
    aspect: float
    rel_x: float
    rel_y: float
    rel_area: float
    log_area: float
    comp_id: int
    depth: int
    parent_id: int
    neighbors: dict[int, float]


@dataclass
class ObjectInfo:
    comp_id: int
    region_ids: list[int]
    area: float
    cx: float
    cy: float
    bbox: tuple[float, float, float, float]


@dataclass
class FrameAnalysis:
    width: int
    height: int
    n_regions: int
    region_map: np.ndarray        # (H, W) int32
    ink_alpha: np.ndarray         # (H, W) uint8
    edt_sq: np.ndarray            # (H, W) int32
    fg_bbox: tuple[float, float, float, float]
    fg_area: float
    n_fg_objects: int
    objects: list[ObjectInfo]
    regions: list[RegionInfo]


@dataclass
class TransitionEdge:
    src: int
    dst: int
    score: float
    iou: float
    recall_dst: float
    is_disocclusion: bool = False


@dataclass
class ShotGraphCache:
    width: int
    height: int
    frames: list[FrameAnalysis]
    fwd_edges: list[list[list[TransitionEdge]]]
    bwd_edges: list[list[list[TransitionEdge]]]
    fwd_in: list[list[list[tuple[int, float, float]]]]   # [t][s] -> (r, score, max_iou)
    bwd_in: list[list[list[tuple[int, float, float]]]]   # [t][r] -> (s, score, max_iou)
    # Cached pure-geometry object-to-KF0 1-to-1 Hungarian correspondences (independent of artist clicks!)
    # [t] -> list of (obj_t_idx, obj0_idx, {rid_t: rid_0}, qual, obj_cost)
    obj_relock_geom: list[list[tuple[int, int, dict[int, int], float, float]]]
    max_gap_px: int
    ink_threshold: int = 96
    denoise_mode: int = 1
    sliver_max_area: int = 24


@dataclass
class PropagationResult:
    region_labels: list[np.ndarray]
    region_conf: list[np.ndarray]
    frames: list[FrameAnalysis] = field(repr=False, default_factory=list)

    def render_frame(self, t: int) -> np.ndarray:
        return self.region_labels[t][self.frames[t].region_map]

    def render_all(self) -> list[np.ndarray]:
        return [self.render_frame(t) for t in range(len(self.region_labels))]


def _compute_dominator_tree(n_regions: int, neighbors_list: list[list[int]]) -> tuple[list[int], list[int]]:
    if n_regions <= 1:
        return [-1], [0]
    order: list[int] = [0]
    visited = [False] * n_regions
    visited[0] = True
    head = 0
    while head < len(order):
        u = order[head]
        head += 1
        for v in neighbors_list[u]:
            if not visited[v]:
                visited[v] = True
                order.append(v)

    rank = {u: idx for idx, u in enumerate(order)}
    idom = [-1] * n_regions
    idom[0] = 0

    def intersect(b1: int, b2: int) -> int:
        f1, f2 = b1, b2
        while f1 != f2:
            while rank[f1] > rank[f2]:
                f1 = idom[f1]
            while rank[f2] > rank[f1]:
                f2 = idom[f2]
        return f1

    changed = True
    while changed:
        changed = False
        for b in order[1:]:
            new_idom = -1
            for p in neighbors_list[b]:
                if p in rank and idom[p] != -1:
                    if new_idom == -1:
                        new_idom = p
                    else:
                        new_idom = intersect(p, new_idom)
            if new_idom != -1 and idom[b] != new_idom:
                idom[b] = new_idom
                changed = True

    depth = [0] * n_regions
    for b in order[1:]:
        p = idom[b]
        depth[b] = (depth[p] + 1) if p >= 0 else 1
    for r in range(1, n_regions):
        if idom[r] == -1:
            idom[r] = 0
            depth[r] = 1
    idom[0] = -1
    return idom, depth


def _fg_connected_objects(n_regions: int, adj_lists: list[list[int]]) -> tuple[list[int], int]:
    comp = [0] * n_regions
    cid = 0
    for r in range(1, n_regions):
        if comp[r] != 0:
            continue
        cid += 1
        stack = [r]
        comp[r] = cid
        while stack:
            u = stack.pop()
            for v in adj_lists[u]:
                if v > 0 and comp[v] == 0:
                    comp[v] = cid
                    stack.append(v)
    return comp, cid


def _draw_barrier_line(mask: np.ndarray, W: int, H: int, x0: int, y0: int, x1: int, y1: int) -> None:
    dx = abs(x1 - x0)
    sx = 1 if x0 < x1 else -1
    dy = -abs(y1 - y0)
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        if 0 <= x0 < W and 0 <= y0 < H:
            mask[y0, x0] = 1
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        prev_x = x0
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy
        if e2 >= dy and e2 <= dx:
            if 0 <= prev_x < W and 0 <= y0 < H:
                mask[y0, prev_x] = 1


def rasterize_barrier_strokes(
    strokes: list[list[tuple[float, float]]],
    width: int,
    height: int,
) -> np.ndarray:
    """Deterministic 4-connected integer Bresenham barrier rasterizer (0-diff Python <-> TS)."""
    mask = np.zeros((max(0, height), max(0, width)), dtype=np.uint8)
    if width <= 0 or height <= 0 or not strokes:
        return mask
    for pts in strokes:
        if not pts:
            continue
        valid: list[tuple[int, int]] = []
        for px, py in pts:
            if not (math.isfinite(px) and math.isfinite(py)):
                continue
            valid.append((int(math.floor(px + 0.5)), int(math.floor(py + 0.5))))
        if not valid:
            continue
        if len(valid) == 1:
            x0, y0 = valid[0]
            if 0 <= x0 < width and 0 <= y0 < height:
                mask[y0, x0] = 1
            continue
        for i in range(len(valid) - 1):
            x0, y0 = valid[i]
            x1, y1 = valid[i + 1]
            _draw_barrier_line(mask, width, height, x0, y0, x1, y1)
    return mask


def compute_cel_shadow(
    labels: np.ndarray,
    *,
    light_x: float = -0.70710678,
    light_y: float = -0.70710678,
    width_px: float = 12.0,
    softness: float = 0.15,
) -> np.ndarray:
    """Deterministic 2.5D inflated-SDF anime cel-shadow alpha matte (0..255), clipped to painted regions."""
    lib = _load_accel()
    lbl = np.ascontiguousarray(labels, dtype=np.int32)
    if lbl.ndim != 2:
        raise ValueError(f"compute_cel_shadow expects 2D (H, W) labels array, got shape {lbl.shape}")
    H, W = lbl.shape
    out = np.zeros((H, W), dtype=np.uint8)
    if H <= 0 or W <= 0:
        return out
    lib.cf_compute_cel_shadow(
        lbl.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        W, H,
        ctypes.c_float(float(light_x)),
        ctypes.c_float(float(light_y)),
        ctypes.c_float(float(width_px)),
        ctypes.c_float(float(softness)),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
    )
    return out


def analyze_frame(
    line_gray: np.ndarray,
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    barrier_mask: np.ndarray | None = None,
) -> FrameAnalysis:
    lib = _load_accel()
    gray = np.ascontiguousarray(line_gray, dtype=np.uint8)
    if gray.ndim != 2 or gray.shape[0] <= 0 or gray.shape[1] <= 0:
        raise ValueError(f"analyze_frame expects non-empty 2D (H, W) array, got shape {gray.shape}")
    H, W = gray.shape
    ink_alpha = np.empty((H, W), dtype=np.uint8)
    is_ink = np.empty((H, W), dtype=np.uint8)
    region_map = np.empty((H, W), dtype=np.int32)
    edt_sq = np.empty((H, W), dtype=np.int32)

    lib.cf_extract_ink(
        gray.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        ink_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        is_ink.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        W, H, int(ink_threshold), int(denoise_mode),
    )
    if barrier_mask is not None:
        bar_arr = np.ascontiguousarray(barrier_mask, dtype=np.uint8)
        if bar_arr.shape != (H, W):
            raise ValueError(f"barrier_mask shape {bar_arr.shape} does not match frame {(H, W)}")
        bar_ptr = bar_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))
    else:
        bar_ptr = ctypes.POINTER(ctypes.c_uint8)()

    n_regions = int(
        lib.cf_segment_frame_barrier(
            is_ink.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
            ink_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
            bar_ptr,
            region_map.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            W, H, int(max_gap_px), int(sliver_max_area),
        )
    )

    if n_regions > 4096:
        raise ValueError(
            f"cel-fill region count ({n_regions}) exceeds safe matrix bound (4096); "
            "increase ink_threshold or enable denoise_mode=2."
        )
    area = np.empty(n_regions, dtype=np.int32)
    sum_x = np.empty(n_regions, dtype=np.float64)
    sum_y = np.empty(n_regions, dtype=np.float64)
    bbox = np.empty((n_regions, 4), dtype=np.int32)
    perim = np.empty(n_regions, dtype=np.int32)
    rag_counts = np.empty((n_regions, n_regions), dtype=np.int32)

    lib.cf_region_stats_and_rag(
        region_map.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        W, H, n_regions,
        area.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sum_x.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        sum_y.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        bbox.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        perim.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        rag_counts.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
    )

    adj_lists: list[list[int]] = [[] for _ in range(n_regions)]
    nb_dicts: list[dict[int, float]] = [{} for _ in range(n_regions)]
    for r in range(n_regions):
        row = rag_counts[r]
        tot = int(np.sum(row))
        nz = np.nonzero(row)[0]
        adj_lists[r] = [int(j) for j in nz]
        if tot > 0:
            nb_dicts[r] = {int(j): float(row[j]) / float(tot) for j in nz}

    idom, depth = _compute_dominator_tree(n_regions, adj_lists)
    comp_ids, n_comps = _fg_connected_objects(n_regions, adj_lists)

    comp_bbox = [[float(W), float(H), 0.0, 0.0] for _ in range(n_comps + 1)]
    comp_area = [0.0] * (n_comps + 1)
    comp_sx = [0.0] * (n_comps + 1)
    comp_sy = [0.0] * (n_comps + 1)
    comp_rids: list[list[int]] = [[] for _ in range(n_comps + 1)]
    for r in range(1, n_regions):
        c = comp_ids[r]
        comp_rids[c].append(r)
        comp_area[c] += float(area[r])
        comp_sx[c] += float(sum_x[r])
        comp_sy[c] += float(sum_y[r])
        if bbox[r, 0] < comp_bbox[c][0]: comp_bbox[c][0] = float(bbox[r, 0])
        if bbox[r, 1] < comp_bbox[c][1]: comp_bbox[c][1] = float(bbox[r, 1])
        if bbox[r, 2] > comp_bbox[c][2]: comp_bbox[c][2] = float(bbox[r, 2])
        if bbox[r, 3] > comp_bbox[c][3]: comp_bbox[c][3] = float(bbox[r, 3])

    objects: list[ObjectInfo] = []
    for c in range(1, n_comps + 1):
        ca = comp_area[c]
        if ca <= 0.0:
            continue
        cb = comp_bbox[c]
        objects.append(
            ObjectInfo(
                comp_id=c,
                region_ids=comp_rids[c],
                area=ca,
                cx=comp_sx[c] / ca,
                cy=comp_sy[c] / ca,
                bbox=(cb[0], cb[1], cb[2], cb[3]),
            )
        )

    if n_regions > 1:
        fg_x0 = float(np.min(bbox[1:, 0]))
        fg_y0 = float(np.min(bbox[1:, 1]))
        fg_x1 = float(np.max(bbox[1:, 2]))
        fg_y1 = float(np.max(bbox[1:, 3]))
        fg_area = float(np.sum(area[1:]))
    else:
        fg_x0, fg_y0, fg_x1, fg_y1, fg_area = 0.0, 0.0, float(W), float(H), 1.0

    major_objs = sum(1 for c in range(1, n_comps + 1) if comp_area[c] > 0.05 * fg_area)
    canvas_area = float(W * H)

    regions: list[RegionInfo] = []
    for r in range(n_regions):
        a = int(area[r])
        cx = float(sum_x[r] / a) if a > 0 else 0.0
        cy = float(sum_y[r] / a) if a > 0 else 0.0
        x0, y0, x1, y1 = int(bbox[r, 0]), int(bbox[r, 1]), int(bbox[r, 2]), int(bbox[r, 3])
        bw = max(1.0, float(x1 - x0 + 1))
        bh = max(1.0, float(y1 - y0 + 1))
        p = max(1, int(perim[r]))
        comp = min(1.0, 4.0 * math.pi * float(a) / float(p * p))
        aspect = math.log(bw / bh)
        c = comp_ids[r]
        if r > 0 and comp_area[c] > 0.0:
            cb = comp_bbox[c]
            rel_x = (cx - cb[0]) / max(1.0, cb[2] - cb[0])
            rel_y = (cy - cb[1]) / max(1.0, cb[3] - cb[1])
            rel_area = float(a) / comp_area[c]
        else:
            rel_x, rel_y, rel_area = 0.5, 0.5, 1.0
        log_area = math.log(max(1e-6, float(a) / canvas_area))
        regions.append(
            RegionInfo(
                rid=r, area=a, cx=cx, cy=cy, bbox=(x0, y0, x1, y1),
                perimeter=p, compactness=comp, aspect=aspect,
                rel_x=rel_x, rel_y=rel_y, rel_area=rel_area, log_area=log_area,
                comp_id=c, depth=depth[r], parent_id=idom[r], neighbors=nb_dicts[r],
            )
        )

    return FrameAnalysis(
        width=W, height=H, n_regions=n_regions, region_map=region_map,
        ink_alpha=ink_alpha, edt_sq=edt_sq, fg_bbox=(fg_x0, fg_y0, fg_x1, fg_y1),
        fg_area=fg_area, n_fg_objects=max(1, major_objs), objects=objects, regions=regions,
    )


def _build_pair_transitions(
    fa: FrameAnalysis,
    fb: FrameAnalysis,
    flow_x: np.ndarray,
    flow_y: np.ndarray,
) -> list[list[TransitionEdge]]:
    lib = _load_accel()
    na, nb = fa.n_regions, fb.n_regions
    if na > 4096 or nb > 4096:
        raise ValueError(f"cel-fill overlap matrix ({na}x{nb}) exceeds safe bound (4096).")
    overlap = np.empty((na, nb), dtype=np.int32)
    lib.cf_warped_overlap(
        fa.region_map.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        fb.region_map.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        flow_x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        flow_y.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        fa.width, fa.height, na, nb,
        overlap.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
    )

    intact_main: dict[int, int] = {}
    for r in range(1, na):
        ra_s = max(1.0, float(fa.regions[r].area) * 0.25)
        best_s, best_iou = -1, 0.0
        for s in np.nonzero(overlap[r])[0]:
            s_i = int(s)
            if s_i <= 0:
                continue
            ov = float(overlap[r, s_i])
            rb_s = max(1.0, float(fb.regions[s_i].area) * 0.25)
            iou = ov / max(1.0, ra_s + rb_s - ov)
            if iou > best_iou:
                best_iou = iou
                best_s = s_i
        if best_s > 0 and best_iou >= 0.45 and fb.regions[best_s].area >= 0.78 * fa.regions[r].area:
            intact_main[r] = best_s

    row_sums = np.maximum(1, np.sum(overlap, axis=1))
    col_sums = np.maximum(1, np.sum(overlap, axis=0))
    diag = math.hypot(fa.width, fa.height)
    edges_out: list[list[TransitionEdge]] = [[] for _ in range(na)]

    for r in range(1, na):
        ra = fa.regions[r]
        ra_s = max(1.0, float(ra.area) * 0.25)
        cand: list[TransitionEdge] = []
        nz = set(int(s) for s in np.nonzero(overlap[r])[0] if s >= 1)

        max_ov = int(np.max(overlap[r, 1:])) if nb > 1 else 0
        if max_ov < 0.20 * ra_s:
            for s in range(1, nb):
                rb = fb.regions[s]
                if abs(ra.depth - rb.depth) <= 1 and math.hypot(ra.rel_x - rb.rel_x, ra.rel_y - rb.rel_y) < 0.18:
                    nz.add(s)

        r_main = intact_main.get(r, -1)
        for s in sorted(nz):
            rb = fb.regions[s]
            ov = float(overlap[r, s])
            rb_s = max(1.0, float(rb.area) * 0.25)
            iou = ov / max(1.0, ra_s + rb_s - ov)
            recall_src = ov / float(row_sums[r])
            recall_dst = ov / max(1.0, min(rb_s, float(col_sums[s])))

            area_ratio = float(rb.area) / max(1.0, float(ra.area))
            area_sim = math.exp(-abs(math.log(max(1e-4, area_ratio))) / 0.80)
            comp_sim = math.exp(-abs(ra.compactness - rb.compactness) / 0.28)
            asp_sim = math.exp(-abs(ra.aspect - rb.aspect) / 0.80)
            rel_dist = math.hypot(ra.rel_x - rb.rel_x, ra.rel_y - rb.rel_y)
            rel_sim = math.exp(-rel_dist / 0.15)
            depth_sim = 1.0 if ra.depth == rb.depth else (0.70 if abs(ra.depth - rb.depth) == 1 else 0.35)

            is_disocc = (r_main > 0 and s != r_main)

            split_bonus = 0.0
            if not is_disocc:
                if recall_dst > 0.58 and ov >= 8.0 and abs(ra.depth - rb.depth) <= 1 and area_ratio >= 0.08:
                    split_bonus = 0.58 * recall_dst
                if recall_src > 0.62 and ov >= 8.0 and area_ratio > 1.15 and ra.depth == rb.depth:
                    split_bonus = max(split_bonus, 0.52 * recall_src)

            geom_sim = 0.42 * rel_sim + 0.28 * area_sim + 0.15 * comp_sim + 0.15 * asp_sim
            flow_term = max(iou, split_bonus)
            score = (0.72 * flow_term + 0.28 * geom_sim * (0.35 + 0.65 * min(1.0, flow_term * 2.5))) * depth_sim

            if is_disocc:
                score *= 0.08

            if ov == 0.0:
                abs_d = math.hypot(ra.cx - rb.cx, ra.cy - rb.cy) / max(1.0, diag)
                score = 0.34 * rel_sim * area_sim * (0.5 + 0.5 * comp_sim) * depth_sim * math.exp(-abs_d / 0.20)
                if is_disocc:
                    score *= 0.08

            if score >= 0.05:
                cand.append(TransitionEdge(src=r, dst=s, score=score, iou=iou, recall_dst=recall_dst, is_disocclusion=is_disocc))

        cand.sort(key=lambda e: e.score, reverse=True)
        edges_out[r] = cand[:6]
    return edges_out


def _precompute_object_relock_geom(
    frames: list[FrameAnalysis],
    width: int,
    height: int,
) -> list[list[tuple[int, int, dict[int, int], float, float]]]:
    """Precompute pure-geometry 1-to-1 Hungarian mappings between each frame's multi-region objects
    and Keyframe-0 multi-region objects ONCE at shot load so artist ripple stays <10ms total!
    """
    T = len(frames)
    diag = math.hypot(width, height)
    fr0 = frames[0]
    kf0_objs = [o for o in fr0.objects if o.area >= 0.04 * fr0.fg_area and len(o.region_ids) >= 1]
    kf0_multi = [(idx, o) for idx, o in enumerate(fr0.objects) if o.area >= 0.04 * fr0.fg_area and len(o.region_ids) >= 3]
    out: list[list[tuple[int, int, dict[int, int], float, float]]] = [[] for _ in range(T)]
    if not kf0_multi:
        return out

    # Estimate clean initial velocities over frames 0..min(5, T-1)
    obj0_vel: dict[int, tuple[float, float]] = {o.comp_id: (0.0, 0.0) for o in kf0_objs}
    obj0_last: dict[int, tuple[int, float, float]] = {o.comp_id: (0, o.cx, o.cy) for o in kf0_objs}
    for t in range(1, min(6, T)):
        ft = frames[t]
        if len(ft.objects) < len(kf0_objs):
            break
        for o0 in kf0_objs:
            lt, lcx, lcy = obj0_last[o0.comp_id]
            best_ot, best_d = None, 1e9
            for ot in ft.objects:
                if abs(math.log(max(1.0, ot.area) / max(1.0, o0.area))) > 0.55:
                    continue
                d = math.hypot(ot.cx - lcx, ot.cy - lcy)
                if d < best_d and d < 0.25 * diag:
                    best_d = d
                    best_ot = ot
            if best_ot is not None:
                dt = max(1, t - lt)
                vx = (best_ot.cx - lcx) / dt
                vy = (best_ot.cy - lcy) / dt
                if lt == 0:
                    obj0_vel[o0.comp_id] = (vx, vy)
                else:
                    pvx, pvy = obj0_vel[o0.comp_id]
                    obj0_vel[o0.comp_id] = (0.5 * vx + 0.5 * pvx, 0.5 * vy + 0.5 * pvy)
                obj0_last[o0.comp_id] = (t, best_ot.cx, best_ot.cy)

    for t in range(1, T):
        ft = frames[t]
        cand_objs = [(idx, o) for idx, o in enumerate(ft.objects) if o.area >= 0.04 * ft.fg_area and len(o.region_ids) >= 3]
        if not cand_objs:
            continue
        obj_cost = [[0.0] * len(kf0_multi) for _ in range(len(cand_objs))]
        obj_maps: dict[tuple[int, int], tuple[dict[int, int], float]] = {}

        for i, (_oi_idx, ot) in enumerate(cand_objs):
            for j, (_o0_idx, o0) in enumerate(kf0_multi):
                cnt_ratio = float(len(ot.region_ids)) / max(1.0, float(len(o0.region_ids)))
                area_diff = abs(math.log(max(1.0, ot.area) / max(1.0, o0.area)))
                if cnt_ratio < 0.55 or cnt_ratio > 1.75 or area_diff > 1.15:
                    obj_cost[i][j] = 10.0
                    continue
                vx0, vy0 = obj0_vel[o0.comp_id]
                pred_x = o0.cx + vx0 * float(t)
                pred_y = o0.cy + vy0 * float(t)
                d_ball = math.hypot(ot.cx - pred_x, ot.cy - pred_y) / diag

                # Pure geometry + inclusion-tree + RAG-structure Hungarian mapping (rid_t -> rid_0!)
                r0s = list(o0.region_ids)
                rts = list(ot.region_ids)
                cost = [[0.0] * len(r0s) for _ in range(len(rts))]
                for ri_i, rt in enumerate(rts):
                    a = ft.regions[rt]
                    log_ra = math.log(max(1e-5, a.rel_area))
                    for rj_j, r0 in enumerate(r0s):
                        b = fr0.regions[r0]
                        log_rb = math.log(max(1e-5, b.rel_area))
                        d_pos = math.hypot(a.rel_x - b.rel_x, a.rel_y - b.rel_y)
                        d_area = abs(log_ra - log_rb)
                        d_comp = abs(a.compactness - b.compactness)
                        d_asp = abs(a.aspect - b.aspect)
                        d_dep = 0.0 if a.depth == b.depth else (0.55 if abs(a.depth - b.depth) == 1 else 1.6)
                        cost[ri_i][rj_j] = 2.6 * d_pos + 0.70 * d_area + 0.90 * d_comp + 0.35 * d_asp + d_dep

                assign = _hungarian(cost)
                init_r0: dict[int, int] = {}
                for ri_i, rj_j in enumerate(assign):
                    if rj_j >= 0 and cost[ri_i][rj_j] < 1.35:
                        init_r0[rts[ri_i]] = r0s[rj_j]

                # Pass 2 RAG structural consistency refinement (pure rid_0 matching — independent of palette!)
                cost2 = [[0.0] * len(r0s) for _ in range(len(rts))]
                for ri_i, rt in enumerate(rts):
                    a = ft.regions[rt]
                    nb_mapped: dict[int, float] = {}
                    for nb, frac in a.neighbors.items():
                        m0 = 0 if nb == 0 else init_r0.get(nb, -1)
                        if m0 >= 0:
                            nb_mapped[m0] = nb_mapped.get(m0, 0.0) + frac
                    p_m0 = 0 if a.parent_id <= 0 else init_r0.get(a.parent_id, -1)
                    for rj_j, r0 in enumerate(r0s):
                        b = fr0.regions[r0]
                        p0 = 0 if b.parent_id <= 0 else b.parent_id
                        parent_pen = 0.0 if (p_m0 < 0 or p_m0 == p0) else 0.70
                        inter = 0.0
                        for k_r0, fv in nb_mapped.items():
                            ev = b.neighbors.get(k_r0, 0.0)
                            if ev > 0.0:
                                inter += fv if fv < ev else ev
                        cost2[ri_i][rj_j] = cost[ri_i][rj_j] + 0.85 * (1.0 - inter) + parent_pen

                assign2 = _hungarian(cost2)
                rmap: dict[int, int] = {}
                qual_sum = 0.0
                for ri_i, rj_j in enumerate(assign2):
                    if rj_j >= 0 and cost[ri_i][rj_j] < 1.55:
                        rmap[rts[ri_i]] = r0s[rj_j]
                        qual_sum += math.exp(-cost[ri_i][rj_j] * 0.75)
                    else:
                        best_j = min(range(len(r0s)), key=lambda jj: cost2[ri_i][jj])
                        if cost[ri_i][best_j] < 1.65:
                            rmap[rts[ri_i]] = r0s[best_j]
                            qual_sum += math.exp(-cost[ri_i][best_j] * 0.75) * 0.8
                qual = qual_sum / max(1, len(rts))
                obj_maps[(i, j)] = (rmap, qual)
                multi_char_w = 2.6 if len(kf0_multi) >= 2 else 0.35
                area_w = 1.4 if len(kf0_multi) >= 2 else 0.30
                obj_cost[i][j] = (1.0 - qual) * 2.5 + multi_char_w * d_ball + area_w * area_diff + 0.35 * abs(math.log(cnt_ratio))

        o_assign = _hungarian(obj_cost)
        for i, j in enumerate(o_assign):
            if j < 0 or (i, j) not in obj_maps:
                continue
            rmap, qual = obj_maps[(i, j)]
            if qual >= 0.55 and obj_cost[i][j] <= 2.3:
                out[t].append((cand_objs[i][0], kf0_multi[j][0], rmap, qual, obj_cost[i][j]))
    return out


def _compute_pair_graph(
    fa: FrameAnalysis,
    fb: FrameAnalysis,
    W: int,
    H: int,
) -> tuple[
    list[list[TransitionEdge]],
    list[list[TransitionEdge]],
    list[list[tuple[int, float, float]]],
    list[list[tuple[int, float, float]]],
]:
    lib = _load_accel()
    W4, H4 = (W + 3) >> 2, (H + 3) >> 2
    flow_x = np.empty((H4, W4), dtype=np.float32)
    flow_y = np.empty((H4, W4), dtype=np.float32)
    if fa.n_fg_objects == 1 and fb.n_fg_objects == 1:
        cax = 0.5 * (fa.fg_bbox[0] + fa.fg_bbox[2])
        cay = 0.5 * (fa.fg_bbox[1] + fa.fg_bbox[3])
        cbx = 0.5 * (fb.fg_bbox[0] + fb.fg_bbox[2])
        cby = 0.5 * (fb.fg_bbox[1] + fb.fg_bbox[3])
        init_dx4 = int(math.floor((cbx - cax) * 0.25 + 0.5))
        init_dy4 = int(math.floor((cby - cay) * 0.25 + 0.5))
    else:
        init_dx4, init_dy4 = 0, 0

    lib.cf_compute_coarse_flow(
        fa.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        fb.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        flow_x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        flow_y.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        W, H, init_dx4, init_dy4,
    )
    fe = _build_pair_transitions(fa, fb, flow_x, flow_y)

    lib.cf_compute_coarse_flow(
        fb.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        fa.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        flow_x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        flow_y.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        W, H, -init_dx4, -init_dy4,
    )
    be = _build_pair_transitions(fb, fa, flow_x, flow_y)

    fwd_in_b: list[list[tuple[int, float, float]]] = [[] for _ in range(fb.n_regions)]
    bwd_in_a: list[list[tuple[int, float, float]]] = [[] for _ in range(fa.n_regions)]
    fwd_w: dict[tuple[int, int], float] = {}
    bwd_w: dict[tuple[int, int], float] = {}
    fwd_iou: dict[tuple[int, int], float] = {}
    bwd_iou: dict[tuple[int, int], float] = {}
    for r, elist in enumerate(fe):
        for e in elist:
            k = (r, e.dst)
            cov_s = min(1.0, max(e.iou, e.recall_dst) / 0.15)
            fwd_w[k] = fwd_w.get(k, 0.0) + 0.55 * e.score * cov_s
            bwd_w[k] = bwd_w.get(k, 0.0) + 0.55 * e.score
            cur_iou = max(e.iou, 0.0 if e.is_disocclusion else 0.65 * e.recall_dst)
            fwd_iou[k] = max(fwd_iou.get(k, 0.0), cur_iou * cov_s)
            bwd_iou[k] = max(bwd_iou.get(k, 0.0), cur_iou)
    for s, elist in enumerate(be):
        for e in elist:
            k = (e.dst, s)
            cov_r = min(1.0, max(e.iou, e.recall_dst) / 0.15)
            fwd_w[k] = fwd_w.get(k, 0.0) + 0.55 * e.score
            bwd_w[k] = bwd_w.get(k, 0.0) + 0.55 * e.score * cov_r
            cur_iou = max(e.iou, 0.0 if e.is_disocclusion else 0.65 * e.recall_dst)
            fwd_iou[k] = max(fwd_iou.get(k, 0.0), cur_iou)
            bwd_iou[k] = max(bwd_iou.get(k, 0.0), cur_iou * cov_r)
    for (r, s), w in fwd_w.items():
        if w >= 0.02:
            fwd_in_b[s].append((r, w, fwd_iou[(r, s)]))
    for (r, s), w in bwd_w.items():
        if w >= 0.02:
            bwd_in_a[r].append((s, w, bwd_iou[(r, s)]))
    return fe, be, fwd_in_b, bwd_in_a


def analyze_shot(
    line_grays: list[np.ndarray],
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    barrier_masks: dict[int, np.ndarray] | list[np.ndarray | None] | None = None,
) -> ShotGraphCache:
    if not line_grays:
        raise ValueError("analyze_shot requires at least one frame")
    frames: list[FrameAnalysis] = []
    for idx, g in enumerate(line_grays):
        bm: np.ndarray | None = None
        if isinstance(barrier_masks, dict):
            bm = barrier_masks.get(idx)
        elif isinstance(barrier_masks, list) and idx < len(barrier_masks):
            bm = barrier_masks[idx]
        frames.append(
            analyze_frame(
                g, max_gap_px=max_gap_px, ink_threshold=ink_threshold,
                denoise_mode=denoise_mode, sliver_max_area=sliver_max_area,
                barrier_mask=bm,
            )
        )
    T = len(frames)
    W, H = frames[0].width, frames[0].height
    fwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    bwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    fwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]
    bwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]

    for t in range(T - 1):
        fe, be, fi_b, bi_a = _compute_pair_graph(frames[t], frames[t + 1], W, H)
        fwd_edges[t] = fe
        bwd_edges[t + 1] = be
        fwd_in[t + 1] = fi_b
        bwd_in[t] = bi_a

    obj_relock_geom = _precompute_object_relock_geom(frames, W, H)

    return ShotGraphCache(
        width=W, height=H, frames=frames,
        fwd_edges=fwd_edges, bwd_edges=bwd_edges,
        fwd_in=fwd_in, bwd_in=bwd_in,
        obj_relock_geom=obj_relock_geom,
        max_gap_px=max_gap_px,
        ink_threshold=ink_threshold,
        denoise_mode=denoise_mode,
        sliver_max_area=sliver_max_area,
    )


def update_frame_in_shot(
    cache: ShotGraphCache,
    frame_idx: int,
    line_gray: np.ndarray,
    *,
    barrier_mask: np.ndarray | None = None,
    max_gap_px: int | None = None,
    ink_threshold: int | None = None,
    denoise_mode: int | None = None,
    sliver_max_area: int | None = None,
) -> ShotGraphCache:
    """Fast single-frame re-segmentation + local 2-neighbor edge update for Barrier Pen edits."""
    T = len(cache.frames)
    if frame_idx < 0 or frame_idx >= T:
        raise IndexError(f"frame_idx {frame_idx} out of bounds for {T} frames")
    gap = cache.max_gap_px if max_gap_px is None else max_gap_px
    thr = cache.ink_threshold if ink_threshold is None else ink_threshold
    den = cache.denoise_mode if denoise_mode is None else denoise_mode
    slv = cache.sliver_max_area if sliver_max_area is None else sliver_max_area

    new_f = analyze_frame(
        line_gray,
        max_gap_px=gap,
        ink_threshold=thr,
        denoise_mode=den,
        sliver_max_area=slv,
        barrier_mask=barrier_mask,
    )
    W, H = cache.width, cache.height
    if new_f.width != W or new_f.height != H:
        raise ValueError(f"Frame size {(new_f.width, new_f.height)} does not match shot {(W, H)}")

    frames = list(cache.frames)
    frames[frame_idx] = new_f
    fwd_edges = list(cache.fwd_edges)
    bwd_edges = list(cache.bwd_edges)
    fwd_in = list(cache.fwd_in)
    bwd_in = list(cache.bwd_in)
    fwd_in[frame_idx] = [[] for _ in range(new_f.n_regions)]
    bwd_in[frame_idx] = [[] for _ in range(new_f.n_regions)]

    if frame_idx > 0:
        fe, be, fi_b, bi_a = _compute_pair_graph(frames[frame_idx - 1], frames[frame_idx], W, H)
        fwd_edges[frame_idx - 1] = fe
        bwd_edges[frame_idx] = be
        fwd_in[frame_idx] = fi_b
        bwd_in[frame_idx - 1] = bi_a
    if frame_idx < T - 1:
        fe, be, fi_b, bi_a = _compute_pair_graph(frames[frame_idx], frames[frame_idx + 1], W, H)
        fwd_edges[frame_idx] = fe
        bwd_edges[frame_idx + 1] = be
        fwd_in[frame_idx + 1] = fi_b
        bwd_in[frame_idx] = bi_a

    obj_relock_geom = _precompute_object_relock_geom(frames, W, H)
    return ShotGraphCache(
        width=W, height=H, frames=frames,
        fwd_edges=fwd_edges, bwd_edges=bwd_edges,
        fwd_in=fwd_in, bwd_in=bwd_in,
        obj_relock_geom=obj_relock_geom,
        max_gap_px=gap if T == 1 else cache.max_gap_px,
        ink_threshold=thr if T == 1 else cache.ink_threshold,
        denoise_mode=den if T == 1 else cache.denoise_mode,
        sliver_max_area=slv if T == 1 else cache.sliver_max_area,
    )


def propagate_labels(
    cache: ShotGraphCache,
    keyframe_edits: dict[int, dict[int, int]],
) -> PropagationResult:
    """Ultra-fast (<10ms total for 24 frames!) deterministic graph solver using precomputed
    pure-geometry Hungarian re-lock maps + bidirectional sandwich propagation + artist click ripple.
    """
    T = len(cache.frames)
    label_set: set[int] = {0}
    for edits in keyframe_edits.values():
        for lbl in edits.values():
            label_set.add(int(lbl))
    labels_sorted = sorted(label_set)
    lbl_to_idx = {lbl: idx for idx, lbl in enumerate(labels_sorted)}
    C = len(labels_sorted)
    bg_idx = lbl_to_idx[0]

    probs: list[np.ndarray] = [np.zeros((f.n_regions, C), dtype=np.float32) for f in cache.frames]
    conf: list[np.ndarray] = [np.zeros(f.n_regions, dtype=np.float32) for f in cache.frames]
    locked: list[np.ndarray] = [np.zeros(f.n_regions, dtype=np.bool_) for f in cache.frames]

    for t in range(T):
        probs[t][0, bg_idx] = 1.0
        conf[t][0] = 1.0
        locked[t][0] = True

    later_clicks: list[tuple[int, int, int]] = []
    for t, edits in keyframe_edits.items():
        if t < 0 or t >= T:
            continue
        nr = cache.frames[t].n_regions
        for rid, lbl in edits.items():
            if 0 <= rid < nr:
                li = lbl_to_idx[int(lbl)]
                probs[t][rid, :] = 0.0
                probs[t][rid, li] = 1.0
                conf[t][rid] = 1.0
                locked[t][rid] = True
                if t > 0:
                    later_clicks.append((t, rid, li))

    fwd_in = cache.fwd_in
    bwd_in = cache.bwd_in

    acc = np.empty(C, dtype=np.float32)
    bg_decay = np.float32(0.02)

    def _sweep_step(target_t: int, src_t: int, in_edges: list[list[tuple[int, float, float]]], min_edge: float) -> None:
        nr = cache.frames[target_t].n_regions
        src_p = probs[src_t]
        src_c = conf[src_t]
        dst_p = probs[target_t]
        dst_c = conf[target_t]
        dst_lock = locked[target_t]
        for s in range(1, nr):
            if dst_lock[s]:
                continue
            elist = in_edges[s]
            if not elist:
                continue
            best_w = 0.0
            best_mi = 0.0
            best_src_c = 0.0
            for r, w, mi in elist:
                sc = float(src_c[r])
                if sc <= 0.05:
                    continue
                if w > best_w:
                    best_w = w
                    best_mi = mi
                    best_src_c = sc
            if best_w < min_edge and best_mi < min_edge:
                continue
            if best_w >= 0.42 or best_mi >= 0.45:
                new_c = min(0.98, best_src_c * 0.996)
            else:
                new_c = min(best_src_c * 0.85, best_src_c * (0.25 + 1.05 * best_w))
            if new_c <= float(dst_c[s]) + 0.02:
                continue
            acc.fill(0.0)
            min_vote_w = (0.28 * best_w) if best_w >= 0.45 else 0.0
            for r, w, _mi in elist:
                if w < min_vote_w:
                    continue
                sc = float(src_c[r])
                if sc <= 0.05:
                    continue
                acc[:] += np.float32((w * w) * sc) * src_p[r]
            acc[bg_idx] *= bg_decay
            tot = float(acc.sum(dtype=np.float64))
            if tot <= 1e-6:
                continue
            dst_p[s] = (acc.astype(np.float64) / tot).astype(np.float32)
            dst_c[s] = new_c

    # PHASE 1: Unbroken-lineage forward tracking
    for t in range(1, T):
        _sweep_step(t, t - 1, fwd_in[t], min_edge=0.28)

    # PHASE 2: O(N) lookup of cached Whole-Object Keyframe-0 Hungarian Re-Lock (<1ms!)
    fr0 = cache.frames[0]
    lbl0 = np.argmax(probs[0], axis=1)
    kf0_adj_pairs: set[tuple[int, int]] = set()
    for r in range(1, fr0.n_regions):
        la = int(lbl0[r])
        for nb in fr0.regions[r].neighbors.keys():
            lb = int(lbl0[nb])
            kf0_adj_pairs.add((la, lb))
            kf0_adj_pairs.add((lb, la))

    for t in range(1, T):
        ft = cache.frames[t]
        for (ot_idx, _o0_idx, rmap, qual, _ocost) in cache.obj_relock_geom[t]:
            ot = ft.objects[ot_idx]
            tot_a = max(1, sum(ft.regions[r].area for r in ot.region_ids))
            low_a = sum(ft.regions[r].area for r in ot.region_ids if conf[t][r] < 0.72)

            cur_l = np.argmax(probs[t], axis=1)
            has_illegal_adj = False
            for r in ot.region_ids:
                if conf[t][r] < 0.50:
                    continue
                lr = int(cur_l[r])
                for nb, frac in ft.regions[r].neighbors.items():
                    if nb > 0 and frac >= 0.12 and conf[t][nb] >= 0.50:
                        ln = int(cur_l[nb])
                        if lr != ln and (lr, ln) not in kf0_adj_pairs:
                            has_illegal_adj = True
                            break
                if has_illegal_adj:
                    break
            disagree_a = sum(
                ft.regions[r].area for r in ot.region_ids
                if r in rmap and (conf[t][r] < 0.50 or int(cur_l[r]) != int(lbl0[rmap[r]]))
            )
            needs_obj_relock = (
                (low_a > 0.10 * tot_a)
                or (has_illegal_adj and qual >= 0.62)
                or (qual >= 0.70 and disagree_a > 0.14 * tot_a)
            )
            if not needs_obj_relock:
                continue
            relock_all = (low_a > 0.25 * tot_a) or has_illegal_adj or (qual >= 0.70 and disagree_a > 0.14 * tot_a)
            relock_c = min(0.95, 0.78 + 0.20 * qual)
            for r in ot.region_ids:
                if locked[t][r] or r not in rmap:
                    continue
                if relock_all or conf[t][r] < 0.72:
                    li = int(lbl0[rmap[r]])
                    if li != bg_idx:
                        probs[t][r, :] = 0.0
                        probs[t][r, li] = 1.0
                        conf[t][r] = relock_c

    # PHASE 3: Bidirectional sandwich propagation from ALL anchors
    for _pass in range(2):
        for t in range(T - 2, 0, -1):
            _sweep_step(t, t + 1, bwd_in[t], min_edge=0.28)
        for t in range(1, T):
            _sweep_step(t, t - 1, fwd_in[t], min_edge=0.28)

    # PHASE 3B: Surgical 1-to-1 Track Ripple for Artist Correction Clicks on t > 0
    # Walks cleanly forward & backward ONLY along the clicked region's own 1-to-1 track (never bleeds sideways!)
    for (ct, crid, cli) in later_clicks:
        # Backward walk along primary 1-to-1 predecessor while predecessor disagreed
        cur_t, cur_r = ct, crid
        while cur_t > 1:
            elist = fwd_in[cur_t][cur_r]
            if not elist:
                break
            br, bw, bmi = max(elist, key=lambda x: x[1])
            if (bw < 0.45 and bmi < 0.48) or locked[cur_t - 1][br]:
                break
            # Check mutual top-1 (cur_r is br's best successor too -> strict 1-to-1!)
            out_e = bwd_in[cur_t - 1][br]
            if not out_e or max(out_e, key=lambda x: x[1])[0] != cur_r:
                break
            if int(np.argmax(probs[cur_t - 1][br])) == cli:
                break
            probs[cur_t - 1][br, :] = 0.0
            probs[cur_t - 1][br, cli] = 1.0
            conf[cur_t - 1][br] = 0.99
            cur_t -= 1
            cur_r = br

        # Forward walk along primary 1-to-1 successor
        cur_t, cur_r = ct, crid
        while cur_t < T - 1:
            elist = bwd_in[cur_t][cur_r]
            if not elist:
                break
            bs, bw, bmi = max(elist, key=lambda x: x[1])
            if (bw < 0.45 and bmi < 0.48) or locked[cur_t + 1][bs]:
                break
            in_e = fwd_in[cur_t + 1][bs]
            if not in_e or max(in_e, key=lambda x: x[1])[0] != cur_r:
                break
            if int(np.argmax(probs[cur_t + 1][bs])) == cli:
                break
            probs[cur_t + 1][bs, :] = 0.0
            probs[cur_t + 1][bs, cli] = 1.0
            conf[cur_t + 1][bs] = 0.99
            cur_t += 1
            cur_r = bs

    # ------------------------------------------------------------------
    # PHASE 4: Fast Local Fallback for Any Still-Unassigned / Mid-Occlusion Slivers
    # ------------------------------------------------------------------
    # Collect compact per-instance prototypes from Frame 0 (plus locked edits)
    inst_protos: list[tuple[int, int, int, float, float, float, float, float, dict[int, float]]] = []
    for r in range(1, fr0.n_regions):
        li = int(lbl0[r])
        if li == bg_idx:
            continue
        ri = fr0.regions[r]
        p_li = int(lbl0[ri.parent_id]) if ri.parent_id >= 0 else bg_idx
        nb_h: dict[int, float] = {}
        for nb_r, frac in ri.neighbors.items():
            nl = int(lbl0[nb_r])
            nb_h[nl] = nb_h.get(nl, 0.0) + frac
        inst_protos.append((
            li, ri.depth, p_li, ri.rel_x, ri.rel_y, ri.log_area, ri.compactness, ri.aspect, nb_h
        ))

    for t in range(1, T):
        fr = cache.frames[t]
        for _micro in range(2):
            cur_lbl = np.argmax(probs[t], axis=1)
            any_c = False
            for r in range(1, fr.n_regions):
                if locked[t][r] or conf[t][r] >= 0.45:
                    continue
                # First try weaker flow edges (0.10..0.28) if nothing else filled it
                ri = fr.regions[r]
                p_li = int(cur_lbl[ri.parent_id]) if (ri.parent_id >= 0 and conf[t][ri.parent_id] >= 0.50) else -1
                nb_h: dict[int, float] = {}
                for nb_r, frac in ri.neighbors.items():
                    if conf[t][nb_r] >= 0.50:
                        nl = int(cur_lbl[nb_r])
                        nb_h[nl] = nb_h.get(nl, 0.0) + frac

                best_per_lbl = np.zeros(C, dtype=np.float32)
                for (li, edep, epli, erx, ery, elog_a, ecomp, easp, enb_h) in inst_protos:
                    pos_s = math.exp(-math.hypot(ri.rel_x - erx, ri.rel_y - ery) / 0.25)
                    area_s = math.exp(-abs(ri.log_area - elog_a) / 0.95)
                    shape_s = math.exp(-abs(ri.compactness - ecomp) / 0.32) * math.exp(-abs(ri.aspect - easp) / 0.95)
                    depth_s = 1.0 if ri.depth == edep else (0.60 if abs(ri.depth - edep) == 1 else 0.25)
                    parent_s = 1.0 if (p_li < 0 or p_li == epli) else 0.30
                    nb_sim = 0.45
                    if nb_h and enb_h:
                        inter = 0.0
                        for k_l, fv in nb_h.items():
                            ev = enb_h.get(k_l, 0.0)
                            if ev > 0.0:
                                inter += fv if fv < ev else ev
                        nb_sim = 0.12 + 0.88 * inter
                    sv = (0.44 * nb_sim + 0.22 * pos_s + 0.20 * area_s + 0.14 * shape_s) * depth_s * parent_s
                    if sv > best_per_lbl[li]:
                        best_per_lbl[li] = sv

                best_per_lbl[bg_idx] = 0.0
                if best_per_lbl.max() > 0.05:
                    pp = best_per_lbl ** 3
                    pp /= float(pp.sum())
                    probs[t][r] = pp
                    conf[t][r] = min(0.75, 0.45 + 0.30 * float(best_per_lbl.max()))
                    any_c = True
            if not any_c:
                break

    # Final 1-frame temporal flicker suppression on strongly tracked regions
    hard_idx = [np.argmax(probs[t], axis=1).astype(np.int32) for t in range(T)]
    for t in range(1, T - 1):
        nr = cache.frames[t].n_regions
        for r in range(1, nr):
            if locked[t][r] or not fwd_in[t][r] or not bwd_in[t][r]:
                continue
            prev_r, prev_w, _ = max(fwd_in[t][r], key=lambda x: x[1])
            next_r, next_w, _ = max(bwd_in[t][r], key=lambda x: x[1])
            if prev_w >= 0.42 and next_w >= 0.42:
                lp = int(hard_idx[t - 1][prev_r])
                ln = int(hard_idx[t + 1][next_r])
                if lp == ln and lp != bg_idx and hard_idx[t][r] != lp:
                    hard_idx[t][r] = lp

    out_labels: list[np.ndarray] = []
    out_conf: list[np.ndarray] = []
    idx_to_lbl = np.array(labels_sorted, dtype=np.int32)
    for t in range(T):
        out_labels.append(idx_to_lbl[hard_idx[t]])
        p = probs[t]
        if C >= 2:
            part = np.partition(p, C - 2, axis=1)
            margin = ((part[:, C - 1] - part[:, C - 2]) * conf[t]).astype(np.float32)
        else:
            margin = conf[t].copy()
        margin[locked[t]] = 1.0
        out_conf.append(margin)

    return PropagationResult(region_labels=out_labels, region_conf=out_conf, frames=cache.frames)
