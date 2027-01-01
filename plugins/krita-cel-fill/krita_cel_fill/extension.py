from __future__ import annotations

"""Self-contained zero-pip Krita 5.2+/5.3+ animation flat-color & kage-sen plugin.

Requires ZERO pip, ZERO NumPy, and ZERO Pillow — runs directly inside Krita's bundled Python
using the embedded _engine (native C99 ctypes when a C compiler is present, or bit-exact
pure-Python stdlib fallback on compiler-free Windows/macOS/Linux installs).
"""

from dataclasses import dataclass, field
import gc
import math
from typing import Any, Callable

try:
    from ._engine import standalone as _st
except ImportError:
    # Source-tree fallback during development/testing before build_plugins.py sync
    from cel_fill import standalone as _st  # type: ignore[no-redef]

Swatch = _st.Swatch


@dataclass
class KritaPropagationOptions:
    max_gap_px: int = 8
    ink_threshold: int = 96
    absorb_kage_sen: bool = True
    auto_shade_kage: bool = True
    chroma_thresh: int = 42
    output_clean_line_art: bool = False
    cel_shadow_enabled: bool = False
    light_angle_deg: float = -135.0
    shadow_width_px: float = 12.0
    shadow_opacity: float = 0.42
    shadow_tint_hex: str = "#584c7a"
    confidence_threshold: float = 0.65
    only_line_keyframes: bool = True
    max_frames: int = 300
    backend: str = "auto"


@dataclass
class KritaShotSession:
    width: int
    height: int
    frame_times: list[int]
    cache: _st.ShotGraphCache
    result: _st.PropagationResult
    swatches: list[Swatch]
    keyframe_edits: dict[int, dict[int, int]]
    low_conf_frames: list[tuple[int, float, int]] = field(default_factory=list)
    low_conf_regions: dict[int, list[int]] = field(default_factory=dict)
    kage_pixels_total: int = 0
    backend_used: str = "python"
    flats_node_uid: str | None = None
    doc_root_uid: str | None = None
    seed_node_uid: str | None = None
    _jump_cursor: int = 0
    _last_jump_step: tuple[int, int, int] | None = None


_RESERVED_HELPER_NAMES = frozenset({
    "cel fill seeds",
    "cel fill barriers",
    "cel fill flats",
    "cel fill shadows",
    "cel fill clean line art",
})


def bgra_to_line_gray(bgra_bytes: bytes, width: int, height: int) -> bytearray:
    """Convert Krita 8-bit BGRA pixelData buffer to white-composited grayscale line art."""
    expected = width * height * 4
    if len(bgra_bytes) != expected:
        raise ValueError(f"Expected {expected} bytes of 8-bit BGRA pixelData, got {len(bgra_bytes)}")
    rgba = _st.bgra_to_rgba(bgra_bytes)
    return _st.rgba_to_gray_over_white(rgba, width, height)


def rgba_to_krita_bgra(rgba: Any) -> bytes:
    """Convert RGBA bytes or (H, W, 4) buffer to Krita 8-bit BGRA byte buffer."""
    raw = rgba.tobytes() if hasattr(rgba, "tobytes") else bytes(rgba)
    out = bytearray(raw)
    out[0::4], out[2::4] = raw[2::4], raw[0::4]
    return bytes(out)


def propagate_krita_layers(
    line_frames_bgra: list[bytes],
    seed_frames_bgra: dict[int, bytes],
    width: int,
    height: int,
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    absorb_kage_sen: bool = True,
    auto_shade_kage: bool = False,
    chroma_thresh: int = 42,
    barrier_frames_bgra: dict[int, bytes] | None = None,
    backend: str = "auto",
) -> tuple[list[bytes], list[Swatch]]:
    """Pure zero-dep Krita layer propagation kernel (BGRA in -> transparent flat BGRA out)."""
    session = run_krita_propagation(
        line_frames_bgra,
        seed_frames_bgra,
        width,
        height,
        barrier_frames_bgra=barrier_frames_bgra,
        options=KritaPropagationOptions(
            max_gap_px=max_gap_px,
            ink_threshold=ink_threshold,
            absorb_kage_sen=absorb_kage_sen,
            auto_shade_kage=auto_shade_kage,
            chroma_thresh=chroma_thresh,
            backend=backend,
        ),
    )
    out_frames = [
        _st.render_flat_bgra_from_regions(
            session.cache.frames[t].region_map, session.result.region_labels[t], session.swatches, backend=backend
        )
        for t in range(len(session.cache.frames))
    ]
    return out_frames, session.swatches


def run_krita_propagation(
    line_frames_bgra: list[bytes],
    seed_frames_bgra: dict[int, bytes],
    width: int,
    height: int,
    *,
    frame_times: list[int] | None = None,
    barrier_frames_bgra: dict[int, bytes] | None = None,
    held_barrier_frames: set[int] | None = None,
    options: KritaPropagationOptions | None = None,
) -> KritaShotSession:
    """Full zero-dep shot analysis + kage-sen absorption + propagation returning a live session."""
    opts = options or KritaPropagationOptions()
    expected = width * height * 4
    for idx, buf in enumerate(line_frames_bgra):
        if len(buf) != expected:
            raise ValueError(f"Line frame {idx} buffer size {len(buf)} != {expected}")

    barriers: dict[int, bytearray] | None = None
    if barrier_frames_bgra:
        barriers = {}
        for t, bbuf in barrier_frames_bgra.items():
            if len(bbuf) != expected:
                raise ValueError(f"Barrier frame {t} buffer size {len(bbuf)} != {expected}")
            barriers[t] = _st.bgra_to_barrier_mask(bbuf, width, height, backend=opts.backend)

    cache = _st.analyze_shot_bgra(
        line_frames_bgra,
        width,
        height,
        max_gap_px=opts.max_gap_px,
        ink_threshold=opts.ink_threshold,
        chroma_thresh=opts.chroma_thresh,
        absorb_kage_sen=opts.absorb_kage_sen,
        barrier_masks=barriers,
        held_barrier_frames=held_barrier_frames,
        backend=opts.backend,
    )

    palette_map: dict[tuple[int, int, int], int] = {}
    swatches: list[Swatch] = []
    keyframe_edits: dict[int, dict[int, int]] = {}
    for t, raw_seed in sorted(seed_frames_bgra.items()):
        if t < 0 or t >= len(cache.frames):
            continue
        if len(raw_seed) != expected:
            raise ValueError(f"Seed frame {t} buffer size {len(raw_seed)} != {expected}")
        edits = _st.extract_seeds_from_bgra(cache.frames[t], raw_seed, palette_map, swatches, backend=opts.backend)
        if edits:
            keyframe_edits[t] = edits

    if not keyframe_edits:
        raise RuntimeError(
            "No painted seed colors found on 'Cel Fill Seeds' — paint flat color regions on Frame 0 first."
        )

    if opts.absorb_kage_sen and opts.auto_shade_kage and 0 in keyframe_edits:
        keyframe_edits[0], swatches = _st.auto_seed_kage_regions(
            cache.frames[0], keyframe_edits[0], swatches
        )

    # Anchor intentionally unpainted interior cutouts on Frame 0 (e.g. transparent arm/handle gaps)
    # to label 0 when they do not sit on an unresolved kage-sen seam, keeping holes transparent downstream.
    if 0 in keyframe_edits:
        f0 = cache.frames[0]
        ed0 = keyframe_edits[0]
        kbc = f0.kage_border_channels
        for r in range(1, f0.n_regions):
            if r in ed0:
                continue
            if any((r, nb) in kbc for nb in f0.regions[r].neighbors):
                continue
            ed0[r] = 0

    result = _st.propagate_labels(cache, keyframe_edits)
    times = frame_times if frame_times is not None else list(range(len(cache.frames)))
    raw_flagged = result.flagged_regions(opts.confidence_threshold)
    low_conf_regions = {times[t]: list(rids) for t, rids in raw_flagged.items() if t < len(times)}
    raw_low = result.low_confidence_frames(opts.confidence_threshold)
    low_conf = [(times[t], mn, cnt) for t, mn, cnt in raw_low if t < len(times)]
    kage_px = sum(len(f.kage_map) - f.kage_map.count(0) for f in cache.frames if f.kage_map is not None)
    return KritaShotSession(
        width=width,
        height=height,
        frame_times=times,
        cache=cache,
        result=result,
        swatches=swatches,
        keyframe_edits=keyframe_edits,
        low_conf_frames=low_conf,
        low_conf_regions=low_conf_regions,
        kage_pixels_total=kage_px,
        backend_used=_st.active_backend_name(opts.backend),
    )


def _node_uid(node: Any) -> str | None:
    if node is None:
        return None
    uid_fn = getattr(node, "uniqueId", None)
    if callable(uid_fn):
        try:
            u = uid_fn()
            if u is not None:
                return str(u)
        except Exception:
            pass
    return None


def _safe_child_nodes(node: Any) -> list[Any]:
    """Return node.childNodes() and transfer unowned C++ wrappers to Python (fixes Krita 5.3 SIP tile leak)."""
    children = list(node.childNodes())
    try:
        try:
            from PyQt5 import sip as _sip
        except ImportError:
            from PyQt6 import sip as _sip
        for ch in children:
            if not _sip.ispyowned(ch) and getattr(ch, "parent", lambda: None)() is None:
                _sip.transferback(ch)
    except Exception:
        pass
    return children


def _find_node_by_uid(node: Any, uid: str) -> Any | None:
    if node is None or not uid:
        return None
    if _node_uid(node) == uid:
        return node
    for child in _safe_child_nodes(node):
        found = _find_node_by_uid(child, uid)
        if found is not None:
            return found
    return None


def _same_node(a: Any, b: Any) -> bool:
    if a is b:
        return True
    if a is None or b is None:
        return False
    uid_a = getattr(a, "uniqueId", None)
    uid_b = getattr(b, "uniqueId", None)
    if callable(uid_a) and callable(uid_b):
        try:
            ua, ub = uid_a(), uid_b()
            if ua is not None and ub is not None:
                return bool(ua == ub)
        except Exception:
            pass
    try:
        return bool(a == b)
    except Exception:
        return False


def _find_node_index(nodes: list[Any], target: Any) -> int:
    for idx, node in enumerate(nodes):
        if _same_node(node, target):
            return idx
    return -1


def _same_doc(a: Any, b: Any) -> bool:
    if a is b:
        return True
    if a is None or b is None:
        return False
    try:
        if a == b:
            return True
    except Exception:
        pass
    if hasattr(a, "rootNode") and hasattr(b, "rootNode"):
        try:
            ra, rb = a.rootNode(), b.rootNode()
            if ra is not None and rb is not None:
                uid_a = getattr(ra, "uniqueId", None)
                uid_b = getattr(rb, "uniqueId", None)
                if callable(uid_a) and callable(uid_b):
                    ua, ub = uid_a(), uid_b()
                    if ua is not None and ub is not None:
                        return bool(ua == ub)
        except Exception:
            pass
    return False


def _find_direct_child(parent: Any, target_name: str) -> Any | None:
    for child in _safe_child_nodes(parent):
        if child.name() == target_name:
            return child
    return None


def _find_all_nodes_recursive(node: Any, target_name: str, out: list[Any] | None = None) -> list[Any]:
    if out is None:
        out = []
    for child in _safe_child_nodes(node):
        if child.name() == target_name:
            out.append(child)
        _find_all_nodes_recursive(child, target_name, out)
    return out


def _find_scoped_node(parent: Any, root: Any, target_name: str) -> Any | None:
    direct = _find_direct_child(parent, target_name)
    if direct is not None:
        return direct
    in_parent = _find_all_nodes_recursive(parent, target_name)
    if len(in_parent) == 1:
        return in_parent[0]
    if len(in_parent) > 1:
        raise RuntimeError(
            f"Multiple '{target_name}' layers found under group '{parent.name()}'; keep one per character group."
        )
    if not _same_node(parent, root):
        in_root = _find_all_nodes_recursive(root, target_name)
        if len(in_root) == 1:
            return in_root[0]
        if len(in_root) > 1:
            raise RuntimeError(
                f"Multiple '{target_name}' layers exist in this document; place one inside '{parent.name()}'."
            )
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


def _validate_paint_node(node: Any, role: str) -> None:
    if hasattr(node, "type"):
        ntype = str(node.type())
        if ntype != "paintlayer":
            raise RuntimeError(f"{role} '{node.name()}' must be a Paint Layer (got '{ntype}').")
    if hasattr(node, "colorModel") and hasattr(node, "colorDepth"):
        model = str(node.colorModel())
        depth = str(node.colorDepth())
        if model != "RGBA" or depth != "U8":
            raise RuntimeError(
                f"{role} '{node.name()}' must be 8-bit RGBA (got {model}/{depth}). "
                "Convert the layer color space to RGB/Alpha 8-bit integer."
            )


def _get_or_create_animated_layer(
    doc: Any,
    parent: Any,
    name: str,
    ref_node: Any,
    *,
    above_ref: bool = False,
    blending_mode: str | None = None,
    opacity_255: int | None = None,
) -> Any:
    node = _find_direct_child(parent, name)
    if node is None:
        node = doc.createNode(name, "paintlayer")
        siblings = _safe_child_nodes(parent)
        ref_idx = _find_node_index(siblings, ref_node)
        if above_ref:
            after = siblings[ref_idx] if ref_idx >= 0 else None
        else:
            after = siblings[ref_idx - 1] if ref_idx > 0 else None
        # Attach to KisImage tree BEFORE enableAnimation so keyframe channels bind to a live parent.
        parent.addChildNode(node, after)
        if hasattr(doc, "waitForDone"):
            doc.waitForDone()
        if hasattr(node, "enableAnimation"):
            node.enableAnimation()
        if hasattr(doc, "waitForDone"):
            doc.waitForDone()
    else:
        _validate_paint_node(node, f"Output layer '{name}'")
        if hasattr(node, "enableAnimation"):
            node.enableAnimation()
    if blending_mode and hasattr(node, "setBlendingMode"):
        node.setBlendingMode(blending_mode)
    if opacity_255 is not None and hasattr(node, "setOpacity"):
        node.setOpacity(max(0, min(255, int(opacity_255))))
    return node


def ensure_helper_layer(doc: Any, name: str = "Cel Fill Barriers") -> Any:
    """Create a named animated paint layer cleanly below the active line-art layer."""
    _validate_doc_format(doc)
    line_node = doc.activeNode()
    if line_node is None:
        raise RuntimeError("Select your animated line-art layer first.")
    root = doc.rootNode()
    parent_node = line_node.parentNode() if hasattr(line_node, "parentNode") else None
    parent = parent_node if parent_node is not None else root
    existing = _find_direct_child(parent, name)
    if existing is not None:
        if name == "Cel Fill Seeds" and hasattr(existing, "setVisible"):
            existing.setVisible(True)
        if hasattr(doc, "setActiveNode"):
            doc.setActiveNode(existing)
        if hasattr(doc, "refreshProjection"):
            doc.refreshProjection()
        if hasattr(doc, "waitForDone"):
            doc.waitForDone()
        return existing
    layer = _get_or_create_animated_layer(doc, parent, name, line_node, above_ref=False)
    if hasattr(doc, "setActiveNode"):
        doc.setActiveNode(layer)
    doc.refreshProjection()
    if hasattr(doc, "waitForDone"):
        doc.waitForDone()
    return layer


def _write_animated_frames(
    doc: Any,
    target_node: Any,
    frame_times: list[int],
    buffers_bgra: list[bytes],
    W: int,
    H: int,
    add_blank_frame_fn: Callable[[], None] | None,
) -> None:
    if hasattr(target_node, "locked") and target_node.locked():
        raise RuntimeError(f"Output layer '{target_node.name()}' is locked; unlock it before propagating.")
    if hasattr(doc, "setActiveNode"):
        doc.setActiveNode(target_node)
    if hasattr(doc, "activeNode") and not _same_node(doc.activeNode(), target_node):
        raise RuntimeError(f"Could not activate layer '{target_node.name()}' for animation keyframe writing.")
    is_real_krita_node = hasattr(target_node, "uniqueId")
    for offset, frame_t in enumerate(frame_times):
        doc.setCurrentTime(frame_t)
        doc.waitForDone()
        if add_blank_frame_fn is not None and not (
            hasattr(target_node, "hasKeyframeAtTime") and target_node.hasKeyframeAtTime(frame_t)
        ):
            add_blank_frame_fn()
            doc.waitForDone()
            if is_real_krita_node and hasattr(target_node, "hasKeyframeAtTime") and not target_node.hasKeyframeAtTime(frame_t):
                raise RuntimeError(
                    f"Krita did not create a keyframe on '{target_node.name()}' at frame {frame_t}. "
                    "Ensure the canvas window is focused and the layer is visible and unlocked."
                )
        target_node.setPixelData(buffers_bgra[offset], 0, 0, W, H)
    doc.waitForDone()


def _read_node_bgra_at(doc: Any, node: Any, W: int, H: int, frame_t: int) -> bytes:
    """Read 8-bit BGRA frame pixels safely across animated and static Krita paint layers."""
    expected = W * H * 4
    anim_fn = getattr(node, "animated", None)
    if callable(anim_fn):
        if anim_fn():
            pdt = getattr(node, "pixelDataAtTime", None)
            if callable(pdt):
                data = bytes(pdt(0, 0, W, H, frame_t))
                if len(data) == expected:
                    return data
        else:
            # Static non-animated paint layers return empty QByteArray from pixelDataAtTime() in Krita 5.3.
            return bytes(node.pixelData(0, 0, W, H))
    doc.setCurrentTime(frame_t)
    doc.waitForDone()
    return bytes(node.pixelData(0, 0, W, H))


def run_on_document_session(
    doc: Any,
    *,
    options: KritaPropagationOptions | None = None,
    add_blank_frame_fn: Callable[[], None] | None = None,
) -> KritaShotSession:
    """Execute full cel-fill propagation on an active Krita Document and return the cached session."""
    opts = options or KritaPropagationOptions()
    _validate_doc_format(doc)
    line_node = doc.activeNode()
    if line_node is None:
        raise RuntimeError("No active line-art layer selected.")
    if line_node.name().strip().lower() in _RESERVED_HELPER_NAMES:
        raise RuntimeError(
            f"Select your animated line-art layer first (currently active: '{line_node.name()}')."
        )
    _validate_paint_node(line_node, "Line-art layer")

    W, H = int(doc.width()), int(doc.height())
    start_f = int(doc.fullClipRangeStartTime())
    end_f = int(doc.fullClipRangeEndTime())
    if end_f < start_f:
        end_f = start_f
    clip_times = list(range(start_f, end_f + 1))

    if opts.only_line_keyframes and hasattr(line_node, "hasKeyframeAtTime"):
        key_times = [t for t in clip_times if line_node.hasKeyframeAtTime(t)]
        frame_times = key_times if key_times else clip_times
    else:
        frame_times = clip_times

    if opts.max_frames > 0 and len(frame_times) > opts.max_frames:
        raise RuntimeError(
            f"Clip range spans {len(frame_times)} frames (limit {opts.max_frames}). "
            "Trim the animation playback range or enable 'Line Keyframes Only' to preserve holds."
        )

    root = doc.rootNode()
    parent_node = line_node.parentNode() if hasattr(line_node, "parentNode") else None
    parent = parent_node if parent_node is not None else root
    siblings = _safe_child_nodes(parent)

    seed_node = _find_scoped_node(parent, root, "Cel Fill Seeds")
    line_idx = _find_node_index(siblings, line_node)
    if seed_node is None and line_idx >= 0:
        for require_visible in (True, False):
            for ci in range(line_idx - 1, -1, -1):
                cand = siblings[ci]
                cname = cand.name().strip().lower()
                if cname == "background" or cname in _RESERVED_HELPER_NAMES:
                    continue
                if require_visible and hasattr(cand, "visible") and not cand.visible():
                    continue
                if hasattr(cand, "type") and str(cand.type()) != "paintlayer":
                    continue
                seed_node = cand
                break
            if seed_node is not None:
                break
    if seed_node is None:
        raise RuntimeError(
            "Create a transparent flat-color reference layer named 'Cel Fill Seeds' "
            "(or a visible non-Background paint layer directly below the line-art layer)."
        )
    _validate_paint_node(seed_node, "Seed layer")

    barrier_node = _find_scoped_node(parent, root, "Cel Fill Barriers")
    if barrier_node is not None:
        _validate_paint_node(barrier_node, "Barrier layer")

    orig_time = int(doc.currentTime())
    out_node: Any = None
    shadow_node: Any = None
    clean_node: Any = None
    try:
        line_frames: list[bytes] = []
        seed_frames: dict[int, bytes] = {}
        barrier_frames: dict[int, bytes] = {}
        held_barrier_offsets: set[int] = set()
        prev_t = start_f - 1
        for offset, frame_t in enumerate(frame_times):
            line_frames.append(_read_node_bgra_at(doc, line_node, W, H, frame_t))
            has_seed_kf = offset == 0 or (
                hasattr(seed_node, "hasKeyframeAtTime")
                and any(seed_node.hasKeyframeAtTime(ft) for ft in range(prev_t + 1, frame_t + 1))
            )
            if has_seed_kf:
                seed_frames[offset] = _read_node_bgra_at(doc, seed_node, W, H, frame_t)
            if barrier_node is not None:
                has_explicit_bar_kf = offset == 0 or (
                    hasattr(barrier_node, "hasKeyframeAtTime")
                    and any(barrier_node.hasKeyframeAtTime(ft) for ft in range(prev_t + 1, frame_t + 1))
                )
                if has_explicit_bar_kf:
                    bdata = _read_node_bgra_at(doc, barrier_node, W, H, frame_t)
                    if offset > 0 or any(bdata[3::4]):
                        barrier_frames[offset] = bdata
                else:
                    held_barrier_offsets.add(offset)
            prev_t = frame_t

        session = run_krita_propagation(
            line_frames,
            seed_frames,
            W,
            H,
            frame_times=frame_times,
            barrier_frames_bgra=barrier_frames or None,
            held_barrier_frames=held_barrier_offsets or None,
            options=opts,
        )

        flat_buffers = [
            _st.render_flat_bgra_from_regions(
                session.cache.frames[t].region_map, session.result.region_labels[t], session.swatches, backend=opts.backend
            )
            for t in range(len(frame_times))
        ]
        out_node = _get_or_create_animated_layer(doc, parent, "Cel Fill Flats", line_node, above_ref=False)
        _write_animated_frames(doc, out_node, frame_times, flat_buffers, W, H, add_blank_frame_fn)
        # Store only plain string UIDs on session so zero C++ KisNodeSP/Document wrappers leak past doc.close()!
        session.flats_node_uid = _node_uid(out_node)
        session.doc_root_uid = _node_uid(root)
        session.seed_node_uid = _node_uid(seed_node)

        if opts.cel_shadow_enabled:
            rad = math.radians(opts.light_angle_deg)
            lx, ly = math.cos(rad), math.sin(rad)
            shadow_buffers = [
                _st.render_shadow_bgra(
                    _st.compute_cel_shadow(
                        session.result.render_frame(t, backend=opts.backend),
                        W,
                        H,
                        light_x=lx,
                        light_y=ly,
                        width_px=opts.shadow_width_px,
                        backend=opts.backend,
                    ),
                    opts.shadow_tint_hex,
                    backend=opts.backend,
                )
                for t in range(len(frame_times))
            ]
            shadow_node = _get_or_create_animated_layer(
                doc,
                parent,
                "Cel Fill Shadows",
                out_node,
                above_ref=True,
                blending_mode="multiply",
                opacity_255=int(round(max(0.0, min(1.0, opts.shadow_opacity)) * 255.0)),
            )
            _write_animated_frames(doc, shadow_node, frame_times, shadow_buffers, W, H, add_blank_frame_fn)

        if opts.absorb_kage_sen and opts.output_clean_line_art and session.kage_pixels_total > 0:
            ink_buffers = [_st.render_clean_ink_bgra(f.ink_alpha, backend=opts.backend) for f in session.cache.frames]
            clean_node = _get_or_create_animated_layer(
                doc, parent, "Cel Fill Clean Line Art", line_node, above_ref=True
            )
            _write_animated_frames(doc, clean_node, frame_times, ink_buffers, W, H, add_blank_frame_fn)
            if hasattr(line_node, "setVisible"):
                line_node.setVisible(False)

        # Hide Seeds layer after successful Fill shot (layer eye remains available; refills still read it).
        if hasattr(seed_node, "setVisible"):
            seed_node.setVisible(False)
        _set_selection_mask(doc, W, H, None)
    finally:
        if hasattr(doc, "setActiveNode") and line_node is not None:
            doc.setActiveNode(line_node)
        doc.setCurrentTime(orig_time)
        doc.waitForDone()
        doc.refreshProjection()
        doc.waitForDone()
        # Release all local PyQt/SIP C++ Node wrappers immediately so KisTileDataStore never leaks on exit.
        line_node = seed_node = barrier_node = out_node = shadow_node = clean_node = None
        parent = parent_node = root = None
        siblings.clear()
        gc.collect()
    return session


def run_on_document(
    doc: Any,
    *,
    max_gap_px: int = 8,
    absorb_kage_sen: bool = True,
    auto_shade_kage: bool = False,
    cel_shadow_enabled: bool = False,
    add_blank_frame_fn: Callable[[], None] | None = None,
) -> int:
    """Backward-compatible entry point executing propagation on the active Krita Document."""
    session = run_on_document_session(
        doc,
        options=KritaPropagationOptions(
            max_gap_px=max_gap_px,
            absorb_kage_sen=absorb_kage_sen,
            auto_shade_kage=auto_shade_kage,
            cel_shadow_enabled=cel_shadow_enabled,
        ),
        add_blank_frame_fn=add_blank_frame_fn,
    )
    return len(session.frame_times)


def recolor_swatch_on_document(
    doc: Any,
    session: KritaShotSession,
    swatch_id: int,
    new_hex: str,
    *,
    add_blank_frame_fn: Callable[[], None] | None = None,
) -> int:
    """Linked-palette recolor: updates a swatch across EVERY animation frame without re-analyzing."""
    _validate_doc_format(doc)
    if int(doc.width()) != session.width or int(doc.height()) != session.height:
        raise RuntimeError(
            f"Document size ({doc.width()}x{doc.height()}) no longer matches cached session ({session.width}x{session.height}); re-run Propagate."
        )
    root = doc.rootNode()
    cur_root_uid = _node_uid(root)
    if session.doc_root_uid is not None and cur_root_uid != session.doc_root_uid:
        raise RuntimeError("Active document changed since last Propagate; re-run Propagate first.")

    out_node = _find_node_by_uid(root, session.flats_node_uid) if session.flats_node_uid else None
    if out_node is None:
        matches = _find_all_nodes_recursive(root, "Cel Fill Flats")
        if len(matches) == 1:
            out_node = matches[0]
        elif len(matches) > 1:
            raise RuntimeError("Multiple 'Cel Fill Flats' layers found; re-run Propagate on the target character.")
    if out_node is None:
        raise RuntimeError("Layer 'Cel Fill Flats' not found; run Propagate first.")

    target_sw = None
    for sw in session.swatches:
        if sw.id == swatch_id:
            target_sw = sw
            break
    if target_sw is None:
        raise KeyError(f"Swatch id {swatch_id} not found in session")

    prev_hex = target_sw.hex
    target_sw.hex = new_hex
    orig_time = int(doc.currentTime())
    orig_node = doc.activeNode() if hasattr(doc, "activeNode") else None
    try:
        flat_buffers = [
            _st.render_flat_bgra_from_regions(
                session.cache.frames[t].region_map, session.result.region_labels[t], session.swatches, backend=session.backend_used
            )
            for t in range(len(session.frame_times))
        ]
        _write_animated_frames(
            doc, out_node, session.frame_times, flat_buffers, session.width, session.height, add_blank_frame_fn
        )
    except Exception:
        target_sw.hex = prev_hex
        raise
    finally:
        if orig_node is not None and hasattr(doc, "setActiveNode"):
            doc.setActiveNode(orig_node)
        doc.setCurrentTime(orig_time)
        doc.waitForDone()
        doc.refreshProjection()
        doc.waitForDone()
        out_node = orig_node = root = None
        gc.collect()
    return len(session.frame_times)


def _set_selection_mask(doc: Any, width: int, height: int, mask_bytes: bytes | None) -> bool:
    """Apply or clear a non-destructive Krita Selection (marching ants) around flagged regions."""
    if not hasattr(doc, "setSelection"):
        return False
    sel: Any = None
    try:
        if mask_bytes is None:
            try:
                from krita import Selection as _Selection  # type: ignore[import-not-found]
                sel = _Selection()
                if hasattr(sel, "clear"):
                    sel.clear()
                doc.setSelection(sel)
            except Exception:
                try:
                    doc.setSelection(None)
                except Exception:
                    return False
            return True
        try:
            from krita import Selection as _Selection  # type: ignore[import-not-found]
            sel = _Selection()
        except ImportError:
            sel_factory = getattr(doc, "createSelection", None)
            if callable(sel_factory):
                sel = sel_factory()
            else:
                return False
        if sel is None or not hasattr(sel, "setPixelData"):
            return False
        sel.setPixelData(mask_bytes, 0, 0, width, height)
        doc.setSelection(sel)
        return True
    except Exception:
        return False
    finally:
        sel = None
        gc.collect()


def _ordered_flag_steps(session: KritaShotSession) -> list[tuple[int, float, int, int, int | None]]:
    """Flatten flagged regions into one-flag-per-click steps ordered by worst frame, then worst conf & area."""
    steps: list[tuple[int, float, int, int, int | None]] = []
    for frame_t, min_c, cnt in session.low_conf_frames:
        rids = list(session.low_conf_regions.get(frame_t, []))
        if not rids:
            steps.append((frame_t, min_c, cnt, 1, None))
            continue
        if frame_t in session.frame_times:
            f_idx = session.frame_times.index(frame_t)
            if 0 <= f_idx < len(session.cache.frames):
                fr = session.cache.frames[f_idx]
                rc = session.result.region_conf[f_idx]
                rids.sort(key=lambda rid: (float(rc[rid]), -int(fr.regions[rid].area), int(rid)))
        total = len(rids)
        for s_idx, rid in enumerate(rids, start=1):
            steps.append((frame_t, min_c, total, s_idx, int(rid)))
    return steps


def jump_to_next_uncertain_frame(doc: Any, session: KritaShotSession) -> tuple[int, float, int] | None:
    """Step one flagged region at a time, snapping Krita's playhead and marching-ants selection to that region."""
    steps = _ordered_flag_steps(session)
    if not steps:
        return None
    frame_t, min_c, total, step_idx, rid = steps[session._jump_cursor % len(steps)]
    session._jump_cursor = (session._jump_cursor + 1) % len(steps)
    session._last_jump_step = (step_idx, total, rid if rid is not None else -1)
    doc.setCurrentTime(frame_t)
    if hasattr(doc, "waitForDone"):
        doc.waitForDone()
    if rid is not None and frame_t in session.frame_times:
        f_idx = session.frame_times.index(frame_t)
        if 0 <= f_idx < len(session.cache.frames):
            rm = session.cache.frames[f_idx].region_map
            mask = bytes(255 if rm[i] == rid else 0 for i in range(session.width * session.height))
            _set_selection_mask(doc, session.width, session.height, mask)
    if hasattr(doc, "waitForDone"):
        doc.waitForDone()
    if hasattr(doc, "refreshProjection"):
        doc.refreshProjection()
    return (frame_t, min_c, total)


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
            "Cel Fill: Fill Shot",
            "tools/scripts",
        )
        action.triggered.connect(self._on_trigger)

    def _show_message(self, title: str, text: str, is_error: bool = False) -> None:
        QMessageBox = None
        try:
            from PyQt5.QtWidgets import QMessageBox
        except ImportError:
            try:
                from PyQt6.QtWidgets import QMessageBox
            except ImportError:
                return
        if is_error:
            QMessageBox.warning(None, title, text)
        else:
            QMessageBox.information(None, title, text)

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
            session = run_on_document_session(doc, add_blank_frame_fn=add_fn)
            n_f = len(session.frame_times)
            msg = f"Filled {n_f} frame" if n_f == 1 else f"Filled {n_f} frames"
            if session.low_conf_frames:
                msg += f" · {len(session.low_conf_frames)} to check"
            self._show_message("Cel Fill", msg)
        except Exception as exc:
            self._show_message("Cel Fill Error", str(exc), is_error=True)
