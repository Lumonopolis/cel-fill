#!/usr/bin/env python3
"""Prepare license-verified real hand-drawn 2D animation Studio demos from Ochy-Bala Episode 1 (CC-BY 4.0).

Source: https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01
Credit: Anastasia Maizhegisheva / Morevna Project (CC-BY 4.0)

Usage:
  python3 scripts/prepare_real_demos.py --source-repo /path/to/ochy-bala-ep01
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from cel_fill.core import analyze_frame  # noqa: E402

W, H = 768, 480
CREDIT_SHORT = "Ochy-Bala · CC-BY 4.0"
CREDIT_FULL = "Ochy-Bala — Episode 1 by Anastasia Maizhegisheva / Morevna Project (CC-BY 4.0)"
LICENSE_NAME = "CC-BY 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
SOURCE_URL = "https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01"


def load_rgba_on_white(path: Path) -> np.ndarray:
    im = Image.open(path).convert("RGBA")
    arr = np.asarray(im, dtype=np.float32)
    a = arr[..., 3:4] / 255.0
    rgb = arr[..., :3] * a + 255.0 * (1.0 - a)
    return (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).clip(0, 255).astype(np.uint8)


def sorted_tifs(repo: Path, rel_prefix: str) -> list[Path]:
    paths = [Path(p) for p in glob.glob(str(repo / (rel_prefix + "*.tif")))]
    if not paths:
        raise FileNotFoundError(f"No TIFF frames matched {repo / rel_prefix}*.tif")
    return sorted(paths, key=lambda p: int(re.search(r"\.(\d+)\.tif$", p.name, re.I).group(1)))


def save_vertical_sheet(frames: list[np.ndarray], out_path: Path) -> None:
    sheet = np.vstack(frames)
    Image.fromarray(sheet, mode="L").save(out_path, format="PNG", optimize=True)


def build_seed_points_0(
    frame0: np.ndarray,
    gap_px: int,
    rid_to_label: dict[int, int],
) -> list[dict[str, int]]:
    fa = analyze_frame(frame0, max_gap_px=gap_px)
    rmap = fa.region_map
    assigned = dict(rid_to_label)
    for r in fa.regions:
        if r.rid > 0 and r.rid not in assigned:
            best_l, best_f = None, -1.0
            for nb, frac in r.neighbors.items():
                if nb in assigned and frac > best_f:
                    best_l, best_f = assigned[nb], frac
            if best_l is not None:
                assigned[r.rid] = best_l

    seeds: list[dict[str, int]] = []
    for r in sorted(fa.regions, key=lambda x: -x.area):
        if r.rid == 0 or r.rid not in assigned:
            continue
        lbl = int(assigned[r.rid])
        if lbl <= 0:
            continue
        mask = rmap == r.rid
        e = np.where(mask, fa.edt_sq, -1)
        idx = int(np.argmax(e))
        py, px = divmod(idx, fa.width)
        seeds.append({"x": int(px), "y": int(py), "label": lbl})
    return seeds


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-repo", required=True, help="Path to local Ochy-Bala Episode 1 git checkout")
    args = ap.parse_args()
    repo = Path(args.source_repo).resolve()
    demos_dir = ROOT / "web" / "demos"
    demos_dir.mkdir(parents=True, exist_ok=True)

    pal_ochy = [
        {"id": 1, "name": "Skin", "hex": "#f4bc9c"},
        {"id": 2, "name": "Hair", "hex": "#5b3835"},
        {"id": 3, "name": "Armor", "hex": "#7e7ca3"},
        {"id": 4, "name": "Tunic", "hex": "#b0aecc"},
        {"id": 5, "name": "Crimson", "hex": "#c24168"},
        {"id": 6, "name": "Gold", "hex": "#f29b38"},
        {"id": 7, "name": "Leather", "hex": "#8c5438"},
    ]

    # 1. Ochy-Bala · Warrior (Scene 014/C, 12 clean acting frames in production exposure order, centered 16:10 hero crop)
    p014 = sorted_tifs(repo, "project/scenes/014/extras/C.")
    idx014 = [0, 3, 5, 10, 8, 12, 14, 16, 18, 20, 25, 27]
    f014: list[np.ndarray] = []
    for i in idx014:
        g = load_rgba_on_white(p014[i])
        canvas = np.full((1120, 1792), 255, dtype=np.uint8)
        canvas[:, 271 : 271 + 1521] = g[220:1340, 0:1521]
        f014.append(np.asarray(Image.fromarray(canvas, "L").resize((W, H), Image.Resampling.LANCZOS), dtype=np.uint8))
    save_vertical_sheet(f014, demos_dir / "ochy_sheet.png")
    map_014 = {
        8: 1, 19: 1, 17: 1, 39: 1, 24: 1, 28: 1, 11: 1, 12: 1, 10: 1,
        5: 2, 6: 2, 7: 2, 14: 2, 13: 2, 15: 2, 16: 2, 20: 2, 21: 2, 22: 2, 18: 2, 9: 2,
        2: 3, 25: 3, 23: 3, 27: 3,
        26: 4, 46: 4, 29: 4, 34: 4, 37: 4, 35: 4,
        1: 5, 3: 5, 42: 5, 38: 5, 40: 5, 44: 5, 45: 5, 31: 5, 32: 5, 33: 5,
        4: 6, 30: 6, 36: 6, 41: 6, 47: 6,
        43: 7, 48: 7, 49: 7,
    }
    seeds_014 = build_seed_points_0(f014[0], 12, map_014)

    # 2. Armor Morph (Scene 092/A, 9 frames — built-in Confidence Heatmap triage & ripple showcase)
    p092 = sorted_tifs(repo, "project/scenes/092/extras/A.")[:9]
    f092 = [
        np.asarray(
            Image.fromarray(load_rgba_on_white(p), "L").crop((120, 20, 1800, 1070)).resize((W, H), Image.Resampling.LANCZOS),
            dtype=np.uint8,
        )
        for p in p092
    ]
    save_vertical_sheet(f092, demos_dir / "morph_sheet.png")
    map_092 = {
        3: 1, 5: 1, 13: 1,
        2: 2, 4: 2, 6: 2, 7: 2, 8: 2, 9: 2, 10: 2, 11: 2, 12: 2,
        1: 3,
        16: 4, 17: 4, 18: 4,
        15: 5, 14: 5,
    }
    seeds_092 = build_seed_points_0(f092[0], 10, map_092)

    # 3. Altai Warrior (Scene 089/A, 12 frames starting at #2 so both boots separate cleanly; >150px arm sweep!)
    p089 = sorted_tifs(repo, "project/scenes/089/extras/A.")
    idx089 = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15]
    f089 = [
        np.asarray(
            Image.fromarray(load_rgba_on_white(p089[i]), "L").crop((300, 220, 1660, 1070)).resize((W, H), Image.Resampling.LANCZOS),
            dtype=np.uint8,
        )
        for i in idx089
    ]
    save_vertical_sheet(f089, demos_dir / "warrior_sheet.png")
    pal_warrior = [
        {"id": 1, "name": "Skin", "hex": "#f0b996"},
        {"id": 2, "name": "Beard", "hex": "#3b3540"},
        {"id": 3, "name": "Tunic", "hex": "#e5d5bc"},
        {"id": 4, "name": "Sash", "hex": "#b9414a"},
        {"id": 5, "name": "Pants", "hex": "#4e6b8a"},
        {"id": 6, "name": "Boots", "hex": "#7d4b34"},
    ]
    map_089 = {
        1: 1, 2: 1, 3: 1, 4: 1, 6: 1, 13: 1, 14: 1, 15: 1, 17: 1,
        8: 2, 10: 2, 11: 2, 12: 2, 16: 2, 20: 2,
        5: 3, 7: 3, 18: 3, 23: 3, 25: 3,
        19: 4, 22: 4, 24: 4, 26: 4, 27: 4,
        21: 5, 28: 5,
        29: 6, 30: 6,
    }
    seeds_089 = build_seed_points_0(f089[0], 12, map_089)

    # 4. Steppe Bull (Scene 016-2/E, 12 frames — 18 horn bands + dramatic Gap 4->8 closure)
    pbull = sorted_tifs(repo, "project/scenes/016-2/extras/E.")
    fbull = [
        np.asarray(
            ImageOps.pad(Image.fromarray(load_rgba_on_white(p), "L"), (W, H), color=255, method=Image.Resampling.LANCZOS),
            dtype=np.uint8,
        )
        for p in pbull
    ]
    save_vertical_sheet(fbull, demos_dir / "bull_sheet.png")
    pal_bull = [
        {"id": 1, "name": "Hide", "hex": "#c84933"},
        {"id": 2, "name": "Shadow", "hex": "#9e3326"},
        {"id": 3, "name": "Horn", "hex": "#f2a43c"},
        {"id": 4, "name": "Stripe", "hex": "#f7cf78"},
        {"id": 5, "name": "Hoof", "hex": "#3d3340"},
    ]
    map_bull = {
        1: 1, 24: 1, 28: 1, 30: 1,
        18: 2, 25: 2, 29: 2, 26: 2,
        3: 3, 5: 3, 7: 3, 9: 3, 11: 3, 13: 3, 15: 3, 17: 3, 8: 3, 19: 3, 21: 3, 22: 3, 23: 3,
        4: 4, 6: 4, 10: 4, 12: 4, 14: 4, 16: 4, 20: 4, 2: 4,
        31: 5, 32: 5, 33: 5, 34: 5, 35: 5, 27: 5,
    }
    seeds_bull = build_seed_points_0(fbull[0], 8, map_bull)

    manifest = {
        "demos": [
            {
                "id": "ochy",
                "title": "Ochy-Bala",
                "width": W,
                "height": H,
                "frames": len(f014),
                "fps": 10,
                "defaultGapPx": 12,
                "sheet": "demos/ochy_sheet.png",
                "creditShort": CREDIT_SHORT,
                "credit": CREDIT_FULL,
                "license": LICENSE_NAME,
                "licenseUrl": LICENSE_URL,
                "sourceUrl": SOURCE_URL,
                "sourceScene": "project/scenes/014/extras/C.*.tif",
                "palette": pal_ochy,
                "seedPoints0": seeds_014,
            },
            {
                "id": "morph",
                "title": "Armor Morph",
                "width": W,
                "height": H,
                "frames": len(f092),
                "fps": 8,
                "defaultGapPx": 10,
                "sheet": "demos/morph_sheet.png",
                "creditShort": CREDIT_SHORT,
                "credit": CREDIT_FULL,
                "license": LICENSE_NAME,
                "licenseUrl": LICENSE_URL,
                "sourceUrl": SOURCE_URL,
                "sourceScene": "project/scenes/092/extras/A.*.tif",
                "palette": pal_ochy,
                "seedPoints0": seeds_092,
            },
            {
                "id": "warrior",
                "title": "Altai Warrior",
                "width": W,
                "height": H,
                "frames": len(f089),
                "fps": 10,
                "defaultGapPx": 12,
                "sheet": "demos/warrior_sheet.png",
                "creditShort": CREDIT_SHORT,
                "credit": CREDIT_FULL,
                "license": LICENSE_NAME,
                "licenseUrl": LICENSE_URL,
                "sourceUrl": SOURCE_URL,
                "sourceScene": "project/scenes/089/extras/A.*.tif",
                "palette": pal_warrior,
                "seedPoints0": seeds_089,
            },
            {
                "id": "bull",
                "title": "Steppe Bull",
                "width": W,
                "height": H,
                "frames": len(fbull),
                "fps": 10,
                "defaultGapPx": 8,
                "sheet": "demos/bull_sheet.png",
                "creditShort": CREDIT_SHORT,
                "credit": CREDIT_FULL,
                "license": LICENSE_NAME,
                "licenseUrl": LICENSE_URL,
                "sourceUrl": SOURCE_URL,
                "sourceScene": "project/scenes/016-2/extras/E.*.tif",
                "palette": pal_bull,
                "seedPoints0": seeds_bull,
            },
        ]
    }
    out_json = demos_dir / "demos.json"
    out_json.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    for d in manifest["demos"]:
        sp = demos_dir / os.path.basename(d["sheet"])
        print(f"Generated {d['id']:8s} ({d['frames']:2d}f, gap={d['defaultGapPx']:2d}, {len(d['seedPoints0']):2d} seeds) -> {sp.name} ({sp.stat().st_size/1024:.1f} KB)")


if __name__ == "__main__":
    main()
