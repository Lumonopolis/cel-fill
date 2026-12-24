from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class FrameMetrics:
    macro_iou: float
    fg_pixel_acc: float
    all_pixel_acc: float
    bg_bleed_rate: float
    aa_halo_error: float
    per_class_iou: dict[int, float]


@dataclass
class ShotMetrics:
    shot_name: str
    category: str
    macro_iou: float
    fg_pixel_acc: float
    bg_bleed_rate: float
    aa_halo_error: float
    temporal_flip_rate: float
    uncolored_fg_rate: float
    per_frame_iou: list[float]


def evaluate_frame(
    pred: np.ndarray,
    gt: np.ndarray,
    ink_alpha: np.ndarray,
) -> FrameMetrics:
    """Evaluate predicted semantic label image against exact ground truth."""
    assert pred.shape == gt.shape == ink_alpha.shape
    # Evaluate non-opaque-ink pixels (interior + AA edge fringe where ink_alpha < 210)
    eval_mask = ink_alpha < 210
    fg_mask = (gt > 0) & eval_mask
    bg_mask = (gt == 0) & eval_mask

    # Foreground classes present in GT
    gt_classes = [int(c) for c in np.unique(gt[fg_mask]) if c > 0]
    per_class: dict[int, float] = {}
    for c in gt_classes:
        p_c = (pred == c) & eval_mask
        g_c = (gt == c) & eval_mask
        inter = int(np.count_nonzero(p_c & g_c))
        union = int(np.count_nonzero(p_c | g_c))
        per_class[c] = (inter / union) if union > 0 else 1.0

    macro_iou = float(np.mean(list(per_class.values()))) if per_class else 1.0
    fg_tot = int(np.count_nonzero(fg_mask))
    fg_acc = float(np.count_nonzero((pred == gt) & fg_mask) / fg_tot) if fg_tot > 0 else 1.0

    all_tot = int(np.count_nonzero(eval_mask))
    all_acc = float(np.count_nonzero((pred == gt) & eval_mask) / all_tot) if all_tot > 0 else 1.0

    # Background bleed: either foreground color leaked into GT background OR background leaked into GT foreground
    bg_tot = int(np.count_nonzero(bg_mask))
    leak_into_bg = int(np.count_nonzero((pred > 0) & bg_mask))
    bg_bleed_rate = (leak_into_bg / bg_tot) if bg_tot > 0 else 0.0

    # Anti-alias halo error: pixels in AA fringe (20 <= ink_alpha < 200) inside GT foreground that received 0 (white/uncolored)
    aa_fg_mask = (ink_alpha >= 20) & (ink_alpha < 200) & (gt > 0)
    aa_tot = int(np.count_nonzero(aa_fg_mask))
    aa_halo = (int(np.count_nonzero((pred == 0) & aa_fg_mask)) / aa_tot) if aa_tot > 0 else 0.0

    return FrameMetrics(
        macro_iou=macro_iou,
        fg_pixel_acc=fg_acc,
        all_pixel_acc=all_acc,
        bg_bleed_rate=bg_bleed_rate,
        aa_halo_error=aa_halo,
        per_class_iou=per_class,
    )


def evaluate_shot(
    shot_name: str,
    category: str,
    preds: list[np.ndarray],
    gts: list[np.ndarray],
    ink_alphas: list[np.ndarray],
    *,
    skip_keyframes: set[int] | None = None,
) -> ShotMetrics:
    """Evaluate propagation over non-keyframe frames (or all frames if skip_keyframes is empty)."""
    skip = skip_keyframes or set()
    fms: list[FrameMetrics] = []
    uncolored_rates: list[float] = []
    for t, (p, g, ia) in enumerate(zip(preds, gts, ink_alphas)):
        if t in skip:
            continue
        fms.append(evaluate_frame(p, g, ia))
        fg_m = (g > 0) & (ia < 210)
        fg_cnt = int(np.count_nonzero(fg_m))
        uncolored_rates.append(float(np.count_nonzero((p == 0) & fg_m) / fg_cnt) if fg_cnt > 0 else 0.0)

    # Spurious temporal label-flip rate: pixels that have the SAME GT foreground label in t-1, t, t+1
    # (unoccluded stable pixels) where pred[t] != pred[t-1] and pred[t] != pred[t+1]
    flip_num, flip_den = 0, 0
    for t in range(1, len(preds) - 1):
        stable = (gts[t] > 0) & (gts[t] == gts[t - 1]) & (gts[t] == gts[t + 1]) & (ink_alphas[t] < 160)
        cnt = int(np.count_nonzero(stable))
        if cnt > 0:
            flips = stable & (preds[t] != preds[t - 1]) & (preds[t] != preds[t + 1])
            flip_num += int(np.count_nonzero(flips))
            flip_den += cnt
    flip_rate = (flip_num / flip_den) if flip_den > 0 else 0.0

    return ShotMetrics(
        shot_name=shot_name,
        category=category,
        macro_iou=float(np.mean([m.macro_iou for m in fms])) if fms else 1.0,
        fg_pixel_acc=float(np.mean([m.fg_pixel_acc for m in fms])) if fms else 1.0,
        bg_bleed_rate=float(np.mean([m.bg_bleed_rate for m in fms])) if fms else 0.0,
        aa_halo_error=float(np.mean([m.aa_halo_error for m in fms])) if fms else 0.0,
        temporal_flip_rate=flip_rate,
        uncolored_fg_rate=float(np.mean(uncolored_rates)) if uncolored_rates else 0.0,
        per_frame_iou=[m.macro_iou for m in fms],
    )


def oracle_seed_regions_from_gt(
    region_map: np.ndarray,
    gt_labels: np.ndarray,
    ink_alpha: np.ndarray,
    n_regions: int,
) -> dict[int, int]:
    """Simulate an artist flatting Keyframe 0 by assigning each region its majority GT label."""
    seeds: dict[int, int] = {}
    valid = ink_alpha < 180
    rm = region_map[valid]
    gt = gt_labels[valid]
    # Fast vectorized histogram per region
    order = np.argsort(rm, kind="mergesort")
    rm_s = rm[order]
    gt_s = gt[order]
    uniq, idx, counts = np.unique(rm_s, return_index=True, return_counts=True)
    for r, start, cnt in zip(uniq, idx, counts):
        r_i = int(r)
        if r_i < 0 or r_i >= n_regions:
            continue
        vals = gt_s[start : start + cnt]
        # Majority label among GT pixels in this region
        u_lbl, u_cnt = np.unique(vals, return_counts=True)
        best_lbl = int(u_lbl[int(np.argmax(u_cnt))])
        seeds[r_i] = best_lbl
    return seeds
