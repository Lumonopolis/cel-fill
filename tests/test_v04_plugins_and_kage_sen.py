from __future__ import annotations

import ast
import builtins
import importlib.util
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import zipfile
from array import array
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "python"))
sys.path.insert(0, str(PROJECT_ROOT / "plugins" / "krita-cel-fill"))
sys.path.insert(0, str(PROJECT_ROOT / "plugins" / "blender-cel-fill"))

from cel_fill import (
    Swatch,
    analyze_shot,
    analyze_shot_rgba,
    auto_seed_kage_regions,
    compute_cel_shadow,
    extract_kage_sen,
    propagate_labels,
    update_frame_in_shot,
)
from cel_fill import standalone as st_mod
from cel_fill.__main__ import main as cli_main
import gp_pipeline  # type: ignore[import-not-found]


def _find_blender() -> str | None:
    for c in (
        os.environ.get("BLENDER_BIN"),
        "/Applications/Blender.app/Contents/MacOS/Blender",
        shutil.which("blender"),
    ):
        if c and Path(c).is_file():
            return c
    return None


KRITA_IMPORTER_PY = Path(
    "/Applications/Krita.app/Contents/Resources/krita/pykrita/plugin_importer/plugin_importer.py"
)


def _make_kage_sen_shot(W: int = 200, H: int = 160, T: int = 4) -> list[np.ndarray]:
    """Build animated anime douga frames with black ink, 5px gap, AA red/blue/green kage-sen & T-junctions."""
    frames: list[np.ndarray] = []
    for t in range(T):
        im = Image.new("RGBA", (W * 2, H * 2), (255, 255, 255, 255))
        dr = ImageDraw.Draw(im)
        ox = t * 14
        dr.arc([162 + ox, 24, 294 + ox, 232], start=105, end=255, fill=(0, 32, 255, 255), width=5)
        dr.arc([76 + ox, 32, 182 + ox, 152], start=280, end=85, fill=(255, 24, 24, 255), width=5)
        dr.line([(168 + ox, 168), (264 + ox, 174)], fill=(0, 215, 40, 255), width=5)
        dr.ellipse([80 + ox, 24, 272 + ox, 232], outline=(14, 14, 16, 255), width=6)
        dr.rectangle([172 + ox, 22, 182 + ox, 32], fill=(255, 255, 255, 255))
        small = im.resize((W, H), Image.Resampling.LANCZOS)
        frames.append(np.asarray(small, dtype=np.uint8))
    return frames


def test_kage_sen_5way_zero_diff_and_audit_parity_regressions():
    """Verify bit-exact 0-pixel-diff parity across Python/C99, WASM, Pure TS, standalone C99, and standalone Pure Python."""
    W, H, T = 160, 128, 3
    frames = _make_kage_sen_shot(W, H, T)

    cache = analyze_shot_rgba(frames, max_gap_px=8, absorb_kage_sen=True)
    f0 = cache.frames[0]
    assert f0.kage_map is not None
    assert int((f0.kage_map == 1).sum()) > 30
    assert int((f0.kage_map == 2).sum()) > 40
    assert int((f0.kage_map == 3).sum()) > 15
    assert int(f0.ink_alpha[f0.kage_map > 0].max()) == 0
    assert int(f0.ink_alpha.max()) >= 200

    # High-luma cyan kage-sen barrier test
    cyan_box = np.full((80, 80, 4), 255, dtype=np.uint8)
    cyan_box[12:68, 12:15] = (14, 14, 16, 255)
    cyan_box[12:68, 65:68] = (14, 14, 16, 255)
    cyan_box[12:15, 12:68] = (14, 14, 16, 255)
    cyan_box[65:68, 12:68] = (14, 14, 16, 255)
    cyan_box[15:65, 39:42] = (60, 235, 255, 255)
    main_i, _wa, is_w, kt = extract_kage_sen(cyan_box)
    assert int(kt[40, 40]) == 2 and int(is_w[40, 40]) == 1 and int(main_i[40, 40]) == 0

    # Audit Important #3: kage_mask_flags=1 (Red only) must NOT erase adjacent Blue stroke in 2-ring AA pass
    cross = np.full((32, 32, 4), 255, dtype=np.uint8)
    cross[16, 4:28] = (255, 20, 20, 255)
    cross[4:16, 16] = (15, 40, 255, 255)
    cross[17:28, 16] = (15, 40, 255, 255)
    mi_py, _, _, _ = extract_kage_sen(cross, kage_mask_flags=1)
    mi_st_c, _, _, _ = st_mod._dispatch_extract_kage_sen(bytearray(cross.tobytes()), 32, 32, 96, 42, 1, "c99")
    mi_st_p, _, _, _ = st_mod._dispatch_extract_kage_sen(bytearray(cross.tobytes()), 32, 32, 96, 42, 1, "python")
    assert int(mi_py[15, 16]) > 150
    assert bytes(mi_st_c) == mi_py.tobytes() == bytes(mi_st_p)

    # Audit Important #4: stray 2-px kage-sen T-junction touch along a 100-px black border must NOT trigger auto-shading
    rm_stray = np.zeros((120, 120), dtype=np.int32)
    rm_stray[10:110, 10:60] = 1
    rm_stray[10:110, 60:110] = 2
    km_stray = np.zeros((120, 120), dtype=np.uint8)
    km_stray[10:12, 59:61] = 2  # only 2 pixels along 100px shared border
    from cel_fill.core import _compute_kage_border_channels
    assert _compute_kage_border_channels(rm_stray, km_stray) == {}
    assert st_mod._compute_kage_borders(array("i", rm_stray.ravel().tolist()), bytearray(km_stray.ravel().tolist()), 120, 120) == {}

    # Audit Important #1: standalone pure-Python _py_compute_cel_shadow matches C99 bit-for-bit on 1e40 + random floats
    lbl_np = np.zeros((48, 48), dtype=np.int32)
    lbl_np[8:40, 8:40] = 1
    lbl_arr = array("i", lbl_np.ravel().tolist())
    rng = random.Random(12345)
    cases = [(1e40, -1.0, 8.0, 0.15), (-0.70710678, -0.70710678, 12.0, 0.15)] + [
        (rng.uniform(-12.0, 12.0), rng.uniform(-12.0, 12.0), rng.uniform(2.0, 48.0), rng.uniform(0.0, 1.0))
        for _ in range(15)
    ]
    for lx, ly, wp, sf in cases:
        sh_c = compute_cel_shadow(lbl_np, light_x=lx, light_y=ly, width_px=wp, softness=sf).tobytes()
        sh_p = bytes(st_mod.compute_cel_shadow(lbl_arr, 48, 48, light_x=lx, light_y=ly, width_px=wp, softness=sf, backend="python"))
        assert sh_c == sh_p, f"Pure-Python float32 shadow drift on {(lx, ly, wp, sf)}"

    # Audit Important #2: half-up deriveAnimeShadeHex parity across Python, standalone, and TS + invalid hex safety
    from cel_fill.core import _derive_anime_shade_hex as py_shade
    for hx in ("#191919", "#4d4d4d", "#f6d4bc", "badhex"):
        for role in ("highlight", "shadow", "deep_shadow"):
            assert py_shade(hx, role) == st_mod._derive_anime_shade_hex(hx, role)
    assert py_shade("#191919", "shadow") == "#131214"
    assert py_shade("#4d4d4d", "highlight") == "#8d8974"

    # Audit Important #9: update_frame_in_shot preserves kage_map on RGBA frames
    upd_cache = update_frame_in_shot(cache, 0, frames[0])
    assert upd_cache.frames[0].kage_map is not None
    assert np.array_equal(upd_cache.frames[0].region_map, f0.region_map)

    # Audit Blocker #7 & Important #11: input & uniform-dimension validation
    with pytest.raises(ValueError):
        analyze_shot([np.full((32, 32), 255, dtype=np.uint8), np.full((32, 40), 255, dtype=np.uint8)])
    with pytest.raises(ValueError):
        analyze_shot_rgba([np.full((32, 32, 4), 255, dtype=np.uint8), np.full((32, 40, 4), 255, dtype=np.uint8)])
    with pytest.raises(ValueError):
        st_mod.analyze_shot_rgba([], 32, 32)
    with pytest.raises(ValueError):
        st_mod.analyze_frame_gray(b"\xff" * 10, 32, 32)
    with pytest.raises(ValueError):
        st_mod.analyze_frame_rgba(b"\xff" * 16, -1, -4)
    with pytest.raises(ValueError):
        st_mod.compute_cel_shadow(array("i", [0] * 10), 32, 32)

    # 5-way bit-exact parity across Python/C99, WASM, Pure TS, standalone C99, standalone Python
    r_skin = int(f0.region_map[64, 78])
    assert r_skin > 0
    ed0, sw0 = auto_seed_kage_regions(f0, {r_skin: 1}, [Swatch(1, "Skin", "#f6d4bc")])
    names = [s.name for s in sw0]
    assert "Skin Highlight" in names and "Skin Shadow" in names and "Skin Deep Shadow" in names, names
    res_py = propagate_labels(cache, {0: ed0})
    py_all = np.stack([res_py.render_frame(t) for t in range(T)], axis=0)

    raw_frames = [f.tobytes() for f in frames]
    for bk in ("c99", "python"):
        cs = st_mod.analyze_shot_rgba(raw_frames, W, H, max_gap_px=8, absorb_kage_sen=True, backend=bk)
        r_st = cs.frames[0].region_map[64 * W + 78]
        ed_s, sw_s = st_mod.auto_seed_kage_regions(cs.frames[0], {r_st: 1}, [st_mod.Swatch(1, "Skin", "#f6d4bc")])
        assert [s.hex for s in sw_s] == [s.hex for s in sw0]
        rs = st_mod.propagate_labels(cs, {0: ed_s})
        st_all = np.stack([np.asarray(rs.render_frame(t), dtype=np.int32).reshape(H, W) for t in range(T)], axis=0)
        assert int(np.count_nonzero(py_all != st_all)) == 0, f"standalone {bk} label diff"
        st_ink = np.frombuffer(cs.frames[0].ink_alpha, dtype=np.uint8).reshape(H, W)
        assert int(np.count_nonzero(f0.ink_alpha != st_ink)) == 0, f"standalone {bk} ink diff"

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        raw_bin = td_p / "rgbas.bin"
        raw_bin.write_bytes(np.ascontiguousarray(np.stack(frames, axis=0), dtype=np.uint8).tobytes())
        wasm_uri = (PROJECT_ROOT / "packages/cel-fill-core/src/cel_fill_accel.wasm").resolve().as_uri()
        core_js = str((PROJECT_ROOT / "web/vendor/cel-fill-core/index.js").resolve())
        script = td_p / "parity_kage.mjs"
        script.write_text(f"""
import fs from "node:fs";
import {{ initWasm, analyzeShotRgba, autoSeedKageRegions, propagateLabels }} from {core_js!r};
await initWasm({wasm_uri!r});
const buf = fs.readFileSync({str(raw_bin)!r});
const stride = {W} * {H} * 4;
const frames = Array.from({{ length: {T} }}, (_, t) => new Uint8Array(buf.buffer, buf.byteOffset + t * stride, stride));
for (const backend of ["wasm", "ts"]) {{
  const c = analyzeShotRgba(frames, {W}, {H}, {{ maxGapPx: 8, absorbKageSen: true, backend }});
  const rSkin = c.frames[0].regionMap[64 * {W} + 78];
  const {{ edits, swatches }} = autoSeedKageRegions(c.frames[0], {{ [rSkin]: 1 }}, [{{ id: 1, name: "Skin", hex: "#f6d4bc" }}]);
  const res = propagateLabels(c, {{ 0: edits }});
  fs.writeFileSync({str(td_p)!r} + "/lbl_" + backend + ".bin", Buffer.concat(res.renderAll().map(a => Buffer.from(a.buffer, a.byteOffset, a.byteLength))));
  fs.writeFileSync({str(td_p)!r} + "/ink_" + backend + ".bin", Buffer.from(c.frames[0].inkAlpha));
  fs.writeFileSync({str(td_p)!r} + "/hex_" + backend + ".txt", swatches.map(s => s.hex).join(","));
}}
""")
        r = subprocess.run(["node", str(script)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr
        expected_hex = ",".join(s.hex for s in sw0)
        for bk in ("wasm", "ts"):
            lbl_ts = np.frombuffer((td_p / f"lbl_{bk}.bin").read_bytes(), dtype="<i4").reshape(T, H, W)
            ink_ts = np.frombuffer((td_p / f"ink_{bk}.bin").read_bytes(), dtype=np.uint8).reshape(H, W)
            assert int(np.count_nonzero(py_all != lbl_ts)) == 0, f"{bk} label diff"
            assert int(np.count_nonzero(f0.ink_alpha != ink_ts)) == 0, f"{bk} ink diff"
            assert (td_p / f"hex_{bk}.txt").read_text() == expected_hex


def test_cli_kage_sen_and_validation():
    W, H, T = 160, 128, 3
    frames = _make_kage_sen_shot(W, H, T)
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        fdir = td_p / "frames"
        fdir.mkdir()
        for t, arr in enumerate(frames):
            Image.fromarray(arr, mode="RGBA").save(fdir / f"frame_{t + 1:03d}.png")
        seed = np.zeros((H, W, 4), dtype=np.uint8)
        seed[54:74, 70:88] = (246, 212, 188, 255)
        seed_p = td_p / "seed.png"
        Image.fromarray(seed, mode="RGBA").save(seed_p)
        out_psd = td_p / "out.psd"
        rc = cli_main([
            str(fdir), "--seed", str(seed_p), "--out", str(out_psd),
            "--format", "psd", "--kage-sen", "--auto-shade-kage",
        ])
        assert rc == 0 and out_psd.is_file() and out_psd.read_bytes()[:4] == b"8BPS"
        # Audit Minor #3: invalid --chroma-thresh and missing paths exit cleanly with code 2
        assert cli_main([str(fdir), "--seed", str(seed_p), "--out", str(out_psd), "--chroma-thresh", "5"]) == 2
        assert cli_main([str(td_p / "missing_dir"), "--seed", str(seed_p), "--out", str(out_psd)]) == 2
        assert cli_main([str(fdir), "--seed", str(td_p / "missing.png"), "--out", str(out_psd)]) == 2


def test_build_plugins_real_krita_importer_zero_numpy_and_safety():
    """Build 1-click ZIPs, run REAL Krita 5.3.3 PluginImporter, and test zero-NumPy/zero-PIL safety & lifecycle."""
    build_res = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts/build_plugins.py")],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
    )
    assert build_res.returncode == 0, build_res.stderr
    krita_zip = PROJECT_ROOT / "dist" / "krita-cel-fill-v0.4.0.zip"
    blender_zip = PROJECT_ROOT / "dist" / "blender-cel-fill-v0.4.0.zip"
    assert krita_zip.is_file() and blender_zip.is_file()

    docker_src = (PROJECT_ROOT / "plugins/krita-cel-fill/krita_cel_fill/docker.py").read_text(encoding="utf-8")
    ast.parse(docker_src)
    assert "PyQt5" in docker_src and "PyQt6" in docker_src

    with tempfile.TemporaryDirectory() as td:
        res_dir = Path(td) / "krita_res"
        res_dir.mkdir()
        if KRITA_IMPORTER_PY.is_file():
            had_i18n = hasattr(builtins, "i18n")
            prev_i18n = getattr(builtins, "i18n", None)
            builtins.i18n = lambda s: s  # type: ignore[attr-defined]
            try:
                spec = importlib.util.spec_from_file_location("real_krita_importer", str(KRITA_IMPORTER_PY))
                assert spec and spec.loader
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                imported = mod.PluginImporter(str(krita_zip), str(res_dir), lambda _p: True).import_all()
                assert len(imported) == 1 and imported[0]["name"] == "krita_cel_fill"
                pykrita_dir = res_dir / "pykrita"
                # Audit Minor #7: X-Krita-Manual README.md exists inside extracted package dir
                assert (pykrita_dir / "krita_cel_fill" / "README.md").is_file()
            finally:
                if had_i18n:
                    builtins.i18n = prev_i18n  # type: ignore[attr-defined]
                else:
                    delattr(builtins, "i18n")
        else:
            with zipfile.ZipFile(krita_zip, "r") as zf:
                zf.extractall(res_dir)
            pykrita_dir = res_dir

        probe = f"""
import sys
sys.modules["numpy"] = None
sys.modules["PIL"] = None
sys.modules["cel_fill"] = None
sys.path.insert(0, {str(pykrita_dir)!r})

from krita_cel_fill.extension import (
    KritaPropagationOptions,
    ensure_helper_layer,
    jump_to_next_uncertain_frame,
    recolor_swatch_on_document,
    run_on_document_session,
)

class FakeNode:
    def __init__(self, name, doc, parent=None, kind="paintlayer", model="RGBA", depth="U8"):
        self._name = name
        self._doc = doc
        self._parent = parent
        self._kind = kind
        self._model = model
        self._depth = depth
        self._visible = True
        self._locked = False
        self._children = []
        self._frames = {{}}
        self.blend_mode = "normal"
        self.opacity = 255
        self.animated = False
    def name(self): return self._name
    def type(self): return self._kind
    def colorModel(self): return self._model
    def colorDepth(self): return self._depth
    def visible(self): return self._visible
    def setVisible(self, v): self._visible = bool(v)
    def locked(self): return self._locked
    def parentNode(self): return self._parent
    def childNodes(self): return list(self._children)
    def addChildNode(self, child, above):
        child._parent = self
        if above is None:
            self._children.insert(0, child)
        else:
            idx = self._children.index(above) + 1
            self._children.insert(idx, child)
    def enableAnimation(self): self.animated = True
    def setBlendingMode(self, m): self.blend_mode = m
    def setOpacity(self, o): self.opacity = o
    def hasKeyframeAtTime(self, t): return t in self._frames
    def pixelData(self, x, y, w, h):
        t = self._doc.currentTime()
        if t in self._frames: return self._frames[t]
        keys = [k for k in self._frames if k <= t]
        return self._frames[max(keys)] if keys else bytes(w * h * 4)
    def setPixelData(self, data, x, y, w, h):
        self._frames[self._doc.currentTime()] = bytes(data)

class FakeDoc:
    def __init__(self, w, h, end_t):
        self._w, self._h, self._end = w, h, end_t
        self._t = 0
        self._root = FakeNode("root", self, kind="grouplayer")
        self._active = None
    def width(self): return self._w
    def height(self): return self._h
    def colorModel(self): return "RGBA"
    def colorDepth(self): return "U8"
    def fullClipRangeStartTime(self): return 0
    def fullClipRangeEndTime(self): return self._end
    def currentTime(self): return self._t
    def setCurrentTime(self, t): self._t = t
    def waitForDone(self): pass
    def refreshProjection(self): pass
    def rootNode(self): return self._root
    def activeNode(self): return self._active
    def setActiveNode(self, n): self._active = n
    def createNode(self, name, kind): return FakeNode(name, self, kind=kind)

W, H = 96, 80
doc = FakeDoc(W, H, 4)
line = doc.createNode("Lines", "paintlayer")
doc.rootNode().addChildNode(line, None)
doc.setActiveNode(line)
seeds = ensure_helper_layer(doc, "Cel Fill Seeds")
barriers = ensure_helper_layer(doc, "Cel Fill Barriers")

# Audit Blocker #4: active helper layer ("Cel Fill Barriers" / "Cel Fill Seeds") must be REJECTED!
for bad in (barriers, seeds):
    doc.setActiveNode(bad)
    try:
        run_on_document_session(doc)
        raise AssertionError("Expected RuntimeError when active node is helper layer")
    except RuntimeError as e:
        assert "line-art layer" in str(e)

# Audit Blocker #4: U16 paintlayer inside U8 doc or grouplayer must be REJECTED!
bad_u16 = FakeNode("LinesU16", doc, model="RGBA", depth="U16")
doc.rootNode().addChildNode(bad_u16, line)
doc.setActiveNode(bad_u16)
try:
    run_on_document_session(doc)
    raise AssertionError("Expected RuntimeError on U16 paint layer")
except RuntimeError as e:
    assert "8-bit RGBA" in str(e)

doc.setActiveNode(doc.rootNode())
try:
    run_on_document_session(doc)
    raise AssertionError("Expected RuntimeError on group layer")
except RuntimeError as e:
    assert "Paint Layer" in str(e)

doc.setActiveNode(line)
# Line keyframes on 2s (0, 2, 4) -> only_line_keyframes=True must preserve holds (3 frames, not 5)!
for idx, kt in enumerate((0, 2, 4)):
    ox = idx * 4
    lbuf = bytearray([255] * (W * H * 4))
    bbuf = bytearray(W * H * 4)
    for y in range(10, 68):
        for x in range(12 + ox, 72 + ox):
            on_top = (y <= 12)
            on_bot = (y >= 65 and not (30 + ox <= x <= 52 + ox))
            on_lr = (x <= 14 + ox or x >= 69 + ox)
            if on_top or on_bot or on_lr:
                off = (y * W + x) * 4
                lbuf[off:off+4] = bytes((15, 15, 15, 255))
            elif 13 <= y <= 64 and 46 + ox <= x <= 48 + ox:
                off = (y * W + x) * 4
                lbuf[off:off+4] = bytes((255, 25, 0, 255))
    for x in range(28 + ox, 55 + ox):
        off = (66 * W + x) * 4
        bbuf[off:off+4] = bytes((255, 0, 255, 255))
    doc.setCurrentTime(kt)
    line.setPixelData(lbuf, 0, 0, W, H)
    barriers.setPixelData(bbuf, 0, 0, W, H)

# Empty seeds must raise clear error!
try:
    run_on_document_session(doc)
    raise AssertionError("Expected RuntimeError on empty seeds")
except RuntimeError as e:
    assert "No painted seed colors" in str(e)

sbuf = bytearray(W * H * 4)
for y in range(30, 44):
    for x in range(22, 36):
        off = (y * W + x) * 4
        sbuf[off:off+4] = bytes((188, 212, 246, 255))
doc.setCurrentTime(0)
seeds.setPixelData(sbuf, 0, 0, W, H)

blank_calls = []
opts = KritaPropagationOptions(
    max_gap_px=6, absorb_kage_sen=True, auto_shade_kage=True,
    output_clean_line_art=True, cel_shadow_enabled=True, only_line_keyframes=True,
)
sess = run_on_document_session(doc, options=opts, add_blank_frame_fn=lambda: blank_calls.append(doc.currentTime()))
assert sess.frame_times == [0, 2, 4], f"Expected 2s hold frames [0,2,4], got {{sess.frame_times}}"
assert len(blank_calls) == 9  # 3 layers x 3 keyframes!
assert line.visible() is False, "Clean line art layer should hide original colored kage-sen layer"
assert seeds.visible() is False, "Seeds layer must hide after successful Fill shot"
assert not hasattr(sess, "flats_node") and not hasattr(sess, "doc_ref"), "Session must not retain C++ wrappers"
assert doc.activeNode() is line

flats_node = [c for c in doc.rootNode().childNodes() if c.name() == "Cel Fill Flats"][0]
f4 = flats_node._frames[4]
assert f4[(2 * W + 2) * 4 + 3] == 0
assert f4[(38 * W + 62) * 4 + 3] == 255

# Refill while Seeds layer is hidden must still succeed cleanly!
sess2 = run_on_document_session(doc, options=opts, add_blank_frame_fn=lambda: blank_calls.append(doc.currentTime()))
assert sess2.frame_times == [0, 2, 4] and seeds.visible() is False
# Clicking + Seeds reveals hidden Seeds layer for editing
ensure_helper_layer(doc, "Cel Fill Seeds")
assert seeds.visible() is True
doc.setActiveNode(line)

# Linked palette recolor + dimension-change guard
assert recolor_swatch_on_document(doc, sess, 1, "#18a868") == 3
for idx, kt in enumerate((0, 2, 4)):
    ft = flats_node._frames[kt]
    off = (38 * W + (28 + idx * 4)) * 4
    assert (ft[off + 2], ft[off + 1], ft[off]) == (0x18, 0xA8, 0x68)

doc._w = W + 16
try:
    recolor_swatch_on_document(doc, sess, 1, "#ff0000")
    raise AssertionError("Expected dimension mismatch error on recolor")
except RuntimeError as e:
    assert "no longer matches" in str(e)

sess.low_conf_frames = [(4, 0.41, 1)]
hit = jump_to_next_uncertain_frame(doc, sess)
assert hit is not None and hit[0] == 4 and doc.currentTime() == 4
print("KRITA ZERO-NUMPY AUDIT-HARDENED LIFECYCLE OK!")
"""
        r = subprocess.run([sys.executable, "-c", probe], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=25)
        assert r.returncode == 0, r.stderr


def test_krita_fresh_wrapper_identity_regression_and_approved_panel_copy():
    """Regression for Krita 5.3.3 PyQt5/SIP fresh-wrapper returns + approved copy in Krita & Blender panels."""
    build_res = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts/build_plugins.py")],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
    )
    assert build_res.returncode == 0, build_res.stderr

    # 1. Verify approved Art panel copy & zero stale strings in both plugin UIs
    docker_src = (PROJECT_ROOT / "plugins/krita-cel-fill/krita_cel_fill/docker.py").read_text(encoding="utf-8")
    blender_src = (PROJECT_ROOT / "plugins/blender-cel-fill/__init__.py").read_text(encoding="utf-8")
    for forbidden in (
        "Ready · zero-pip",
        "Ready (zero-pip GPv3)",
        "Solver & Kage-Sen",
        "Animated Cel Shadows",
        "Gap Close",
        "Ink Threshold",
        "Linked Palette (Click",
        "Propagate Shot",
        "Jump ?",
        "+ Seeds Layer",
        "+ Barrier Layer",
        "Absorb Kage-Sen",
        "Auto-Shade Kage-Sen",
        "Output Clean Line Art",
        "Line Keyframes Only",
        "Generate Multiply Shadow",
    ):
        assert forbidden not in docker_src, f"Stale copy {forbidden!r} still in Krita docker.py"
        assert forbidden not in blender_src, f"Stale copy {forbidden!r} still in Blender __init__.py"

    for required in (
        '"+ Seeds"',
        '"+ Barriers"',
        '"Lines"',
        '"Shadows"',
        '"Palette"',
        '"Gap"',
        '"Ink"',
        '"Colour lines"',
        '"Shade from colour lines"',
        '"Clean line layer"',
        '"Keep holds"',
        '"Shadow layer"',
        '"Fill shot"',
        '"Recoloured"',
        "Check {",
        "setAccessibleName",
    ):
        assert required in docker_src, f"Missing approved copy {required!r} in Krita docker.py"
    for required_bl in (
        '"+ Seeds"',
        '"+ Barriers"',
        '"Lines"',
        '"Shadows"',
        '"Gap"',
        '"Ink"',
        '"Colour lines"',
        '"Shade from colour lines"',
        '"Clean line layer"',
        '"Shadow layer"',
        '"Fill shot"',
        "Check {",
    ):
        assert required_bl in blender_src, f"Missing approved copy {required_bl!r} in Blender __init__.py"
    assert blender_src.index('"Fill shot"') < blender_src.index('box2.label(text="Lines")')
    draw_overlay_src = blender_src.split("def _draw_check_overlay")[1].split("\ndef ")[0]
    assert "gpu.state.blend_get()" in draw_overlay_src
    assert "gpu.state.depth_test_get()" in draw_overlay_src
    assert "finally:" in draw_overlay_src and "gpu.state.blend_set(prev_blend)" in draw_overlay_src

    # 2. Verify palette grouping + singular/plural status formatters
    from krita_cel_fill.extension import (
        KritaPropagationOptions,
        Swatch as KSwatch,
        ensure_helper_layer,
        jump_to_next_uncertain_frame,
        recolor_swatch_on_document,
        run_on_document_session,
    )
    # Test pure helper functions in docker.py via AST-safe import or direct logic check when Qt is absent
    tree = ast.parse(docker_src)
    helper_names = {"_DERIVED_SUFFIXES", "_split_swatch_group", "group_swatches_for_palette", "format_filled_status", "format_triage_status"}
    ns: dict[str, object] = {"Swatch": KSwatch}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.Assign, ast.AnnAssign)):
            name = (
                node.name if isinstance(node, ast.FunctionDef)
                else (node.target.id if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                      else (node.targets[0].id if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) else ""))
            )
            if name in helper_names:
                exec(compile(ast.Module(body=[node], type_ignores=[]), "<docker_helpers>", "exec"), ns)
    assert ns["format_filled_status"](1) == "Filled 1 frame"
    assert ns["format_filled_status"](12) == "Filled 12 frames"
    assert ns["format_triage_status"](5, 2) == "Frame 5 · 2 to check"
    assert ns["format_triage_status"](12, 2, 1) == "Frame 12 · 1/2 to check"
    assert ns["format_triage_status"](12, 2, 2) == "Frame 12 · 2/2 to check"
    assert ns["format_triage_status"](118, 1, 1) == "Frame 118 · 1 to check"
    grouped = ns["group_swatches_for_palette"]([
        KSwatch(1, "Color 1", "#ffa63b"),
        KSwatch(2, "Color 2", "#4488cc"),
        KSwatch(3, "Color 1 Shadow", "#b86b24"),
        KSwatch(4, "Color 1 Highlight", "#ffd591"),
        KSwatch(5, "Color 2 Shadow", "#2b5688"),
    ])
    assert [[s.name for s in row] for row in grouped] == [
        ["Color 1", "Color 1 Highlight", "Color 1 Shadow"],
        ["Color 2", "Color 2 Shadow"],
    ]

    # 3. Fresh-wrapper SIP regression: EVERY call to activeNode / parentNode / rootNode / childNodes / activeDocument
    # returns a brand-new Python wrapper instance (`a is b` is ALWAYS False, while `uniqueId()` and `==` match!).
    class _NodeCore:
        _seq = 0
        def __init__(self, name: str, doc_core: "_DocCore", parent: "_NodeCore | None" = None, kind: str = "paintlayer"):
            _NodeCore._seq += 1
            self.uid = f"{{00000000-0000-0000-0000-{_NodeCore._seq:012d}}}"
            self.name = name
            self.doc_core = doc_core
            self.parent = parent
            self.kind = kind
            self.visible = True
            self.locked = False
            self.children: list[_NodeCore] = []
            self.frames: dict[int, bytes] = {}
            self.animated = False

    class _FreshNodeWrapper:
        def __init__(self, core: _NodeCore):
            self._core = core
        def __eq__(self, other: object) -> bool:
            return isinstance(other, _FreshNodeWrapper) and self._core is other._core
        def uniqueId(self) -> str: return self._core.uid
        def name(self) -> str: return self._core.name
        def type(self) -> str: return self._core.kind
        def colorModel(self) -> str: return "RGBA"
        def colorDepth(self) -> str: return "U8"
        def visible(self) -> bool: return self._core.visible
        def setVisible(self, v: bool) -> None: self._core.visible = bool(v)
        def locked(self) -> bool: return self._core.locked
        def parentNode(self) -> "_FreshNodeWrapper | None":
            return _FreshNodeWrapper(self._core.parent) if self._core.parent is not None else None
        def childNodes(self) -> list["_FreshNodeWrapper"]:
            return [_FreshNodeWrapper(c) for c in self._core.children]
        def addChildNode(self, child: "_FreshNodeWrapper", above: "_FreshNodeWrapper | None") -> None:
            child._core.parent = self._core
            if above is None:
                self._core.children.insert(0, child._core)
            else:
                idx = self._core.children.index(above._core) + 1
                self._core.children.insert(idx, child._core)
        def enableAnimation(self) -> None: self._core.animated = True
        def setBlendingMode(self, _m: str) -> None: pass
        def setOpacity(self, _o: int) -> None: pass
        def hasKeyframeAtTime(self, t: int) -> bool: return t in self._core.frames
        def pixelData(self, _x: int, _y: int, w: int, h: int) -> bytes:
            t = self._core.doc_core.time
            if t in self._core.frames:
                return self._core.frames[t]
            keys = [k for k in self._core.frames if k <= t]
            return self._core.frames[max(keys)] if keys else bytes(w * h * 4)
        def setPixelData(self, data: bytes, _x: int, _y: int, _w: int, _h: int) -> None:
            self._core.frames[self._core.doc_core.time] = bytes(data)

    class _DocCore:
        def __init__(self, w: int, h: int, end_t: int):
            self.w, self.h, self.end_t = w, h, end_t
            self.time = 0
            self.root = _NodeCore("root", self, kind="grouplayer")
            self.active: _NodeCore | None = None

    class _FreshDocWrapper:
        """Intentionally omits __eq__ to prove rootNode().uniqueId() also distinguishes same vs different docs."""
        def __init__(self, core: _DocCore):
            self._core = core
        def width(self) -> int: return self._core.w
        def height(self) -> int: return self._core.h
        def colorModel(self) -> str: return "RGBA"
        def colorDepth(self) -> str: return "U8"
        def fullClipRangeStartTime(self) -> int: return 0
        def fullClipRangeEndTime(self) -> int: return self._core.end_t
        def currentTime(self) -> int: return self._core.time
        def setCurrentTime(self, t: int) -> None: self._core.time = t
        def waitForDone(self) -> None: pass
        def refreshProjection(self) -> None: pass
        def rootNode(self) -> _FreshNodeWrapper: return _FreshNodeWrapper(self._core.root)
        def activeNode(self) -> _FreshNodeWrapper | None:
            return _FreshNodeWrapper(self._core.active) if self._core.active is not None else None
        def setActiveNode(self, n: _FreshNodeWrapper) -> None: self._core.active = n._core
        def createNode(self, name: str, kind: str) -> _FreshNodeWrapper:
            return _FreshNodeWrapper(_NodeCore(name, self._core, kind=kind))

    W, H = 96, 80
    doc_core = _DocCore(W, H, 2)
    doc1 = _FreshDocWrapper(doc_core)
    line = doc1.createNode("Line Art", "paintlayer")
    doc1.rootNode().addChildNode(line, None)
    doc1.setActiveNode(line)
    # Prove wrapper identity fails (`is` is False) while `==` and `uniqueId()` match!
    assert doc1.activeNode() is not line and doc1.activeNode() == line
    assert line.parentNode() is not doc1.rootNode() and line.parentNode() == doc1.rootNode()

    seeds = ensure_helper_layer(doc1, "Cel Fill Seeds")
    doc1.setActiveNode(line)

    # Paint 2 frames of a box with red/blue kage-sen + 1 orange seed on frame 0
    for kt in (0, 2):
        lbuf = bytearray([255] * (W * H * 4))
        for y in range(10, 68):
            for x in range(12 + kt * 2, 74 + kt * 2):
                if y <= 12 or y >= 65 or x <= 14 + kt * 2 or x >= 71 + kt * 2:
                    off = (y * W + x) * 4
                    lbuf[off:off+4] = bytes((12, 12, 12, 255))
                elif 13 <= y <= 64 and 50 + kt * 2 <= x <= 52 + kt * 2:
                    off = (y * W + x) * 4
                    lbuf[off:off+4] = bytes((255, 24, 0, 255))  # blue kage-sen in BGRA
        doc1.setCurrentTime(kt)
        line.setPixelData(lbuf, 0, 0, W, H)

    sbuf = bytearray(W * H * 4)
    for y in range(30, 44):
        for x in range(24, 38):
            off = (y * W + x) * 4
            sbuf[off:off+4] = bytes((59, 166, 255, 255))  # orange in BGRA
    doc1.setCurrentTime(0)
    seeds.setPixelData(sbuf, 0, 0, W, H)

    def add_blank_frame() -> None:
        assert doc_core.active is not None
        doc_core.active.frames[doc_core.time] = bytes(W * H * 4)

    opts = KritaPropagationOptions(
        max_gap_px=8, absorb_kage_sen=True, auto_shade_kage=True,
        output_clean_line_art=True, only_line_keyframes=True,
    )
    sess = run_on_document_session(doc1, options=opts, add_blank_frame_fn=add_blank_frame)
    assert sess.frame_times == [0, 2]
    assert len(sess.swatches) == 2
    assert doc1.activeNode() == line and doc1.activeNode() is not line

    # Recolor via a BRAND-NEW FreshDocWrapper pointing to the same underlying document!
    doc1_fresh = _FreshDocWrapper(doc_core)
    assert doc1_fresh is not doc1
    assert recolor_swatch_on_document(doc1_fresh, sess, 1, "#22aa66", add_blank_frame_fn=add_blank_frame) == 2

    # Recolor on a genuinely DIFFERENT document must still fail cleanly!
    other_doc = _FreshDocWrapper(_DocCore(W, H, 2))
    with pytest.raises(RuntimeError, match="Active document changed"):
        recolor_swatch_on_document(other_doc, sess, 1, "#ff0000", add_blank_frame_fn=add_blank_frame)

    sess.low_conf_frames = [(2, 0.43, 1)]
    hit = jump_to_next_uncertain_frame(doc1_fresh, sess)
    assert hit == (2, 0.43, 1) and doc1_fresh.currentTime() == 2


def test_blender_gpv3_eberly_hole_bridging_zero_crossings_and_shadow_holes():
    """Verify 0 strict self-intersections on multi-hole / concave hole bridging AND ring-shadow hole preservation."""
    # 1. Ring-shaped binary shadow mask must preserve its lit center hole!
    W, H = 64, 64
    ring = bytearray(W * H)
    for y in range(H):
        for x in range(W):
            d2 = (x - 32) ** 2 + (y - 32) ** 2
            if 10 * 10 <= d2 <= 24 * 24:
                ring[y * W + x] = 255
    sh_polys = gp_pipeline.extract_binary_mask_polygons(ring, W, H, thresh=128, simplify_eps=0.75)
    assert len(sh_polys) == 1
    assert not gp_pipeline._point_in_poly(32.0, 32.0, sh_polys[0]), "Ring shadow must keep lit center hole!"
    assert gp_pipeline._point_in_poly(48.0, 32.0, sh_polys[0]), "Ring shadow body must be filled!"

    # 2. Concave C-like outer + 2 interior holes -> Eberly hole bridging must have ZERO strict edge crossings!
    mask = bytearray(96 * 80)
    for y in range(6, 74):
        for x in range(6, 90):
            # Concave notch intruding from top-center + two distinct holes
            in_notch = (36 <= x <= 58 and y <= 28)
            in_h1 = ((x - 24) ** 2 + (y - 44) ** 2) <= 9 * 9
            in_h2 = ((x - 70) ** 2 + (y - 44) ** 2) <= 9 * 9
            if not (in_notch or in_h1 or in_h2):
                mask[y * 96 + x] = 1
    polys = gp_pipeline._vectorize_mask_with_holes(mask, 96, 80, simplify_eps=0.8)
    assert len(polys) == 1
    poly = polys[0]
    assert not gp_pipeline._point_in_poly(24.0, 44.0, poly)
    assert not gp_pipeline._point_in_poly(70.0, 44.0, poly)
    # Verify zero strict self-intersections among non-bridge edges
    n = len(poly)
    strict_crossings = 0
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            c, d = poly[j], poly[(j + 1) % n]
            # Exact reversed keyhole bridge edges (a==d and b==c) are intentional zero-width slits, not crossings
            if (a == d and b == c) or (a == c and b == d):
                continue
            if gp_pipeline._segments_strictly_intersect(a, b, c, d):
                strict_crossings += 1
    assert strict_crossings == 0, f"Found {strict_crossings} self-intersecting edges in spliced polygon!"

    # 3. Full 2D donut + kage-sen propagation test
    def circ(cx, cy, rx, ry, n=40, a0=0.0, a1=2 * math.pi):
        return [(cx + rx * math.cos(a0 + (a1 - a0) * i / n), cy + ry * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]

    frames = []
    for k in range(3):
        ox = k * 0.15
        outer = gp_pipeline.Stroke2D(circ(ox, 0.0, 1.0, 1.0, 56, 0.03, 2 * math.pi - 0.03), [0.02] * 57, (14, 14, 16, 255), cyclic=False)
        hole = gp_pipeline.Stroke2D(circ(ox, 0.0, 0.34, 0.34, 32), [0.02] * 33, (14, 14, 16, 255), cyclic=True)
        kage_top = gp_pipeline.Stroke2D([(ox + 0.45, 0.90), (ox + 0.45, -0.90)], [0.02, 0.02], (0, 20, 255, 255), cyclic=False)
        seeds = []
        if k == 0:
            seeds.append(gp_pipeline.Stroke2D(circ(-0.62, 0.0, 0.10, 0.10, 12), [0.02] * 13, (230, 80, 60, 255), is_filled=True, fill_color_srgb=(230, 80, 60, 255), cyclic=True))
        frames.append(gp_pipeline.GPFrameInput(frame_number=1 + k * 2, line_strokes=[outer, hole, kage_top], seed_strokes=seeds))

    out = gp_pipeline.propagate_gp_sequence_2d(
        frames, raster_long_edge=384, max_gap_px=10, absorb_kage_sen=True, auto_shade_kage=True
    )
    assert len(out.swatches) == 2 and out.swatches[1].name == "Color 1 Shadow"
    for fnum in out.frame_numbers:
        fpolys = out.fill_polygons[fnum]
        assert len(fpolys) == 2


@pytest.mark.skipif(_find_blender() is None, reason="Blender 4.3+/5.x not installed")
def test_real_blender_5_extension_validate_install_guards_and_hole_cutout():
    """Install blender-cel-fill-v0.4.0.zip inside REAL Blender 5.2.1 LTS and verify safety, multi-object isolation, & donut holes."""
    blender = _find_blender()
    assert blender is not None
    subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts/build_plugins.py")],
        stdin=subprocess.DEVNULL, check=True, timeout=20,
    )
    zip_path = PROJECT_ROOT / "dist" / "blender-cel-fill-v0.4.0.zip"

    val = subprocess.run(
        [blender, "--background", "--factory-startup", "--command", "extension", "validate", str(zip_path)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )
    assert val.returncode == 0, f"Blender extension validate failed:\n{val.stdout}\n{val.stderr}"

    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ)
        env["BLENDER_USER_CONFIG"] = str(Path(td) / "config")
        env["BLENDER_USER_EXTENSIONS"] = str(Path(td) / "extensions")
        script = f"""
import math, bpy

res = bpy.ops.extensions.package_install_files(repo='user_default', filepath={str(zip_path)!r}, enable_on_install=True)
assert 'FINISHED' in res

def make_char(name, seed_rgb, include_donut=True):
    gp = bpy.data.grease_pencils.new(name)
    obj = bpy.data.objects.new(name, gp)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)

    def add_mat(mname, stroke=None, fill=None):
        m = bpy.data.materials.new(mname)
        bpy.data.materials.create_gpencil_data(m)
        if bpy.app.version < (5, 2, 0):
            m.grease_pencil.show_stroke = stroke is not None
            m.grease_pencil.show_fill = fill is not None
        if stroke: m.grease_pencil.color = stroke
        if fill: m.grease_pencil.fill_color = fill
        gp.materials.append(m)
        return len(gp.materials) - 1

    m_ink = add_mat(f'{{name}}_Ink', stroke=(0.005, 0.005, 0.008, 1.0))
    m_blue = add_mat(f'{{name}}_KageBlue', stroke=(0.0, 0.015, 1.0, 1.0))
    m_red = add_mat(f'{{name}}_KageRed', stroke=(1.0, 0.01, 0.01, 1.0))
    m_skin = add_mat(f'{{name}}_SeedSkin', fill=seed_rgb)
    m_eye = add_mat(f'{{name}}_SeedEye', fill=(0.06, 0.32, 0.80, 1.0))
    m_ring = add_mat(f'{{name}}_SeedRing', fill=(0.75, 0.08, 0.14, 1.0))

    ly_lines = gp.layers.new('Lines', set_active=True)
    ly_seeds = gp.layers.new('Cel Fill Seeds', set_active=False)

    def circ(cx, cz, rx, rz, n=52, a0=0.0, a1=2*math.pi):
        return [(cx + rx * math.cos(a0 + (a1 - a0) * i / n), 0.0, cz + rz * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]

    def write_s(layer, fnum, specs, filled=False):
        fr = layer.frames.new(fnum)
        d = fr.drawing
        d.add_strokes([len(p) for _m, _c, _r, p in specs])
        for i, (mi, cyc, rad, pts) in enumerate(specs):
            s = d.strokes[i]
            s.material_index = mi
            s.cyclic = cyc
            if filled and hasattr(s, 'fill_id'):
                s.fill_id = i + 1
                s.hide_stroke = True
            for j, co in enumerate(pts):
                s.points[j].position = co
                s.points[j].radius = rad
                s.points[j].opacity = 1.0
        d.tag_positions_changed()

    for k in range(5):
        fnum = 1 + k * 2
        ox = k * 0.16
        head = circ(ox, 0.28, 0.68, 0.72, 60, math.pi*0.5 + 0.022, math.pi*2.5 - 0.022)
        eye = circ(ox - 0.16, 0.38, 0.13, 0.14, 28)
        blue = [(ox + 0.68 * math.cos(0.95) + 0.08 * math.sin(t * math.pi), 0.0, 0.28 + 0.72 * math.sin(0.95) * (1.0 - 2.0 * t)) for t in [i/20 for i in range(21)]]
        red = [(ox + 0.68 * math.cos(2.05) * (1.0 - t) + 0.68 * math.cos(3.05) * t, 0.0, 0.28 + 0.72 * math.sin(2.05) * (1.0 - t) + 0.72 * math.sin(3.05) * t) for t in [i/16 for i in range(17)]]
        specs = [
            (m_ink, False, 0.015, head),
            (m_ink, True,  0.012, eye),
            (m_blue, False, 0.012, blue),
            (m_red, False, 0.012, red),
        ]
        if include_donut:
            specs.append((m_ink, True, 0.014, circ(ox, -0.82, 0.68, 0.28, 48)))
            specs.append((m_ink, True, 0.012, circ(ox, -0.82, 0.22, 0.10, 28)))
        write_s(ly_lines, fnum, specs, filled=False)

    s_specs = [
        (m_skin, True, 0.02, circ(-0.08, 0.08, 0.10, 0.10, 12)),
        (m_eye,  True, 0.02, circ(-0.16, 0.38, 0.06, 0.06, 12)),
    ]
    if include_donut:
        s_specs.append((m_ring, True, 0.02, circ(0.45, -0.82, 0.07, 0.07, 12)))
    write_s(ly_seeds, 1, s_specs, filled=True)
    return obj, gp

objA, gpA = make_char('CharA', (0.92, 0.66, 0.50, 1.0), include_donut=True)
props = bpy.context.scene.cel_fill_gp
assert props.last_summary == '', f'Expected empty initial status, got {{props.last_summary!r}}'
props.line_layer = 'Lines'
props.seed_layer = 'Cel Fill Seeds'

# Audit Blocker #1: Layer collision guard must reject without deleting Lines!
props.output_layer = 'Lines'
try:
    res_col = bpy.ops.cel_fill.propagate()
    assert 'CANCELLED' in res_col
except RuntimeError as exc:
    assert 'collides' in str(exc)
assert len(gpA.layers['Lines'].frames) == 5

props.output_layer = 'Cel Fill Flats'
props.max_gap_px = 10
props.raster_long_edge = 512
props.absorb_kage_sen = True
props.auto_shade_kage = True
props.hide_kage_materials = True
props.cel_shadow_enabled = True

assert 'FINISHED' in bpy.ops.cel_fill.propagate()
assert props.last_summary == 'Filled 5 frames', f'Unexpected status: {{props.last_summary!r}}'
flats = gpA.layers.get('Cel Fill Flats')
shadows = gpA.layers.get('Cel Fill Shadows')
assert flats is not None and len(flats.frames) == 5
assert shadows is not None and len(shadows.frames) == 5 and shadows.blend_mode == 'MULTIPLY'
assert gpA.layers.find('Cel Fill Flats') < gpA.layers.find('Cel Fill Shadows') < gpA.layers.find('Lines')
assert bpy.data.materials['CharA_KageBlue'].grease_pencil.hide is True
assert bpy.data.materials['CharA_KageRed'].grease_pencil.hide is True
# Seed materials must NEVER be hidden globally; Seeds layer itself is hidden after Fill shot!
assert bpy.data.materials['CharA_SeedSkin'].grease_pencil.hide is False
assert bpy.data.materials['CharA_SeedEye'].grease_pencil.hide is False
assert bpy.data.materials['CharA_SeedRing'].grease_pencil.hide is False
assert gpA.layers['Cel Fill Seeds'].hide is True
# Verify Blender 5.2+ per-stroke fill_id (distinct positive IDs) and hide_stroke=True on BOTH flats & shadows!
if bpy.app.version >= (5, 2, 0):
    for ly_chk in (flats, shadows):
        for f in ly_chk.frames:
            fids = [int(s.fill_id) for s in f.drawing.strokes]
            assert all(fid > 0 for fid in fids), f'{{ly_chk.name}} f={{f.frame_number}} had fill_id<=0: {{fids}}'
            assert len(set(fids)) == len(fids), f'{{ly_chk.name}} f={{f.frame_number}} had duplicate fill_ids: {{fids}}'
            assert all(bool(s.hide_stroke) for s in f.drawing.strokes), f'{{ly_chk.name}} f={{f.frame_number}} hide_stroke False'
# Verify donut transparent hole cutout stayed unpainted on EVERY frame (5 strokes: face, face shadow, face highlight, eye, donut ring — NO 6th fill for inner hole!)
for f in flats.frames:
    assert len(f.drawing.strokes) == 5, f'Frame {{f.frame_number}}: expected 5 strokes (hole unpainted), got {{len(f.drawing.strokes)}}'

# Audit Important #6: deleting last line frame + re-running while Seeds layer is hidden purges stale frame & restores kage-sen!
gpA.layers['Lines'].frames.remove(9)
props.hide_kage_materials = False
assert 'FINISHED' in bpy.ops.cel_fill.propagate()
assert sorted(f.frame_number for f in flats.frames) == [1, 3, 5, 7]
assert bpy.data.materials['CharA_KageBlue'].grease_pencil.hide is False
assert gpA.layers['Cel Fill Seeds'].hide is True

# Audit Blocker #2: Second GP object (CharB) must NOT clobber CharA's materials!
objB, gpB = make_char('CharB', (0.10, 0.78, 0.25, 1.0), include_donut=False)
props.line_layer = 'Lines'
props.seed_layer = 'Cel Fill Seeds'
props.output_layer = 'Cel Fill Flats'
assert 'FINISHED' in bpy.ops.cel_fill.propagate()
a_mats = [m.name for m in gpA.materials if m.name.startswith('CelFill_')]
b_mats = [m.name for m in gpB.materials if m.name.startswith('CelFill_')]
assert all('CharA' in n for n in a_mats) and all('CharB' in n for n in b_mats)
assert set(a_mats).isdisjoint(set(b_mats))
print('BLENDER_REAL_AUDIT_TEST_OK')
"""
        run = subprocess.run(
            [blender, "--background", "--factory-startup", "--python-expr", script],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        assert run.returncode == 0 and "BLENDER_REAL_AUDIT_TEST_OK" in run.stdout, f"STDOUT:\n{run.stdout}\nSTDERR:\n{run.stderr}"


def test_v04_held_barrier_warping_gap24_ray_cap_and_blender_compound_ink():
    """Verify flow-warped held barriers, explicit blank clear, Gap=24 interior ray cap, and Blender compound fill_id ink."""
    # 1. Stage-2 interior ray cap at Gap=24: decorative interior stroke 14 px from opposite wall must NOT slice box,
    #    while an open stroke 14 px from the canvas border MUST still seal to the border!
    W, H = 96, 80
    gray = np.full((H, W), 255, dtype=np.uint8)
    # Closed box [10..70, 10..60]
    gray[10:12, 10:70] = 0
    gray[58:60, 10:70] = 0
    gray[10:60, 10:12] = 0
    gray[10:60, 68:70] = 0
    # Decorative interior vertical stroke inside box ending 15 px shy of bottom wall (y=12..43, x=40)
    gray[12:43, 39:41] = 0
    c_cap = analyze_shot([gray], max_gap_px=24)
    rm = c_cap.frames[0].region_map
    assert int(rm[30, 25]) > 0 and int(rm[30, 25]) == int(rm[30, 55]), "Gap=24 interior ray sliced open decorative stroke!"

    # 2. Flow-warped held barriers + explicit blank keyframe clearing across 3 translating frames (18 px open gap!)
    W2, H2 = 96, 80
    frames_rgba: list[bytes] = []
    for t in range(3):
        ox = t * 10
        buf = bytearray([255] * (W2 * H2 * 4))
        for y in range(12, 60):
            for x in range(10 + ox, 54 + ox):
                on_top = y <= 14
                on_bot = y >= 57 and not (22 + ox <= x <= 40 + ox)  # 19 px bottom gap (wider than Gap=6!)
                on_lr = x <= 12 + ox or x >= 51 + ox
                if on_top or on_bot or on_lr:
                    off = (y * W2 + x) * 4
                    buf[off:off + 4] = bytes((12, 12, 12, 255))
        frames_rgba.append(bytes(buf))
    bar0 = bytearray(W2 * H2)
    for x in range(20, 43):
        bar0[58 * W2 + x] = 1
    # Frame 0 explicit barrier, Frame 1 held (warped +10 px!), Frame 2 explicit blank (clears barrier -> leaks to bg 0!)
    cache_hb = st_mod.analyze_shot_rgba(
        frames_rgba, W2, H2, max_gap_px=6, absorb_kage_sen=False,
        barrier_masks={0: bar0, 2: bytearray(W2 * H2)},
        held_barrier_frames={1},
        backend="c99",
    )
    assert cache_hb.frames[0].region_map[35 * W2 + 30] > 0, "Frame 0 explicit barrier must seal region"
    assert cache_hb.frames[1].region_map[35 * W2 + 40] > 0, "Frame 1 flow-warped held barrier must follow +10 px motion"
    assert cache_hb.frames[2].region_map[35 * W2 + 50] == 0, "Frame 2 explicit blank barrier must clear held barrier"

    # 3. Blender GPv3 compound shared-fill_id even-odd ink (outer ring + inner cutout sharing fill_id=1, hide_stroke=True)
    #    plus cropped bottom border zero-padding (left/right/top margins stay open so 4-corner exterior flood stops at hem!).
    outer_box = [(-0.35, -0.5), (-0.35, 0.35), (0.35, 0.35), (0.35, -0.5)]
    inner_cut = [(-0.27, -0.5), (-0.27, 0.27), (0.27, 0.27), (0.27, -0.5)]
    # Curved crown stroke above arch so top/left/right are NOT straight cropped borders while bottom v=-0.5 IS cropped
    crown = [(-0.48, 0.05), (0.0, 0.52), (0.48, 0.05)]
    st_out = gp_pipeline.Stroke2D(outer_box, [0.001] * 4, (0, 0, 0, 0), is_filled=True, fill_color_srgb=(0, 0, 0, 255), cyclic=True, fill_id=1, hide_stroke=True)
    st_in = gp_pipeline.Stroke2D(inner_cut, [0.001] * 4, (0, 0, 0, 0), is_filled=True, fill_color_srgb=(0, 0, 0, 255), cyclic=True, fill_id=1, hide_stroke=True)
    st_crown = gp_pipeline.Stroke2D(crown, [0.015] * 3, (12, 12, 12, 255), cyclic=False)
    seed_dab = gp_pipeline.Stroke2D([(0.0, 0.0), (0.02, 0.0)], [0.03, 0.03], (180, 175, 210, 255), cyclic=False)
    out_gp = gp_pipeline.propagate_gp_sequence_2d(
        [gp_pipeline.GPFrameInput(0, [st_out, st_in, st_crown], [seed_dab])],
        raster_long_edge=256, max_gap_px=6, absorb_kage_sen=False,
    )
    assert len(out_gp.fill_polygons[0]) == 1
    assert gp_pipeline._point_in_poly(0.0, 0.0, out_gp.fill_polygons[0][0].points_2d)
    assert gp_pipeline._point_in_poly(0.0, -0.45, out_gp.fill_polygons[0][0].points_2d), "Cropped bottom border must seal without padding leak!"
    assert out_gp.flagged_loops_2d == {}


def test_v04_native_acceptance_check_barriers_and_five_way_parity():
    """Verify native acceptance fixes: pinhole split, thick exterior barrier zero-spill,
    staircase endpoint bridging, Check U1/U2/U3 + explicit Empty suppression + same-label merge,
    Krita marching-ants Check selection, Blender Check loops, and 5-way bit-exact parity.
    """
    # 1. Pinhole split (two large regions joined by 1-px pinhole must split cleanly)
    W, H = 96, 64
    gray = np.full((H, W), 255, dtype=np.uint8)
    gray[6:58, 6:90] = 255
    gray[6:9, 6:90] = 0
    gray[55:58, 6:90] = 0
    gray[6:58, 6:9] = 0
    gray[6:58, 87:90] = 0
    # Dividing wall at x=47..49 with a 1-px pinhole at y=32
    gray[6:58, 47:50] = 0
    gray[32, 47:50] = 255
    fa_pin = analyze_shot([gray], max_gap_px=0).frames[0]
    r_left = int(fa_pin.region_map[32, 24])
    r_right = int(fa_pin.region_map[32, 70])
    assert r_left > 0 and r_right > 0 and r_left != r_right, "1-px pinhole between two large regions must split"

    # 2. Thick exterior-facing barrier must NOT spill paint outside the closed region,
    #    while sealing an open exterior gap cleanly.
    W2, H2 = 96, 80
    rgba_b = np.full((H2, W2, 4), 255, dtype=np.uint8)
    # Closed box [20..75, 20..60] with a 14-px open gap on right edge x=73..75, y=33..47
    rgba_b[20:23, 20:76] = (10, 10, 10, 255)
    rgba_b[57:60, 20:76] = (10, 10, 10, 255)
    rgba_b[20:60, 20:23] = (10, 10, 10, 255)
    rgba_b[20:33, 73:76] = (10, 10, 10, 255)
    rgba_b[47:60, 73:76] = (10, 10, 10, 255)
    # Thick 6-px barrier painted over the gap, sticking 4 px outside x=74..79
    bar_thick = np.zeros((H2, W2), dtype=np.uint8)
    bar_thick[31:49, 73:80] = 1
    fa_bar = analyze_shot_rgba([rgba_b], max_gap_px=4, barrier_masks={0: bar_thick}, absorb_kage_sen=False).frames[0]
    assert int(fa_bar.region_map[40, 45]) > 0, "Thick barrier must seal the open gap"
    assert int(fa_bar.region_map[40, 78]) == 0, "Exterior-facing half of thick barrier must stay bg 0 (zero spill)"

    # 3. Check gate: unlabelled interior region -> flagged (U3, conf=0.20); explicit Empty (0) suppresses flag;
    #    same-label merge stays high confidence; carved sub-pocket inside empty region gets flagged.
    def _make_frame(boxes: list[tuple[int, int, int, int]]) -> np.ndarray:
        img = np.full((120, 120, 4), 255, dtype=np.uint8)
        for x0, y0, x1, y1 in boxes:
            img[y0:y0 + 3, x0:x1] = (12, 12, 12, 255)
            img[y1 - 3:y1, x0:x1] = (12, 12, 12, 255)
            img[y0:y1, x0:x0 + 3] = (12, 12, 12, 255)
            img[y0:y1, x1 - 3:x1] = (12, 12, 12, 255)
        return img

    # Frame 0: left painted box (10..55, 10..110) + right empty box (65..110, 10..110)
    # Frame 1: character shifts slightly and carves a brand-new small sub-pocket (60..105, 84..110) inside empty area
    f0 = _make_frame([(10, 10, 55, 110), (65, 10, 110, 110)])
    f1 = _make_frame([(10, 10, 55, 110), (65, 10, 110, 86), (60, 84, 105, 110)])
    cache_chk = analyze_shot_rgba([f0, f1], max_gap_px=4, absorb_kage_sen=False)
    r_left0 = int(cache_chk.frames[0].region_map[50, 30])
    r_right0 = int(cache_chk.frames[0].region_map[50, 85])
    r_carved1 = int(cache_chk.frames[1].region_map[96, 82])
    assert r_left0 > 0 and r_right0 > 0 and r_carved1 > 0

    # Without explicit Empty lock on r_right0, r_right0 is flagged on Frame 0 (U3)
    res_unmarked = propagate_labels(cache_chk, {0: {r_left0: 1}})
    assert r_right0 in res_unmarked.flagged_regions(0.65).get(0, []), "Unmarked interior region on key 0 must be flagged"

    # With explicit Empty (0) lock on r_right0, Frame 0 has 0 flags, while carved sub-pocket r_carved1 on Frame 1 IS flagged!
    res_marked = propagate_labels(cache_chk, {0: {r_left0: 1, r_right0: 0}})
    assert 0 not in res_marked.flagged_regions(0.65), "Explicit Empty (0) lock must suppress U3 flag on key 0"
    assert r_carved1 in res_marked.flagged_regions(0.65).get(1, []), "Carved sub-pocket inside empty region must be flagged"
    # Count parity between flagged_regions() and low_confidence_frames()
    fl_map = res_marked.flagged_regions(0.65)
    lc_frames = res_marked.low_confidence_frames(0.65)
    assert dict((f, c) for f, _, c in lc_frames) == {f: len(rs) for f, rs in fl_map.items()}

    # 4. 5-way bit-exact parity across core.py (C99) <-> standalone (C99) <-> standalone (pure Python) <-> WASM <-> Pure TS
    f0_k = f0.copy()
    f0_k[30:55, 25:27] = (20, 60, 235, 255)  # blue kage-sen inside left box
    f1_k = f1.copy()
    f1_k[30:55, 27:29] = (20, 60, 235, 255)
    bar0_k = np.zeros((120, 120), dtype=np.uint8)
    bar0_k[58:62, 55:66] = 1
    c_core = analyze_shot_rgba([f0_k, f1_k], max_gap_px=6, barrier_masks={0: bar0_k}, absorb_kage_sen=True)
    r_core = propagate_labels(c_core, {0: {int(c_core.frames[0].region_map[20, 20]): 1}})

    c_st_c = st_mod.analyze_shot_rgba(
        [f0_k.tobytes(), f1_k.tobytes()], 120, 120, max_gap_px=6,
        barrier_masks={0: bytearray(bar0_k.tobytes())}, absorb_kage_sen=True, backend="c99",
    )
    r_st_c = st_mod.propagate_labels(c_st_c, {0: {int(c_st_c.frames[0].region_map[20 * 120 + 20]): 1}})

    c_st_py = st_mod.analyze_shot_rgba(
        [f0_k.tobytes(), f1_k.tobytes()], 120, 120, max_gap_px=6,
        barrier_masks={0: bytearray(bar0_k.tobytes())}, absorb_kage_sen=True, backend="python",
    )
    r_st_py = st_mod.propagate_labels(c_st_py, {0: {int(c_st_py.frames[0].region_map[20 * 120 + 20]): 1}})

    for t in range(2):
        rm_core = c_core.frames[t].region_map.ravel().tolist()
        assert rm_core == list(c_st_c.frames[t].region_map)
        assert rm_core == list(c_st_py.frames[t].region_map)
        assert r_core.region_labels[t].tolist() == r_st_c.region_labels[t]
        assert r_core.region_labels[t].tolist() == r_st_py.region_labels[t]
        assert np.allclose(r_core.region_conf[t], r_st_c.region_conf[t], atol=1e-5)
        assert np.allclose(r_core.region_conf[t], r_st_py.region_conf[t], atol=1e-5)
    assert r_core.flagged_regions(0.65) == r_st_c.flagged_regions(0.65) == r_st_py.flagged_regions(0.65)

    # Also cross-check against Node WASM & Pure TS in packages/cel-fill-core!
    node = shutil.which("node")
    if node:
        with tempfile.TemporaryDirectory() as td:
            p_in = Path(td) / "in.json"
            p_in.write_text(json.dumps({
                "w": 120, "h": 120,
                "frames": [list(f0_k.tobytes()), list(f1_k.tobytes())],
                "bar0": list(bar0_k.tobytes()),
                "seed_rid": int(c_core.frames[0].region_map[20, 20]),
            }))
            js_code = f"""
            import fs from 'node:fs';
            import {{ analyzeShotRgba, propagateLabels, initWasm, pureTsBackend, getWasmBackend }} from '{(PROJECT_ROOT / "packages/cel-fill-core/dist/index.js").as_posix()}';
            const d = JSON.parse(fs.readFileSync('{p_in.as_posix()}', 'utf8'));
            const frames = d.frames.map(a => new Uint8Array(a));
            const bars = new Map([[0, new Uint8Array(d.bar0)]]);
            const cTs = analyzeShotRgba(frames, d.w, d.h, {{ maxGapPx: 6, barrierMasks: bars, absorbKageSen: true, backend: pureTsBackend }});
            const rTs = propagateLabels(cTs, new Map([[0, new Map([[d.seed_rid, 1]])]]));
            await initWasm();
            const wa = getWasmBackend();
            if (!wa) throw new Error('WASM backend failed to load');
            const cWa = analyzeShotRgba(frames, d.w, d.h, {{ maxGapPx: 6, barrierMasks: bars, absorbKageSen: true, backend: wa }});
            const rWa = propagateLabels(cWa, new Map([[0, new Map([[d.seed_rid, 1]])]]));
            const out = {{
              rmTs: cTs.frames.map(f => Array.from(f.regionMap)),
              rmWa: cWa.frames.map(f => Array.from(f.regionMap)),
              lblTs: rTs.regionLabels.map(a => Array.from(a)),
              lblWa: rWa.regionLabels.map(a => Array.from(a)),
              confTs: rTs.regionConf.map(a => Array.from(a)),
              confWa: rWa.regionConf.map(a => Array.from(a)),
            }};
            process.stdout.write(JSON.stringify(out));
            """
            run_js = subprocess.run([node, "--input-type=module", "-e", js_code], capture_output=True, text=True, timeout=30)
            assert run_js.returncode == 0, f"Node parity failed: {run_js.stderr}"
            out_js = json.loads(run_js.stdout)
            for t in range(2):
                rm_core = c_core.frames[t].region_map.ravel().tolist()
                assert out_js["rmWa"][t] == rm_core, f"WASM regionMap mismatch on t={t}"
                assert out_js["rmTs"][t] == rm_core, f"Pure-TS regionMap mismatch on t={t}"
                assert out_js["lblWa"][t] == r_core.region_labels[t].tolist()
                assert out_js["lblTs"][t] == r_core.region_labels[t].tolist()
                assert np.allclose(out_js["confWa"][t], r_core.region_conf[t], atol=1e-5)
                assert np.allclose(out_js["confTs"][t], r_core.region_conf[t], atol=1e-5)

    # 5. Empty-merge return: dabbing a transient painted sub-pocket carved inside a Key-0 empty pocket
    #    must NOT spill paint forward when the pocket returns to its original Key-0 empty shape!
    #    Connected 4-region character: 3 painted boxes sharing ink walls with 1 large empty pocket [52..112, 8..112]
    e0 = _make_frame([(8, 8, 54, 40), (8, 38, 54, 74), (8, 72, 54, 112), (52, 8, 112, 112)])
    e1 = _make_frame([(8, 8, 54, 40), (8, 38, 54, 74), (8, 72, 54, 112), (52, 8, 112, 56), (52, 54, 112, 86), (52, 84, 112, 112)])
    e2 = e0.copy()
    c_em = analyze_shot_rgba([e0, e1, e2], max_gap_px=4, absorb_kage_sen=False)
    r_b0 = int(c_em.frames[0].region_map[22, 30])
    r_b1 = int(c_em.frames[0].region_map[58, 30])
    r_b2 = int(c_em.frames[0].region_map[95, 30])
    r_emp0 = int(c_em.frames[0].region_map[60, 85])
    r_up1 = int(c_em.frames[1].region_map[30, 85])
    r_mid1 = int(c_em.frames[1].region_map[70, 85])
    r_emp2 = int(c_em.frames[2].region_map[60, 85])
    # Dab both upper and middle transient pockets on Frame 1 -> Frame 2 must stay empty (0) with 0 spill & 0 false flags!
    res_em = propagate_labels(
        c_em,
        {0: {r_b0: 1, r_b1: 2, r_b2: 3, r_emp0: 0}, 1: {r_up1: 4, r_mid1: 4}},
    )
    assert int(res_em.region_labels[1][r_up1]) == 4 and int(res_em.region_labels[1][r_mid1]) == 4
    assert int(res_em.region_labels[2][r_emp2]) == 0, "Empty pocket returning to Key-0 shape must preserve air (0 spill)!"
    assert r_emp2 not in res_em.flagged_regions(0.65).get(2, []), "Returning Key-0 empty pocket must not false-flag U2!"
    # Verify standalone matches bit-for-bit on empty-merge return
    c_em_st = st_mod.analyze_shot_rgba([e0.tobytes(), e1.tobytes(), e2.tobytes()], 120, 120, max_gap_px=4, absorb_kage_sen=False, backend="c99")
    r_em_st = st_mod.propagate_labels(c_em_st, {0: {r_b0: 1, r_b1: 2, r_b2: 3, r_emp0: 0}, 1: {r_up1: 4, r_mid1: 4}})
    assert r_em_st.region_labels[2][r_emp2] == 0 and res_em.flagged_regions(0.65) == r_em_st.flagged_regions(0.65)


def test_host_c99_helpers_bit_exact_parity():
    """Verify 0-byte-diff parity between host-only C99 helpers (#ifndef __wasm__) and pure-Python fallbacks."""
    from cel_fill import standalone as st_mod

    if st_mod._try_load_c_accel() is None:
        pytest.skip("C99 compiler not available")

    W, H = 96, 80
    # 1. BGRA/RGBA conversions & barrier mask
    raw_bgra = bytearray(W * H * 4)
    for i in range(W * H):
        o = i * 4
        raw_bgra[o] = (i * 17) & 255
        raw_bgra[o + 1] = (i * 31) & 255
        raw_bgra[o + 2] = (i * 47) & 255
        raw_bgra[o + 3] = (i * 53) & 255
    assert st_mod.bgra_to_rgba(raw_bgra, backend="c99") == st_mod.bgra_to_rgba(raw_bgra, backend="python")
    rgba_buf = st_mod.bgra_to_rgba(raw_bgra, backend="c99")
    assert st_mod.rgba_to_gray_over_white(rgba_buf, W, H, backend="c99") == st_mod.rgba_to_gray_over_white(rgba_buf, W, H, backend="python")
    assert st_mod.bgra_to_barrier_mask(raw_bgra, W, H, 32, backend="c99") == st_mod.bgra_to_barrier_mask(raw_bgra, W, H, 32, backend="python")

    # 2. Full kage-sen + multi-frame relock + seed extraction + BGRA renderers C99 vs Python
    frames_bgra = []
    for t in range(3):
        buf = bytearray([255] * (W * H * 4))
        ox = t * 4
        for y in range(10, 68):
            for x in range(12 + ox, 76 + ox):
                o = (y * W + x) * 4
                if y <= 12 or y >= 65 or x <= 14 + ox or x >= 73 + ox:
                    buf[o:o+4] = bytes((14, 14, 16, 255))
                elif 13 <= y <= 64 and 44 + ox <= x <= 46 + ox:
                    buf[o:o+4] = bytes((255, 20, 0, 255))  # blue kage-sen in BGRA
                elif 13 <= y <= 64 and 26 + ox <= x <= 28 + ox:
                    buf[o:o+4] = bytes((0, 20, 255, 255))  # red kage-sen in BGRA
        frames_bgra.append(bytes(buf))
    seed0 = bytearray(W * H * 4)
    for y in range(28, 46):
        for x in range(32, 40):
            o = (y * W + x) * 4
            seed0[o:o+4] = bytes((100, 180, 240, 255))
    c_c = st_mod.analyze_shot_bgra(frames_bgra, W, H, max_gap_px=4, absorb_kage_sen=True, backend="c99")
    c_p = st_mod.analyze_shot_bgra(frames_bgra, W, H, max_gap_px=4, absorb_kage_sen=True, backend="python")
    for t in range(3):
        assert c_c.frames[t].region_map == c_p.frames[t].region_map
        assert c_c.frames[t].open_areas == c_p.frames[t].open_areas
        assert c_c.frames[t].kage_border_channels == c_p.frames[t].kage_border_channels
        assert c_c.obj_relock_geom[t] == c_p.obj_relock_geom[t]

    pm_c, sw_c = {}, []
    pm_p, sw_p = {}, []
    ed_c = st_mod.extract_seeds_from_bgra(c_c.frames[0], bytes(seed0), pm_c, sw_c, backend="c99")
    ed_p = st_mod.extract_seeds_from_bgra(c_p.frames[0], bytes(seed0), pm_p, sw_p, backend="python")
    assert ed_c == ed_p and sw_c == sw_p
    ed_c, sw_c = st_mod.auto_seed_kage_regions(c_c.frames[0], ed_c, sw_c)
    ed_p, sw_p = st_mod.auto_seed_kage_regions(c_p.frames[0], ed_p, sw_p)
    r_c = st_mod.propagate_labels(c_c, {0: ed_c})
    r_p = st_mod.propagate_labels(c_p, {0: ed_p})
    for t in range(3):
        lbl_c = r_c.render_frame(t, backend="c99")
        lbl_p = r_p.render_frame(t, backend="python")
        assert lbl_c == lbl_p
        fb_c = st_mod.render_flat_bgra_from_regions(c_c.frames[t].region_map, r_c.region_labels[t], sw_c, backend="c99")
        fb_p = st_mod.render_flat_bgra(lbl_p, sw_p, backend="python")
        assert fb_c == fb_p
        assert st_mod.render_flat_bgra(lbl_c, sw_c, backend="c99") == fb_p
        assert st_mod.render_clean_ink_bgra(c_c.frames[t].ink_alpha, backend="c99") == st_mod.render_clean_ink_bgra(c_p.frames[t].ink_alpha, backend="python")
        sh = st_mod.compute_cel_shadow(lbl_c, W, H, backend="c99")
        assert st_mod.render_shadow_bgra(sh, "#584c7a", backend="c99") == st_mod.render_shadow_bgra(sh, "#584c7a", backend="python")

    # 3. Blender GPv3 C99 rasterizers, bbox loop tracers, and self-intersection parity
    b1, b2 = bytearray([255] * (W * H * 4)), bytearray([255] * (W * H * 4))
    poly = [(15.2, 14.8), (78.6, 18.3), (72.1, 64.9), (18.4, 59.7)]
    hole = [(32.5, 28.0), (54.0, 28.0), (54.0, 48.0), (32.5, 48.0)]
    gp_pipeline._fill_compound_polygons_rgba(b1, W, H, [poly, hole], (16, 18, 22, 255), overwrite=False, backend="c99")
    gp_pipeline._fill_compound_polygons_rgba(b2, W, H, [poly, hole], (16, 18, 22, 255), overwrite=False, backend="python")
    assert b1 == b2
    gp_pipeline._fill_compound_polygons_rgba(b1, W, H, [poly, hole], (200, 80, 40, 255), overwrite=True, backend="c99")
    gp_pipeline._fill_compound_polygons_rgba(b2, W, H, [poly, hole], (200, 80, 40, 255), overwrite=True, backend="python")
    assert b1 == b2
    gp_pipeline._draw_polyline_rgba(b1, W, H, poly, [1.8, 2.2, 1.5, 2.0], (14, 14, 16, 255), cyclic=True, backend="c99")
    gp_pipeline._draw_polyline_rgba(b2, W, H, poly, [1.8, 2.2, 1.5, 2.0], (14, 14, 16, 255), cyclic=True, backend="python")
    assert b1 == b2

    bow_tie = [(0.0, 0.0), (10.0, 10.0), (10.0, 0.0), (0.0, 10.0)]
    clean_sq = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert gp_pipeline._loop_has_self_intersection(bow_tie, backend="c99") is True
    assert gp_pipeline._loop_has_self_intersection(bow_tie, backend="python") is True
    assert gp_pipeline._loop_has_self_intersection(clean_sq, backend="c99") is False
    assert gp_pipeline._loop_has_self_intersection(clean_sq, backend="python") is False

    # Trace crack loops C99 vs Python: exact same area set
    rm0 = c_c.frames[0].region_map
    lib = st_mod._try_load_c_accel()
    for rid in range(1, c_c.frames[0].n_regions):
        lc = gp_pipeline._trace_region_loops_c99(lib, rm0, c_c.frames[0].ink_alpha, c_c.frames[0].kage_map, W, H, rid, c_c.frames[0].regions[rid].bbox, True)
        # Compare against mask-based C99 and Python loop areas
        lc_no_tuck = gp_pipeline._trace_region_loops_c99(lib, rm0, None, None, W, H, rid, c_c.frames[0].regions[rid].bbox, False)
        fmask = bytearray(1 if rm0[i] == rid else 0 for i in range(W * H))
        lp_no_tuck = gp_pipeline._trace_mask_loops(fmask, W, H, backend="python")
        assert sorted(gp_pipeline._signed_area_2d(l) for l in lc_no_tuck) == sorted(gp_pipeline._signed_area_2d(l) for l in lp_no_tuck)
        assert len(lc) >= 1

    # 4. Krita _read_node_bgra_at static vs animated pixelDataAtTime safety regression
    from krita_cel_fill import extension as krita_ext

    class _MockDoc:
        def __init__(self): self.t = 0; self.switches = 0
        def setCurrentTime(self, t: int): self.t = t; self.switches += 1
        def waitForDone(self): pass

    class _MockNode:
        def __init__(self, animated: bool, data: bytes):
            self._anim = animated
            self._data = data
        def animated(self) -> bool: return self._anim
        def pixelDataAtTime(self, _x, _y, _w, _h, _t) -> bytes:
            return self._data if self._anim else b""
        def pixelData(self, _x, _y, _w, _h) -> bytes: return self._data

    md = _MockDoc()
    sample = bytes([1, 2, 3, 255] * (4 * 4))
    assert krita_ext._read_node_bgra_at(md, _MockNode(True, sample), 4, 4, 3) == sample
    assert krita_ext._read_node_bgra_at(md, _MockNode(False, sample), 4, 4, 3) == sample
    assert md.switches == 0, "Neither animated pixelDataAtTime nor static pixelData should trigger setCurrentTime!"
