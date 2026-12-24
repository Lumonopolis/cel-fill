from __future__ import annotations

"""Thin Krita 5.x Python plugin wrapping cel_fill.

Workflow inside Krita (8-bit RGBA documents):
  1. Keep animated line-art frames on the active Paint Layer (may live inside a Group Layer).
  2. Paint flat color seeds on Keyframe 0 (and optional correction keyframes) on a Paint Layer
     named "Cel Fill Seeds" (or a non-Background paint layer directly below the line-art layer).
  3. Run Tools -> Scripts -> Cel Fill: Propagate Flat Colors.
  4. Crisp transparent flat-color keyframes are written onto a "Cel Fill Flats" animated
     paint layer directly underneath the line-art layer in the same parent group.
"""

from typing import Any, Callable

import numpy as np

from cel_fill.core import analyze_shot, propagate_labels
from cel_fill.exporters import Swatch, rasterize_flat_rgba


def bgra_to_line_gray(bgra_bytes: bytes, width: int, height: int) -> np.ndarray:
    """Convert Krita 8-bit BGRA pixelData buffer to white-composited grayscale line art."""
    expected = width * height * 4
    if len(bgra_bytes) != expected:
        raise ValueError(f"Expected {expected} bytes of 8-bit BGRA pixelData, got {len(bgra_bytes)}")
    arr = np.frombuffer(bgra_bytes, dtype=np.uint8).reshape((height, width, 4))
    alpha = arr[:, :, 3].astype(np.float32) / 255.0
    lum = 0.114 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.299 * arr[:, :, 2]
    gray = lum * alpha + 255.0 * (1.0 - alpha)
    return np.clip(np.round(gray), 0, 255).astype(np.uint8)


def rgba_to_krita_bgra(rgba: np.ndarray) -> bytes:
    """Convert RGBA uint8 array (H, W, 4) to Krita 8-bit BGRA byte buffer."""
    bgra = rgba[:, :, [2, 1, 0, 3]]
    return np.ascontiguousarray(bgra, dtype=np.uint8).tobytes()


def propagate_krita_layers(
    line_frames_bgra: list[bytes],
    seed_frames_bgra: dict[int, bytes],
    width: int,
    height: int,
    *,
    max_gap_px: int = 8,
) -> tuple[list[bytes], list[Swatch]]:
    """Pure testable Krita layer propagation kernel (BGRA in -> transparent flat BGRA out)."""
    grays = [bgra_to_line_gray(buf, width, height) for buf in line_frames_bgra]
    cache = analyze_shot(grays, max_gap_px=max_gap_px)

    palette_map: dict[tuple[int, int, int], int] = {}
    swatches: list[Swatch] = []
    keyframe_edits: dict[int, dict[int, int]] = {}
    expected = width * height * 4

    for t, raw_seed in sorted(seed_frames_bgra.items()):
        if t < 0 or t >= len(cache.frames):
            continue
        if len(raw_seed) != expected:
            raise ValueError(f"Seed frame {t} buffer size {len(raw_seed)} != {expected}")
        bgra = np.frombuffer(raw_seed, dtype=np.uint8).reshape((height, width, 4))
        alpha = bgra[:, :, 3]
        rm = cache.frames[t].region_map
        edits: dict[int, int] = {}
        for r in range(1, cache.frames[t].n_regions):
            m = (rm == r) & (alpha >= 128)
            if not np.any(m):
                continue
            bgr = bgra[m, :3]
            q = (bgr & 0xFC).astype(np.int32)
            packed = (q[:, 2] << 16) | (q[:, 1] << 8) | q[:, 0]
            uniq, cnt = np.unique(packed, return_counts=True)
            top_q = int(uniq[int(np.argmax(cnt))])
            med = np.median(bgr[packed == top_q], axis=0).astype(np.int32)
            q_key = ((top_q >> 16) & 255, (top_q >> 8) & 255, top_q & 255)
            rgb = (int(med[2]), int(med[1]), int(med[0]))
            if q_key not in palette_map:
                new_id = len(swatches) + 1
                palette_map[q_key] = new_id
                swatches.append(
                    Swatch(id=new_id, name=f"Color {new_id}", hex=f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}")
                )
            edits[r] = palette_map[q_key]
        if edits:
            keyframe_edits[t] = edits

    result = propagate_labels(cache, keyframe_edits)
    out_frames: list[bytes] = []
    for t in range(len(cache.frames)):
        flat_rgba = rasterize_flat_rgba(result.render_frame(t), swatches)
        out_frames.append(rgba_to_krita_bgra(flat_rgba))
    return out_frames, swatches


def _find_node_recursive(node: Any, target_name: str) -> Any | None:
    for child in node.childNodes():
        if child.name() == target_name:
            return child
        found = _find_node_recursive(child, target_name)
        if found is not None:
            return found
    return None


def _validate_doc_format(doc: Any) -> None:
    if hasattr(doc, "colorModel") and hasattr(doc, "colorDepth"):
        model = str(doc.colorModel())
        depth = str(doc.colorDepth())
        if model != "RGBA" or depth != "U8":
            raise RuntimeError(
                f"cel-fill requires an 8-bit RGBA document (got {model}/{depth}). "
                "Convert via Image -> Convert Image Color Space -> RGB/Alpha 8-bit integer."
            )


def run_on_document(
    doc: Any,
    *,
    max_gap_px: int = 8,
    add_blank_frame_fn: Callable[[], None] | None = None,
) -> int:
    """Execute cel-fill propagation on an active Krita Document (or compatible test double)."""
    _validate_doc_format(doc)
    line_node = doc.activeNode()
    if line_node is None:
        raise RuntimeError("No active line-art layer selected.")

    W, H = int(doc.width()), int(doc.height())
    start_f = int(doc.fullClipRangeStartTime())
    end_f = int(doc.fullClipRangeEndTime())
    if end_f < start_f:
        end_f = start_f

    root = doc.rootNode()
    parent = line_node.parentNode() if hasattr(line_node, "parentNode") and line_node.parentNode() is not None else root
    siblings = list(parent.childNodes())

    seed_node = _find_node_recursive(root, "Cel Fill Seeds")
    if seed_node is None and line_node in siblings:
        idx = siblings.index(line_node)
        if idx > 0:
            cand = siblings[idx - 1]
            # Never silently treat Krita's default opaque white Background layer as flat seeds
            if cand.name().strip().lower() != "background":
                seed_node = cand
    if seed_node is None:
        raise RuntimeError(
            "Create a transparent flat-color reference layer named 'Cel Fill Seeds' "
            "(or a non-Background paint layer directly below the line-art layer)."
        )

    orig_time = int(doc.currentTime())
    try:
        line_frames: list[bytes] = []
        seed_frames: dict[int, bytes] = {}
        for offset, frame_t in enumerate(range(start_f, end_f + 1)):
            doc.setCurrentTime(frame_t)
            doc.waitForDone()
            line_frames.append(bytes(line_node.pixelData(0, 0, W, H)))
            if offset == 0 or (hasattr(seed_node, "hasKeyframeAtTime") and seed_node.hasKeyframeAtTime(frame_t)):
                seed_frames[offset] = bytes(seed_node.pixelData(0, 0, W, H))

        out_frames, _swatches = propagate_krita_layers(line_frames, seed_frames, W, H, max_gap_px=max_gap_px)

        out_node = _find_node_recursive(parent, "Cel Fill Flats")
        if out_node is None:
            out_node = doc.createNode("Cel Fill Flats", "paintlayer")
            out_node.enableAnimation()
            siblings = list(parent.childNodes())
            below = siblings[siblings.index(line_node) - 1] if (line_node in siblings and siblings.index(line_node) > 0) else None
            parent.addChildNode(out_node, below)

        # Select out_node so Krita's add_blank_frame action allocates distinct animation keyframes!
        if hasattr(doc, "setActiveNode"):
            doc.setActiveNode(out_node)
        for offset, frame_t in enumerate(range(start_f, end_f + 1)):
            doc.setCurrentTime(frame_t)
            doc.waitForDone()
            if add_blank_frame_fn is not None and not (hasattr(out_node, "hasKeyframeAtTime") and out_node.hasKeyframeAtTime(frame_t)):
                add_blank_frame_fn()
                doc.waitForDone()
            out_node.setPixelData(out_frames[offset], 0, 0, W, H)

        if hasattr(doc, "setActiveNode"):
            doc.setActiveNode(line_node)
    finally:
        doc.setCurrentTime(orig_time)
        doc.refreshProjection()
    return len(out_frames)


try:
    from krita import Extension as _KritaExtensionBase
except ImportError:
    class _KritaExtensionBase:  # type: ignore[no-redef]
        def __init__(self, parent: Any = None) -> None:
            self._parent = parent


class CelFillExtension(_KritaExtensionBase):
    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)

    def setup(self) -> None:
        pass

    def createActions(self, window: Any) -> None:
        action = window.createAction(
            "cel_fill_propagate",
            "Cel Fill: Propagate Flat Colors",
            "tools/scripts",
        )
        action.triggered.connect(self._on_trigger)

    def _show_message(self, title: str, text: str, is_error: bool = False) -> None:
        try:
            from PyQt5.QtWidgets import QMessageBox

            if is_error:
                QMessageBox.warning(None, title, text)
            else:
                QMessageBox.information(None, title, text)
        except ImportError:
            pass

    def _on_trigger(self) -> None:
        from krita import Krita

        app = Krita.instance()
        doc = app.activeDocument()
        if doc is None:
            self._show_message("Cel Fill", "Open an animated 8-bit RGBA document first.", is_error=True)
            return

        add_frame_action = app.action("add_blank_frame")
        add_fn = add_frame_action.trigger if add_frame_action is not None else None
        try:
            n_frames = run_on_document(doc, max_gap_px=8, add_blank_frame_fn=add_fn)
            self._show_message("Cel Fill", f"Propagated flat colors across {n_frames} frames onto 'Cel Fill Flats'.")
        except Exception as exc:
            self._show_message("Cel Fill Error", str(exc), is_error=True)
