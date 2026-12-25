from __future__ import annotations

import io
import json
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "python"))
sys.path.insert(0, str(PROJECT_ROOT / "plugins" / "krita-cel-fill"))

from cel_fill import (
    analyze_shot,
    compute_cel_shadow,
    propagate_labels,
    rasterize_barrier_strokes,
    update_frame_in_shot,
)
from cel_fill.exporters import (
    CelShadowOptions,
    Swatch,
    export_color_mattes_zip,
    export_flat_png_sequence_zip,
    export_layered_ora,
    export_layered_psd,
    export_psd_sequence_zip,
    export_spritesheet_zip,
    rasterize_composited_rgba,
    rasterize_flat_rgba,
)
from cel_fill.__main__ import main as cli_main
from krita_cel_fill.extension import rgba_to_krita_bgra, run_on_document  # type: ignore[import-not-found]


def _make_two_box_shot(W: int = 160, H: int = 120, T: int = 4) -> list[np.ndarray]:
    frames: list[np.ndarray] = []
    for t in range(T):
        img = Image.new("L", (W, H), 255)
        dr = ImageDraw.Draw(img)
        ox = t * 6
        dr.rectangle([20 + ox, 20, 68 + ox, 92], outline=12, width=3)
        dr.rectangle([82 + ox, 32, 124 + ox, 86], outline=12, width=3)
        # Deliberate 4px gap on top of left box
        dr.rectangle([42 + ox, 19, 46 + ox, 23], fill=255)
        frames.append(np.asarray(img, dtype=np.uint8))
    return frames


def _assert_valid_png_bytes(data: bytes, expected_size: tuple[int, int] | None = None) -> np.ndarray:
    img = Image.open(io.BytesIO(data))
    img.verify()
    img2 = Image.open(io.BytesIO(data)).convert("RGBA")
    if expected_size is not None:
        assert img2.size == expected_size, f"expected {expected_size}, got {img2.size}"
    return np.asarray(img2, dtype=np.uint8)


def _validate_all_four_artifacts(
    flat_zip_bytes: bytes,
    mattes_zip_bytes: bytes,
    ora_bytes: bytes,
    sprite_zip_bytes: bytes,
    W: int,
    H: int,
    T: int,
) -> None:
    # 1. Transparent flat PNG sequence ZIP
    with zipfile.ZipFile(io.BytesIO(flat_zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "palette.json" in names
        for t in range(T):
            fn = f"flat_{t + 1:04d}.png"
            assert fn in names
            rgba = _assert_valid_png_bytes(zf.read(fn), (W, H))
            # Exterior corner must be transparent alpha=0
            assert int(rgba[2, 2, 3]) == 0
            # Left box interior must be opaque red (#e04040)
            assert int(rgba[55, 44 + t * 6, 3]) == 255
            assert int(rgba[55, 44 + t * 6, 0]) == 0xE0
            # Right box interior must be opaque blue (#3070d0)
            assert int(rgba[55, 102 + t * 6, 2]) == 0xD0

    # 2. Per-color alpha-matte PNG sequence ZIP
    with zipfile.ZipFile(io.BytesIO(mattes_zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "mattes/palette.json" in names
        assert "mattes/1_crimson/matte_0001.png" in names
        assert "mattes/2_cobalt/matte_0004.png" in names
        m1 = _assert_valid_png_bytes(zf.read("mattes/1_crimson/matte_0001.png"), (W, H))
        assert int(m1[55, 44, 3]) == 255
        assert int(m1[55, 102, 3]) == 0

    # 3. OpenRaster (.ora) spec compliance
    with zipfile.ZipFile(io.BytesIO(ora_bytes), "r") as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype", "OpenRaster requires entry 0 == mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED, "OpenRaster mimetype must be uncompressed"
        assert zf.read("mimetype") == b"image/openraster"
        stack = ET.fromstring(zf.read("stack.xml"))
        assert int(stack.attrib["w"]) == W and int(stack.attrib["h"]) == H
        layer_srcs = [el.attrib["src"] for el in stack.findall(".//layer")]
        assert "data/lineart.png" in layer_srcs
        assert len(layer_srcs) >= 3
        for src in layer_srcs:
            _assert_valid_png_bytes(zf.read(src), (W, H))
        _assert_valid_png_bytes(zf.read("mergedimage.png"), (W, H))
        thumb = _assert_valid_png_bytes(zf.read("Thumbnails/thumbnail.png"))
        assert max(thumb.shape[0], thumb.shape[1]) <= 256

    # 4. Spritesheet PNG + JSON manifest
    with zipfile.ZipFile(io.BytesIO(sprite_zip_bytes), "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["schema"] == "cel-fill-spritesheet/v1"
        assert manifest["frameWidth"] == W and manifest["frameHeight"] == H
        assert len(manifest["frames"]) == T
        _assert_valid_png_bytes(zf.read("spritesheet.png"), (manifest["sheetWidth"], manifest["sheetHeight"]))


def test_python_and_typescript_exporters_all_valid():
    W, H, T = 160, 120, 4
    frames = _make_two_box_shot(W, H, T)
    cache = analyze_shot(frames, max_gap_px=8)
    r_left = int(cache.frames[0].region_map[55, 44])
    r_right = int(cache.frames[0].region_map[55, 102])
    assert r_left > 0 and r_right > 0 and r_left != r_right

    edits = {0: {r_left: 1, r_right: 2}}
    res = propagate_labels(cache, edits)
    swatches = [Swatch(1, "Crimson", "#e04040"), Swatch(2, "Cobalt", "#3070d0")]

    # Validate Python exporters
    _validate_all_four_artifacts(
        export_flat_png_sequence_zip(cache, res, swatches),
        export_color_mattes_zip(cache, res, swatches),
        export_layered_ora(cache, res, swatches, frame_idx=0),
        export_spritesheet_zip(cache, res, swatches, fps=12),
        W, H, T,
    )

    # Validate TypeScript zero-dep exporters (with WASM backend!)
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        frames_path = td_p / "frames.bin"
        frames_path.write_bytes(np.ascontiguousarray(np.stack(frames, axis=0), dtype=np.uint8).tobytes())
        cfg = {
            "width": W,
            "height": H,
            "nFrames": T,
            "framesPath": str(frames_path),
            "edits": {"0": {str(r_left): 1, str(r_right): 2}},
            "palette": [{"id": s.id, "name": s.name, "hex": s.hex} for s in swatches],
            "outDir": str(td_p),
        }
        cfg_path = td_p / "cfg.json"
        cfg_path.write_text(json.dumps(cfg))
        cli = PROJECT_ROOT / "packages" / "cel-fill-core" / "tests" / "export_cli.ts"
        subprocess.run(["node", "--experimental-strip-types", str(cli), str(cfg_path)], check=True)

        _validate_all_four_artifacts(
            (td_p / "flat_ts.zip").read_bytes(),
            (td_p / "mattes_ts.zip").read_bytes(),
            (td_p / "frame0_ts.ora").read_bytes(),
            (td_p / "spritesheet_ts.zip").read_bytes(),
            W, H, T,
        )


def test_python_cli_end_to_end():
    W, H, T = 160, 120, 4
    frames = _make_two_box_shot(W, H, T)
    cache = analyze_shot(frames, max_gap_px=8)
    r_left = int(cache.frames[0].region_map[55, 44])
    r_right = int(cache.frames[0].region_map[55, 102])
    res0 = propagate_labels(cache, {0: {r_left: 1, r_right: 2}})
    seed_rgba = rasterize_flat_rgba(res0.render_frame(0), [Swatch(1, "Crimson", "#e04040"), Swatch(2, "Cobalt", "#3070d0")])
    # Inject minor ±1 RGB drift into seed to prove 6-bit quantization does not spawn duplicate swatches
    seed_rgba[55, 44, 0] = 0xE1

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        fdir = td_p / "frames"
        fdir.mkdir()
        # Non-padded names (f_1, f_2, f_9, f_10) to prove natural numeric sorting!
        nums = [1, 2, 9, 10]
        for num, g in zip(nums, frames):
            Image.fromarray(g, mode="L").save(fdir / f"f_{num}.png")
        seed_path = td_p / "seed0.png"
        Image.fromarray(seed_rgba, mode="RGBA").save(seed_path)
        out_zip = td_p / "out.zip"
        rc = cli_main([str(fdir), "--seed", str(seed_path), "--out", str(out_zip), "--format", "png-zip"])
        assert rc == 0 and out_zip.exists()
        with zipfile.ZipFile(out_zip, "r") as zf:
            pal = json.loads(zf.read("palette.json").decode("utf-8"))
            assert len(pal["palette"]) == 2, f"Quantization failed: got {pal['palette']}"
            rgba3 = _assert_valid_png_bytes(zf.read("flat_0004.png"), (W, H))
            assert int(rgba3[55, 44 + 18, 0]) in (0xE0, 0xE1)
            assert int(rgba3[55, 102 + 18, 2]) == 0xD0

        # Mismatched seed dimensions must fail cleanly with rc == 2
        bad_seed = td_p / "bad_seed.png"
        Image.new("RGBA", (W + 10, H), (0, 0, 0, 0)).save(bad_seed)
        assert cli_main([str(fdir), "--seed", str(bad_seed), "--out", str(td_p / "bad.zip")]) == 2


class _MockKritaNode:
    def __init__(self, name: str, W: int, H: int, frames: dict[int, bytes] | None = None):
        self._name = name
        self.W = W
        self.H = H
        self.frames: dict[int, bytes] = dict(frames or {})
        self.animated = False
        self.children: list[_MockKritaNode] = []
        self._parent: _MockKritaNode | None = None
        self._doc: _MockKritaDoc | None = None

    def name(self) -> str:
        return self._name

    def parentNode(self) -> _MockKritaNode | None:
        return self._parent

    def enableAnimation(self) -> None:
        self.animated = True

    def childNodes(self) -> list[_MockKritaNode]:
        return list(self.children)

    def addChildNode(self, node: _MockKritaNode, above: _MockKritaNode | None) -> None:
        node._doc = self._doc
        node._parent = self
        if above is None:
            self.children.insert(0, node)
        else:
            idx = self.children.index(above) + 1
            self.children.insert(idx, node)

    def hasKeyframeAtTime(self, t: int) -> bool:
        return t in self.frames

    def pixelData(self, x: int, y: int, w: int, h: int) -> bytes:
        assert self._doc is not None
        t = self._doc.time
        return self.frames.get(t, bytes(w * h * 4))

    def setPixelData(self, data: bytes, x: int, y: int, w: int, h: int) -> None:
        assert self._doc is not None
        self.frames[self._doc.time] = bytes(data)


class _MockKritaDoc:
    def __init__(self, W: int, H: int, n_frames: int, color_model: str = "RGBA", color_depth: str = "U8"):
        self._W = W
        self._H = H
        self._n = n_frames
        self._model = color_model
        self._depth = color_depth
        self.time = 0
        self.refreshed = False
        self._root = _MockKritaNode("root", W, H)
        self._root._doc = self
        self._active: _MockKritaNode | None = None

    def width(self) -> int: return self._W
    def height(self) -> int: return self._H
    def colorModel(self) -> str: return self._model
    def colorDepth(self) -> str: return self._depth
    def fullClipRangeStartTime(self) -> int: return 0
    def fullClipRangeEndTime(self) -> int: return self._n - 1
    def currentTime(self) -> int: return self.time
    def setCurrentTime(self, t: int) -> None: self.time = t
    def waitForDone(self) -> None: pass
    def refreshProjection(self) -> None: self.refreshed = True
    def rootNode(self) -> _MockKritaNode: return self._root
    def activeNode(self) -> _MockKritaNode | None: return self._active
    def setActiveNode(self, node: _MockKritaNode) -> None: self._active = node

    def createNode(self, name: str, node_type: str) -> _MockKritaNode:
        assert node_type == "paintlayer"
        n = _MockKritaNode(name, self._W, self._H)
        n._doc = self
        return n


def test_krita_plugin_document_flow_and_safety():
    W, H, T = 160, 120, 4
    frames = _make_two_box_shot(W, H, T)
    cache = analyze_shot(frames, max_gap_px=8)
    r_left = int(cache.frames[0].region_map[55, 44])
    r_right = int(cache.frames[0].region_map[55, 102])
    res0 = propagate_labels(cache, {0: {r_left: 1, r_right: 2}})
    seed_rgba = rasterize_flat_rgba(res0.render_frame(0), [Swatch(1, "Crimson", "#e04040"), Swatch(2, "Cobalt", "#3070d0")])

    line_bgra_frames = {}
    for t, g in enumerate(frames):
        ink_a = (255 - g).astype(np.uint8)
        rgba = np.zeros((H, W, 4), dtype=np.uint8)
        rgba[:, :, 3] = ink_a
        line_bgra_frames[t] = rgba_to_krita_bgra(rgba)

    # 1. Group Layer nesting + keyframe allocation hook + active node restoration
    doc = _MockKritaDoc(W, H, T)
    bg_node = _MockKritaNode("Background", W, H, {0: bytes([255] * W * H * 4)})
    group = _MockKritaNode("Character Group", W, H)
    seed_node = _MockKritaNode("Cel Fill Seeds", W, H, {0: rgba_to_krita_bgra(seed_rgba)})
    line_node = _MockKritaNode("Line Art", W, H, line_bgra_frames)
    doc.rootNode().addChildNode(bg_node, None)
    doc.rootNode().addChildNode(group, bg_node)
    group.addChildNode(seed_node, None)
    group.addChildNode(line_node, seed_node)
    doc._active = line_node

    blank_frames_created: list[int] = []
    n_written = run_on_document(doc, max_gap_px=8, add_blank_frame_fn=lambda: blank_frames_created.append(doc.currentTime()))
    assert n_written == T
    assert blank_frames_created == [0, 1, 2, 3], f"Expected blank frame created per frame, got {blank_frames_created}"
    assert doc.refreshed is True
    assert doc.activeNode() is line_node
    assert doc.currentTime() == 0

    group_names = [c.name() for c in group.childNodes()]
    assert "Cel Fill Flats" in group_names
    assert group_names.index("Cel Fill Flats") < group_names.index("Line Art")

    flats = [c for c in group.childNodes() if c.name() == "Cel Fill Flats"][0]
    assert flats.animated is True
    f3 = np.frombuffer(flats.frames[3], dtype=np.uint8).reshape((H, W, 4))
    assert tuple(int(v) for v in f3[55, 44 + 18]) == (0x40, 0x40, 0xE0, 255)
    assert tuple(int(v) for v in f3[55, 102 + 18]) == (0xD0, 0x70, 0x30, 255)
    assert int(f3[2, 2, 3]) == 0

    # 2. Reject 16-bit documents cleanly instead of crashing/garbling BGRA reshape
    doc16 = _MockKritaDoc(W, H, T, color_model="RGBA", color_depth="U16")
    doc16._active = line_node
    try:
        run_on_document(doc16)
        raise AssertionError("Expected RuntimeError on U16 document")
    except RuntimeError as exc:
        assert "8-bit RGBA" in str(exc)

    # 3. Never silently treat Krita's default white Background layer as seeds!
    doc_bg_only = _MockKritaDoc(W, H, T)
    doc_bg_only.rootNode().addChildNode(bg_node, None)
    doc_bg_only.rootNode().addChildNode(line_node, bg_node)
    doc_bg_only._active = line_node
    try:
        run_on_document(doc_bg_only)
        raise AssertionError("Expected RuntimeError when only Background layer is below line art")
    except RuntimeError as exc:
        assert "Cel Fill Seeds" in str(exc)


def _packbits_decode(data: bytes, expected_len: int) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        i += 1
        if b < 128:
            cnt = b + 1
            out.extend(data[i : i + cnt])
            i += cnt
        elif b > 128:
            cnt = 257 - b
            out.extend([data[i]] * cnt)
            i += 1
    assert len(out) == expected_len, f"PackBits decoded {len(out)} bytes, expected {expected_len}"
    return bytes(out)


def _strict_parse_psd_v1(psd: bytes) -> dict:
    """Strict independent Adobe PSD v1 binary spec validator (consumes every byte to EOF)."""
    pos = 0
    sig, ver, resv, ch, H, W, depth, mode = struct.unpack_from(">4sH6sHIIHH", psd, pos)
    pos += 26
    assert sig == b"8BPS" and ver == 1 and resv == b"\x00" * 6
    assert ch == 4 and depth == 8 and mode == 3

    (cm_len,) = struct.unpack_from(">I", psd, pos)
    pos += 4 + cm_len
    (res_len,) = struct.unpack_from(">I", psd, pos)
    pos += 4
    res_end = pos + res_len
    found_03ed = False
    while pos < res_end:
        rsig = psd[pos : pos + 4]
        assert rsig == b"8BIM"
        rid = struct.unpack_from(">H", psd, pos + 4)[0]
        nlen = psd[pos + 6]
        npad = 1 + nlen + ((1 + nlen) % 2)
        dlen = struct.unpack_from(">I", psd, pos + 6 + npad)[0]
        pos += 6 + npad + 4 + dlen + (dlen % 2)
        if rid == 0x03ED:
            found_03ed = True
    assert pos == res_end and found_03ed

    (lm_len,) = struct.unpack_from(">I", psd, pos)
    pos += 4
    lm_end = pos + lm_len
    (li_len,) = struct.unpack_from(">I", psd, pos)
    pos += 4
    assert li_len % 2 == 0, "Layer Info length must be even per PSD spec"
    li_end = pos + li_len
    (layer_count_signed,) = struct.unpack_from(">h", psd, pos)
    pos += 2
    assert layer_count_signed < 0, "Negative layerCount required to declare alpha transparency"
    n_layers = -layer_count_signed

    parsed_layers = []
    for _ in range(n_layers):
        top, left, bottom, right, nch = struct.unpack_from(">iiiiH", psd, pos)
        pos += 18
        assert nch == 4
        ch_info = []
        for _c in range(nch):
            cid, clen = struct.unpack_from(">hI", psd, pos)
            pos += 6
            ch_info.append((cid, clen))
        bsig = psd[pos : pos + 4]
        bkey = psd[pos + 4 : pos + 8]
        op, clip, flags, filler = struct.unpack_from(">BBBB", psd, pos + 8)
        assert bsig == b"8BIM" and clip == 0 and flags == 0x00 and filler == 0
        pos += 12
        (extra_len,) = struct.unpack_from(">I", psd, pos)
        pos += 4
        extra_end = pos + extra_len
        (mask_len,) = struct.unpack_from(">I", psd, pos)
        pos += 4 + mask_len
        (ranges_len,) = struct.unpack_from(">I", psd, pos)
        pos += 4 + ranges_len
        plen = psd[pos]
        pascal_name = psd[pos + 1 : pos + 1 + plen].decode("ascii")
        p_total = 1 + plen
        p_total += (4 - (p_total % 4)) % 4
        pos += p_total
        luni_name = None
        while pos < extra_end:
            asig = psd[pos : pos + 4]
            akey = psd[pos + 4 : pos + 8]
            alen = struct.unpack_from(">I", psd, pos + 8)[0]
            assert asig == b"8BIM"
            adata = psd[pos + 12 : pos + 12 + alen]
            if akey == b"luni":
                cu = struct.unpack_from(">I", adata, 0)[0]
                luni_name = adata[4 : 4 + cu * 2].decode("utf-16-be")
            pos += 12 + alen + (alen % 2)
        assert pos == extra_end
        parsed_layers.append({
            "rect": (top, left, bottom, right),
            "channels": ch_info,
            "blend": bkey.decode("ascii"),
            "opacity": op,
            "flags": flags,
            "pascal_name": pascal_name,
            "unicode_name": luni_name,
        })

    # Validate PackBits RLE decode of every layer channel
    for lyr in parsed_layers:
        top, left, bottom, right = lyr["rect"]
        bw, bh = right - left, bottom - top
        for _cid, clen in lyr["channels"]:
            cdata = psd[pos : pos + clen]
            pos += clen
            (comp,) = struct.unpack_from(">H", cdata, 0)
            if bw == 0 or bh == 0:
                assert comp == 0 and clen == 2
            else:
                assert comp == 1
                row_lens = struct.unpack_from(f">{bh}H", cdata, 2)
                off = 2 + 2 * bh
                for rl in row_lens:
                    _packbits_decode(cdata[off : off + rl], bw)
                    off += rl
                assert off == clen

    if pos < li_end:
        assert li_end - pos == 1 and psd[pos] == 0
        pos = li_end
    (glm_len,) = struct.unpack_from(">I", psd, pos)
    pos += 4 + glm_len
    assert pos == lm_end

    # Decode merged composite RGBA and assert EOF
    (m_comp,) = struct.unpack_from(">H", psd, pos)
    pos += 2
    assert m_comp == 1
    m_row_lens = struct.unpack_from(f">{4 * H}H", psd, pos)
    pos += 8 * H
    merged = np.empty((H, W, 4), dtype=np.uint8)
    ridx = 0
    for c in range(4):
        for y in range(H):
            rl = m_row_lens[ridx]
            ridx += 1
            merged[y, :, c] = np.frombuffer(_packbits_decode(psd[pos : pos + rl], W), dtype=np.uint8)
            pos += rl
    assert pos == len(psd), f"Unparsed trailing bytes in PSD: {len(psd) - pos}"
    return {"width": W, "height": H, "layers": parsed_layers, "merged": merged}


def test_zero_dep_psd_cel_shadow_and_barrier_3way_byte_parity():
    W, H, T = 160, 120, 4
    frames = _make_two_box_shot(W, H, T)
    # Widen gap on Frame 0 left box to 22px so Barrier Pen MUST seal it
    frames[0] = frames[0].copy()
    frames[0][18:24, 34:56] = 255

    strokes = [[(30.0, 21.0), (60.0, 21.0)]]
    bmask = rasterize_barrier_strokes(strokes, W, H)

    base_cache = analyze_shot(frames, max_gap_px=8)
    assert int(base_cache.frames[0].region_map[55, 44]) == 0, "22px opening must leak without barrier"
    cache = update_frame_in_shot(base_cache, 0, frames[0], barrier_mask=bmask)
    fresh_cache = analyze_shot(frames, max_gap_px=8, barrier_masks={0: bmask})
    assert np.array_equal(cache.frames[0].region_map, fresh_cache.frames[0].region_map)

    r_left = int(cache.frames[0].region_map[55, 44])
    r_right = int(cache.frames[0].region_map[55, 102])
    assert r_left > 0 and r_right > 0 and r_left != r_right
    # Barrier seam itself has zero uncolored slit
    assert int(cache.frames[0].region_map[21, 45]) == r_left

    edits = {0: {r_left: 1, r_right: 2}}
    res = propagate_labels(cache, edits)
    # Include Unicode + quote + non-BMP emoji swatch names to verify XML escape & UTF-16BE/Pascal PSD parity (B3, B4)
    swatches = [Swatch(1, 'Crimson "紅" 🎨', "#e04040"), Swatch(2, "Cobalt — Sky", "#3070d0")]
    shadow_opts = CelShadowOptions(
        enabled=True, light_x=-0.70710678, light_y=-0.70710678,
        width_px=12.0, softness=0.15, opacity=0.45, tint_hex="#584c7a",
    )

    py_psd_plain = export_layered_psd(cache, res, swatches, frame_idx=0, cel_shadow=None)
    py_psd_shadow = export_layered_psd(cache, res, swatches, frame_idx=0, cel_shadow=shadow_opts)
    py_psd_zip = export_psd_sequence_zip(cache, res, swatches, cel_shadow=shadow_opts)
    py_ora_shadow = export_layered_ora(cache, res, swatches, frame_idx=0, cel_shadow=shadow_opts)
    py_shadow0 = compute_cel_shadow(
        res.render_frame(0),
        light_x=shadow_opts.light_x, light_y=shadow_opts.light_y,
        width_px=shadow_opts.width_px, softness=shadow_opts.softness,
    )

    # Strict independent PSD binary parse + Pillow decode check
    parsed = _strict_parse_psd_v1(py_psd_shadow)
    assert [l["unicode_name"] for l in parsed["layers"]] == [
        "Cobalt — Sky", 'Crimson "紅" 🎨', "Cel Shadows", "Line Art"
    ]
    assert [l["blend"] for l in parsed["layers"]] == ["norm", "norm", "mul ", "norm"]
    assert parsed["layers"][2]["opacity"] == 115  # round(0.45 * 255)

    # Pillow Image.open() roundtrip on our zero-dep PSD
    pil_img = Image.open(io.BytesIO(py_psd_shadow))
    assert pil_img.format == "PSD" and pil_img.size == (W, H) and pil_img.mode == "RGBA"
    pil_rgba = np.asarray(pil_img, dtype=np.uint8)
    expected_merged = rasterize_composited_rgba(
        res.render_frame(0), cache.frames[0].ink_alpha, swatches,
        transparent_bg=True, shadow_alpha=py_shadow0,
        shadow_tint_hex=shadow_opts.tint_hex, shadow_opacity=shadow_opts.opacity,
    )
    assert np.array_equal(pil_rgba, expected_merged), "Pillow PSD decode must match merged composite bit-for-bit"
    assert np.array_equal(parsed["merged"], expected_merged)

    # Verify Cel Shadows layer in .ora
    with zipfile.ZipFile(io.BytesIO(py_ora_shadow), "r") as zf:
        stack = ET.fromstring(zf.read("stack.xml"))
        sh_els = [el for el in stack.findall(".//layer") if el.attrib["name"] == "Cel Shadows"]
        assert len(sh_els) == 1 and sh_els[0].attrib["composite-op"] == "svg:multiply"
        _assert_valid_png_bytes(zf.read("data/cel_shadows.png"), (W, H))

    # Verify PSD sequence ZIP
    with zipfile.ZipFile(io.BytesIO(py_psd_zip), "r") as zf:
        assert set(zf.namelist()) == {f"frame_{i:04d}.psd" for i in range(1, T + 1)} | {"palette.json"}
        assert zf.read("frame_0001.psd") == py_psd_shadow

    # Run Node/WASM/TS exporters and assert 0-PIXEL-DIFF shadow + 0-BYTE-DIFF PSD!
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        frames_path = td_p / "frames.bin"
        frames_path.write_bytes(np.ascontiguousarray(np.stack(frames, axis=0), dtype=np.uint8).tobytes())
        cfg = {
            "width": W,
            "height": H,
            "nFrames": T,
            "framesPath": str(frames_path),
            "edits": {"0": {str(r_left): 1, str(r_right): 2}},
            "palette": [{"id": s.id, "name": s.name, "hex": s.hex} for s in swatches],
            "outDir": str(td_p),
            "barrierFrame": 0,
            "barrierStrokes": [{"points": [[30.0, 21.0], [60.0, 21.0]]}],
            "celShadow": {
                "enabled": True,
                "lightX": shadow_opts.light_x,
                "lightY": shadow_opts.light_y,
                "widthPx": shadow_opts.width_px,
                "softness": shadow_opts.softness,
                "opacity": shadow_opts.opacity,
                "tintHex": shadow_opts.tint_hex,
            },
        }
        cfg_path = td_p / "cfg.json"
        cfg_path.write_text(json.dumps(cfg))
        cli = PROJECT_ROOT / "packages" / "cel-fill-core" / "tests" / "export_cli.ts"
        subprocess.run(["node", "--experimental-strip-types", str(cli), str(cfg_path)], check=True)

        sh_wasm = np.frombuffer((td_p / "shadow_wasm.bin").read_bytes(), dtype=np.uint8).reshape(H, W)
        sh_ts = np.frombuffer((td_p / "shadow_ts.bin").read_bytes(), dtype=np.uint8).reshape(H, W)
        assert np.array_equal(py_shadow0, sh_wasm), "Python C99 vs WASM cel-shadow must be 0-pixel-diff!"
        assert np.array_equal(py_shadow0, sh_ts), "Python C99 vs Pure-TS cel-shadow must be 0-pixel-diff!"

        ts_psd_plain = (td_p / "frame0_ts.psd").read_bytes()
        ts_psd_shadow = (td_p / "frame0_shadow_ts.psd").read_bytes()
        assert py_psd_plain == ts_psd_plain, "Plain PSD must be byte-for-byte identical between Python and TS!"
        assert py_psd_shadow == ts_psd_shadow, "Cel-shadow PSD must be byte-for-byte identical between Python and TS!"

        # Also test CLI --format psd & --format psd-zip with --cel-shadow
        fdir = td_p / "cli_frames"
        fdir.mkdir()
        for t_i, g in enumerate(_make_two_box_shot(W, H, T)):
            Image.fromarray(g, mode="L").save(fdir / f"f_{t_i + 1:02d}.png")
        c2 = analyze_shot(_make_two_box_shot(W, H, T), max_gap_px=8)
        rl2 = int(c2.frames[0].region_map[55, 44])
        rr2 = int(c2.frames[0].region_map[55, 102])
        seed_rgba = rasterize_flat_rgba(
            propagate_labels(c2, {0: {rl2: 1, rr2: 2}}).render_frame(0),
            [Swatch(1, "Crimson", "#e04040"), Swatch(2, "Cobalt", "#3070d0")],
        )
        seed_path = td_p / "seed0.png"
        Image.fromarray(seed_rgba, mode="RGBA").save(seed_path)
        out_psd = td_p / "cli_out.psd"
        assert cli_main([str(fdir), "--seed", str(seed_path), "--out", str(out_psd), "--format", "psd", "--cel-shadow"]) == 0
        parsed_cli = _strict_parse_psd_v1(out_psd.read_bytes())
        assert any(l["unicode_name"] == "Cel Shadows" and l["blend"] == "mul " for l in parsed_cli["layers"])
        out_psd_zip = td_p / "cli_out_psd.zip"
        assert cli_main([str(fdir), "--seed", str(seed_path), "--out", str(out_psd_zip), "--format", "psd-zip", "--cel-shadow"]) == 0
        with zipfile.ZipFile(out_psd_zip, "r") as zf:
            assert "frame_0004.psd" in zf.namelist()
        # I8: CLI validation rejects invalid --fps / --frame / --shadow-opacity / --shadow-tint cleanly
        assert cli_main([str(fdir), "--seed", str(seed_path), "--out", str(out_psd), "--fps", "0"]) == 2
        assert cli_main([str(fdir), "--seed", str(seed_path), "--out", str(out_psd), "--frame", "99"]) == 2
        assert cli_main([str(fdir), "--seed", str(seed_path), "--out", str(out_psd), "--cel-shadow", "--shadow-opacity", "1.5"]) == 2
        assert cli_main([str(fdir), "--seed", str(seed_path), "--out", str(out_psd), "--cel-shadow", "--shadow-tint", "nothex"]) == 2
