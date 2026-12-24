from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from cel_fill.core import FrameAnalysis, ShotGraphCache, _load_accel
import ctypes


def _connected_regions_with_bg(wall: np.ndarray, overfill: bool = False) -> tuple[np.ndarray, int]:
    """4-connected components with border-touching background labeled 0."""
    H, W = wall.shape
    open_mask = ~wall
    raw, n_comp = ndimage.label(open_mask)  # 4-connected by default
    # Identify border-touching background components
    border_ids = set(
        int(x)
        for x in np.concatenate([raw[0, :], raw[-1, :], raw[:, 0], raw[:, -1]])
        if x > 0
    )
    remap = np.zeros(n_comp + 1, dtype=np.int32)
    next_id = 1
    for cid in range(1, n_comp + 1):
        if cid in border_ids:
            remap[cid] = 0
        else:
            remap[cid] = next_id
            next_id += 1
    rm = np.where(open_mask, remap[raw], -1).astype(np.int32)
    if overfill:
        # Nearest-neighbor fill of wall pixels
        _, inds = ndimage.distance_transform_edt(rm < 0, return_indices=True)
        rm = rm[inds[0], inds[1]]
    else:
        rm[rm < 0] = 0
    return rm, next_id


def segment_naive_flood(line_gray: np.ndarray, ink_threshold: int = 96) -> tuple[np.ndarray, int]:
    ink_alpha = (255 - line_gray).astype(np.uint8)
    wall = ink_alpha >= ink_threshold
    return _connected_regions_with_bg(wall, overfill=False)


def segment_morph_close(line_gray: np.ndarray, close_radius: int = 4, ink_threshold: int = 96) -> tuple[np.ndarray, int]:
    """Standard morphological closing of ink strokes to bridge gaps, then flood fill."""
    ink_alpha = (255 - line_gray).astype(np.uint8)
    wall = ink_alpha >= ink_threshold
    if close_radius > 0:
        yy, xx = np.ogrid[-close_radius : close_radius + 1, -close_radius : close_radius + 1]
        disk = (xx * xx + yy * yy) <= (close_radius * close_radius)
        closed = ndimage.binary_closing(wall, structure=disk)
    else:
        closed = wall
    return _connected_regions_with_bg(closed, overfill=True)


def _region_centroids_areas(rm: np.ndarray, n_regions: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    areas = np.bincount(rm.ravel(), minlength=n_regions).astype(np.float64)
    H, W = rm.shape
    ys, xs = np.mgrid[0:H, 0:W]
    cx = np.bincount(rm.ravel(), weights=xs.ravel(), minlength=n_regions) / np.maximum(1.0, areas)
    cy = np.bincount(rm.ravel(), weights=ys.ravel(), minlength=n_regions) / np.maximum(1.0, areas)
    return cx, cy, areas


def propagate_nearest_centroid(
    region_maps: list[np.ndarray],
    n_regions_list: list[int],
    seeds_frame0: dict[int, int],
) -> list[np.ndarray]:
    """Baseline A/B tracker: greedy nearest-centroid + area similarity frame-to-frame."""
    T = len(region_maps)
    H, W = region_maps[0].shape
    diag = math.hypot(W, H)
    labels_per_frame: list[np.ndarray] = []

    lbl0 = np.zeros(n_regions_list[0], dtype=np.int32)
    for r, v in seeds_frame0.items():
        if 0 <= r < len(lbl0):
            lbl0[r] = v
    labels_per_frame.append(lbl0)
    prev_cx, prev_cy, prev_a = _region_centroids_areas(region_maps[0], n_regions_list[0])

    for t in range(1, T):
        nr = n_regions_list[t]
        cx, cy, a = _region_centroids_areas(region_maps[t], nr)
        lbl = np.zeros(nr, dtype=np.int32)
        prev_lbl = labels_per_frame[t - 1]
        for s in range(1, nr):
            if a[s] <= 0:
                continue
            best_r = 0
            best_cost = 1e9
            for r in range(1, len(prev_lbl)):
                if prev_a[r] <= 0 or prev_lbl[r] == 0:
                    continue
                d = math.hypot(cx[s] - prev_cx[r], cy[s] - prev_cy[r]) / diag
                ar = abs(math.log(max(1.0, a[s]) / max(1.0, prev_a[r])))
                cost = d * 4.0 + ar * 0.25
                if cost < best_cost:
                    best_cost = cost
                    best_r = r
            if best_r > 0 and best_cost < 0.85:
                lbl[s] = prev_lbl[best_r]
        labels_per_frame.append(lbl)
        prev_cx, prev_cy, prev_a = cx, cy, a

    return [labels_per_frame[t][region_maps[t]] for t in range(T)]


def propagate_flow_majority_vote(
    cache: ShotGraphCache,
    seeds_frame0: dict[int, int],
) -> list[np.ndarray]:
    """Baseline C: Flow-warped pixel majority vote (uses cel-fill's own gap-closed segmentation
    and coarse optical flow, WITHOUT inclusion tree, global prototype memory, or bidirectional graph!).
    """
    lib = _load_accel()
    T = len(cache.frames)
    W, H = cache.width, cache.height
    W4, H4 = (W + 3) >> 2, (H + 3) >> 2
    flow_x = np.empty((H4, W4), dtype=np.float32)
    flow_y = np.empty((H4, W4), dtype=np.float32)

    lbl0 = np.zeros(cache.frames[0].n_regions, dtype=np.int32)
    for r, v in seeds_frame0.items():
        if 0 <= r < len(lbl0):
            lbl0[r] = v
    preds = [lbl0[cache.frames[0].region_map]]

    for t in range(1, T):
        fa, fb = cache.frames[t - 1], cache.frames[t]
        # Backward flow fb -> fa WITHOUT global character-bbox jump initialization (standard local flow!)
        lib.cf_compute_coarse_flow(
            fb.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            fa.edt_sq.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
            flow_x.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
            flow_y.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
            W, H, 0, 0,
        )
        # Warp previous pixel labels into frame t via flow, then take majority per region in frame t
        ys = np.arange(H, dtype=np.int32)
        xs = np.arange(W, dtype=np.int32)
        y4 = np.minimum(H4 - 1, ys >> 2)
        x4 = np.minimum(W4 - 1, xs >> 2)
        fx_full = flow_x[np.ix_(y4, x4)] * 4.0
        fy_full = flow_y[np.ix_(y4, x4)] * 4.0
        src_x = np.clip(np.rint(xs[None, :] + fx_full).astype(np.int32), 0, W - 1)
        src_y = np.clip(np.rint(ys[:, None] + fy_full).astype(np.int32), 0, H - 1)
        warped = preds[t - 1][src_y, src_x]

        rm = fb.region_map
        lbl = np.zeros(fb.n_regions, dtype=np.int32)
        # Vectorized majority vote per region
        rm_f = rm.ravel()
        w_f = warped.ravel()
        order = np.argsort(rm_f, kind="mergesort")
        rm_s = rm_f[order]
        w_s = w_f[order]
        uniq, idx, counts = np.unique(rm_s, return_index=True, return_counts=True)
        for r, start, cnt in zip(uniq, idx, counts):
            r_i = int(r)
            if r_i <= 0 or r_i >= fb.n_regions:
                continue
            vals = w_s[start : start + cnt]
            nz = vals[vals > 0]
            if len(nz) > 0:
                u, c = np.unique(nz, return_counts=True)
                lbl[r_i] = int(u[int(np.argmax(c))])
        preds.append(lbl[rm])

    return preds
