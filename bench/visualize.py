from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .generator import PALETTE


def render_labels_rgb(labels: np.ndarray, ink_alpha: np.ndarray | None = None) -> np.ndarray:
    H, W = labels.shape
    out = np.full((H, W, 3), 245, dtype=np.uint8)
    for k, rgb in PALETTE.items():
        if k == 0:
            continue
        m = labels == k
        if np.any(m):
            out[m] = rgb
    if ink_alpha is not None:
        a = (ink_alpha.astype(np.float32) / 255.0)[:, :, None]
        ink_col = np.array([[[22.0, 22.0, 28.0]]], dtype=np.float32)
        out = np.clip(out.astype(np.float32) * (1.0 - a) + ink_col * a, 0, 255).astype(np.uint8)
    return out


def render_error_heatmap(pred: np.ndarray, gt: np.ndarray, ink_alpha: np.ndarray) -> np.ndarray:
    H, W = gt.shape
    out = np.full((H, W, 3), 242, dtype=np.uint8)
    eval_m = ink_alpha < 210
    # Correct foreground: soft mint green
    ok_fg = (pred == gt) & (gt > 0) & eval_m
    out[ok_fg] = (108, 198, 134)
    # Wrong foreground class: vivid crimson
    wrong_fg = (pred != gt) & (gt > 0) & (pred > 0) & eval_m
    out[wrong_fg] = (232, 46, 56)
    # Uncolored foreground (missed / white hole / halo): vivid amber-orange
    uncol_fg = (pred == 0) & (gt > 0) & eval_m
    out[uncol_fg] = (246, 174, 34)
    # Bleed into background: bright magenta
    bleed_bg = (pred > 0) & (gt == 0) & eval_m
    out[bleed_bg] = (212, 42, 212)
    # Overlay faint ink
    ink_m = ink_alpha >= 140
    out[ink_m] = (40, 42, 48)
    return out


def save_contact_sheet(
    out_path: str | Path,
    rows: list[tuple[str, list[np.ndarray]]],
    cell_w: int = 320,
    cell_h: int = 180,
) -> Path:
    """Save labeled multi-row RGB contact sheet."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n_rows = len(rows)
    n_cols = max(len(imgs) for _, imgs in rows)
    pad = 8
    label_w = 175
    W = label_w + n_cols * (cell_w + pad) + pad
    H = n_rows * (cell_h + pad) + pad
    canvas = Image.new("RGB", (W, H), (28, 30, 34))
    draw = ImageDraw.Draw(canvas)

    for r_idx, (title, imgs) in enumerate(rows):
        y0 = pad + r_idx * (cell_h + pad)
        draw.text((10, y0 + cell_h // 2 - 10), title, fill=(235, 238, 245))
        for c_idx, img_arr in enumerate(imgs):
            x0 = label_w + pad + c_idx * (cell_w + pad)
            if img_arr.ndim == 2:
                pil_im = Image.fromarray(img_arr, mode="L").convert("RGB")
            else:
                pil_im = Image.fromarray(img_arr, mode="RGB")
            pil_im = pil_im.resize((cell_w, cell_h), resample=Image.Resampling.BILINEAR)
            canvas.paste(pil_im, (x0, y0))
    canvas.save(out_path)
    return out_path
