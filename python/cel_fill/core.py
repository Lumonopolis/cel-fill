from __future__ import annotations

import ctypes
import hashlib
import math
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

_LIB: ctypes.CDLL | None = None
_LIB_LOCK = threading.Lock()
_HEX_RE = re.compile(r"^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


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


def _is_safe_cache_dir(d: Path) -> bool:
    try:
        st = os.lstat(d)
        if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
            return False
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            return False
        if os.name != "nt" and (st.st_mode & 0o022) != 0:
            return False
        return os.access(d, os.W_OK)
    except OSError:
        return False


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
    uid_tag = f"-{os.getuid()}" if hasattr(os, "getuid") else ""
    candidates.append(Path(tempfile.gettempdir()) / f"cel-fill-cache{uid_tag}")
    for d in candidates:
        try:
            d.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(d, 0o700)
                except OSError:
                    pass
            if _is_safe_cache_dir(d):
                return d
        except OSError:
            continue
    return Path(tempfile.mkdtemp(prefix="cel-fill-cache-"))


def _load_accel() -> ctypes.CDLL:
    global _LIB
    if _LIB is not None:
        return _LIB
    with _LIB_LOCK:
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
            tmp_so = cache_dir / f"._accel_{src_hash}_{os.getpid()}_{threading.get_ident()}{ext}"
            cmd = [compiler, "-O3", "-ffp-contract=off", "-shared", "-std=c99", str(src), "-o", str(tmp_so)]
            if os.name != "nt":
                cmd.insert(4, "-fPIC")
                cmd.append("-lm")
            kwargs: dict = {}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                subprocess.check_call(cmd, stdin=subprocess.DEVNULL, **kwargs)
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
        lib.cf_extract_kage_sen.argtypes = [
            u8p, u8p, u8p, u8p, u8p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        lib.cf_segment_frame.argtypes = [u8p, u8p, i32p, i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.cf_segment_frame.restype = ctypes.c_int
        lib.cf_segment_frame_barrier.argtypes = [u8p, u8p, u8p, i32p, i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.cf_segment_frame_barrier.restype = ctypes.c_int
        lib.cf_compute_coarse_flow.argtypes = [i32p, i32p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.cf_flow_pyr_bytes.argtypes = [ctypes.c_int, ctypes.c_int]
        lib.cf_flow_pyr_bytes.restype = ctypes.c_int
        lib.cf_build_flow_pyr.argtypes = [i32p, ctypes.c_int, ctypes.c_int, u8p]
        lib.cf_compute_coarse_flow_pyr.argtypes = [u8p, u8p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.cf_region_stats_and_rag.argtypes = [i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p, f64p, f64p, i32p, i32p, i32p]
        lib.cf_open_areas.argtypes = [i32p, u8p, i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p]
        lib.cf_hungarian_f64.argtypes = [f64p, ctypes.c_int, ctypes.c_int, i32p]
        lib.cf_warped_overlap.argtypes = [i32p, i32p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p]
        lib.cf_compute_cel_shadow.argtypes = [
            i32p, ctypes.c_int, ctypes.c_int,
            ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
            u8p,
        ]
        _LIB = lib
        return lib


def _hungarian_np(cost_np: np.ndarray) -> list[int]:
    n, m = cost_np.shape
    if n == 0:
        return []
    if m == 0:
        return [-1] * n
    c_arr = np.ascontiguousarray(cost_np, dtype=np.float64)
    out = np.empty(n, dtype=np.int32)
    _load_accel().cf_hungarian_f64(
        c_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        int(n), int(m),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
    )
    return out.tolist()


def _hungarian(cost: list[list[float]]) -> list[int]:
    """Exact Hungarian algorithm for rectangular cost matrix (C99-accelerated, bit-identical to pure-Python/TS)."""
    n = len(cost)
    if n == 0:
        return []
    m = len(cost[0])
    if m == 0:
        return [-1] * n
    return _hungarian_np(np.asarray(cost, dtype=np.float64))


@dataclass(slots=True)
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


@dataclass(slots=True)
class ObjectInfo:
    comp_id: int
    region_ids: list[int]
    area: float
    cx: float
    cy: float
    bbox: tuple[float, float, float, float]


@dataclass(slots=True)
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
    kage_map: np.ndarray | None = None
    kage_border_channels: dict[tuple[int, int], int] = field(default_factory=dict)
    open_areas: list[int] = field(default_factory=list)


@dataclass(slots=True)
class TransitionEdge:
    src: int
    dst: int
    score: float
    iou: float
    recall_dst: float
    is_disocclusion: bool = False
    recall_src: float = 0.0


@dataclass(slots=True)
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
    absorb_kage_sen: bool = False
    chroma_thresh: int = 42
    kage_mask_flags: int = 7


@dataclass(slots=True)
class PropagationResult:
    region_labels: list[np.ndarray]
    region_conf: list[np.ndarray]
    frames: list[FrameAnalysis] = field(repr=False, default_factory=list)
    locked: list[np.ndarray] = field(repr=False, default_factory=list)

    def render_frame(self, t: int) -> np.ndarray:
        return self.region_labels[t][self.frames[t].region_map]

    def render_all(self) -> list[np.ndarray]:
        return [self.render_frame(t) for t in range(len(self.region_labels))]

    def flagged_regions(self, threshold: float = 0.65, min_open_area: int | None = None) -> dict[int, list[int]]:
        """Return {frame_idx: [region_ids...]} for unlocked regions below confidence threshold."""
        if not self.frames:
            return {}
        if min_open_area is None:
            W, H = self.frames[0].width, self.frames[0].height
            min_open = max(16, int(math.floor(W * H * 0.00034 + 0.5)))
        else:
            min_open = max(0, int(min_open_area))
        out: dict[int, list[int]] = {}
        for t, rc in enumerate(self.region_conf):
            fr = self.frames[t]
            lk = self.locked[t] if t < len(self.locked) else None
            oa = fr.open_areas if fr.open_areas else [ri.area for ri in fr.regions]
            rids = [
                r for r in range(1, len(rc))
                if not (lk is not None and bool(lk[r]))
                and float(rc[r]) < threshold
                and oa[r] >= min_open
            ]
            if rids:
                out[t] = rids
        return out

    def low_confidence_frames(
        self, threshold: float = 0.65, min_open_area: int | None = None
    ) -> list[tuple[int, float, int]]:
        """Return list of (frame_idx, min_conf, n_uncertain_regions) sorted worst-first."""
        flagged = self.flagged_regions(threshold, min_open_area)
        out = [
            (t, min(float(self.region_conf[t][r]) for r in rids), len(rids))
            for t, rids in flagged.items()
        ]
        out.sort(key=lambda x: (x[1], -x[2], x[0]))
        return out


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


def extract_kage_sen(
    rgba: np.ndarray,
    *,
    ink_threshold: int = 96,
    chroma_thresh: int = 42,
    kage_mask_flags: int = 7,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Separate anime red(1)/blue(2)/green(3) kage-sen shadow/highlight trace lines from black main ink.
    Returns (main_ink_alpha, wall_alpha, is_wall, kage_type), all (H, W) uint8.
    """
    lib = _load_accel()
    arr = np.ascontiguousarray(rgba, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 4 or arr.shape[0] <= 0 or arr.shape[1] <= 0:
        raise ValueError(f"extract_kage_sen expects non-empty (H, W, 4) RGBA array, got shape {arr.shape}")
    H, W = arr.shape[:2]
    main_ink = np.empty((H, W), dtype=np.uint8)
    wall_alpha = np.empty((H, W), dtype=np.uint8)
    is_wall = np.empty((H, W), dtype=np.uint8)
    kage_type = np.empty((H, W), dtype=np.uint8)
    lib.cf_extract_kage_sen(
        arr.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        main_ink.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        wall_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        is_wall.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        kage_type.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        W, H, int(ink_threshold), int(chroma_thresh), int(kage_mask_flags),
    )
    return main_ink, wall_alpha, is_wall, kage_type


def _compute_kage_border_channels(region_map: np.ndarray, kage_type: np.ndarray) -> dict[tuple[int, int], int]:
    """Identify the dominant kage-sen channel (1=RED, 2=BLUE, 3=GREEN) along each adjacent region pair (r, s)."""
    total_counts: dict[tuple[int, int], int] = {}
    kage_votes: dict[tuple[int, int], list[int]] = {}

    for r_left, r_right, k_left, k_right in (
        (region_map[:, :-1], region_map[:, 1:], kage_type[:, :-1], kage_type[:, 1:]),
        (region_map[:-1, :], region_map[1:, :], kage_type[:-1, :], kage_type[1:, :]),
    ):
        m = (r_left != r_right) & (r_left > 0) & (r_right > 0)
        if not np.any(m):
            continue
        a = np.minimum(r_left[m], r_right[m]).astype(np.int64)
        b = np.maximum(r_left[m], r_right[m]).astype(np.int64)
        packed = (a << 20) | b
        uniq, cnts = np.unique(packed, return_counts=True)
        for pval, cnt in zip(uniq.tolist(), cnts.tolist()):
            key = (pval >> 20, pval & 0xFFFFF)
            total_counts[key] = total_counts.get(key, 0) + cnt

        k0 = k_left[m]
        k1 = k_right[m]
        km = (k0 > 0) | (k1 > 0)
        if not np.any(km):
            continue
        for pa, pb, c0, c1 in zip(a[km].tolist(), b[km].tolist(), k0[km].tolist(), k1[km].tolist()):
            key = (pa, pb)
            v = kage_votes.get(key)
            if v is None:
                v = [0, 0, 0, 0, 0]
                kage_votes[key] = v
            v[4] += 1
            if c0 > 0:
                v[c0] += 1
            if c1 > 0 and c1 != c0:
                v[c1] += 1

    out: dict[tuple[int, int], int] = {}
    for key, v in kage_votes.items():
        kc = v[4]
        tot = total_counts.get(key, kc)
        if kc < 2 or (kc * 4 < tot and kc < 16):
            continue
        best_ch = 1
        best_v = v[1]
        for ch in (2, 3):
            if v[ch] > best_v:
                best_v = v[ch]
                best_ch = ch
        if best_v > 0:
            out[key] = best_ch
            out[(key[1], key[0])] = best_ch
    return out


def _finish_frame_analysis(
    is_ink: np.ndarray,
    seg_alpha: np.ndarray,
    display_ink_alpha: np.ndarray,
    *,
    max_gap_px: int,
    sliver_max_area: int,
    barrier_mask: np.ndarray | None,
    kage_map: np.ndarray | None = None,
    ink_threshold: int = 96,
) -> FrameAnalysis:
    lib = _load_accel()
    H, W = is_ink.shape
    region_map = np.empty((H, W), dtype=np.int32)
    edt_sq = np.empty((H, W), dtype=np.int32)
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
            seg_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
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
    rag_list = rag_counts.tolist()
    for r in range(n_regions):
        row = rag_list[r]
        nz = [j for j, c in enumerate(row) if c > 0]
        adj_lists[r] = nz
        if nz:
            tot = float(sum(row[j] for j in nz))
            nb_dicts[r] = {j: row[j] / tot for j in nz}

    idom, depth = _compute_dominator_tree(n_regions, adj_lists)
    comp_ids, n_comps = _fg_connected_objects(n_regions, adj_lists)

    area_list = area.tolist()
    sx_list = sum_x.tolist()
    sy_list = sum_y.tolist()
    bbox_list = bbox.tolist()
    perim_list = perim.tolist()

    comp_bbox = [[float(W), float(H), 0.0, 0.0] for _ in range(n_comps + 1)]
    comp_area = [0.0] * (n_comps + 1)
    comp_sx = [0.0] * (n_comps + 1)
    comp_sy = [0.0] * (n_comps + 1)
    comp_rids: list[list[int]] = [[] for _ in range(n_comps + 1)]
    for r in range(1, n_regions):
        c = comp_ids[r]
        comp_rids[c].append(r)
        comp_area[c] += float(area_list[r])
        comp_sx[c] += sx_list[r]
        comp_sy[c] += sy_list[r]
        bx0, by0, bx1, by1 = bbox_list[r]
        cb = comp_bbox[c]
        if bx0 < cb[0]: cb[0] = float(bx0)
        if by0 < cb[1]: cb[1] = float(by0)
        if bx1 > cb[2]: cb[2] = float(bx1)
        if by1 > cb[3]: cb[3] = float(by1)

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
        fg_x0 = float(min(bbox_list[r][0] for r in range(1, n_regions)))
        fg_y0 = float(min(bbox_list[r][1] for r in range(1, n_regions)))
        fg_x1 = float(max(bbox_list[r][2] for r in range(1, n_regions)))
        fg_y1 = float(max(bbox_list[r][3] for r in range(1, n_regions)))
        fg_area = float(sum(area_list[1:]))
    else:
        fg_x0, fg_y0, fg_x1, fg_y1, fg_area = 0.0, 0.0, float(W), float(H), 1.0

    major_objs = sum(1 for c in range(1, n_comps + 1) if comp_area[c] > 0.05 * fg_area)
    canvas_area = float(W * H)

    regions: list[RegionInfo] = []
    for r in range(n_regions):
        a = area_list[r]
        cx = sx_list[r] / a if a > 0 else 0.0
        cy = sy_list[r] / a if a > 0 else 0.0
        x0, y0, x1, y1 = bbox_list[r]
        bw = max(1.0, float(x1 - x0 + 1))
        bh = max(1.0, float(y1 - y0 + 1))
        p = max(1, perim_list[r])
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

    kage_borders = _compute_kage_border_channels(region_map, kage_map) if kage_map is not None else {}
    open_arr = np.empty(n_regions, dtype=np.int32)
    lib.cf_open_areas(
        region_map.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        display_ink_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        area.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        W, H, n_regions, int(ink_threshold),
        open_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
    )
    open_areas = open_arr.tolist()
    return FrameAnalysis(
        width=W, height=H, n_regions=n_regions, region_map=region_map,
        ink_alpha=display_ink_alpha, edt_sq=edt_sq, fg_bbox=(fg_x0, fg_y0, fg_x1, fg_y1),
        fg_area=fg_area, n_fg_objects=max(1, major_objs), objects=objects, regions=regions,
        kage_map=kage_map, kage_border_channels=kage_borders, open_areas=open_areas,
    )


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

    lib.cf_extract_ink(
        gray.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        ink_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        is_ink.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        W, H, int(ink_threshold), int(denoise_mode),
    )
    return _finish_frame_analysis(
        is_ink, ink_alpha, ink_alpha,
        max_gap_px=max_gap_px, sliver_max_area=sliver_max_area,
        barrier_mask=barrier_mask, kage_map=None, ink_threshold=ink_threshold,
    )


def analyze_frame_rgba(
    line_rgba: np.ndarray,
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    chroma_thresh: int = 42,
    kage_mask_flags: int = 7,
    absorb_kage_sen: bool = True,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    barrier_mask: np.ndarray | None = None,
) -> FrameAnalysis:
    """Analyze an RGBA line-art frame with optional anime red/blue/green kage-sen detection & absorption."""
    arr = np.ascontiguousarray(line_rgba, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 4 or arr.shape[0] <= 0 or arr.shape[1] <= 0:
        raise ValueError(f"analyze_frame_rgba expects (H, W, 4) RGBA array, got {arr.shape}")
    if not absorb_kage_sen:
        a = arr[:, :, 3].astype(np.int32)
        inv = 255 - a
        r = (arr[:, :, 0].astype(np.int32) * a + 255 * inv + 127) // 255
        g = (arr[:, :, 1].astype(np.int32) * a + 255 * inv + 127) // 255
        b = (arr[:, :, 2].astype(np.int32) * a + 255 * inv + 127) // 255
        gray = ((77 * r + 150 * g + 29 * b + 128) >> 8).astype(np.uint8)
        return analyze_frame(
            gray, max_gap_px=max_gap_px, ink_threshold=ink_threshold,
            denoise_mode=denoise_mode, sliver_max_area=sliver_max_area,
            barrier_mask=barrier_mask,
        )
    main_ink, wall_alpha, is_wall, kage_type = extract_kage_sen(
        arr, ink_threshold=ink_threshold, chroma_thresh=chroma_thresh, kage_mask_flags=kage_mask_flags,
    )
    return _finish_frame_analysis(
        is_wall, wall_alpha, main_ink,
        max_gap_px=max_gap_px, sliver_max_area=sliver_max_area,
        barrier_mask=barrier_mask, kage_map=kage_type, ink_threshold=ink_threshold,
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

    ov_list = overlap.tolist()
    fa_regs = fa.regions
    fb_regs = fb.regions
    _exp = math.exp
    _log = math.log
    _hypot = math.hypot
    rb_s_list = [a if a > 1.0 else 1.0 for a in (float(fb_regs[s].area) * 0.25 for s in range(nb))]
    intact_main: dict[int, int] = {}
    for r in range(1, na):
        ra_a = fa_regs[r].area
        ra_s = float(ra_a) * 0.25
        if ra_s < 1.0:
            ra_s = 1.0
        best_s, best_iou = -1, 0.0
        ov_r = ov_list[r]
        for s_i in range(1, nb):
            ov_i = ov_r[s_i]
            if ov_i <= 0:
                continue
            ov = float(ov_i)
            den = ra_s + rb_s_list[s_i] - ov
            iou = ov / (den if den > 1.0 else 1.0)
            if iou > best_iou:
                best_iou = iou
                best_s = s_i
        if best_s > 0 and best_iou >= 0.45 and fb_regs[best_s].area >= 0.78 * ra_a:
            intact_main[r] = best_s

    row_sums = [s if s > 1 else 1 for s in (sum(row) for row in ov_list)]
    col_sums = [c if c > 1 else 1 for c in np.sum(overlap, axis=0).tolist()]
    diag = _hypot(fa.width, fa.height)
    inv_diag = 1.0 / (diag if diag > 1.0 else 1.0)
    edges_out: list[list[TransitionEdge]] = [[] for _ in range(na)]

    bg_edges: list[TransitionEdge] = []
    kbc_b = fb.kage_border_channels
    ov0 = ov_list[0]
    for s in range(1, nb):
        bg_ov = float(ov0[s])
        if bg_ov < 8.0:
            continue
        if kbc_b and any((s, nb_r) in kbc_b for nb_r in fb_regs[s].neighbors):
            continue
        cs_s = col_sums[s]
        fg_ov = float(cs_s - ov0[s]) if cs_s > ov0[s] else 0.0
        rb_s = rb_s_list[s]
        bf_sum = bg_ov + fg_ov
        denom = rb_s if rb_s > bf_sum else bf_sum
        bg_frac = bg_ov / denom
        fg_frac = fg_ov / denom
        if bg_frac >= 0.52 and fg_frac < 0.28:
            sc = 0.75 * bg_frac + 0.17
            if sc > 0.92:
                sc = 0.92
            bg_edges.append(TransitionEdge(src=0, dst=s, score=sc, iou=bg_frac, recall_dst=bg_frac, is_disocclusion=False, recall_src=bg_frac))
    bg_edges.sort(key=lambda e: e.score, reverse=True)
    edges_out[0] = bg_edges

    kbc_a = fa.kage_border_channels
    for r in range(1, na):
        ra = fa_regs[r]
        ra_area = float(ra.area)
        ra_area_pos = ra_area if ra_area > 1.0 else 1.0
        ra_s = ra_area * 0.25
        if ra_s < 1.0:
            ra_s = 1.0
        cand: list[TransitionEdge] = []
        ov_r = ov_list[r]
        nz_list: list[int] = []
        max_ov = 0
        for s in range(1, nb):
            ov_i = ov_r[s]
            if ov_i > 0:
                nz_list.append(s)
                if ov_i > max_ov:
                    max_ov = ov_i

        if max_ov < 0.20 * ra_s:
            nz_list = []
            ra_d, ra_rx, ra_ry = ra.depth, ra.rel_x, ra.rel_y
            for s in range(1, nb):
                if ov_r[s] > 0:
                    nz_list.append(s)
                else:
                    rb = fb_regs[s]
                    dd = ra_d - rb.depth
                    if -1 <= dd <= 1:
                        dx = ra_rx - rb.rel_x
                        if -0.18 < dx < 0.18:
                            dy = ra_ry - rb.rel_y
                            if -0.18 < dy < 0.18 and _hypot(dx, dy) < 0.18:
                                nz_list.append(s)

        r_main = intact_main.get(r, -1)
        rs_r = float(row_sums[r])
        ra_d = ra.depth
        ra_rx = ra.rel_x
        ra_ry = ra.rel_y
        ra_comp = ra.compactness
        ra_asp = ra.aspect
        ra_cx = ra.cx
        ra_cy = ra.cy
        r_main_area = fb_regs[r_main].area if r_main > 0 else 0
        for s in nz_list:
            rb = fb_regs[s]
            ov = float(ov_r[s])
            rb_s = rb_s_list[s]
            den = ra_s + rb_s - ov
            iou = ov / (den if den > 1.0 else 1.0)
            recall_src = ov / rs_r
            cs_f = float(col_sums[s])
            m_rc = rb_s if rb_s < cs_f else cs_f
            recall_dst = ov / (m_rc if m_rc > 1.0 else 1.0)

            rb_area = float(rb.area)
            area_ratio = rb_area / ra_area_pos
            ar_c = area_ratio if area_ratio > 1e-4 else 1e-4
            area_sim = _exp(-abs(_log(ar_c)) / 0.80)
            comp_sim = _exp(-abs(ra_comp - rb.compactness) / 0.28)
            asp_sim = _exp(-abs(ra_asp - rb.aspect) / 0.80)
            rel_dist = _hypot(ra_rx - rb.rel_x, ra_ry - rb.rel_y)
            rel_sim = _exp(-rel_dist / 0.15)
            dd = abs(ra_d - rb.depth)
            depth_sim = 1.0 if dd == 0 else (0.70 if dd == 1 else 0.35)

            is_disocc = (r_main > 0 and s != r_main)
            if is_disocc:
                shrink = float(ra.area - r_main_area)
                if shrink >= 0.45 * rb_area and recall_dst >= 0.80 and (ov / rb_s) >= 0.78 and ov >= 16.0:
                    is_disocc = False

            split_bonus = 0.0
            if not is_disocc:
                if recall_dst > 0.58 and ov >= 8.0 and dd <= 1 and area_ratio >= 0.08:
                    split_bonus = 0.58 * recall_dst
                if recall_src > 0.62 and ov >= 8.0 and area_ratio > 1.15 and dd == 0:
                    sb2 = 0.52 * recall_src
                    if sb2 > split_bonus:
                        split_bonus = sb2

            geom_sim = 0.42 * rel_sim + 0.28 * area_sim + 0.15 * comp_sim + 0.15 * asp_sim
            flow_term = iou if iou > split_bonus else split_bonus
            ft25 = flow_term * 2.5
            if ft25 > 1.0:
                ft25 = 1.0
            score = (0.72 * flow_term + 0.28 * geom_sim * (0.35 + 0.65 * ft25)) * depth_sim

            if is_disocc:
                score *= 0.08

            if ov == 0.0:
                abs_d = _hypot(ra_cx - rb.cx, ra_cy - rb.cy) * inv_diag
                score = 0.34 * rel_sim * area_sim * (0.5 + 0.5 * comp_sim) * depth_sim * _exp(-abs_d / 0.20)
                if is_disocc:
                    score *= 0.08

            if score >= 0.05:
                cand.append(TransitionEdge(src=r, dst=s, score=score, iou=iou, recall_dst=recall_dst, is_disocclusion=is_disocc, recall_src=recall_src))

        bg_ov_r = float(ov_r[0])
        if bg_ov_r >= 8.0 and not (kbc_a and any((r, nb_r) in kbc_a for nb_r in ra.neighbors)):
            fg_ov_r = float(row_sums[r] - ov_r[0]) if row_sums[r] > ov_r[0] else 0.0
            bf_r = bg_ov_r + fg_ov_r
            denom_r = ra_s if ra_s > bf_r else bf_r
            bg_frac_r = bg_ov_r / denom_r
            fg_frac_r = fg_ov_r / denom_r
            if bg_frac_r >= 0.52 and fg_frac_r < 0.28:
                sc_r = 0.75 * bg_frac_r + 0.17
                if sc_r > 0.92:
                    sc_r = 0.92
                cand.append(TransitionEdge(src=r, dst=0, score=sc_r, iou=bg_frac_r, recall_dst=bg_frac_r, is_disocclusion=False, recall_src=bg_frac_r))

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

    kf0_precomp = []
    for _o0_idx, o0 in kf0_multi:
        r0s = list(o0.region_ids)
        n_r0 = len(r0s)
        rx_b = np.array([fr0.regions[r0].rel_x for r0 in r0s], dtype=np.float64)[None, :]
        ry_b = np.array([fr0.regions[r0].rel_y for r0 in r0s], dtype=np.float64)[None, :]
        la_b = np.array([math.log(max(1e-5, fr0.regions[r0].rel_area)) for r0 in r0s], dtype=np.float64)[None, :]
        cp_b = np.array([fr0.regions[r0].compactness for r0 in r0s], dtype=np.float64)[None, :]
        as_b = np.array([fr0.regions[r0].aspect for r0 in r0s], dtype=np.float64)[None, :]
        dp_b = np.array([fr0.regions[r0].depth for r0 in r0s], dtype=np.int32)[None, :]
        p0_arr = np.array([0 if fr0.regions[r0].parent_id <= 0 else fr0.regions[r0].parent_id for r0 in r0s], dtype=np.int32)[None, :]
        r0_nb_inv: dict[int, list[tuple[int, float]]] = {}
        for rj_j, r0 in enumerate(r0s):
            for knb, ev in fr0.regions[r0].neighbors.items():
                if ev > 0.0:
                    r0_nb_inv.setdefault(knb, []).append((rj_j, ev))
        kf0_precomp.append((r0s, n_r0, rx_b, ry_b, la_b, cp_b, as_b, dp_b, p0_arr, r0_nb_inv))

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
                r0s, n_r0, rx_b, ry_b, la_b, cp_b, as_b, dp_b, p0_arr, r0_nb_inv = kf0_precomp[j]
                rts = list(ot.region_ids)
                n_rt = len(rts)
                ft_regs = ft.regions
                rx_a = np.array([ft_regs[rt].rel_x for rt in rts], dtype=np.float64)[:, None]
                ry_a = np.array([ft_regs[rt].rel_y for rt in rts], dtype=np.float64)[:, None]
                la_a = np.array([math.log(max(1e-5, ft_regs[rt].rel_area)) for rt in rts], dtype=np.float64)[:, None]
                cp_a = np.array([ft_regs[rt].compactness for rt in rts], dtype=np.float64)[:, None]
                as_a = np.array([ft_regs[rt].aspect for rt in rts], dtype=np.float64)[:, None]
                dp_a = np.array([ft_regs[rt].depth for rt in rts], dtype=np.int32)[:, None]

                ddp = np.abs(dp_a - dp_b)
                d_dep_m = np.where(ddp == 0, 0.0, np.where(ddp == 1, 0.55, 1.6))
                cost_np = (
                    2.6 * np.hypot(rx_a - rx_b, ry_a - ry_b)
                    + 0.70 * np.abs(la_a - la_b)
                    + 0.90 * np.abs(cp_a - cp_b)
                    + 0.35 * np.abs(as_a - as_b)
                    + d_dep_m
                )
                assign = _hungarian_np(cost_np)
                init_r0: dict[int, int] = {}
                for ri_i, rj_j in enumerate(assign):
                    if rj_j >= 0 and float(cost_np[ri_i, rj_j]) < 1.35:
                        init_r0[rts[ri_i]] = r0s[rj_j]

                # Pass 2 RAG structural consistency refinement (pure rid_0 matching — independent of palette!)
                pm0_arr = np.array([0 if ft_regs[rt].parent_id <= 0 else init_r0.get(ft_regs[rt].parent_id, -1) for rt in rts], dtype=np.int32)[:, None]
                parent_pen_m = np.where((pm0_arr < 0) | (pm0_arr == p0_arr), 0.0, 0.70)
                inter_m = np.zeros((n_rt, n_r0), dtype=np.float64)
                for ri_i, rt in enumerate(rts):
                    nb_mapped: dict[int, float] = {}
                    for nb, frac in ft_regs[rt].neighbors.items():
                        m0 = 0 if nb == 0 else init_r0.get(nb, -1)
                        if m0 >= 0:
                            nb_mapped[m0] = nb_mapped.get(m0, 0.0) + frac
                    for k_r0, fv in nb_mapped.items():
                        hits = r0_nb_inv.get(k_r0)
                        if hits:
                            for rj_j, ev in hits:
                                inter_m[ri_i, rj_j] += fv if fv < ev else ev
                cost2_np = cost_np + 0.85 * (1.0 - inter_m) + parent_pen_m
                assign2 = _hungarian_np(cost2_np)
                rmap: dict[int, int] = {}
                qual_sum = 0.0
                for ri_i, rj_j in enumerate(assign2):
                    if rj_j >= 0 and float(cost_np[ri_i, rj_j]) < 1.55:
                        rmap[rts[ri_i]] = r0s[rj_j]
                        qual_sum += math.exp(-float(cost_np[ri_i, rj_j]) * 0.75)
                    else:
                        best_j = int(np.argmin(cost2_np[ri_i]))
                        c_best = float(cost_np[ri_i, best_j])
                        if c_best < 1.65:
                            rmap[rts[ri_i]] = r0s[best_j]
                            qual_sum += math.exp(-c_best * 0.75) * 0.8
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
    pyr_a: np.ndarray | None = None,
    pyr_b: np.ndarray | None = None,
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

    if pyr_a is None or pyr_b is None:
        pbytes = int(lib.cf_flow_pyr_bytes(W, H))
        if pyr_a is None:
            pyr_a = np.empty(pbytes, dtype=np.uint8)
            lib.cf_build_flow_pyr(fa.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), W, H, pyr_a.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))
        if pyr_b is None:
            pyr_b = np.empty(pbytes, dtype=np.uint8)
            lib.cf_build_flow_pyr(fb.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), W, H, pyr_b.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))

    lib.cf_compute_coarse_flow_pyr(
        pyr_a.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        pyr_b.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        flow_x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        flow_y.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        W, H, init_dx4, init_dy4,
    )
    fe = _build_pair_transitions(fa, fb, flow_x, flow_y)

    lib.cf_compute_coarse_flow_pyr(
        pyr_b.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        pyr_a.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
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
    fe_disocc = {(r, e.dst) for r, elist in enumerate(fe) for e in elist if e.is_disocclusion}
    be_disocc = {(e.dst, s) for s, elist in enumerate(be) for e in elist if e.is_disocclusion}
    for r, elist in enumerate(fe):
        for e in elist:
            k = (r, e.dst)
            cov_s = min(1.0, max(e.iou, e.recall_dst) / 0.15)
            b_damp = 0.08 if k in be_disocc else 1.0
            fwd_w[k] = fwd_w.get(k, 0.0) + 0.55 * e.score * cov_s
            bwd_w[k] = bwd_w.get(k, 0.0) + 0.55 * e.score * b_damp
            cur_iou = max(e.iou, 0.0 if e.is_disocclusion else 0.65 * e.recall_dst)
            fwd_iou[k] = max(fwd_iou.get(k, 0.0), cur_iou * cov_s)
            bwd_iou[k] = max(bwd_iou.get(k, 0.0), cur_iou * b_damp)
    for s, elist in enumerate(be):
        for e in elist:
            k = (e.dst, s)
            cov_r = min(1.0, max(e.iou, e.recall_dst) / 0.15)
            f_damp = 0.08 if k in fe_disocc else 1.0
            fwd_w[k] = fwd_w.get(k, 0.0) + 0.55 * e.score * f_damp
            bwd_w[k] = bwd_w.get(k, 0.0) + 0.55 * e.score * cov_r
            cur_iou = max(e.iou, 0.0 if e.is_disocclusion else 0.65 * e.recall_dst)
            fwd_iou[k] = max(fwd_iou.get(k, 0.0), cur_iou * f_damp)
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
    for idx, fr in enumerate(frames[1:], start=1):
        if fr.width != W or fr.height != H:
            raise ValueError(f"Frame {idx} size {(fr.width, fr.height)} does not match Frame 0 size {(W, H)}")
    fwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    bwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    fwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]
    bwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]

    if T > 1:
        lib = _load_accel()
        pbytes = int(lib.cf_flow_pyr_bytes(W, H))
        pyr_prev = np.empty(pbytes, dtype=np.uint8)
        pyr_cur = np.empty(pbytes, dtype=np.uint8)
        lib.cf_build_flow_pyr(frames[0].edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), W, H, pyr_prev.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))
        for t in range(T - 1):
            lib.cf_build_flow_pyr(frames[t + 1].edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), W, H, pyr_cur.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))
            fe, be, fi_b, bi_a = _compute_pair_graph(frames[t], frames[t + 1], W, H, pyr_prev, pyr_cur)
            fwd_edges[t] = fe
            bwd_edges[t + 1] = be
            fwd_in[t + 1] = fi_b
            bwd_in[t] = bi_a
            pyr_prev, pyr_cur = pyr_cur, pyr_prev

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


def analyze_shot_rgba(
    line_rgbas: list[np.ndarray],
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    chroma_thresh: int = 42,
    kage_mask_flags: int = 7,
    absorb_kage_sen: bool = True,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    barrier_masks: dict[int, np.ndarray] | list[np.ndarray | None] | None = None,
) -> ShotGraphCache:
    """Analyze a sequence of RGBA frames with anime kage-sen (red/blue/green) shadow-line detection & absorption."""
    if not line_rgbas:
        raise ValueError("analyze_shot_rgba requires at least one frame")
    frames: list[FrameAnalysis] = []
    for idx, rgba in enumerate(line_rgbas):
        bm: np.ndarray | None = None
        if isinstance(barrier_masks, dict):
            bm = barrier_masks.get(idx)
        elif isinstance(barrier_masks, list) and idx < len(barrier_masks):
            bm = barrier_masks[idx]
        frames.append(
            analyze_frame_rgba(
                rgba,
                max_gap_px=max_gap_px,
                ink_threshold=ink_threshold,
                chroma_thresh=chroma_thresh,
                kage_mask_flags=kage_mask_flags,
                absorb_kage_sen=absorb_kage_sen,
                denoise_mode=denoise_mode,
                sliver_max_area=sliver_max_area,
                barrier_mask=bm,
            )
        )
    T = len(frames)
    W, H = frames[0].width, frames[0].height
    for idx, fr in enumerate(frames[1:], start=1):
        if fr.width != W or fr.height != H:
            raise ValueError(f"Frame {idx} size {(fr.width, fr.height)} does not match Frame 0 size {(W, H)}")
    fwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    bwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    fwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]
    bwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]

    if T > 1:
        lib = _load_accel()
        pbytes = int(lib.cf_flow_pyr_bytes(W, H))
        pyr_prev = np.empty(pbytes, dtype=np.uint8)
        pyr_cur = np.empty(pbytes, dtype=np.uint8)
        lib.cf_build_flow_pyr(frames[0].edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), W, H, pyr_prev.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))
        for t in range(T - 1):
            lib.cf_build_flow_pyr(frames[t + 1].edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)), W, H, pyr_cur.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)))
            fe, be, fi_b, bi_a = _compute_pair_graph(frames[t], frames[t + 1], W, H, pyr_prev, pyr_cur)
            fwd_edges[t] = fe
            bwd_edges[t + 1] = be
            fwd_in[t + 1] = fi_b
            bwd_in[t] = bi_a
            pyr_prev, pyr_cur = pyr_cur, pyr_prev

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
        absorb_kage_sen=absorb_kage_sen,
        chroma_thresh=chroma_thresh,
        kage_mask_flags=kage_mask_flags,
    )


def _derive_anime_shade_hex(base_hex: str, role: str) -> str:
    """Derive a clean hue-shifted anime cel shadow/highlight hex from a base flat color."""
    s = base_hex.strip().lstrip("#")
    if _HEX_RE.match(s):
        if len(s) == 3:
            r, g, b = int(s[0] * 2, 16), int(s[1] * 2, 16), int(s[2] * 2, 16)
        else:
            r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    else:
        r, g, b = 180, 180, 180
    if role == "highlight":
        nr = min(255, int(math.floor(r + (255 - r) * 0.36 + 0.5)))
        ng = min(255, int(math.floor(g + (252 - g) * 0.34 + 0.5)))
        nb = min(255, int(math.floor(b + (240 - b) * 0.24 + 0.5)))
    elif role == "deep_shadow":
        nr = max(0, int(math.floor(r * 0.56 + 0.5)))
        ng = max(0, int(math.floor(g * 0.52 + 0.5)))
        nb = max(0, int(math.floor(b * 0.64 + 0.5)))
    else:
        nr = max(0, int(math.floor(r * 0.74 + 0.5)))
        ng = max(0, int(math.floor(g * 0.70 + 0.5)))
        nb = max(0, int(math.floor(b * 0.80 + 0.5)))
    return f"#{nr:02x}{ng:02x}{nb:02x}"


def auto_seed_kage_regions(
    frame: FrameAnalysis,
    seed_edits: dict[int, int],
    swatches: list,
    *,
    channel_roles: dict[int, str] | None = None,
) -> tuple[dict[int, int], list]:
    """Auto-seed unpainted regions separated by red(1)/blue(2)/green(3) kage-sen boundaries from painted regions.
    Returns (updated_edits, updated_swatches). Existing manually painted regions are NEVER overwritten.
    Pass 1 matches directly against artist-painted base regions; Pass 2 chains nested secondary pockets
    (e.g. a green deep-shadow pocket inside a blue shadow zone) back to the underlying base swatch.
    Default Japanese anime convention: 1 (Red) = highlight, 2 (Blue) = shadow, 3 (Green) = deep_shadow.
    """
    roles = channel_roles or {1: "highlight", 2: "shadow", 3: "deep_shadow"}
    role_suffix = {"highlight": "Highlight", "shadow": "Shadow", "deep_shadow": "Deep Shadow"}
    base_edits = dict(seed_edits)
    edits = dict(seed_edits)
    out_swatches = list(swatches)
    if not frame.kage_border_channels or not base_edits:
        return edits, out_swatches

    swatch_by_id = {sw.id: sw for sw in out_swatches}
    region_root_base: dict[int, int] = dict(base_edits)
    derived_cache: dict[tuple[int, str], int] = {}
    swatch_cls = type(out_swatches[0]) if out_swatches else None
    next_id = max((sw.id for sw in out_swatches), default=0) + 1

    def _get_or_create_derived(base_lbl: int, role: str) -> int:
        nonlocal next_id
        cache_key = (base_lbl, role)
        if cache_key not in derived_cache:
            base_sw = swatch_by_id[base_lbl]
            new_hex = _derive_anime_shade_hex(base_sw.hex, role)
            new_name = f"{base_sw.name} {role_suffix.get(role, 'Shadow')}"
            if swatch_cls is not None:
                try:
                    new_sw = swatch_cls(id=next_id, name=new_name, hex=new_hex)
                except TypeError:
                    from .exporters import Swatch as _DefaultSwatch
                    new_sw = _DefaultSwatch(id=next_id, name=new_name, hex=new_hex)
            else:
                new_sw = {"id": next_id, "name": new_name, "hex": new_hex}
            out_swatches.append(new_sw)
            swatch_by_id[next_id] = new_sw
            derived_cache[cache_key] = next_id
            next_id += 1
        return derived_cache[cache_key]

    for pass_idx in range(2):
        source_map = base_edits if pass_idx == 0 else dict(edits)
        new_assigns: list[tuple[int, int, int]] = []
        for r in range(1, frame.n_regions):
            if r in edits:
                continue
            ri = frame.regions[r]
            best_root = 0
            best_ch = 0
            best_frac = 0.0
            for nb_r, frac in ri.neighbors.items():
                if nb_r <= 0 or nb_r not in source_map:
                    continue
                ch = frame.kage_border_channels.get((r, nb_r), 0)
                if ch > 0 and frac > best_frac:
                    root_lbl = region_root_base.get(nb_r, source_map[nb_r])
                    if root_lbl in swatch_by_id:
                        best_frac = frac
                        best_root = root_lbl
                        best_ch = ch
            if pass_idx == 0 and best_root > 0:
                # Defer secondary pocket if a LARGER unpainted kage-sen neighbor shares a stronger border
                defer = False
                for nb_r, frac in ri.neighbors.items():
                    if nb_r > 0 and nb_r not in source_map and frame.kage_border_channels.get((r, nb_r), 0) > 0:
                        if frame.regions[nb_r].area > ri.area and frac > best_frac:
                            defer = True
                            break
                if defer:
                    continue
            if best_root > 0 and best_ch > 0:
                new_assigns.append((r, best_root, best_ch))
        for r, root_lbl, ch in new_assigns:
            role = roles.get(ch, "shadow")
            edits[r] = _get_or_create_derived(root_lbl, role)
            region_root_base[r] = root_lbl
    return edits, out_swatches


def update_frame_in_shot(
    cache: ShotGraphCache,
    frame_idx: int,
    line_frame: np.ndarray,
    *,
    barrier_mask: np.ndarray | None = None,
    max_gap_px: int | None = None,
    ink_threshold: int | None = None,
    denoise_mode: int | None = None,
    sliver_max_area: int | None = None,
    absorb_kage_sen: bool | None = None,
    chroma_thresh: int | None = None,
    kage_mask_flags: int | None = None,
) -> ShotGraphCache:
    """Fast single-frame re-segmentation + local 2-neighbor edge update for Barrier Pen edits."""
    T = len(cache.frames)
    if frame_idx < 0 or frame_idx >= T:
        raise IndexError(f"frame_idx {frame_idx} out of bounds for {T} frames")
    gap = cache.max_gap_px if max_gap_px is None else max_gap_px
    thr = cache.ink_threshold if ink_threshold is None else ink_threshold
    den = cache.denoise_mode if denoise_mode is None else denoise_mode
    slv = cache.sliver_max_area if sliver_max_area is None else sliver_max_area

    if line_frame.ndim == 3 and line_frame.shape[2] == 4:
        new_f = analyze_frame_rgba(
            line_frame,
            max_gap_px=gap,
            ink_threshold=thr,
            chroma_thresh=cache.chroma_thresh if chroma_thresh is None else chroma_thresh,
            kage_mask_flags=cache.kage_mask_flags if kage_mask_flags is None else kage_mask_flags,
            absorb_kage_sen=cache.absorb_kage_sen if absorb_kage_sen is None else absorb_kage_sen,
            denoise_mode=den,
            sliver_max_area=slv,
            barrier_mask=barrier_mask,
        )
    else:
        new_f = analyze_frame(
            line_frame,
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
        absorb_kage_sen=cache.absorb_kage_sen,
        chroma_thresh=cache.chroma_thresh,
        kage_mask_flags=cache.kage_mask_flags,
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
            raw_tot = float(acc.sum(dtype=np.float64))
            if raw_tot <= 1e-6:
                continue
            if float(acc[bg_idx]) < 0.55 * raw_tot:
                acc[bg_idx] *= bg_decay
            tot = float(acc.sum(dtype=np.float64))
            if tot <= 1e-6:
                continue
            dst_p[s] = (acc.astype(np.float64) / tot).astype(np.float32)
            dst_c[s] = new_c

    # PHASE 1: Unbroken-lineage forward tracking (+ empty-merge return to original Key-0 empty shape)
    fr0 = cache.frames[0]
    lbl0 = np.argmax(probs[0], axis=1)
    relocked_bg: list[set[int]] = [set() for _ in range(T)]
    for t in range(1, T):
        _sweep_step(t, t - 1, fwd_in[t], min_edge=0.26)
        ft_p1 = cache.frames[t]
        for (ot_idx, _o0_idx, rmap, qual, _ocost) in cache.obj_relock_geom[t]:
            if qual < 0.70:
                continue
            ot_p1 = ft_p1.objects[ot_idx]
            for r in ot_p1.region_ids:
                if locked[t][r] or r not in rmap:
                    continue
                r0 = rmap[r]
                if int(lbl0[r0]) != bg_idx:
                    continue
                rt_info = ft_p1.regions[r]
                r0_info = fr0.regions[r0]
                if rt_info.depth != r0_info.depth:
                    continue
                if abs(math.log(max(1.0, float(rt_info.area)) / max(1.0, float(r0_info.area)))) > 0.35:
                    continue
                if math.hypot(rt_info.rel_x - r0_info.rel_x, rt_info.rel_y - r0_info.rel_y) > 0.08:
                    continue
                has_bg_pred = False
                has_large_fg_pred = False
                for pr, pw, pmi in fwd_in[t][r]:
                    if pw < 0.20 and pmi < 0.25:
                        continue
                    pl = int(np.argmax(probs[t - 1][pr]))
                    if pl == bg_idx:
                        if pr == 0 or float(conf[t - 1][pr]) >= 0.50:
                            has_bg_pred = True
                    elif cache.frames[t - 1].regions[pr].area >= 0.60 * rt_info.area:
                        has_large_fg_pred = True
                if has_bg_pred and not has_large_fg_pred:
                    if int(np.argmax(probs[t][r])) != bg_idx:
                        probs[t][r, :] = 0.0
                        probs[t][r, bg_idx] = 1.0
                        conf[t][r] = 0.98
                    relocked_bg[t].add(r)

    # PHASE 2: O(N) lookup of cached Whole-Object Keyframe-0 Hungarian Re-Lock (<1ms!)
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
                if lr == bg_idx:
                    continue
                for nb, frac in ft.regions[r].neighbors.items():
                    if nb > 0 and frac >= 0.12 and conf[t][nb] >= 0.50:
                        ln = int(cur_l[nb])
                        if ln != bg_idx and lr != ln and (lr, ln) not in kf0_adj_pairs:
                            has_illegal_adj = True
                            break
                if has_illegal_adj:
                    break
            disagree_a = sum(
                ft.regions[r].area for r in ot.region_ids
                if r in rmap and not (int(cur_l[r]) == bg_idx and float(conf[t][r]) >= 0.60)
                and (conf[t][r] < 0.50 or int(cur_l[r]) != int(lbl0[rmap[r]]))
            )
            needs_obj_relock = (
                (low_a > 0.10 * tot_a)
                or (has_illegal_adj and qual >= 0.62 and disagree_a > 0.08 * tot_a)
                or (qual >= 0.70 and disagree_a > 0.14 * tot_a)
            )
            if not needs_obj_relock:
                continue
            relock_all = (
                (low_a > 0.25 * tot_a)
                or (has_illegal_adj and disagree_a > 0.08 * tot_a)
                or (qual >= 0.70 and disagree_a > 0.14 * tot_a)
            )
            relock_c = min(0.95, 0.78 + 0.20 * qual)
            for r in ot.region_ids:
                if locked[t][r] or r not in rmap:
                    continue
                if int(cur_l[r]) == bg_idx and float(conf[t][r]) >= 0.60:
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
            _sweep_step(t, t + 1, bwd_in[t], min_edge=0.26)
        for t in range(1, T):
            _sweep_step(t, t - 1, fwd_in[t], min_edge=0.26)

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
            if (bw < 0.45 and bmi < 0.48) or locked[cur_t - 1][br] or br in relocked_bg[cur_t - 1]:
                break
            cur_a = max(1, cache.frames[cur_t].regions[cur_r].area)
            br_a = max(1, cache.frames[cur_t - 1].regions[br].area)
            if br_a > 2.2 * cur_a or cur_a > 2.2 * br_a:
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
            if (bw < 0.45 and bmi < 0.48) or locked[cur_t + 1][bs] or bs in relocked_bg[cur_t + 1]:
                break
            cur_a = max(1, cache.frames[cur_t].regions[cur_r].area)
            bs_a = max(1, cache.frames[cur_t + 1].regions[bs].area)
            if bs_a > 2.2 * cur_a or cur_a > 2.2 * bs_a:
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

                for pr_r, pw, _pmi in fwd_in[t][r]:
                    sc = float(conf[t - 1][pr_r])
                    if pw >= 0.14 and sc >= 0.50:
                        best_per_lbl += np.float32(0.45 * pw * sc) * probs[t - 1][pr_r]
                if t + 1 < T:
                    for nx_r, nw, _nmi in bwd_in[t][r]:
                        sc = float(conf[t + 1][nx_r])
                        if nw >= 0.14 and sc >= 0.50:
                            best_per_lbl += np.float32(0.45 * nw * sc) * probs[t + 1][nx_r]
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
    min_open_u2 = max(16, int(math.floor(cache.width * cache.height * 0.00034 + 0.5)))
    for t in range(T):
        fr = cache.frames[t]
        nr = fr.n_regions
        out_labels.append(idx_to_lbl[hard_idx[t]])
        p = probs[t]
        if C >= 2:
            part = np.partition(p, C - 2, axis=1)
            margins = (part[:, C - 1] - part[:, C - 2]).astype(np.float64)
        else:
            margins = np.ones(nr, dtype=np.float64)
        rc = np.zeros(nr, dtype=np.float32)
        u2_lost: set[int] = set()
        if t > 0:
            prev_fr = cache.frames[t - 1]
            prev_oa = prev_fr.open_areas if prev_fr.open_areas else [ri.area for ri in prev_fr.regions]
            prev_fe = cache.fwd_edges[t - 1]
            for r_prev in range(1, prev_fr.n_regions):
                if int(hard_idx[t - 1][r_prev]) == bg_idx or prev_oa[r_prev] < min_open_u2:
                    continue
                elist = prev_fe[r_prev]
                if elist and elist[0].dst > 0 and elist[0].recall_src >= 0.55:
                    u2_lost.add(elist[0].dst)
        kbc = fr.kage_border_channels
        for r in range(nr):
            if locked[t][r]:
                rc[r] = 1.0
                continue
            margin = float(margins[r])
            base_c = margin * float(conf[t][r])
            li = int(hard_idx[t][r])
            if li == bg_idx:
                has_kage = bool(kbc and any((r, nb) in kbc for nb in fr.regions[r].neighbors))
                if has_kage:
                    rc[r] = 0.15
                elif t == 0:
                    rc[r] = 0.20
                elif r in u2_lost and r not in relocked_bg[t]:
                    rc[r] = 0.25
                else:
                    has_interior_empty = False
                    has_ext_air = False
                    for pr, pw, pmi in fwd_in[t][r]:
                        if int(hard_idx[t - 1][pr]) == bg_idx and (pw >= 0.35 or pmi >= 0.35):
                            if pr == 0:
                                has_ext_air = True
                            elif float(out_conf[t - 1][pr]) >= 0.50 and (
                                pmi >= 0.45 or fr.regions[r].area >= 0.55 * cache.frames[t - 1].regions[pr].area
                            ):
                                has_interior_empty = True
                                break
                    if has_interior_empty:
                        rc[r] = max(0.75, base_c)
                    elif has_ext_air:
                        rc[r] = 0.55
                    else:
                        rc[r] = 0.20
                continue
            best_pr = -1
            best_pw = -1.0
            best_pmi = 0.0
            best_ref_t = -1
            merge_conflict = False
            same_lbl_cnt = 0
            same_lbl_area = 0
            same_lbl_mi = 0.0
            same_lbl_max_c = -1.0
            if t > 0:
                lbl_max_a: dict[int, int] = {}
                for pr, pw, pmi in fwd_in[t][r]:
                    if pr <= 0:
                        continue
                    pli = int(hard_idx[t - 1][pr])
                    if pli == li:
                        if pw > best_pw:
                            best_pw, best_pr, best_pmi, best_ref_t = pw, pr, pmi, t - 1
                        if pw >= 0.15:
                            same_lbl_cnt += 1
                            same_lbl_area += cache.frames[t - 1].regions[pr].area
                            same_lbl_mi += pmi
                            pc_val = float(out_conf[t - 1][pr])
                            if pc_val > same_lbl_max_c:
                                same_lbl_max_c = pc_val
                    if pw >= 0.25 and pli != bg_idx:
                        pa = cache.frames[t - 1].regions[pr].area
                        if pa > lbl_max_a.get(pli, 0):
                            lbl_max_a[pli] = pa
                if len(lbl_max_a) >= 2:
                    a_win = lbl_max_a.get(li, max(lbl_max_a.values()))
                    a_other = max((a for k, a in lbl_max_a.items() if k != li), default=0)
                    if a_other >= 0.30 * max(1, a_win):
                        merge_conflict = True
            if best_pr < 0 and t + 1 < T:
                for nr_id, nw, nmi in bwd_in[t][r]:
                    if nr_id > 0 and (t == 0 or bool(locked[t + 1][nr_id])) and int(hard_idx[t + 1][nr_id]) == li and nw > best_pw:
                        best_pw, best_pr, best_pmi, best_ref_t = nw, nr_id, nmi, t + 1
            if best_pr < 0:
                rc[r] = min(base_c, 0.35)
            elif merge_conflict:
                rc[r] = min(base_c, 0.42)
            else:
                ra = cache.frames[best_ref_t].regions[best_pr]
                rb = fr.regions[r]
                if best_ref_t == t - 1 and same_lbl_cnt >= 2:
                    geom_iou = min(1.0, same_lbl_mi)
                    ref_area = float(same_lbl_area)
                else:
                    geom_iou = best_pmi
                    ref_area = float(ra.area)
                area_fit = math.exp(-abs(math.log(max(1.0, float(rb.area)) / max(1.0, ref_area))) / 0.65)
                eff_area_fit = max(area_fit, min(1.0, geom_iou / 0.65)) if rb.area <= ref_area else area_fit
                shift_fit = math.exp(-math.hypot(rb.rel_x - ra.rel_x, rb.rel_y - ra.rel_y) / 0.14)
                geom_score = 0.45 * min(1.0, geom_iou) + 0.30 * eff_area_fit + 0.25 * shift_fit
                prev_c = (
                    same_lbl_max_c
                    if (best_ref_t == t - 1 and same_lbl_cnt >= 2 and same_lbl_max_c >= 0.0)
                    else (float(out_conf[best_ref_t][best_pr]) if best_ref_t == t - 1 else 1.0)
                )
                eff_base = max(base_c, margin * min(0.98, prev_c * 0.996)) if (best_ref_t == t - 1 and same_lbl_cnt >= 2) else base_c
                if prev_c <= 0.361:
                    rc[r] = min(eff_base, 0.36)
                elif geom_iou >= 0.72 and eff_area_fit >= 0.75 and shift_fit >= 0.75 and margin >= 0.85:
                    rc[r] = max(eff_base, min(0.95, 0.75 + 0.20 * geom_score))
                elif geom_score < 0.55:
                    rc[r] = min(eff_base, 0.15 + 0.75 * geom_score)
                else:
                    rc[r] = min(eff_base, 0.30 + 0.70 * geom_score)
        out_conf.append(rc)

    return PropagationResult(region_labels=out_labels, region_conf=out_conf, frames=cache.frames, locked=locked)
