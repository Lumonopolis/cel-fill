from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from .core import analyze_shot, propagate_labels
from .exporters import (
    Swatch,
    export_color_mattes_zip,
    export_flat_png_sequence_zip,
    export_layered_ora,
    export_spritesheet_zip,
)


def load_line_frame_gray(path: Path) -> np.ndarray:
    img = Image.open(path).convert("RGBA")
    arr = np.asarray(img, dtype=np.uint8)
    alpha = arr[:, :, 3].astype(np.float32) / 255.0
    lum = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    # Composite transparent line art cleanly onto white paper
    gray = lum * alpha + 255.0 * (1.0 - alpha)
    return np.clip(np.round(gray), 0, 255).astype(np.uint8)


def _natural_key(path: Path) -> list[int | str]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", path.name)]


def extract_seeds_from_flat_rgba(
    region_map: np.ndarray,
    n_regions: int,
    seed_rgba: np.ndarray,
    palette_map: dict[tuple[int, int, int], int],
    swatches: list[Swatch],
) -> dict[int, int]:
    edits: dict[int, int] = {}
    alpha = seed_rgba[:, :, 3]
    for r in range(1, n_regions):
        m = (region_map == r) & (alpha >= 128)
        if not np.any(m):
            continue
        rgb_vals = seed_rgba[m, :3]
        # Quantize to 6-bit bins (step 4) so minor AA/ICC rounding does not spawn duplicate swatches
        q = (rgb_vals & 0xFC).astype(np.int32)
        packed = (q[:, 0] << 16) | (q[:, 1] << 8) | q[:, 2]
        uniq, cnt = np.unique(packed, return_counts=True)
        top_q = int(uniq[int(np.argmax(cnt))])
        in_bin = packed == top_q
        med = np.median(rgb_vals[in_bin], axis=0).astype(np.int32)
        q_key = ((top_q >> 16) & 255, (top_q >> 8) & 255, top_q & 255)
        rgb = (int(med[0]), int(med[1]), int(med[2]))
        if q_key not in palette_map:
            new_id = len(swatches) + 1
            palette_map[q_key] = new_id
            swatches.append(Swatch(id=new_id, name=f"Color {new_id}", hex=f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"))
        edits[r] = palette_map[q_key]
    return edits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cel-fill", description="Deterministic 2D cel animation flat-color propagator")
    ap.add_argument("frames_dir", type=Path, help="Directory of sorted line-art PNG frames")
    ap.add_argument("--seed", type=Path, required=True, help="Flat-colored reference PNG for Frame 0 (transparent bg)")
    ap.add_argument("--out", type=Path, required=True, help="Output file path (.zip or .ora)")
    ap.add_argument("--format", choices=["png-zip", "mattes", "ora", "spritesheet"], default="png-zip")
    ap.add_argument("--gap", type=int, default=8, help="Max gap-closing radius in pixels (default: 8)")
    ap.add_argument("--fps", type=int, default=12, help="Playback FPS for spritesheet manifest (default: 12)")
    ap.add_argument("--frame", type=int, default=0, help="Frame index for single-frame .ora export (default: 0)")
    args = ap.parse_args(argv)

    frame_paths = sorted(
        (p for p in args.frames_dir.iterdir() if p.suffix.lower() == ".png"),
        key=_natural_key,
    )
    if not frame_paths:
        print(f"No PNG frames found in {args.frames_dir}", file=sys.stderr)
        return 2

    grays = [load_line_frame_gray(p) for p in frame_paths]
    ref_shape = grays[0].shape
    for p, g in zip(frame_paths[1:], grays[1:]):
        if g.shape != ref_shape:
            print(
                f"Frame size mismatch: {p.name} is {g.shape[1]}x{g.shape[0]}, "
                f"expected {ref_shape[1]}x{ref_shape[0]} (matching {frame_paths[0].name}).",
                file=sys.stderr,
            )
            return 2

    seed_rgba = np.asarray(Image.open(args.seed).convert("RGBA"), dtype=np.uint8)
    if seed_rgba.shape[:2] != ref_shape:
        print(
            f"Seed size mismatch: {args.seed.name} is {seed_rgba.shape[1]}x{seed_rgba.shape[0]}, "
            f"expected {ref_shape[1]}x{ref_shape[0]}.",
            file=sys.stderr,
        )
        return 2

    cache = analyze_shot(grays, max_gap_px=args.gap)
    palette_map: dict[tuple[int, int, int], int] = {}
    swatches: list[Swatch] = []
    seeds0 = extract_seeds_from_flat_rgba(cache.frames[0].region_map, cache.frames[0].n_regions, seed_rgba, palette_map, swatches)
    result = propagate_labels(cache, {0: seeds0})

    if args.format == "png-zip":
        data = export_flat_png_sequence_zip(cache, result, swatches)
    elif args.format == "mattes":
        data = export_color_mattes_zip(cache, result, swatches)
    elif args.format == "ora":
        data = export_layered_ora(cache, result, swatches, frame_idx=args.frame)
    else:
        data = export_spritesheet_zip(cache, result, swatches, fps=args.fps)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(data)
    print(f"Wrote {args.out} ({len(data)} bytes, {len(grays)} frames, {len(swatches)} colors)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
