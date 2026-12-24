from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "python"))
sys.path.insert(0, str(PROJECT_ROOT / "bench"))

from cel_fill import analyze_frame, analyze_shot, propagate_labels
from generator import generate_shot


PARITY_CLI = PROJECT_ROOT / "packages" / "cel-fill-core" / "tests" / "parity_cli.ts"


def _kf0_edits_from_gt(cache, gt_label0: np.ndarray) -> dict[int, int]:
    rm0 = cache.frames[0].region_map
    edits: dict[int, int] = {}
    for r in range(1, cache.frames[0].n_regions):
        vals = gt_label0[rm0 == r]
        if vals.size == 0:
            continue
        uniq, cnt = np.unique(vals, return_counts=True)
        lbl = int(uniq[int(np.argmax(cnt))])
        if lbl != 0:
            edits[r] = lbl
    return edits


def _pick_correction_click(cache, res_1kf, gt_labels: list[np.ndarray]) -> tuple[int, int, int]:
    """Pick a deterministic correction click on t > 0 (worst mislabeled region, or a valid fg region)."""
    best = None
    for t in range(1, len(cache.frames)):
        rm = cache.frames[t].region_map
        pred = res_1kf.region_labels[t]
        gt = gt_labels[t]
        for r in range(1, cache.frames[t].n_regions):
            mask = rm == r
            vals = gt[mask]
            if vals.size == 0:
                continue
            uniq, cnt = np.unique(vals, return_counts=True)
            gt_l = int(uniq[int(np.argmax(cnt))])
            if gt_l != 0 and int(pred[r]) != gt_l:
                score = int(vals.size)
                if best is None or score > best[0]:
                    best = (score, t, r, gt_l)
    if best is not None:
        return best[1], best[2], best[3]
    # Fallback if 1-KF was already 100% accurate: flip a real foreground region on middle frame
    t_mid = max(1, len(cache.frames) // 2)
    return t_mid, 1, 99


def _run_node_parity(
    line_grays: list[np.ndarray],
    edits_1kf: dict[int, dict[int, int]],
    edits_click: dict[int, dict[int, int]],
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    backend: str = "ts",
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    T = len(line_grays)
    H, W = line_grays[0].shape
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        frames_path = td_p / "frames.bin"
        out_regions = td_p / "regions.bin"
        out_1kf = td_p / "labels_1kf.bin"
        out_click = td_p / "labels_click.bin"
        cfg_path = td_p / "cfg.json"

        stacked = np.ascontiguousarray(np.stack(line_grays, axis=0), dtype=np.uint8)
        frames_path.write_bytes(stacked.tobytes())

        cfg = {
            "width": W,
            "height": H,
            "nFrames": T,
            "maxGapPx": max_gap_px,
            "inkThreshold": ink_threshold,
            "denoiseMode": denoise_mode,
            "sliverMaxArea": sliver_max_area,
            "backend": backend,
            "framesPath": str(frames_path),
            "edits1kf": {str(k): {str(rk): int(rv) for rk, rv in v.items()} for k, v in edits_1kf.items()},
            "editsClick": {str(k): {str(rk): int(rv) for rk, rv in v.items()} for k, v in edits_click.items()},
            "outRegionsPath": str(out_regions),
            "out1kfPath": str(out_1kf),
            "outClickPath": str(out_click),
        }
        cfg_path.write_text(json.dumps(cfg))

        proc = subprocess.run(
            ["node", "--experimental-strip-types", str(PARITY_CLI), str(cfg_path)],
            capture_output=True,
            text=True,
            check=True,
        )
        stats = json.loads(proc.stdout.strip().splitlines()[-1])
        regions_ts = np.frombuffer(out_regions.read_bytes(), dtype=np.int32).reshape(T, H, W)
        labels_1kf_ts = np.frombuffer(out_1kf.read_bytes(), dtype=np.int32).reshape(T, H, W)
        labels_click_ts = np.frombuffer(out_click.read_bytes(), dtype=np.int32).reshape(T, H, W)
        return regions_ts, labels_1kf_ts, labels_click_ts, stats


def test_edge_cases_blank_solid_single_frame():
    white = np.full((64, 64), 255, dtype=np.uint8)
    fw = analyze_frame(white)
    assert fw.n_regions == 1
    assert np.all(fw.region_map == 0)

    black = np.zeros((64, 64), dtype=np.uint8)
    fb = analyze_frame(black)
    assert fb.n_regions == 1

    cache = analyze_shot([white])
    res = propagate_labels(cache, {0: {}})
    assert np.all(res.render_frame(0) == 0)


@pytest.mark.parametrize(
    "shot_name",
    [
        "03_thin_hair_fingers_6px",
        "05_smear_jump_45px",
        "06_full_occlusion_reentry",
        "07_sketchy_double_strokes",
        "10_scan_grain_aa_brush",
        "12_two_char_crossing",
        "13_full_24f_1080p_stress",
    ],
)
def test_zero_pixel_diff_python_vs_typescript(shot_name: str):
    if shot_name == "13_full_24f_1080p_stress":
        W, H, max_gap = 1920, 1080, 14
    else:
        W, H = 960, 540
        max_gap = 10 if "8px" in shot_name else 8

    shot = generate_shot(shot_name, width=W, height=H)
    line_grays = shot.line_gray
    gt_labels = shot.gt_labels

    t0 = time.perf_counter()
    cache = analyze_shot(line_grays, max_gap_px=max_gap)
    t1 = time.perf_counter()

    edits_1kf = {0: _kf0_edits_from_gt(cache, gt_labels[0])}
    res_1kf = propagate_labels(cache, edits_1kf)

    ct, crid, clbl = _pick_correction_click(cache, res_1kf, gt_labels)
    edits_click = {0: dict(edits_1kf[0]), ct: {crid: clbl}}

    py_samples = []
    res_click = propagate_labels(cache, edits_click)
    for _ in range(5):
        t2 = time.perf_counter()
        res_click = propagate_labels(cache, edits_click)
        py_samples.append((time.perf_counter() - t2) * 1000.0)
    py_samples.sort()
    py_ripple_ms = py_samples[2]

    py_regions = np.stack([f.region_map for f in cache.frames], axis=0)
    py_1kf = np.stack(res_1kf.render_all(), axis=0)
    py_click = np.stack(res_click.render_all(), axis=0)

    ts_regions, ts_1kf, ts_click, ts_stats = _run_node_parity(
        line_grays, edits_1kf, edits_click, max_gap_px=max_gap, backend="ts"
    )
    wasm_regions, wasm_1kf, wasm_click, wasm_stats = _run_node_parity(
        line_grays, edits_1kf, edits_click, max_gap_px=max_gap, backend="wasm"
    )

    reg_diffs_ts = int(np.count_nonzero(py_regions != ts_regions))
    kf1_diffs_ts = int(np.count_nonzero(py_1kf != ts_1kf))
    clk_diffs_ts = int(np.count_nonzero(py_click != ts_click))
    reg_diffs_wasm = int(np.count_nonzero(py_regions != wasm_regions))
    kf1_diffs_wasm = int(np.count_nonzero(py_1kf != wasm_1kf))
    clk_diffs_wasm = int(np.count_nonzero(py_click != wasm_click))

    py_an_ms = (t1 - t0) * 1000.0 / len(line_grays)
    print(
        f"\n[3-WAY PARITY {shot_name}] "
        f"TS_diffs=({reg_diffs_ts},{kf1_diffs_ts},{clk_diffs_ts}) "
        f"WASM_diffs=({reg_diffs_wasm},{kf1_diffs_wasm},{clk_diffs_wasm}) | "
        f"Py an={py_an_ms:.1f}ms/f rip={py_ripple_ms:.1f}ms | "
        f"WASM an={wasm_stats['analyzeMsPerFrame']:.1f}ms/f rip={wasm_stats['rippleClickMs']:.1f}ms | "
        f"TS an={ts_stats['analyzeMsPerFrame']:.1f}ms/f rip={ts_stats['rippleClickMs']:.1f}ms"
    )

    assert reg_diffs_ts == 0 and kf1_diffs_ts == 0 and clk_diffs_ts == 0
    assert reg_diffs_wasm == 0 and kf1_diffs_wasm == 0 and clk_diffs_wasm == 0

    if shot_name == "13_full_24f_1080p_stress":
        assert py_ripple_ms < 50.0, f"Python 24f 1080p ripple took {py_ripple_ms:.1f}ms (>=50ms)"
        assert wasm_stats["rippleClickMs"] < 50.0, f"WASM 24f 1080p ripple took {wasm_stats['rippleClickMs']:.1f}ms (>=50ms)"
        assert ts_stats["rippleClickMs"] < 50.0, f"TS 24f 1080p ripple took {ts_stats['rippleClickMs']:.1f}ms (>=50ms)"
