from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))

from bench.baselines import (
    propagate_flow_majority_vote,
    propagate_nearest_centroid,
    segment_morph_close,
    segment_naive_flood,
)
from bench.generator import ALL_SHOTS, generate_shot, generate_single_frame_gap_suite
from bench.metrics import evaluate_frame, evaluate_shot, oracle_seed_regions_from_gt
from bench.visualize import render_error_heatmap, render_labels_rgb, save_contact_sheet
from cel_fill import analyze_frame, analyze_shot, propagate_labels


def simulate_interactive_budget(
    cache,
    gt_labels: list[np.ndarray],
    ink_alphas: list[np.ndarray],
    base_seeds: dict[int, int],
    clicks_per_8f: int = 1,
) -> tuple[list[np.ndarray], int, float]:
    """Simulate an artist making at most `clicks_per_8f` correction clicks per 8 frames,
    always fixing the largest wrongly-colored region on the worst frame, measuring ripple time!
    """
    T = len(cache.frames)
    budget = max(1, (T - 1) // 8) * clicks_per_8f
    edits: dict[int, dict[int, int]] = {0: dict(base_seeds)}
    res = propagate_labels(cache, edits)
    ripple_times: list[float] = []
    clicks_used = 0

    for _ in range(budget):
        # Find the single region with the most misclassified foreground pixels across frames 1..T-1
        best_err = 0
        best_target: tuple[int, int, int] | None = None
        for t in range(1, T):
            fr = cache.frames[t]
            pred_px = res.render_frame(t)
            gt_px = gt_labels[t]
            ia = ink_alphas[t]
            wrong = (pred_px != gt_px) & (gt_px > 0) & (ia < 200)
            if not np.any(wrong):
                continue
            rm_w = fr.region_map[wrong]
            u_r, u_c = np.unique(rm_w, return_counts=True)
            top_idx = int(np.argmax(u_c))
            err_px = int(u_c[top_idx])
            rid = int(u_r[top_idx])
            if rid <= 0 or rid in edits.get(t, {}):
                continue
            if err_px > best_err:
                # Find majority GT label for that region
                reg_gt = gt_px[(fr.region_map == rid) & (ia < 200)]
                ul, uc = np.unique(reg_gt, return_counts=True)
                true_lbl = int(ul[int(np.argmax(uc))])
                best_err = err_px
                best_target = (t, rid, true_lbl)
        if best_target is None or best_err < 25:
            break
        ft, frid, flbl = best_target
        edits.setdefault(ft, {})[frid] = flbl
        t0 = time.perf_counter()
        res = propagate_labels(cache, edits)
        ripple_times.append((time.perf_counter() - t0) * 1000.0)
        clicks_used += 1

    avg_ripple_ms = float(np.mean(ripple_times)) if ripple_times else 0.0
    return res.render_all(), clicks_used, avg_ripple_ms


def run_single_frame_gap_bench(out_dir: Path) -> dict:
    print("\n=== 1. SINGLE-FRAME 1080p GAP-CLOSING & AA HALO BENCHMARK (2, 4, 6, 8 px) ===")
    cases = generate_single_frame_gap_suite(1920, 1080)
    summary = []
    sheet_rows = []

    for name, gap_px, gray, ink, gt in cases:
        # Naive flood
        rm_naive, n_naive = segment_naive_flood(gray)
        s_naive = oracle_seed_regions_from_gt(rm_naive, gt, ink, n_naive)
        lbl_naive = np.zeros(n_naive, dtype=np.int32)
        for r, v in s_naive.items():
            lbl_naive[r] = v
        m_naive = evaluate_frame(lbl_naive[rm_naive], gt, ink)

        # Morph closing (radius = ceil(gap_px / 2) + 1 so it actually tries to close the gap)
        close_r = max(1, int(round(gap_px * 0.5)) + 1)
        rm_morph, n_morph = segment_morph_close(gray, close_radius=close_r)
        s_morph = oracle_seed_regions_from_gt(rm_morph, gt, ink, n_morph)
        lbl_morph = np.zeros(n_morph, dtype=np.int32)
        for r, v in s_morph.items():
            lbl_morph[r] = v
        m_morph = evaluate_frame(lbl_morph[rm_morph], gt, ink)

        # cel-fill Stage 1
        t0 = time.perf_counter()
        fa = analyze_frame(gray, max_gap_px=int(max(8, gap_px + 2)))
        dt_ms = (time.perf_counter() - t0) * 1000.0
        s_cf = oracle_seed_regions_from_gt(fa.region_map, gt, ink, fa.n_regions)
        lbl_cf = np.zeros(fa.n_regions, dtype=np.int32)
        for r, v in s_cf.items():
            lbl_cf[r] = v
        pred_cf = lbl_cf[fa.region_map]
        m_cf = evaluate_frame(pred_cf, gt, ink)

        row = {
            "case": name,
            "gap_px": gap_px,
            "naive_iou": m_naive.macro_iou,
            "naive_bleed": m_naive.bg_bleed_rate,
            "morph_iou": m_morph.macro_iou,
            "morph_bleed": m_morph.bg_bleed_rate,
            "celfill_iou": m_cf.macro_iou,
            "celfill_bleed": m_cf.bg_bleed_rate,
            "celfill_halo": m_cf.aa_halo_error,
            "ms_1080p": dt_ms,
        }
        summary.append(row)
        print(
            f"  {name:24s} | Naive IoU={m_naive.macro_iou:.3f} bleed={m_naive.bg_bleed_rate*100:5.2f}% "
            f"| Morph(r={close_r}) IoU={m_morph.macro_iou:.3f} bleed={m_morph.bg_bleed_rate*100:5.2f}% "
            f"| cel-fill IoU={m_cf.macro_iou:.4f} bleed={m_cf.bg_bleed_rate*100:5.2f}% halo={m_cf.aa_halo_error*100:5.2f}% ({dt_ms:.1f}ms)"
        )

        if "thin_fingers_hair" in name and gap_px in (6.0, 8.0):
            # Zoom crop on the upper-right thin waving hand + hair strands so defects are crystal clear!
            y0, y1, x0, x1 = 180, 760, 680, 1460
            sheet_rows.append((
                f"{name}\n(zoom)",
                [
                    gray[y0:y1, x0:x1],
                    render_labels_rgb(gt[y0:y1, x0:x1], ink[y0:y1, x0:x1]),
                    render_labels_rgb(lbl_morph[rm_morph][y0:y1, x0:x1], ink[y0:y1, x0:x1]),
                    render_labels_rgb(pred_cf[y0:y1, x0:x1], ink[y0:y1, x0:x1]),
                    render_error_heatmap(pred_cf[y0:y1, x0:x1], gt[y0:y1, x0:x1], ink[y0:y1, x0:x1]),
                ],
            ))

    save_contact_sheet(
        out_dir / "01_gap_closing_thin_geom_1080p.png",
        sheet_rows,
        cell_w=310,
        cell_h=230,
    )
    mean_cf_iou = float(np.mean([r["celfill_iou"] for r in summary]))
    mean_cf_bleed = float(np.mean([r["celfill_bleed"] for r in summary]))
    mean_cf_halo = float(np.mean([r["celfill_halo"] for r in summary]))
    mean_morph_iou = float(np.mean([r["morph_iou"] for r in summary]))
    mean_naive_iou = float(np.mean([r["naive_iou"] for r in summary]))
    print(
        f"  ==> SINGLE-FRAME MEAN: cel-fill IoU={mean_cf_iou:.4f} (bleed={mean_cf_bleed*100:.2f}%, halo={mean_cf_halo*100:.2f}%) "
        f"vs Morph={mean_morph_iou:.4f} vs Naive={mean_naive_iou:.4f}"
    )
    return {
        "cases": summary,
        "mean_celfill_iou": mean_cf_iou,
        "mean_celfill_bleed": mean_cf_bleed,
        "mean_celfill_halo": mean_cf_halo,
        "mean_morph_iou": mean_morph_iou,
        "mean_naive_iou": mean_naive_iou,
    }


def run_multiframe_bench(out_dir: Path) -> dict:
    print("\n=== 2. MULTI-FRAME ARTICULATED PROPAGATION BENCHMARK (13 SHOTS) ===")
    results = []
    sheet_traps = []

    for shot_name in ALL_SHOTS:
        # Shot 13 runs at FULL 1920x1080 (24 frames) for real studio latency + ripple proof!
        if shot_name == "13_full_24f_1080p_stress":
            W, H = 1920, 1080
            max_gap = 14
        else:
            W, H = 960, 540
            max_gap = 10 if "8px" in shot_name else 8

        shot = generate_shot(shot_name, width=W, height=H)

        # Baseline A: Naive Flood + Nearest Centroid
        rms_a, ns_a = [], []
        for g in shot.line_gray:
            rm, nr = segment_naive_flood(g)
            rms_a.append(rm); ns_a.append(nr)
        seeds_a = oracle_seed_regions_from_gt(rms_a[0], shot.gt_labels[0], shot.ink_alpha[0], ns_a[0])
        preds_a = propagate_nearest_centroid(rms_a, ns_a, seeds_a)
        m_a = evaluate_shot(shot_name, shot.category, preds_a, shot.gt_labels, shot.ink_alpha, skip_keyframes={0})

        # Baseline B: Morph Close + Nearest Centroid
        close_r = 4 if ("6px" in shot_name or "8px" in shot_name or "13_" in shot_name) else 3
        rms_b, ns_b = [], []
        for g in shot.line_gray:
            rm, nr = segment_morph_close(g, close_radius=close_r)
            rms_b.append(rm); ns_b.append(nr)
        seeds_b = oracle_seed_regions_from_gt(rms_b[0], shot.gt_labels[0], shot.ink_alpha[0], ns_b[0])
        preds_b = propagate_nearest_centroid(rms_b, ns_b, seeds_b)
        m_b = evaluate_shot(shot_name, shot.category, preds_b, shot.gt_labels, shot.ink_alpha, skip_keyframes={0})

        # cel-fill one-time shot cache
        t_an0 = time.perf_counter()
        cache = analyze_shot(shot.line_gray, max_gap_px=max_gap)
        analyze_ms = (time.perf_counter() - t_an0) * 1000.0
        seeds_cf = oracle_seed_regions_from_gt(cache.frames[0].region_map, shot.gt_labels[0], shot.ink_alpha[0], cache.frames[0].n_regions)

        # Baseline C: Flow-Warped Majority Vote (given cel-fill's own clean segmentation!)
        preds_c = propagate_flow_majority_vote(cache, seeds_cf)
        m_c = evaluate_shot(shot_name, shot.category, preds_c, shot.gt_labels, shot.ink_alpha, skip_keyframes={0})

        # cel-fill 1-keyframe propagation
        t_pr0 = time.perf_counter()
        res_1kf = propagate_labels(cache, {0: seeds_cf})
        prop_ms = (time.perf_counter() - t_pr0) * 1000.0
        preds_1kf = res_1kf.render_all()
        m_1kf = evaluate_shot(shot_name, shot.category, preds_1kf, shot.gt_labels, shot.ink_alpha, skip_keyframes={0})

        # cel-fill interactive <= 1 click / 8 frames
        preds_int, clicks_used, ripple_ms = simulate_interactive_budget(
            cache, shot.gt_labels, shot.ink_alpha, seeds_cf, clicks_per_8f=1
        )
        m_int = evaluate_shot(shot_name, shot.category, preds_int, shot.gt_labels, shot.ink_alpha, skip_keyframes={0})

        rec = {
            "shot": shot_name,
            "res": f"{W}x{H}",
            "n_frames": len(shot.line_gray),
            "naive_iou": m_a.macro_iou,
            "morph_iou": m_b.macro_iou,
            "flow_mv_iou": m_c.macro_iou,
            "celfill_1kf_iou": m_1kf.macro_iou,
            "celfill_1kf_fg_acc": m_1kf.fg_pixel_acc,
            "celfill_1kf_bleed": m_1kf.bg_bleed_rate,
            "celfill_1kf_halo": m_1kf.aa_halo_error,
            "celfill_1kf_flip": m_1kf.temporal_flip_rate,
            "celfill_int_iou": m_int.macro_iou,
            "clicks_used": clicks_used,
            "analyze_ms_per_frame": analyze_ms / len(shot.line_gray),
            "prop_total_ms": prop_ms,
            "ripple_total_ms": ripple_ms if ripple_ms > 0 else prop_ms,
        }
        results.append(rec)
        print(
            f"  {shot_name:26s} | A={m_a.macro_iou:.3f} B={m_b.macro_iou:.3f} C={m_c.macro_iou:.3f} "
            f"| CF-1kf IoU={m_1kf.macro_iou:.3f} Acc={m_1kf.fg_pixel_acc:.3f} flip={m_1kf.temporal_flip_rate*100:.2f}% "
            f"| CF-int({clicks_used}c)={m_int.macro_iou:.3f} | an={rec['analyze_ms_per_frame']:.1f}ms/f prop={prop_ms:.1f}ms"
        )

        # Save detailed visual inspection sheets on the brutal trap shots!
        if shot_name in (
            "03_thin_hair_fingers_6px",
            "05_smear_jump_45px",
            "06_full_occlusion_reentry",
            "07_sketchy_double_strokes",
            "08_arm_splits_torso",
            "09_head_turn_blink",
            "10_scan_grain_aa_brush",
            "12_two_char_crossing",
            "13_full_24f_1080p_stress",
        ):
            T = len(shot.line_gray)
            pick = [1, T // 3, (2 * T) // 3, T - 1]
            rows = [
                ("Line Art", [shot.line_gray[t] for t in pick]),
                ("Ground Truth", [render_labels_rgb(shot.gt_labels[t], shot.ink_alpha[t]) for t in pick]),
                ("Baseline B\n(Morph+Cent)", [render_labels_rgb(preds_b[t], shot.ink_alpha[t]) for t in pick]),
                ("Baseline C\n(Flow MajVote)", [render_labels_rgb(preds_c[t], shot.ink_alpha[t]) for t in pick]),
                ("cel-fill 1-KF", [render_labels_rgb(preds_1kf[t], shot.ink_alpha[t]) for t in pick]),
                ("cel-fill Error\n(G=ok R=wr Y=un)", [render_error_heatmap(preds_1kf[t], shot.gt_labels[t], shot.ink_alpha[t]) for t in pick]),
            ]
            save_contact_sheet(out_dir / f"sheet_{shot_name}.png", rows, cell_w=300, cell_h=168)
            sheet_traps.append(shot_name)

    agg = {
        "mean_naive_iou": float(np.mean([r["naive_iou"] for r in results])),
        "mean_morph_iou": float(np.mean([r["morph_iou"] for r in results])),
        "mean_flow_mv_iou": float(np.mean([r["flow_mv_iou"] for r in results])),
        "mean_celfill_1kf_iou": float(np.mean([r["celfill_1kf_iou"] for r in results])),
        "mean_celfill_1kf_fg_acc": float(np.mean([r["celfill_1kf_fg_acc"] for r in results])),
        "mean_celfill_1kf_bleed": float(np.mean([r["celfill_1kf_bleed"] for r in results])),
        "mean_celfill_1kf_halo": float(np.mean([r["celfill_1kf_halo"] for r in results])),
        "mean_celfill_1kf_flip": float(np.mean([r["celfill_1kf_flip"] for r in results])),
        "mean_celfill_int_iou": float(np.mean([r["celfill_int_iou"] for r in results])),
        "shots": results,
    }
    print(
        f"\n  ==> MULTI-FRAME MEAN (13 shots): "
        f"Naive={agg['mean_naive_iou']:.3f} | Morph={agg['mean_morph_iou']:.3f} | FlowMV={agg['mean_flow_mv_iou']:.3f} "
        f"| CF-1kf IoU={agg['mean_celfill_1kf_iou']:.4f} FG-Acc={agg['mean_celfill_1kf_fg_acc']:.4f} "
        f"Flip={agg['mean_celfill_1kf_flip']*100:.2f}% | CF-Int={agg['mean_celfill_int_iou']:.4f}"
    )
    return agg


def main() -> None:
    out_dir = ROOT / "bench" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    sf = run_single_frame_gap_bench(out_dir)
    mf = run_multiframe_bench(out_dir)
    (out_dir / "gate1_summary.json").write_text(json.dumps({"single_frame": sf, "multi_frame": mf}, indent=2))
    print("\nSaved gate1_summary.json and contact sheets to:", out_dir)


if __name__ == "__main__":
    main()
