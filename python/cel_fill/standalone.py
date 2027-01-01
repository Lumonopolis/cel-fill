"""Self-contained zero-pip, zero-NumPy, zero-PIL cel-fill engine for Krita & Blender plugins.

Uses stdlib ctypes + bundled _accel.c for native C99 speed whenever a C compiler is present,
and falls back seamlessly to a bit-exact pure-Python stdlib implementation when no compiler
(and no NumPy/PIL) is installed.
"""
from __future__ import annotations

from array import array
import ctypes
from dataclasses import dataclass, field
import hashlib
import math
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading

INF_DIST = 1073741823
_C_LIB: ctypes.CDLL | None = None
_C_TRIED = False
_C_LOCK = threading.Lock()
_HEX_RE = re.compile(r"^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_PACK_F = struct.Struct("<f").pack
_UNPACK_F = struct.Struct("<f").unpack
_FLT_MAX = 3.4028234663852886e38


def _f32(x: float) -> float:
    if not math.isfinite(x):
        return x
    if x > _FLT_MAX:
        return math.inf
    if x < -_FLT_MAX:
        return -math.inf
    return _UNPACK_F(_PACK_F(x))[0]


def _cleanf32(x: float, default: float, lo: float, hi: float) -> float:
    xf = _f32(x)
    if not math.isfinite(xf):
        return _f32(default)
    lof = _f32(lo)
    hif = _f32(hi)
    return lof if xf < lof else (hif if xf > hif else xf)


def _clampf32(x: float, lo: float, hi: float) -> float:
    xf = _f32(x)
    lof = _f32(lo)
    hif = _f32(hi)
    return lof if xf < lof else (hif if xf > hif else xf)


def _dims_ok(W: int, H: int) -> bool:
    return W > 0 and H > 0 and W <= 30000 and H <= 30000 and (W * H) <= 67108864


def _lroundf(x: float) -> int:
    return int(math.floor(x + 0.5)) if x >= 0.0 else -int(math.floor(-x + 0.5))


def _clampf(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else (hi if x > hi else x)


def _pick_c_compiler() -> str | None:
    env_cc = os.environ.get("CC", "").strip()
    if env_cc:
        found = shutil.which(env_cc) or (env_cc if Path(env_cc).is_file() else None)
        if found:
            return found
    for name in ("cc", "clang", "gcc"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _is_safe_cache_dir(d: Path) -> bool:
    try:
        st = os.lstat(d)
        if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
            return False
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            return False
        if os.name != "nt" and (st.st_mode & 0o022) != 0:
            return False
        return os.access(d, os.W_OK)
    except OSError:
        return False


def _cache_dir() -> Path:
    candidates = []
    env_dir = os.environ.get("CEL_FILL_CACHE_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    # Inside Blender 4.2+ Extensions, keep compiled cache inside the extension's user data directory.
    try:
        import bpy  # type: ignore[import-not-found]

        if hasattr(bpy.utils, "extension_path_user") and __package__:
            pkg_parts = __package__.split(".")
            ext_pkg = ".".join(pkg_parts[:3]) if len(pkg_parts) >= 3 else __package__
            ext_dir = bpy.utils.extension_path_user(ext_pkg, path="cache", create=True)
            if ext_dir:
                candidates.append(Path(ext_dir))
    except Exception:
        pass
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        candidates.append(Path(xdg) / "cel-fill")
    else:
        candidates.append(Path.home() / ".cache" / "cel-fill")
    uid_tag = f"-{os.getuid()}" if hasattr(os, "getuid") else ""
    candidates.append(Path(tempfile.gettempdir()) / f"cel-fill-cache{uid_tag}")
    for d in candidates:
        try:
            d.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(d, 0o700)
                except OSError:
                    pass
            if _is_safe_cache_dir(d):
                return d
        except OSError:
            continue
    return Path(tempfile.mkdtemp(prefix="cel-fill-cache-"))


def _try_load_c_accel() -> ctypes.CDLL | None:
    global _C_LIB, _C_TRIED
    if _C_TRIED:
        return _C_LIB
    with _C_LOCK:
        if _C_TRIED:
            return _C_LIB
        here = Path(__file__).resolve().parent
        src = here / "_accel.c"
        if not src.is_file():
            _C_TRIED = True
            return None
        compiler = _pick_c_compiler()
        if not compiler:
            _C_TRIED = True
            return None
        tmp_so: Path | None = None
        try:
            src_hash = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
            ext = ".dylib" if sys.platform == "darwin" else (".dll" if os.name == "nt" else ".so")
            arch = platform.machine().lower() or "unknown"
            cc_tag = Path(compiler).name
            cache_dir = _cache_dir()
            so = cache_dir / f"_accel_{src_hash}_fp0_{sys.platform}_{arch}_{cc_tag}{ext}"
            if not so.exists():
                tmp_so = cache_dir / f"._accel_{src_hash}_{os.getpid()}_{threading.get_ident()}{ext}"
                cmd = [compiler, "-O3", "-ffp-contract=off", "-shared", "-std=c99", str(src), "-o", str(tmp_so)]
                if os.name != "nt":
                    cmd.insert(4, "-fPIC")
                    cmd.append("-lm")
                kwargs: dict = {}
                if os.name == "nt":
                    kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.check_call(
                    cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs
                )
                os.replace(tmp_so, so)
                tmp_so = None
            lib = ctypes.CDLL(str(so))
            u8p = ctypes.POINTER(ctypes.c_uint8)
            i32p = ctypes.POINTER(ctypes.c_int32)
            f32p = ctypes.POINTER(ctypes.c_float)
            f64p = ctypes.POINTER(ctypes.c_double)
            vp = ctypes.c_void_p

            lib.cf_edt_sq.argtypes = [u8p, i32p, ctypes.c_int, ctypes.c_int]
            lib.cf_extract_ink.argtypes = [u8p, u8p, u8p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            lib.cf_extract_kage_sen.argtypes = [
                u8p, u8p, u8p, u8p, u8p,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ]
            lib.cf_segment_frame_barrier.argtypes = [
                u8p, u8p, u8p, i32p, i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ]
            lib.cf_segment_frame_barrier.restype = ctypes.c_int
            lib.cf_compute_coarse_flow.argtypes = [
                i32p, i32p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ]
            lib.cf_flow_pyr_bytes.argtypes = [ctypes.c_int, ctypes.c_int]
            lib.cf_flow_pyr_bytes.restype = ctypes.c_int
            lib.cf_build_flow_pyr.argtypes = [i32p, ctypes.c_int, ctypes.c_int, u8p]
            lib.cf_compute_coarse_flow_pyr.argtypes = [
                u8p, u8p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ]
            lib.cf_region_stats_and_rag.argtypes = [
                i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p, f64p, f64p, i32p, i32p, i32p,
            ]
            lib.cf_open_areas.argtypes = [
                i32p, u8p, i32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p,
            ]
            lib.cf_hungarian_f64.argtypes = [f64p, ctypes.c_int, ctypes.c_int, i32p]
            lib.cf_warped_overlap.argtypes = [
                i32p, i32p, f32p, f32p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p,
            ]
            lib.cf_compute_cel_shadow.argtypes = [
                i32p, ctypes.c_int, ctypes.c_int,
                ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
                u8p,
            ]
            # Host-only C99 helpers (#ifndef __wasm__)
            lib.cf_bgra_to_rgba.argtypes = [vp, u8p, ctypes.c_int]
            lib.cf_rgba_to_gray_over_white.argtypes = [vp, u8p, ctypes.c_int]
            lib.cf_bgra_to_barrier_mask.argtypes = [vp, u8p, ctypes.c_int, ctypes.c_int]
            lib.cf_render_labels_from_regions.argtypes = [i32p, i32p, ctypes.c_int, ctypes.c_int, i32p]
            lib.cf_render_flat_bgra_from_regions.argtypes = [
                i32p, i32p, ctypes.c_int, u8p, ctypes.c_int, ctypes.c_int, u8p,
            ]
            lib.cf_render_flat_bgra.argtypes = [i32p, u8p, ctypes.c_int, ctypes.c_int, u8p]
            lib.cf_render_clean_ink_bgra.argtypes = [vp, ctypes.c_int, u8p]
            lib.cf_render_shadow_bgra.argtypes = [
                vp, ctypes.c_int, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, u8p,
            ]
            lib.cf_overlap_row_col_sums.argtypes = [i32p, ctypes.c_int, ctypes.c_int, i32p, i32p]
            lib.cf_kage_borders.argtypes = [
                i32p, u8p, ctypes.c_int, ctypes.c_int, ctypes.c_int, i32p, i32p, i32p, ctypes.c_int,
            ]
            lib.cf_kage_borders.restype = ctypes.c_int
            lib.cf_extract_seeds_bgra.argtypes = [
                i32p, i32p, vp, i32p, ctypes.c_int, ctypes.c_int, i32p, i32p, i32p, ctypes.c_int,
            ]
            lib.cf_extract_seeds_bgra.restype = ctypes.c_int
            lib.cf_relock_object_pair.argtypes = [
                ctypes.c_int, ctypes.c_int,
                f64p, f64p, f64p, f64p, f64p, i32p, i32p, i32p, i32p, f64p,
                f64p, f64p, f64p, f64p, f64p, i32p, i32p, i32p, i32p, i32p, f64p,
                ctypes.c_int, i32p,
            ]
            lib.cf_relock_object_pair.restype = ctypes.c_double
            lib.cf_raster_polyline_rgba.argtypes = [
                u8p, ctypes.c_int, ctypes.c_int, f64p, f64p, ctypes.c_int,
                ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_int,
            ]
            lib.cf_raster_compound_polys_rgba.argtypes = [
                u8p, ctypes.c_int, ctypes.c_int, f64p, i32p, ctypes.c_int,
                ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_int,
            ]
            lib.cf_trace_region_loops_bbox.argtypes = [
                i32p, u8p, u8p, ctypes.c_int, ctypes.c_int, ctypes.c_int32,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                i32p, ctypes.c_int, i32p, ctypes.c_int, i32p,
            ]
            lib.cf_trace_region_loops_bbox.restype = ctypes.c_int
            lib.cf_trace_mask_loops_bbox.argtypes = [
                u8p, ctypes.c_int, ctypes.c_int, i32p, ctypes.c_int, i32p, ctypes.c_int, i32p,
            ]
            lib.cf_trace_mask_loops_bbox.restype = ctypes.c_int
            lib.cf_loop_has_self_intersection.argtypes = [f64p, ctypes.c_int]
            lib.cf_loop_has_self_intersection.restype = ctypes.c_int
            _C_LIB = lib
        except Exception:
            if tmp_so is not None:
                try:
                    tmp_so.unlink(missing_ok=True)
                except OSError:
                    pass
            _C_LIB = None
        finally:
            _C_TRIED = True
        return _C_LIB


def _u8_ptr(buf: bytearray) -> ctypes.POINTER(ctypes.c_uint8):
    return (ctypes.c_uint8 * len(buf)).from_buffer(buf)


def _ro_ptr(buf: bytes | bytearray) -> ctypes.c_void_p:
    if isinstance(buf, bytearray):
        return ctypes.cast((ctypes.c_uint8 * len(buf)).from_buffer(buf), ctypes.c_void_p)
    return ctypes.cast(ctypes.c_char_p(buf), ctypes.c_void_p)


def _i32_ptr(buf: array) -> ctypes.POINTER(ctypes.c_int32):
    return (ctypes.c_int32 * len(buf)).from_buffer(buf)


def _f32_ptr(buf: array) -> ctypes.POINTER(ctypes.c_float):
    return (ctypes.c_float * len(buf)).from_buffer(buf)


def _f64_ptr(buf: array) -> ctypes.POINTER(ctypes.c_double):
    return (ctypes.c_double * len(buf)).from_buffer(buf)


def active_backend_name(pref: str = "auto") -> str:
    if pref == "python":
        return "python"
    lib = _try_load_c_accel()
    if pref == "c99" and lib is None:
        raise RuntimeError("Native C99 accelerator requested but no C99 compiler / _accel.c is available.")
    return "c99" if lib is not None else "python"


# ---------------------------------------------------------------------------
# Pure-Python Stdlib Pixel Kernels (bit-exact mirror of _accel.c)
# ---------------------------------------------------------------------------

def _edt_1d_int(f: list[int], d: list[int], v: list[int], z: list[float], n: int) -> None:
    k = 0
    v[0] = 0
    z[0] = -1e18
    z[1] = 1e18
    for q in range(1, n):
        fq = float(f[q])
        qq = float(q * q)
        while True:
            vk = v[k]
            s = ((fq + qq) - (float(f[vk]) + float(vk * vk))) / (2.0 * (q - vk))
            if s <= z[k]:
                k -= 1
                if k < 0:
                    k = 0
                    break
            else:
                break
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = 1e18
    k = 0
    for q in range(n):
        while z[k + 1] < float(q):
            k += 1
        vk = v[k]
        dq = q - vk
        val = dq * dq + f[vk]
        d[q] = INF_DIST if val > INF_DIST else val


def _py_edt_sq(wall: bytearray, W: int, H: int) -> array:
    max_dim = W if W > H else H
    f = [0] * max_dim
    d = [0] * max_dim
    v = [0] * max_dim
    z = [0.0] * (max_dim + 1)
    tmp = array("i", [0]) * (W * H)
    out = array("i", [0]) * (W * H)
    for x in range(W):
        for y in range(H):
            f[y] = 0 if wall[y * W + x] else INF_DIST
        _edt_1d_int(f, d, v, z, H)
        for y in range(H):
            tmp[y * W + x] = d[y]
    for y in range(H):
        base = y * W
        for x in range(W):
            f[x] = tmp[base + x]
        _edt_1d_int(f, d, v, z, W)
        for x in range(W):
            out[base + x] = d[x]
    return out


def _py_apply_ridge_hysteresis(ink_alpha: bytearray, is_ink: bytearray, W: int, H: int, ink_threshold: int) -> None:
    weak_thresh = (ink_threshold * 3) // 8
    if weak_thresh < 28:
        weak_thresh = 28
    if weak_thresh >= ink_threshold or W < 5 or H < 5:
        return
    N = W * H
    ridge = bytearray(N)
    offs = (1, W, W + 1, -W + 1)
    for y in range(2, H - 2):
        row = y * W
        for x in range(2, W - 2):
            i = row + x
            if is_ink[i]:
                continue
            c = ink_alpha[i]
            if c < weak_thresh:
                continue
            for off in offs:
                p1 = ink_alpha[i + off]
                m1 = ink_alpha[i - off]
                if c > p1 + 8 and c > m1 + 8:
                    ridge[i] = 1
                    break
                p2 = ink_alpha[i + 2 * off]
                m2 = ink_alpha[i - 2 * off]
                if (c > m1 + 8 and c + 10 >= p1 and c > p2 + 8) or (
                    c > p1 + 8 and c + 10 >= m1 and c > m2 + 8
                ):
                    ridge[i] = 1
                    break
    q = [i for i in range(N) if is_ink[i]]
    qh = 0
    d8 = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
    while qh < len(q):
        cur = q[qh]
        qh += 1
        cx = cur % W
        cy = cur // W
        for dx, dy in d8:
            nx = cx + dx
            ny = cy + dy
            if 0 <= nx < W and 0 <= ny < H:
                ni = ny * W + nx
                if ridge[ni] and not is_ink[ni]:
                    is_ink[ni] = 1
                    q.append(ni)


def _py_extract_ink(gray: bytearray, W: int, H: int, ink_threshold: int, denoise_mode: int) -> tuple[bytearray, bytearray]:
    N = W * H
    ink_alpha = bytearray(N)
    is_ink = bytearray(N)
    use_denoise = denoise_mode == 2
    if denoise_mode == 1:
        s1 = 0.0
        s2 = 0.0
        cnt = 0
        for y in range(H):
            if 4 <= y < H - 4:
                continue
            row = y * W
            for x in range(W):
                val = gray[row + x]
                if val > 170:
                    s1 += val
                    s2 += val * val
                    cnt += 1
        if cnt > 64:
            mean = s1 / cnt
            if (s2 / cnt - mean * mean) > 25.0:
                use_denoise = True

    if not use_denoise:
        for i in range(N):
            a = 255 - gray[i]
            ink_alpha[i] = a
            if a >= ink_threshold:
                is_ink[i] = 1
        _py_apply_ridge_hysteresis(ink_alpha, is_ink, W, H, ink_threshold)
        return ink_alpha, is_ink

    bw = (W + 7) >> 3
    bh = (H + 7) >> 3
    bg_grid = bytearray(bw * bh)
    for by in range(bh):
        y0 = by << 3
        y1 = H if y0 + 8 > H else y0 + 8
        for bx in range(bw):
            x0 = bx << 3
            x1 = W if x0 + 8 > W else x0 + 8
            s = 0
            cnt = 0
            mx = 0
            for y in range(y0, y1):
                row = y * W
                for x in range(x0, x1):
                    v = gray[row + x]
                    if v > mx:
                        mx = v
                    if v > 180:
                        s += v
                        cnt += 1
            bg_grid[by * bw + bx] = (s // cnt) if cnt > 8 else (mx if mx > 180 else 240)
    bg_sm = bytearray(bw * bh)
    for by in range(bh):
        for bx in range(bw):
            acc = 0
            cnt = 0
            for dy in (-1, 0, 1):
                ny = by + dy
                if 0 <= ny < bh:
                    for dx in (-1, 0, 1):
                        nx = bx + dx
                        if 0 <= nx < bw:
                            acc += bg_grid[ny * bw + nx]
                            cnt += 1
            bg_sm[by * bw + bx] = acc // cnt

    raw = bytearray(N)
    for y in range(H):
        by = y >> 3
        if by >= bh:
            by = bh - 1
        row = y * W
        brow = by * bw
        for x in range(W):
            bx = x >> 3
            if bx >= bw:
                bx = bw - 1
            bg = bg_sm[brow + bx]
            diff = bg - gray[row + x]
            if diff > 18:
                v = (diff * 255) // (bg if bg > 32 else 32)
                raw[row + x] = 255 if v > 255 else v

    for y in range(H):
        row = y * W
        for x in range(W):
            idx = row + x
            v = raw[idx]
            if v < 35:
                continue
            nb_strong = 0
            for dy in (-1, 0, 1):
                ny = y + dy
                if 0 <= ny < H:
                    nrow = ny * W
                    for dx in (-1, 0, 1):
                        if dx == 0 and dy == 0:
                            continue
                        nx = x + dx
                        if 0 <= nx < W and raw[nrow + nx] >= 48:
                            nb_strong += 1
            if not (nb_strong < 2 and v < 180):
                ink_alpha[idx] = v
                if v >= ink_threshold:
                    is_ink[idx] = 1

    _py_apply_ridge_hysteresis(ink_alpha, is_ink, W, H, ink_threshold)
    return ink_alpha, is_ink


def _py_extract_kage_sen(
    rgba: bytearray, W: int, H: int, ink_threshold: int, chroma_thresh: int, kage_mask_flags: int
) -> tuple[bytearray, bytearray, bytearray, bytearray]:
    N = W * H
    main_ink = bytearray(N)
    wall_alpha = bytearray(N)
    is_wall = bytearray(N)
    kage_type = bytearray(N)
    ct = max(12, min(220, int(chroma_thresh)))
    it = max(8, min(250, int(ink_threshold)))
    chroma_buf = bytearray(N)
    black_buf = bytearray(N)
    hue_buf = bytearray(N)
    kage_seed = bytearray(N)

    for i in range(N):
        off = i * 4
        a = rgba[off + 3]
        inv_a = 255 - a
        r = (rgba[off] * a + 255 * inv_a + 127) // 255
        g = (rgba[off + 1] * a + 255 * inv_a + 127) // 255
        b = (rgba[off + 2] * a + 255 * inv_a + 127) // 255

        cmax = r if (r >= g and r >= b) else (g if g >= b else b)
        cmin = r if (r <= g and r <= b) else (g if g <= b else b)
        chroma = cmax - cmin
        black_den = 255 - cmax
        lum = (77 * r + 150 * g + 29 * b + 128) >> 8
        achrom = 255 - lum
        if achrom < 0:
            achrom = 0
        elif achrom > 255:
            achrom = 255

        chroma_buf[i] = chroma
        black_buf[i] = black_den

        raw_ch = 0
        if chroma >= 12:
            if r > g and r >= b:
                raw_ch = 1
            elif b >= r and b >= g:
                raw_ch = 2
            else:
                raw_ch = 3
            hue_buf[i] = raw_ch
        ch = raw_ch if chroma >= ct else 0
        enabled = ch > 0 and ((kage_mask_flags & (1 << (ch - 1))) != 0)

        if enabled and chroma * 2 >= black_den:
            wa = chroma if chroma > achrom else achrom
            kage_type[i] = ch
            kage_seed[i] = 1
            main_ink[i] = 0
            wall_alpha[i] = wa
            is_wall[i] = 1 if (wa >= it or chroma >= ct + 24) else 0
        elif enabled and chroma * 2 < black_den:
            kage_type[i] = 0
            main_ink[i] = black_den
            wall_alpha[i] = achrom
            is_wall[i] = 1 if (black_den >= it or achrom >= it) else 0
        else:
            kage_type[i] = 0
            main_ink[i] = achrom
            wall_alpha[i] = achrom
            is_wall[i] = 1 if achrom >= it else 0

    d8 = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
    for _ in range(2):
        ring_next = bytearray(kage_seed)
        for y in range(H):
            row = y * W
            for x in range(W):
                i = row + x
                if kage_seed[i]:
                    continue
                chv = chroma_buf[i]
                if chv < 12 or black_buf[i] > chv * 2:
                    continue
                hch = hue_buf[i]
                if hch <= 0 or ((kage_mask_flags & (1 << (hch - 1))) == 0):
                    continue
                for dx, dy in d8:
                    nx = x + dx
                    ny = y + dy
                    if 0 <= nx < W and 0 <= ny < H and kage_seed[ny * W + nx]:
                        main_ink[i] = 0
                        ring_next[i] = 1
                        break
        kage_seed = ring_next

    _py_apply_ridge_hysteresis(wall_alpha, is_wall, W, H, it)
    return main_ink, wall_alpha, is_wall, kage_type


def _draw_barrier_line(mask: bytearray, W: int, H: int, x0: int, y0: int, x1: int, y1: int) -> None:
    dx = abs(x1 - x0)
    sx = 1 if x0 < x1 else -1
    dy = -abs(y1 - y0)
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        if 0 <= x0 < W and 0 <= y0 < H:
            mask[y0 * W + x0] = 1
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        prev_x = x0
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy
        if e2 >= dy and e2 <= dx:
            if 0 <= prev_x < W and 0 <= y0 < H:
                mask[y0 * W + prev_x] = 1


def _py_zhang_suen_thin(src: bytearray, W: int, H: int, max_iters: int = 8) -> bytearray:
    skel = bytearray(src)
    active = []
    for y in range(1, H - 1):
        row = y * W
        for x in range(1, W - 1):
            if skel[row + x]:
                active.append(row + x)
    for _ in range(max_iters):
        if not active:
            break
        changed = False
        for step in (0, 1):
            rem = []
            nxt = []
            for i in active:
                if not skel[i]:
                    continue
                p2 = skel[i - W]
                p3 = skel[i - W + 1]
                p4 = skel[i + 1]
                p5 = skel[i + W + 1]
                p6 = skel[i + W]
                p7 = skel[i + W - 1]
                p8 = skel[i - 1]
                p9 = skel[i - W - 1]
                B = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
                if 2 <= B <= 6:
                    A = (
                        (not p2 and p3) + (not p3 and p4) + (not p4 and p5) + (not p5 and p6)
                        + (not p6 and p7) + (not p7 and p8) + (not p8 and p9) + (not p9 and p2)
                    )
                    if A == 1:
                        cond = (p2 * p4 * p6 == 0 and p4 * p6 * p8 == 0) if step == 0 else (
                            p2 * p4 * p8 == 0 and p2 * p6 * p8 == 0
                        )
                        if cond:
                            rem.append(i)
                            changed = True
                            continue
                nxt.append(i)
            for idx in rem:
                skel[idx] = 0
            active = nxt
        if not changed:
            break
    return skel


def _py_bridge_gaps(is_ink: bytearray, W: int, H: int, max_gap_px: int) -> bytearray:
    N = W * H
    barrier = bytearray(N)
    if max_gap_px <= 0:
        return barrier
    skel = _py_zhang_suen_thin(is_ink, W, H, 8)
    d8 = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))
    eps: list[list] = []  # [x, y, tx, ty, comp_len, used]
    for y in range(1, H - 1):
        row = y * W
        for x in range(1, W - 1):
            idx = row + x
            if not skel[idx]:
                continue
            nb = (
                skel[idx - W] + skel[idx - W + 1] + skel[idx + 1] + skel[idx + W + 1]
                + skel[idx + W] + skel[idx + W - 1] + skel[idx - 1] + skel[idx - W - 1]
            )
            if nb == 1:
                cx, cy, px, py = x, y, -1, -1
                sx_skip, sy_skip = -1, -1
                trace_x = [cx]
                trace_y = [cy]
                for _ in range(10):
                    c0x = c0y = c1x = c1y = -1
                    cnt = 0
                    for dx, dy in d8:
                        tx, ty = cx + dx, cy + dy
                        if (tx == px and ty == py) or (tx == sx_skip and ty == sy_skip):
                            continue
                        if 0 <= tx < W and 0 <= ty < H and skel[ty * W + tx]:
                            if cnt == 0:
                                c0x, c0y = tx, ty
                            elif cnt == 1:
                                c1x, c1y = tx, ty
                            cnt += 1
                    if cnt == 0:
                        break
                    nx, ny = c0x, c0y
                    is_branch = False
                    if cnt == 1:
                        sx_skip, sy_skip = -1, -1
                    elif cnt == 2 and (abs(c0x - c1x) + abs(c0y - c1y)) == 1:
                        d0 = abs(c0x - cx) + abs(c0y - cy)
                        d1 = abs(c1x - cx) + abs(c1y - cy)
                        if d0 >= d1:
                            nx, ny, sx_skip, sy_skip = c0x, c0y, c1x, c1y
                        else:
                            nx, ny, sx_skip, sy_skip = c1x, c1y, c0x, c0y
                    else:
                        is_branch = True
                        if len(trace_x) >= 2:
                            break
                        sx_skip, sy_skip = -1, -1
                    px, py, cx, cy = cx, cy, nx, ny
                    trace_x.append(cx)
                    trace_y.append(cy)
                    if is_branch:
                        break
                ref = len(trace_x) - 1
                dx = float(x - trace_x[ref])
                dy = float(y - trace_y[ref])
                ln = math.hypot(dx, dy)
                if ln >= 1e-4:
                    eps.append([x, y, dx / ln, dy / ln, len(trace_x), False])

    max_search = float(max_gap_px + 6)
    n_ep = len(eps)
    for i in range(n_ep):
        if eps[i][5]:
            continue
        best_j = -1
        best_score = 1e9
        ex, ey, etx, ety, ecl, _ = eps[i]
        for j in range(i + 1, n_ep):
            if eps[j][5]:
                continue
            fx, fy, ftx, fty, fcl, _ = eps[j]
            dx = float(fx - ex)
            dy = float(fy - ey)
            dist = math.hypot(dx, dy)
            if dist < 2.0 or dist > max_search:
                continue
            ux, uy = dx / dist, dy / dist
            align_i = etx * ux + ety * uy
            align_j = -(ftx * ux + fty * uy)
            if align_i < 0.25 or align_j < 0.25:
                continue
            steps = int(dist)
            open_cnt = 0
            for s in range(1, steps):
                mx = _lroundf(ex + ux * s)
                my = _lroundf(ey + uy * s)
                if 0 <= mx < W and 0 <= my < H and not is_ink[my * W + mx]:
                    open_cnt += 1
            if open_cnt < 1:
                continue
            if ecl <= 4 and fcl <= 4 and dist < 8.0:
                continue
            score = dist * (2.2 - 0.5 * (align_i + align_j))
            if score < best_score:
                best_score = score
                best_j = j
        if best_j >= 0:
            _draw_barrier_line(barrier, W, H, ex, ey, eps[best_j][0], eps[best_j][1])
            eps[i][5] = True
            eps[best_j][5] = True

    ray_max = max_gap_px + 4
    interior_ray_max = ray_max if ray_max < 10 else 10
    for i in range(n_ep):
        if eps[i][5] or eps[i][4] <= 5:
            continue
        ex, ey, etx, ety = eps[i][0], eps[i][1], eps[i][2], eps[i][3]
        hit_x = hit_y = -1
        left_ink = False
        for step in range(2, ray_max + 1):
            fx = ex + etx * step
            fy = ey + ety * step
            rx, ry = _lroundf(fx), _lroundf(fy)
            if rx < 0 or rx >= W or ry < 0 or ry >= H:
                out_dot = 0.0
                if rx < 0:
                    out_dot = -etx
                elif rx >= W:
                    out_dot = etx
                if ry < 0 and -ety > out_dot:
                    out_dot = -ety
                elif ry >= H and ety > out_dot:
                    out_dot = ety
                if out_dot >= 0.45:
                    hit_x = 0 if rx < 0 else (W - 1 if rx >= W else rx)
                    hit_y = 0 if ry < 0 else (H - 1 if ry >= H else ry)
                break
            if not is_ink[ry * W + rx]:
                left_ink = True
            elif left_ink:
                if step <= interior_ray_max:
                    hit_x, hit_y = rx, ry
                break
            if left_ink and step <= interior_ray_max:
                px, py = -ety, etx
                lat_max = int(0.38 * step)
                for lat in range(1, lat_max + 1):
                    for sgn in (-1, 1):
                        sx = _lroundf(fx + px * (lat * sgn))
                        sy = _lroundf(fy + py * (lat * sgn))
                        if 0 <= sx < W and 0 <= sy < H and is_ink[sy * W + sx]:
                            hit_x, hit_y = sx, sy
                            break
                    if hit_x >= 0:
                        break
                if hit_x >= 0:
                    break
        if hit_x >= 0:
            _draw_barrier_line(barrier, W, H, ex, ey, hit_x, hit_y)
            eps[i][5] = True
    return barrier


def _py_segment_frame_barrier(
    is_ink: bytearray,
    ink_alpha: bytearray,
    user_barrier: bytearray | None,
    W: int,
    H: int,
    max_gap_px: int,
    sliver_max_area: int,
) -> tuple[array, array, int]:
    N = W * H
    max_gap_px = max(0, min(64, int(max_gap_px)))
    barrier = _py_bridge_gaps(is_ink, W, H, max_gap_px)
    wall = bytearray(N)
    if user_barrier is not None:
        for i in range(N):
            if is_ink[i] or barrier[i] or user_barrier[i]:
                wall[i] = 1
    else:
        for i in range(N):
            if is_ink[i] or barrier[i]:
                wall[i] = 1
    region_map = array("i", [-1]) * N
    edt_sq = _py_edt_sq(wall, W, H)

    r_guard = ((max_gap_px + 1) // 2) if max_gap_px > 2 else 1
    r_guard_sq = r_guard * r_guard
    bg_core = bytearray(N)
    q = []
    for ci in (0, W - 1, (H - 1) * W, (H - 1) * W + (W - 1)):
        if not wall[ci] and edt_sq[ci] >= r_guard_sq and not bg_core[ci]:
            bg_core[ci] = 1
            q.append(ci)
    if not q:
        for x in range(W):
            for ci in (x, (H - 1) * W + x):
                if not wall[ci] and edt_sq[ci] >= r_guard_sq and not bg_core[ci]:
                    bg_core[ci] = 1
                    q.append(ci)
        for y in range(H):
            for ci in (y * W, y * W + W - 1):
                if not wall[ci] and edt_sq[ci] >= r_guard_sq and not bg_core[ci]:
                    bg_core[ci] = 1
                    q.append(ci)
    d4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
    qh = 0
    while qh < len(q):
        cur = q[qh]
        qh += 1
        cx = cur % W
        cy = cur // W
        for dx, dy in d4:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < W and 0 <= ny < H:
                ni = ny * W + nx
                if not wall[ni] and not bg_core[ni] and edt_sq[ni] >= r_guard_sq:
                    bg_core[ni] = 1
                    q.append(ni)

    q2 = []
    for i in range(N):
        if bg_core[i]:
            region_map[i] = 0
            q2.append(i)
    qh = 0
    while qh < len(q2):
        cur = q2[qh]
        qh += 1
        cx = cur % W
        cy = cur // W
        ce = edt_sq[cur]
        for dx, dy in d4:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < W and 0 <= ny < H:
                ni = ny * W + nx
                if not wall[ni] and region_map[ni] == -1 and edt_sq[ni] <= ce:
                    region_map[ni] = 0
                    q2.append(ni)

    next_id = 1
    for i in range(N):
        if wall[i] or region_map[i] != -1 or edt_sq[i] < 2:
            continue
        rid = next_id
        next_id += 1
        comp = [i]
        region_map[i] = rid
        qh = 0
        while qh < len(comp):
            cur = comp[qh]
            qh += 1
            cx = cur % W
            cy = cur // W
            for dx, dy in d4:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < W and 0 <= ny < H:
                    ni = ny * W + nx
                    if not wall[ni] and region_map[ni] == -1 and edt_sq[ni] >= 2:
                        region_map[ni] = rid
                        comp.append(ni)

    wq = []
    for i in range(N):
        if region_map[i] <= 0:
            continue
        cx = i % W
        cy = i // W
        for dx, dy in d4:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < W and 0 <= ny < H:
                ni = ny * W + nx
                if not wall[ni] and region_map[ni] == -1:
                    wq.append(i)
                    break
    qh = 0
    while qh < len(wq):
        cur = wq[qh]
        qh += 1
        r = region_map[cur]
        cx = cur % W
        cy = cur // W
        for dx, dy in d4:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < W and 0 <= ny < H:
                ni = ny * W + nx
                if not wall[ni] and region_map[ni] == -1:
                    region_map[ni] = r
                    wq.append(ni)

    if next_id > 1:
        r_cnt = [0] * next_id
        r_maxe = [0] * next_id
        r_bdr = bytearray(next_id)
        uf = list(range(next_id))
        for i in range(N):
            r = region_map[i]
            if r <= 0:
                continue
            r_cnt[r] += 1
            if edt_sq[i] > r_maxe[r]:
                r_maxe[r] = edt_sq[i]
            cx = i % W
            cy = i // W
            if cx == 0 or cx == W - 1 or cy == 0 or cy == H - 1:
                r_bdr[r] = 1
        for y in range(H):
            row = y * W
            for x in range(W):
                i = row + x
                if wall[i]:
                    continue
                r1 = region_map[i]
                if r1 <= 0:
                    continue
                for ni in (i + 1 if x + 1 < W else -1, i + W if y + 1 < H else -1):
                    if ni < 0 or wall[ni]:
                        continue
                    r2 = region_map[ni]
                    if r2 <= 0 or r2 == r1:
                        continue
                    a = r1
                    while uf[a] != a:
                        a = uf[a]
                    b = r2
                    while uf[b] != b:
                        b = uf[b]
                    if a == b:
                        continue
                    min_e = r_maxe[a] if r_maxe[a] < r_maxe[b] else r_maxe[b]
                    min_c = r_cnt[a] if r_cnt[a] < r_cnt[b] else r_cnt[b]
                    if min_e < 9 or min_c < 160:
                        if a > b:
                            a, b = b, a
                        uf[b] = a
                        r_cnt[a] += r_cnt[b]
                        if r_maxe[b] > r_maxe[a]:
                            r_maxe[a] = r_maxe[b]
                        r_bdr[a] |= r_bdr[b]
        for r in range(1, next_id):
            root = r
            while uf[root] != root:
                root = uf[root]
            uf[r] = root
        for i in range(N):
            r = region_map[i]
            if r > 0:
                region_map[i] = uf[r]
        for r in range(1, next_id):
            if uf[r] != r:
                r_cnt[r] = 0
                r_maxe[r] = 0
        remap = [0] * next_id
        kept = 1
        for r in range(1, next_id):
            if r_cnt[r] == 0 or (r_cnt[r] <= sliver_max_area and r_maxe[r] <= 2) or (r_bdr[r] and r_cnt[r] <= 16):
                remap[r] = -1
            else:
                remap[r] = kept
                kept += 1
        if kept < next_id:
            for i in range(N):
                r = region_map[i]
                if r > 0:
                    region_map[i] = remap[r]
            next_id = kept

    for i in range(N):
        if wall[i] or region_map[i] != -1:
            continue
        rid = next_id
        next_id += 1
        comp = [i]
        region_map[i] = rid
        max_e = edt_sq[i]
        touches_border = False
        qh = 0
        while qh < len(comp):
            cur = comp[qh]
            qh += 1
            cx = cur % W
            cy = cur // W
            if cx == 0 or cx == W - 1 or cy == 0 or cy == H - 1:
                touches_border = True
            if edt_sq[cur] > max_e:
                max_e = edt_sq[cur]
            for dx, dy in d4:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < W and 0 <= ny < H:
                    ni = ny * W + nx
                    if not wall[ni] and region_map[ni] == -1:
                        region_map[ni] = rid
                        comp.append(ni)
        if (len(comp) <= sliver_max_area and max_e <= 2) or (touches_border and len(comp) <= 16):
            for idx in comp:
                region_map[idx] = -1
            next_id -= 1

    if user_barrier is not None:
        ub_dist = [0] * N
        uq = []
        for i in range(N):
            if region_map[i] != -1 or not user_barrier[i] or is_ink[i]:
                continue
            cx = i % W
            cy = i // W
            adj_bg = False
            adj_fg = False
            for dx, dy in d4:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < W and 0 <= ny < H:
                    nr = region_map[ny * W + nx]
                    if nr == 0:
                        adj_bg = True
                    elif nr > 0:
                        adj_fg = True
            if adj_bg and not adj_fg:
                region_map[i] = 0
                ub_dist[i] = 1
                uq.append(i)
        qh = 0
        while qh < len(uq):
            cur = uq[qh]
            qh += 1
            cd = ub_dist[cur]
            if cd >= 8:
                continue
            cx = cur % W
            cy = cur // W
            for dx, dy in d4:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < W and 0 <= ny < H:
                    ni = ny * W + nx
                    if region_map[ni] != -1 or not user_barrier[ni] or is_ink[ni]:
                        continue
                    adj_fg = False
                    for mdx, mdy in d4:
                        mx, my = nx + mdx, ny + mdy
                        if 0 <= mx < W and 0 <= my < H and region_map[my * W + mx] > 0:
                            adj_fg = True
                            break
                    if not adj_fg:
                        region_map[ni] = 0
                        ub_dist[ni] = cd + 1
                        uq.append(ni)

    bq = []
    for pass_idx in (0, 1):
        for i in range(N):
            r = region_map[i]
            if r < 0 or (pass_idx == 0 and r == 0) or (pass_idx == 1 and r > 0):
                continue
            cx = i % W
            cy = i // W
            for dx, dy in d4:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < W and 0 <= ny < H and region_map[ny * W + nx] == -1:
                    bq.append(i)
                    break
    qh = 0
    while qh < len(bq):
        cur = bq[qh]
        qh += 1
        r = region_map[cur]
        cx = cur % W
        cy = cur // W
        for dx, dy in d4:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < W and 0 <= ny < H:
                ni = ny * W + nx
                if region_map[ni] == -1:
                    region_map[ni] = r
                    bq.append(ni)
    for i in range(N):
        if region_map[i] < 0:
            region_map[i] = 0

    fixes: list[tuple[int, int]] = []
    for y in range(H):
        row = y * W
        for x in range(W):
            i = row + x
            if region_map[i] != 0 or ink_alpha[i] < 32:
                continue
            for dx, dy in d4:
                nx, ny = x + dx, y + dy
                if 0 <= nx < W and 0 <= ny < H:
                    nr = region_map[ny * W + nx]
                    if nr > 0:
                        fixes.append((i, nr))
                        break
    for i, nr in fixes:
        region_map[i] = nr
    return region_map, edt_sq, next_id


def _py_compute_coarse_flow(
    edt_a: array, edt_b: array, W: int, H: int, init_dx4: int, init_dy4: int
) -> tuple[array, array]:
    W4, H4 = (W + 3) >> 2, (H + 3) >> 2
    W8, H8 = (W4 + 1) >> 1, (H4 + 1) >> 1
    W16, H16 = (W8 + 1) >> 1, (H8 + 1) >> 1

    d4a = bytearray(W4 * H4)
    d4b = bytearray(W4 * H4)
    for y in range(H4):
        sy = min(H - 1, y << 2)
        srow = sy * W
        drow = y * W4
        for x in range(W4):
            sx = min(W - 1, x << 2)
            va = int(math.sqrt(edt_a[srow + sx]) + 0.5)
            vb = int(math.sqrt(edt_b[srow + sx]) + 0.5)
            d4a[drow + x] = 48 if va > 48 else va
            d4b[drow + x] = 48 if vb > 48 else vb

    def _down2(src: bytearray, sw: int, sh: int, dw: int, dh: int) -> bytearray:
        out = bytearray(dw * dh)
        for y in range(dh):
            y0 = y << 1
            y1 = y0 + 1 if y0 + 1 < sh else y0
            for x in range(dw):
                x0 = x << 1
                x1 = x0 + 1 if x0 + 1 < sw else x0
                out[y * dw + x] = (
                    src[y0 * sw + x0] + src[y0 * sw + x1] + src[y1 * sw + x0] + src[y1 * sw + x1]
                ) >> 2
        return out

    d8a, d8b = _down2(d4a, W4, H4, W8, H8), _down2(d4b, W4, H4, W8, H8)
    d16a, d16b = _down2(d8a, W8, H8, W16, H16), _down2(d8b, W8, H8, W16, H16)

    c16x = int(init_dx4 / 4)
    c16y = int(init_dy4 / 4)
    fx16 = [0] * (W16 * H16)
    fy16 = [0] * (W16 * H16)
    for y in range(H16):
        for x in range(W16):
            if d16a[y * W16 + x] >= 44:
                fx16[y * W16 + x], fy16[y * W16 + x] = c16x, c16y
                continue
            best_sad = 1000000000
            bx, by = c16x, c16y
            for dy in range(c16y - 6, c16y + 7):
                for dx in range(c16x - 6, c16x + 7):
                    sad = (abs(dx - c16x) + abs(dy - c16y)) * 2
                    for py in range(-2, 3):
                        ay = min(H16 - 1, max(0, y + py))
                        qy = min(H16 - 1, max(0, ay + dy))
                        arow, qrow = ay * W16, qy * W16
                        for px in range(-2, 3):
                            ax = min(W16 - 1, max(0, x + px))
                            qx = min(W16 - 1, max(0, ax + dx))
                            sad += abs(d16a[arow + ax] - d16b[qrow + qx])
                    if sad < best_sad:
                        best_sad, bx, by = sad, dx, dy
            fx16[y * W16 + x], fy16[y * W16 + x] = bx, by

    fx8 = [0] * (W8 * H8)
    fy8 = [0] * (W8 * H8)
    for y in range(H8):
        py16 = min(H16 - 1, y >> 1)
        for x in range(W8):
            px16 = min(W16 - 1, x >> 1)
            gx = fx16[py16 * W16 + px16] * 2
            gy = fy16[py16 * W16 + px16] * 2
            if d8a[y * W8 + x] >= 44:
                fx8[y * W8 + x], fy8[y * W8 + x] = gx, gy
                continue
            best_sad = 1000000000
            bx, by = gx, gy
            for dy in range(gy - 2, gy + 3):
                for dx in range(gx - 2, gx + 3):
                    sad = (abs(dx - gx) + abs(dy - gy)) * 2
                    for py in range(-2, 3):
                        ay = min(H8 - 1, max(0, y + py))
                        qy = min(H8 - 1, max(0, ay + dy))
                        arow, qrow = ay * W8, qy * W8
                        for px in range(-2, 3):
                            ax = min(W8 - 1, max(0, x + px))
                            qx = min(W8 - 1, max(0, ax + dx))
                            sad += abs(d8a[arow + ax] - d8b[qrow + qx])
                    if sad < best_sad:
                        best_sad, bx, by = sad, dx, dy
            fx8[y * W8 + x], fy8[y * W8 + x] = bx, by

    fx4 = [0] * (W4 * H4)
    fy4 = [0] * (W4 * H4)
    for y in range(H4):
        py8 = min(H8 - 1, y >> 1)
        for x in range(W4):
            px8 = min(W8 - 1, x >> 1)
            gx = fx8[py8 * W8 + px8] * 2
            gy = fy8[py8 * W8 + px8] * 2
            if d4a[y * W4 + x] >= 44:
                fx4[y * W4 + x], fy4[y * W4 + x] = gx, gy
                continue
            best_sad = 1000000000
            bx, by = gx, gy
            for dy in range(gy - 2, gy + 3):
                for dx in range(gx - 2, gx + 3):
                    sad = abs(dx - gx) + abs(dy - gy)
                    for py in range(-1, 2):
                        ay = min(H4 - 1, max(0, y + py))
                        qy = min(H4 - 1, max(0, ay + dy))
                        arow, qrow = ay * W4, qy * W4
                        for px in range(-1, 2):
                            ax = min(W4 - 1, max(0, x + px))
                            qx = min(W4 - 1, max(0, ax + dx))
                            sad += abs(d4a[arow + ax] - d4b[qrow + qx])
                    if sad < best_sad:
                        best_sad, bx, by = sad, dx, dy
            fx4[y * W4 + x], fy4[y * W4 + x] = bx, by

    flow_x = array("f", [0.0]) * (W4 * H4)
    flow_y = array("f", [0.0]) * (W4 * H4)
    for y in range(H4):
        for x in range(W4):
            sx = sy = 0.0
            cnt = 0
            for dy in (-1, 0, 1):
                ny = y + dy
                if 0 <= ny < H4:
                    for dx in (-1, 0, 1):
                        nx = x + dx
                        if 0 <= nx < W4:
                            sx += fx4[ny * W4 + nx]
                            sy += fy4[ny * W4 + nx]
                            cnt += 1
            flow_x[y * W4 + x] = sx / cnt
            flow_y[y * W4 + x] = sy / cnt
    return flow_x, flow_y


def _py_region_stats_and_rag(
    region_map: array, W: int, H: int, n_regions: int
) -> tuple[array, array, array, array, array, array]:
    area = array("i", [0]) * n_regions
    sum_x = array("d", [0.0]) * n_regions
    sum_y = array("d", [0.0]) * n_regions
    bbox = array("i", [0]) * (n_regions * 4)
    for r in range(n_regions):
        bbox[r * 4] = W
        bbox[r * 4 + 1] = H
    perim = array("i", [0]) * n_regions
    rag = array("i", [0]) * (n_regions * n_regions)
    for y in range(H):
        row = y * W
        for x in range(W):
            r = region_map[row + x]
            if 0 <= r < n_regions:
                area[r] += 1
                sum_x[r] += x
                sum_y[r] += y
                b = r * 4
                if x < bbox[b]:
                    bbox[b] = x
                if y < bbox[b + 1]:
                    bbox[b + 1] = y
                if x > bbox[b + 2]:
                    bbox[b + 2] = x
                if y > bbox[b + 3]:
                    bbox[b + 3] = y
                if x + 1 < W:
                    r2 = region_map[row + x + 1]
                    if r2 != r and 0 <= r2 < n_regions:
                        perim[r] += 1
                        perim[r2] += 1
                        rag[r * n_regions + r2] += 1
                        rag[r2 * n_regions + r] += 1
                if y + 1 < H:
                    r2 = region_map[row + W + x]
                    if r2 != r and 0 <= r2 < n_regions:
                        perim[r] += 1
                        perim[r2] += 1
                        rag[r * n_regions + r2] += 1
                        rag[r2 * n_regions + r] += 1
    return area, sum_x, sum_y, bbox, perim, rag


def _py_warped_overlap(
    rm_a: array, rm_b: array, flow_x: array, flow_y: array, W: int, H: int, n_a: int, n_b: int
) -> array:
    ov = array("i", [0]) * (n_a * n_b)
    W4, H4 = (W + 3) >> 2, (H + 3) >> 2
    for y in range(0, H, 2):
        y4 = min(H4 - 1, y >> 2)
        arow = y * W
        frow = y4 * W4
        for x in range(0, W, 2):
            r = rm_a[arow + x]
            if r < 0 or r >= n_a:
                continue
            x4 = min(W4 - 1, x >> 2)
            idx4 = frow + x4
            tx = _lroundf(x + flow_x[idx4] * 4.0)
            ty = _lroundf(y + flow_y[idx4] * 4.0)
            if 0 <= tx < W and 0 <= ty < H:
                s = rm_b[ty * W + tx]
                if 0 <= s < n_b and (r > 0 or s > 0):
                    ov[r * n_b + s] += 1
    return ov


def _py_box_blur_i32(src: array, W: int, H: int, rad: int) -> array:
    if rad < 1:
        return array("i", src)
    tmp = array("i", [0]) * (W * H)
    dst = array("i", [0]) * (W * H)
    for y in range(H):
        row = y * W
        acc = 0
        cnt = 0
        x_init = rad if rad < W else W - 1
        for xx in range(x_init + 1):
            acc += src[row + xx]
            cnt += 1
        for x in range(W):
            tmp[row + x] = (acc + (cnt >> 1)) // cnt
            rem = x - rad
            add = x + rad + 1
            if rem >= 0:
                acc -= src[row + rem]
                cnt -= 1
            if add < W:
                acc += src[row + add]
                cnt += 1
    for x in range(W):
        acc = 0
        cnt = 0
        y_init = rad if rad < H else H - 1
        for yy in range(y_init + 1):
            acc += tmp[yy * W + x]
            cnt += 1
        for y in range(H):
            dst[y * W + x] = (acc + (cnt >> 1)) // cnt
            rem = y - rad
            add = y + rad + 1
            if rem >= 0:
                acc -= tmp[rem * W + x]
                cnt -= 1
            if add < H:
                acc += tmp[add * W + x]
                cnt += 1
    return dst


def _py_compute_cel_shadow(
    labels: array, W: int, H: int, light_x: float, light_y: float, width_px: float, softness: float
) -> bytearray:
    N = W * H
    out = bytearray(N)
    width_px = _cleanf32(width_px, 12.0, 2.0, 48.0)
    softness = _cleanf32(softness, 0.15, 0.0, 1.0)
    lx = _cleanf32(light_x, -0.70710678, -10.0, 10.0)
    ly = _cleanf32(light_y, -0.70710678, -10.0, 10.0)
    ln = _f32(math.sqrt(_f32(_f32(lx * lx) + _f32(ly * ly))))
    if ln < _f32(1e-4):
        lx, ly = _f32(-0.70710678), _f32(-0.70710678)
    else:
        lx, ly = _f32(lx / ln), _f32(ly / ln)

    bmask = bytearray(N)
    any_fg = False
    for y in range(H):
        row = y * W
        for x in range(W):
            i = row + x
            lbl = labels[i]
            if lbl <= 0:
                bmask[i] = 1
                continue
            any_fg = True
            if x == 0 or x == W - 1 or y == 0 or y == H - 1:
                bmask[i] = 1
            elif labels[i - 1] != lbl or labels[i + 1] != lbl or labels[i - W] != lbl or labels[i + W] != lbl:
                bmask[i] = 1
    if not any_fg:
        return out

    d_sq = _py_edt_sq(bmask, W, H)
    max_d = _f32(width_px * _f32(1.6))
    phi = array("i", [0]) * N
    for i in range(N):
        if labels[i] > 0:
            d = _f32(math.sqrt(_f32(float(d_sq[i]))))
            if d > max_d:
                d = max_d
            phi[i] = int(math.floor(_f32(_f32(d * _f32(256.0)) + _f32(0.5))))

    r_sm = max(2, min(10, int(math.floor(_f32(_f32(width_px * _f32(0.40)) + _f32(0.5))))))
    phi = _py_box_blur_i32(_py_box_blur_i32(phi, W, H, r_sm), W, H, r_sm)

    r_loc = max(4, min(18, int(math.floor(_f32(width_px + _f32(0.5))))))
    tmp = array("i", [0]) * N
    loc_max = array("i", [0]) * N
    max_dim = W if W > H else H
    dq_pos = [0] * max_dim
    dq_val = [0] * max_dim
    for y in range(H):
        row = y * W
        qh = qt = prev_lbl = 0
        for x in range(W):
            i = row + x
            lbl = labels[i]
            if lbl <= 0:
                tmp[i] = 0
                qh = qt = prev_lbl = 0
                continue
            if lbl != prev_lbl:
                qh = qt = 0
                prev_lbl = lbl
            v = d_sq[i]
            while qh < qt and x - dq_pos[qh] > r_loc:
                qh += 1
            while qh < qt and dq_val[qt - 1] <= v:
                qt -= 1
            dq_pos[qt] = x
            dq_val[qt] = v
            qt += 1
            tmp[i] = dq_val[qh]
        qh = qt = prev_lbl = 0
        for x in range(W - 1, -1, -1):
            i = row + x
            lbl = labels[i]
            if lbl <= 0:
                qh = qt = prev_lbl = 0
                continue
            if lbl != prev_lbl:
                qh = qt = 0
                prev_lbl = lbl
            v = d_sq[i]
            while qh < qt and dq_pos[qh] - x > r_loc:
                qh += 1
            while qh < qt and dq_val[qt - 1] <= v:
                qt -= 1
            dq_pos[qt] = x
            dq_val[qt] = v
            qt += 1
            if dq_val[qh] > tmp[i]:
                tmp[i] = dq_val[qh]
    for x in range(W):
        qh = qt = prev_lbl = 0
        for y in range(H):
            i = y * W + x
            lbl = labels[i]
            if lbl <= 0:
                loc_max[i] = 0
                qh = qt = prev_lbl = 0
                continue
            if lbl != prev_lbl:
                qh = qt = 0
                prev_lbl = lbl
            v = tmp[i]
            while qh < qt and y - dq_pos[qh] > r_loc:
                qh += 1
            while qh < qt and dq_val[qt - 1] <= v:
                qt -= 1
            dq_pos[qt] = y
            dq_val[qt] = v
            qt += 1
            loc_max[i] = dq_val[qh]
        qh = qt = prev_lbl = 0
        for y in range(H - 1, -1, -1):
            i = y * W + x
            lbl = labels[i]
            if lbl <= 0:
                qh = qt = prev_lbl = 0
                continue
            if lbl != prev_lbl:
                qh = qt = 0
                prev_lbl = lbl
            v = tmp[i]
            while qh < qt and dq_pos[qh] - y > r_loc:
                qh += 1
            while qh < qt and dq_val[qt - 1] <= v:
                qt -= 1
            dq_pos[qt] = y
            dq_val[qt] = v
            qt += 1
            if dq_val[qh] > loc_max[i]:
                loc_max[i] = dq_val[qh]

    l3x = _f32(lx * _f32(0.8660254))
    l3y = _f32(ly * _f32(0.8660254))
    l3z = _f32(0.5)
    thresh = _f32(0.36)
    eps = _f32(_f32(0.015) + _f32(_f32(0.14) * softness))
    inv_2eps = _f32(_f32(1.0) / _f32(_f32(2.0) * eps))
    w_cap = _f32(width_px * _f32(1.45))
    c_095 = _f32(0.95)
    c_2p5 = _f32(2.5)
    c_1e3 = _f32(1e-3)
    c_1 = _f32(1.0)
    c_2 = _f32(2.0)
    c_3 = _f32(3.0)
    c_255 = _f32(255.0)
    c_05 = _f32(0.5)

    for y in range(H):
        row = y * W
        ym = y - 1 if y > 0 else 0
        yp = y + 1 if y + 1 < H else H - 1
        for x in range(W):
            i = row + x
            if labels[i] <= 0:
                continue
            xm = x - 1 if x > 0 else 0
            xp = x + 1 if x + 1 < W else W - 1
            gx = _f32(float(phi[row + xp] - phi[row + xm]))
            gy = _f32(float(phi[yp * W + x] - phi[ym * W + x]))
            gn = _f32(math.sqrt(_f32(_f32(gx * gx) + _f32(gy * gy))))
            nx = _f32(-gx / gn) if gn > c_1e3 else 0.0
            ny = _f32(-gy / gn) if gn > c_1e3 else 0.0
            r_eff = _clampf32(_f32(_f32(math.sqrt(_f32(float(loc_max[i])))) * c_095), c_2p5, w_cap)
            s = _clampf32(_f32(c_1 - _f32(_f32(math.sqrt(_f32(float(d_sq[i])))) / r_eff)), 0.0, c_1)
            nz_sq = _f32(c_1 - _f32(s * s))
            nz = _f32(math.sqrt(nz_sq)) if nz_sq > 0.0 else 0.0
            ndotl = _f32(_f32(_f32(_f32(nx * s) * l3x) + _f32(_f32(ny * s) * l3y)) + _f32(nz * l3z))
            u = _clampf32(_f32(_f32(_f32(thresh - ndotl) + eps) * inv_2eps), 0.0, c_1)
            sm = _f32(_f32(u * u) * _f32(c_3 - _f32(c_2 * u)))
            a = int(math.floor(_f32(_f32(sm * c_255) + c_05)))
            out[i] = 0 if a < 0 else (255 if a > 255 else a)
    return out


# ---------------------------------------------------------------------------
# Unified Dispatch (C99 ctypes when available, pure Python stdlib fallback)
# ---------------------------------------------------------------------------

def _dispatch_edt_sq(wall: bytearray, W: int, H: int, backend: str = "auto") -> array:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        out = array("i", [0]) * (W * H)
        lib.cf_edt_sq(_u8_ptr(wall), _i32_ptr(out), W, H)
        return out
    return _py_edt_sq(wall, W, H)


def _dispatch_extract_ink(
    gray: bytearray, W: int, H: int, ink_threshold: int, denoise_mode: int, backend: str = "auto"
) -> tuple[bytearray, bytearray]:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        N = W * H
        ia = bytearray(N)
        ii = bytearray(N)
        lib.cf_extract_ink(_u8_ptr(gray), _u8_ptr(ia), _u8_ptr(ii), W, H, int(ink_threshold), int(denoise_mode))
        return ia, ii
    return _py_extract_ink(gray, W, H, ink_threshold, denoise_mode)


def _dispatch_extract_kage_sen(
    rgba: bytearray, W: int, H: int, ink_threshold: int, chroma_thresh: int, kage_mask_flags: int, backend: str = "auto"
) -> tuple[bytearray, bytearray, bytearray, bytearray]:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        N = W * H
        mi = bytearray(N)
        wa = bytearray(N)
        iw = bytearray(N)
        kt = bytearray(N)
        lib.cf_extract_kage_sen(
            _u8_ptr(rgba), _u8_ptr(mi), _u8_ptr(wa), _u8_ptr(iw), _u8_ptr(kt),
            W, H, int(ink_threshold), int(chroma_thresh), int(kage_mask_flags),
        )
        return mi, wa, iw, kt
    return _py_extract_kage_sen(rgba, W, H, ink_threshold, chroma_thresh, kage_mask_flags)


def _dispatch_segment_frame(
    is_ink: bytearray, ink_alpha: bytearray, user_barrier: bytearray | None,
    W: int, H: int, max_gap_px: int, sliver_max_area: int, backend: str = "auto"
) -> tuple[array, array, int]:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        N = W * H
        rm = array("i", [0]) * N
        edt = array("i", [0]) * N
        bp = _u8_ptr(user_barrier) if user_barrier is not None else ctypes.POINTER(ctypes.c_uint8)()
        nr = int(lib.cf_segment_frame_barrier(
            _u8_ptr(is_ink), _u8_ptr(ink_alpha), bp, _i32_ptr(rm), _i32_ptr(edt),
            W, H, int(max_gap_px), int(sliver_max_area),
        ))
        return rm, edt, nr
    return _py_segment_frame_barrier(is_ink, ink_alpha, user_barrier, W, H, max_gap_px, sliver_max_area)


def _dispatch_coarse_flow(
    edt_a: array, edt_b: array, W: int, H: int, init_dx4: int, init_dy4: int, backend: str = "auto"
) -> tuple[array, array]:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        W4, H4 = (W + 3) >> 2, (H + 3) >> 2
        fx = array("f", [0.0]) * (W4 * H4)
        fy = array("f", [0.0]) * (W4 * H4)
        lib.cf_compute_coarse_flow(_i32_ptr(edt_a), _i32_ptr(edt_b), _f32_ptr(fx), _f32_ptr(fy), W, H, int(init_dx4), int(init_dy4))
        return fx, fy
    return _py_compute_coarse_flow(edt_a, edt_b, W, H, init_dx4, init_dy4)


def _dispatch_stats_and_rag(
    region_map: array, W: int, H: int, n_regions: int, backend: str = "auto"
) -> tuple[array, array, array, array, array, array]:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        area = array("i", [0]) * n_regions
        sx = array("d", [0.0]) * n_regions
        sy = array("d", [0.0]) * n_regions
        bbox = array("i", [0]) * (n_regions * 4)
        perim = array("i", [0]) * n_regions
        rag = array("i", [0]) * (n_regions * n_regions)
        lib.cf_region_stats_and_rag(
            _i32_ptr(region_map), W, H, n_regions,
            _i32_ptr(area), _f64_ptr(sx), _f64_ptr(sy), _i32_ptr(bbox), _i32_ptr(perim), _i32_ptr(rag),
        )
        return area, sx, sy, bbox, perim, rag
    return _py_region_stats_and_rag(region_map, W, H, n_regions)


def _dispatch_warped_overlap(
    rm_a: array, rm_b: array, fx: array, fy: array, W: int, H: int, na: int, nb: int, backend: str = "auto"
) -> array:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        ov = array("i", [0]) * (na * nb)
        lib.cf_warped_overlap(_i32_ptr(rm_a), _i32_ptr(rm_b), _f32_ptr(fx), _f32_ptr(fy), W, H, na, nb, _i32_ptr(ov))
        return ov
    return _py_warped_overlap(rm_a, rm_b, fx, fy, W, H, na, nb)


def compute_cel_shadow(
    labels: array,
    W: int,
    H: int,
    *,
    light_x: float = -0.70710678,
    light_y: float = -0.70710678,
    width_px: float = 12.0,
    softness: float = 0.15,
    backend: str = "auto",
) -> bytearray:
    if not _dims_ok(W, H):
        raise ValueError(f"Invalid frame dimensions {W}x{H}")
    if len(labels) != W * H:
        raise ValueError(f"Expected {W * H} labels, got {len(labels)}")
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None:
        out = bytearray(W * H)
        lib.cf_compute_cel_shadow(
            _i32_ptr(labels), W, H,
            ctypes.c_float(float(light_x)), ctypes.c_float(float(light_y)),
            ctypes.c_float(float(width_px)), ctypes.c_float(float(softness)),
            _u8_ptr(out),
        )
        return out
    return _py_compute_cel_shadow(labels, W, H, light_x, light_y, width_px, softness)


# ---------------------------------------------------------------------------
# Data Structures & Pure-Stdlib Graph Propagation Solver
# ---------------------------------------------------------------------------

@dataclass
class Swatch:
    id: int
    name: str
    hex: str


@dataclass
class RegionInfo:
    rid: int
    area: int
    cx: float
    cy: float
    bbox: tuple[int, int, int, int]
    perimeter: int
    compactness: float
    aspect: float
    rel_x: float
    rel_y: float
    rel_area: float
    log_area: float
    comp_id: int
    depth: int
    parent_id: int
    neighbors: dict[int, float]


@dataclass
class ObjectInfo:
    comp_id: int
    region_ids: list[int]
    area: float
    cx: float
    cy: float
    bbox: tuple[float, float, float, float]


@dataclass
class FrameAnalysis:
    width: int
    height: int
    n_regions: int
    region_map: array       # int32 flat H*W
    ink_alpha: bytearray    # uint8 flat H*W
    edt_sq: array           # int32 flat H*W
    fg_bbox: tuple[float, float, float, float]
    fg_area: float
    n_fg_objects: int
    objects: list[ObjectInfo]
    regions: list[RegionInfo]
    kage_map: bytearray | None = None
    kage_border_channels: dict[tuple[int, int], int] = field(default_factory=dict)
    open_areas: list[int] = field(default_factory=list)


@dataclass
class TransitionEdge:
    src: int
    dst: int
    score: float
    iou: float
    recall_dst: float
    is_disocclusion: bool = False
    recall_src: float = 0.0


@dataclass
class ShotGraphCache:
    width: int
    height: int
    frames: list[FrameAnalysis]
    fwd_edges: list[list[list[TransitionEdge]]]
    bwd_edges: list[list[list[TransitionEdge]]]
    fwd_in: list[list[list[tuple[int, float, float]]]]
    bwd_in: list[list[list[tuple[int, float, float]]]]
    obj_relock_geom: list[list[tuple[int, int, dict[int, int], float, float]]]
    max_gap_px: int
    ink_threshold: int = 96
    denoise_mode: int = 1
    sliver_max_area: int = 24
    backend: str = "auto"


@dataclass
class PropagationResult:
    region_labels: list[list[int]]
    region_conf: list[list[float]]
    frames: list[FrameAnalysis] = field(repr=False, default_factory=list)
    locked: list[list[bool]] = field(repr=False, default_factory=list)

    def render_frame(self, t: int, backend: str = "auto") -> array:
        rm = self.frames[t].region_map
        rl = self.region_labels[t]
        lib = None if backend == "python" else _try_load_c_accel()
        if lib is not None and len(rm) > 0:
            rl_arr = array("i", rl)
            out = array("i", [0]) * len(rm)
            lib.cf_render_labels_from_regions(_i32_ptr(rm), _i32_ptr(rl_arr), len(rl_arr), len(rm), _i32_ptr(out))
            return out
        return array("i", (rl[r] for r in rm))

    def flagged_regions(self, threshold: float = 0.65, min_open_area: int | None = None) -> dict[int, list[int]]:
        """Return {frame_idx: [region_ids...]} for unlocked regions below confidence threshold."""
        if not self.frames:
            return {}
        if min_open_area is None:
            W, H = self.frames[0].width, self.frames[0].height
            min_open = max(16, int(math.floor(W * H * 0.00034 + 0.5)))
        else:
            min_open = max(0, int(min_open_area))
        out: dict[int, list[int]] = {}
        for t, (rl, rc) in enumerate(zip(self.region_labels, self.region_conf)):
            fr = self.frames[t]
            lk = self.locked[t] if t < len(self.locked) else None
            oa = fr.open_areas if fr.open_areas else [ri.area for ri in fr.regions]
            rids = [
                r for r in range(1, len(rc))
                if not (lk is not None and lk[r])
                and rc[r] < threshold
                and oa[r] >= min_open
            ]
            if rids:
                out[t] = rids
        return out

    def low_confidence_frames(
        self, threshold: float = 0.65, min_open_area: int | None = None
    ) -> list[tuple[int, float, int]]:
        """Return list of (frame_idx, min_conf, n_uncertain_regions) sorted worst-first."""
        flagged = self.flagged_regions(threshold, min_open_area)
        out = [
            (t, min(self.region_conf[t][r] for r in rids), len(rids))
            for t, rids in flagged.items()
        ]
        out.sort(key=lambda x: (x[1], -x[2], x[0]))
        return out


def _hungarian(cost: list[list[float]], backend: str = "auto") -> list[int]:
    n = len(cost)
    if n == 0:
        return []
    m = len(cost[0])
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and m > 0:
        flat = array("d")
        for row in cost:
            flat.extend(row)
        out = array("i", [-1]) * n
        lib.cf_hungarian_f64(_f64_ptr(flat), n, m, _i32_ptr(out))
        return list(out)
    transposed = False
    if n > m:
        cost = [[cost[i][j] for i in range(n)] for j in range(m)]
        n, m = m, n
        transposed = True
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)
    way = [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [1e18] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = 1e18
            j1 = 0
            row_i0 = cost[i0 - 1]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = row_i0[j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    if not transposed:
        ans = [-1] * n
        for j in range(1, m + 1):
            if p[j] > 0:
                ans[p[j] - 1] = j - 1
        return ans
    ans = [-1] * m
    for j in range(1, m + 1):
        if p[j] > 0:
            ans[j - 1] = p[j] - 1
    return ans


def _compute_dominator_tree(n_regions: int, neighbors_list: list[list[int]]) -> tuple[list[int], list[int]]:
    if n_regions <= 1:
        return [-1], [0]
    order = [0]
    visited = [False] * n_regions
    visited[0] = True
    head = 0
    while head < len(order):
        u = order[head]
        head += 1
        for v in neighbors_list[u]:
            if not visited[v]:
                visited[v] = True
                order.append(v)
    rank = {u: idx for idx, u in enumerate(order)}
    idom = [-1] * n_regions
    idom[0] = 0

    def intersect(b1: int, b2: int) -> int:
        f1, f2 = b1, b2
        while f1 != f2:
            while rank[f1] > rank[f2]:
                f1 = idom[f1]
            while rank[f2] > rank[f1]:
                f2 = idom[f2]
        return f1

    changed = True
    while changed:
        changed = False
        for b in order[1:]:
            new_idom = -1
            for p in neighbors_list[b]:
                if p in rank and idom[p] != -1:
                    new_idom = p if new_idom == -1 else intersect(p, new_idom)
            if new_idom != -1 and idom[b] != new_idom:
                idom[b] = new_idom
                changed = True
    depth = [0] * n_regions
    for b in order[1:]:
        p = idom[b]
        depth[b] = (depth[p] + 1) if p >= 0 else 1
    for r in range(1, n_regions):
        if idom[r] == -1:
            idom[r] = 0
            depth[r] = 1
    idom[0] = -1
    return idom, depth


def _fg_connected_objects(n_regions: int, adj_lists: list[list[int]]) -> tuple[list[int], int]:
    comp = [0] * n_regions
    cid = 0
    for r in range(1, n_regions):
        if comp[r] != 0:
            continue
        cid += 1
        stack = [r]
        comp[r] = cid
        while stack:
            u = stack.pop()
            for v in adj_lists[u]:
                if v > 0 and comp[v] == 0:
                    comp[v] = cid
                    stack.append(v)
    return comp, cid


def _compute_kage_borders(
    region_map: array, kage_map: bytearray, W: int, H: int, n_regions: int = 0, backend: str = "auto"
) -> dict[tuple[int, int], int]:
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and n_regions > 1:
        cap = max(256, n_regions * 8)
        while True:
            oa = array("i", [0]) * cap
            ob = array("i", [0]) * cap
            oc = array("i", [0]) * cap
            cnt = int(lib.cf_kage_borders(
                _i32_ptr(region_map), _u8_ptr(kage_map), W, H, n_regions,
                _i32_ptr(oa), _i32_ptr(ob), _i32_ptr(oc), cap,
            ))
            if cnt == -2147483648:
                break
            if cnt >= 0:
                out: dict[tuple[int, int], int] = {}
                for k in range(cnt):
                    a, b, ch = oa[k], ob[k], oc[k]
                    out[(a, b)] = ch
                    out[(b, a)] = ch
                return out
            cap = -cnt
    # [totalContacts, ch1Votes, ch2Votes, ch3Votes, kageContacts]
    stats: dict[tuple[int, int], list[int]] = {}
    for y in range(H):
        row = y * W
        for x in range(W - 1):
            i = row + x
            r0 = region_map[i]
            r1 = region_map[i + 1]
            if r0 != r1 and r0 > 0 and r1 > 0:
                key = (r0, r1) if r0 < r1 else (r1, r0)
                v = stats.get(key)
                if v is None:
                    v = [0, 0, 0, 0, 0]
                    stats[key] = v
                v[0] += 1
                k0, k1 = kage_map[i], kage_map[i + 1]
                if k0 > 0 or k1 > 0:
                    v[4] += 1
                    if k0 > 0:
                        v[k0] += 1
                    if k1 > 0 and k1 != k0:
                        v[k1] += 1
    for y in range(H - 1):
        row = y * W
        for x in range(W):
            i = row + x
            r0 = region_map[i]
            r1 = region_map[i + W]
            if r0 != r1 and r0 > 0 and r1 > 0:
                key = (r0, r1) if r0 < r1 else (r1, r0)
                v = stats.get(key)
                if v is None:
                    v = [0, 0, 0, 0, 0]
                    stats[key] = v
                v[0] += 1
                k0, k1 = kage_map[i], kage_map[i + W]
                if k0 > 0 or k1 > 0:
                    v[4] += 1
                    if k0 > 0:
                        v[k0] += 1
                    if k1 > 0 and k1 != k0:
                        v[k1] += 1
    out: dict[tuple[int, int], int] = {}
    for key, v in stats.items():
        tot = v[0]
        kc = v[4]
        if kc < 2 or (kc * 4 < tot and kc < 16):
            continue
        best_ch, best_v = 1, v[1]
        for ch in (2, 3):
            if v[ch] > best_v:
                best_v, best_ch = v[ch], ch
        if best_v > 0:
            out[key] = best_ch
            out[(key[1], key[0])] = best_ch
    return out


def bgra_to_rgba(bgra_bytes: bytes | bytearray, backend: str = "auto") -> bytearray:
    n_bytes = len(bgra_bytes)
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and n_bytes >= 4 and (n_bytes & 3) == 0:
        out = bytearray(n_bytes)
        lib.cf_bgra_to_rgba(_ro_ptr(bgra_bytes), _u8_ptr(out), n_bytes >> 2)
        return out
    out = bytearray(bgra_bytes)
    out[0::4], out[2::4] = bgra_bytes[2::4], bgra_bytes[0::4]
    return out


def rgba_to_gray_over_white(rgba: bytes | bytearray, W: int, H: int, backend: str = "auto") -> bytearray:
    N = W * H
    out = bytearray(N)
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and N > 0 and len(rgba) >= N * 4:
        lib.cf_rgba_to_gray_over_white(_ro_ptr(rgba), _u8_ptr(out), N)
        return out
    for i in range(N):
        off = i * 4
        a = rgba[off + 3]
        inv = 255 - a
        r = (rgba[off] * a + 255 * inv + 127) // 255
        g = (rgba[off + 1] * a + 255 * inv + 127) // 255
        b = (rgba[off + 2] * a + 255 * inv + 127) // 255
        out[i] = (77 * r + 150 * g + 29 * b + 128) >> 8
    return out


def bgra_to_barrier_mask(
    bgra_bytes: bytes | bytearray, W: int, H: int, alpha_thresh: int = 32, backend: str = "auto"
) -> bytearray:
    N = W * H
    mask = bytearray(N)
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and N > 0 and len(bgra_bytes) >= N * 4:
        lib.cf_bgra_to_barrier_mask(_ro_ptr(bgra_bytes), _u8_ptr(mask), N, int(alpha_thresh))
        return mask
    for i in range(N):
        if bgra_bytes[i * 4 + 3] >= alpha_thresh:
            mask[i] = 1
    return mask


def _finish_frame(
    is_ink: bytearray, seg_alpha: bytearray, display_ink: bytearray, W: int, H: int,
    max_gap_px: int, sliver_max_area: int, barrier_mask: bytearray | None,
    kage_map: bytearray | None, backend: str, ink_threshold: int = 96,
) -> FrameAnalysis:
    region_map, edt_sq, n_regions = _dispatch_segment_frame(
        is_ink, seg_alpha, barrier_mask, W, H, max_gap_px, sliver_max_area, backend
    )
    if n_regions > 4096:
        raise ValueError(f"cel-fill region count ({n_regions}) exceeds safe bound (4096).")
    area, sum_x, sum_y, bbox, perim, rag = _dispatch_stats_and_rag(region_map, W, H, n_regions, backend)
    adj_lists: list[list[int]] = [[] for _ in range(n_regions)]
    nb_dicts: list[dict[int, float]] = [{} for _ in range(n_regions)]
    for r in range(n_regions):
        base = r * n_regions
        tot = 0
        nz = []
        for j in range(n_regions):
            c = rag[base + j]
            if c > 0:
                nz.append(j)
                tot += c
        adj_lists[r] = nz
        if tot > 0:
            inv_t = 1.0 / float(tot)
            nb_dicts[r] = {j: rag[base + j] * inv_t for j in nz}

    idom, depth = _compute_dominator_tree(n_regions, adj_lists)
    comp_ids, n_comps = _fg_connected_objects(n_regions, adj_lists)

    comp_bbox = [[float(W), float(H), 0.0, 0.0] for _ in range(n_comps + 1)]
    comp_area = [0.0] * (n_comps + 1)
    comp_sx = [0.0] * (n_comps + 1)
    comp_sy = [0.0] * (n_comps + 1)
    comp_rids: list[list[int]] = [[] for _ in range(n_comps + 1)]
    for r in range(1, n_regions):
        c = comp_ids[r]
        comp_rids[c].append(r)
        comp_area[c] += float(area[r])
        comp_sx[c] += sum_x[r]
        comp_sy[c] += sum_y[r]
        b = r * 4
        if bbox[b] < comp_bbox[c][0]: comp_bbox[c][0] = float(bbox[b])
        if bbox[b + 1] < comp_bbox[c][1]: comp_bbox[c][1] = float(bbox[b + 1])
        if bbox[b + 2] > comp_bbox[c][2]: comp_bbox[c][2] = float(bbox[b + 2])
        if bbox[b + 3] > comp_bbox[c][3]: comp_bbox[c][3] = float(bbox[b + 3])

    objects: list[ObjectInfo] = []
    for c in range(1, n_comps + 1):
        ca = comp_area[c]
        if ca > 0.0:
            cb = comp_bbox[c]
            objects.append(ObjectInfo(c, comp_rids[c], ca, comp_sx[c] / ca, comp_sy[c] / ca, (cb[0], cb[1], cb[2], cb[3])))

    if n_regions > 1:
        fg_x0 = float(min(bbox[r * 4] for r in range(1, n_regions)))
        fg_y0 = float(min(bbox[r * 4 + 1] for r in range(1, n_regions)))
        fg_x1 = float(max(bbox[r * 4 + 2] for r in range(1, n_regions)))
        fg_y1 = float(max(bbox[r * 4 + 3] for r in range(1, n_regions)))
        fg_area = float(sum(area[r] for r in range(1, n_regions)))
    else:
        fg_x0, fg_y0, fg_x1, fg_y1, fg_area = 0.0, 0.0, float(W), float(H), 1.0

    major_objs = sum(1 for c in range(1, n_comps + 1) if comp_area[c] > 0.05 * fg_area)
    canvas_area = float(W * H)
    regions: list[RegionInfo] = []
    for r in range(n_regions):
        a = area[r]
        cx = (sum_x[r] / a) if a > 0 else 0.0
        cy = (sum_y[r] / a) if a > 0 else 0.0
        b = r * 4
        x0, y0, x1, y1 = bbox[b], bbox[b + 1], bbox[b + 2], bbox[b + 3]
        bw = max(1.0, float(x1 - x0 + 1))
        bh = max(1.0, float(y1 - y0 + 1))
        p = max(1, perim[r])
        comp = min(1.0, 4.0 * math.pi * float(a) / float(p * p))
        aspect = math.log(bw / bh)
        c = comp_ids[r]
        if r > 0 and comp_area[c] > 0.0:
            cb = comp_bbox[c]
            rel_x = (cx - cb[0]) / max(1.0, cb[2] - cb[0])
            rel_y = (cy - cb[1]) / max(1.0, cb[3] - cb[1])
            rel_area = float(a) / comp_area[c]
        else:
            rel_x, rel_y, rel_area = 0.5, 0.5, 1.0
        log_area = math.log(max(1e-6, float(a) / canvas_area))
        regions.append(RegionInfo(
            r, a, cx, cy, (x0, y0, x1, y1), p, comp, aspect,
            rel_x, rel_y, rel_area, log_area, c, depth[r], idom[r], nb_dicts[r],
        ))
    kage_borders = _compute_kage_borders(region_map, kage_map, W, H, n_regions, backend) if kage_map is not None else {}
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and n_regions > 0:
        oa_arr = array("i", [0]) * n_regions
        lib.cf_open_areas(_i32_ptr(region_map), _u8_ptr(display_ink), _i32_ptr(area), W, H, n_regions, int(ink_threshold), _i32_ptr(oa_arr))
        open_areas = list(oa_arr)
    else:
        open_areas = [0] * n_regions
        for i in range(W * H):
            if display_ink[i] < ink_threshold:
                r = region_map[i]
                if 0 <= r < n_regions:
                    open_areas[r] += 1
    return FrameAnalysis(
        W, H, n_regions, region_map, display_ink, edt_sq,
        (fg_x0, fg_y0, fg_x1, fg_y1), fg_area, max(1, major_objs), objects, regions,
        kage_map, kage_borders, open_areas,
    )


def analyze_frame_rgba(
    rgba_bytes: bytes | bytearray,
    width: int,
    height: int,
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    chroma_thresh: int = 42,
    kage_mask_flags: int = 7,
    absorb_kage_sen: bool = True,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    barrier_mask: bytearray | None = None,
    backend: str = "auto",
) -> FrameAnalysis:
    if not _dims_ok(width, height):
        raise ValueError(f"Invalid frame dimensions {width}x{height}")
    buf = rgba_bytes if isinstance(rgba_bytes, bytearray) else bytearray(rgba_bytes)
    if len(buf) != width * height * 4:
        raise ValueError(f"Expected {width * height * 4} RGBA bytes, got {len(buf)}")
    if barrier_mask is not None and len(barrier_mask) != width * height:
        raise ValueError(f"Expected {width * height} barrier_mask bytes, got {len(barrier_mask)}")
    if not absorb_kage_sen:
        gray = rgba_to_gray_over_white(buf, width, height, backend=backend)
        ia, ii = _dispatch_extract_ink(gray, width, height, ink_threshold, denoise_mode, backend)
        return _finish_frame(ii, ia, ia, width, height, max_gap_px, sliver_max_area, barrier_mask, None, backend, ink_threshold)
    mi, wa, iw, kt = _dispatch_extract_kage_sen(buf, width, height, ink_threshold, chroma_thresh, kage_mask_flags, backend)
    return _finish_frame(iw, wa, mi, width, height, max_gap_px, sliver_max_area, barrier_mask, kt, backend, ink_threshold)


def analyze_frame_gray(
    gray_bytes: bytes | bytearray,
    width: int,
    height: int,
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    barrier_mask: bytearray | None = None,
    backend: str = "auto",
) -> FrameAnalysis:
    if not _dims_ok(width, height):
        raise ValueError(f"Invalid frame dimensions {width}x{height}")
    buf = gray_bytes if isinstance(gray_bytes, bytearray) else bytearray(gray_bytes)
    if len(buf) != width * height:
        raise ValueError(f"Expected {width * height} grayscale bytes, got {len(buf)}")
    if barrier_mask is not None and len(barrier_mask) != width * height:
        raise ValueError(f"Expected {width * height} barrier_mask bytes, got {len(barrier_mask)}")
    ia, ii = _dispatch_extract_ink(buf, width, height, ink_threshold, denoise_mode, backend)
    return _finish_frame(ii, ia, ia, width, height, max_gap_px, sliver_max_area, barrier_mask, None, backend, ink_threshold)


def _build_pair_transitions(
    fa: FrameAnalysis, fb: FrameAnalysis, flow_x: array, flow_y: array, backend: str
) -> list[list[TransitionEdge]]:
    na, nb = fa.n_regions, fb.n_regions
    ov_flat = _dispatch_warped_overlap(fa.region_map, fb.region_map, flow_x, flow_y, fa.width, fa.height, na, nb, backend)

    intact_main: dict[int, int] = {}
    for r in range(1, na):
        ra_s = max(1.0, float(fa.regions[r].area) * 0.25)
        best_s, best_iou = -1, 0.0
        base = r * nb
        for s in range(1, nb):
            ov = float(ov_flat[base + s])
            if ov <= 0.0:
                continue
            rb_s = max(1.0, float(fb.regions[s].area) * 0.25)
            iou = ov / max(1.0, ra_s + rb_s - ov)
            if iou > best_iou:
                best_iou, best_s = iou, s
        if best_s > 0 and best_iou >= 0.45 and fb.regions[best_s].area >= 0.78 * fa.regions[r].area:
            intact_main[r] = best_s

    lib_t = None if backend == "python" else _try_load_c_accel()
    if lib_t is not None and na > 0 and nb > 0:
        rs_arr = array("i", [1]) * na
        cs_arr = array("i", [1]) * nb
        lib_t.cf_overlap_row_col_sums(_i32_ptr(ov_flat), na, nb, _i32_ptr(rs_arr), _i32_ptr(cs_arr))
        row_sums = list(rs_arr)
        col_sums = list(cs_arr)
    else:
        row_sums = [max(1, sum(ov_flat[r * nb + s] for s in range(nb))) for r in range(na)]
        col_sums = [max(1, sum(ov_flat[r * nb + s] for r in range(na))) for s in range(nb)]
    diag = math.hypot(fa.width, fa.height)
    edges_out: list[list[TransitionEdge]] = [[] for _ in range(na)]

    bg_edges: list[TransitionEdge] = []
    kbc_b = fb.kage_border_channels
    for s in range(1, nb):
        bg_ov = float(ov_flat[s])
        if bg_ov < 8.0:
            continue
        if kbc_b and any((s, nb_r) in kbc_b for nb_r in fb.regions[s].neighbors):
            continue
        fg_ov = float(col_sums[s] - ov_flat[s]) if col_sums[s] > ov_flat[s] else 0.0
        rb_s = max(1.0, float(fb.regions[s].area) * 0.25)
        denom = max(rb_s, bg_ov + fg_ov)
        bg_frac = bg_ov / denom
        fg_frac = fg_ov / denom
        if bg_frac >= 0.52 and fg_frac < 0.28:
            sc = min(0.92, 0.75 * bg_frac + 0.17)
            bg_edges.append(TransitionEdge(0, s, sc, bg_frac, bg_frac, False, bg_frac))
    bg_edges.sort(key=lambda e: e.score, reverse=True)
    edges_out[0] = bg_edges

    kbc_a = fa.kage_border_channels
    for r in range(1, na):
        ra = fa.regions[r]
        ra_s = max(1.0, float(ra.area) * 0.25)
        base = r * nb
        nz = {s for s in range(1, nb) if ov_flat[base + s] > 0}
        max_ov = max((ov_flat[base + s] for s in range(1, nb)), default=0)
        if max_ov < 0.20 * ra_s:
            for s in range(1, nb):
                rb = fb.regions[s]
                if abs(ra.depth - rb.depth) <= 1 and math.hypot(ra.rel_x - rb.rel_x, ra.rel_y - rb.rel_y) < 0.18:
                    nz.add(s)
        r_main = intact_main.get(r, -1)
        cand: list[TransitionEdge] = []
        for s in sorted(nz):
            rb = fb.regions[s]
            ov = float(ov_flat[base + s])
            rb_s = max(1.0, float(rb.area) * 0.25)
            iou = ov / max(1.0, ra_s + rb_s - ov)
            recall_src = ov / float(row_sums[r])
            recall_dst = ov / max(1.0, min(rb_s, float(col_sums[s])))
            area_ratio = float(rb.area) / max(1.0, float(ra.area))
            area_sim = math.exp(-abs(math.log(max(1e-4, area_ratio))) / 0.80)
            comp_sim = math.exp(-abs(ra.compactness - rb.compactness) / 0.28)
            asp_sim = math.exp(-abs(ra.aspect - rb.aspect) / 0.80)
            rel_sim = math.exp(-math.hypot(ra.rel_x - rb.rel_x, ra.rel_y - rb.rel_y) / 0.15)
            depth_sim = 1.0 if ra.depth == rb.depth else (0.70 if abs(ra.depth - rb.depth) == 1 else 0.35)
            is_disocc = (r_main > 0 and s != r_main)
            if is_disocc:
                shrink = float(ra.area - fb.regions[r_main].area)
                if shrink >= 0.45 * float(rb.area) and recall_dst >= 0.80 and (ov / rb_s) >= 0.78 and ov >= 16.0:
                    is_disocc = False
            split_bonus = 0.0
            if not is_disocc:
                if recall_dst > 0.58 and ov >= 8.0 and abs(ra.depth - rb.depth) <= 1 and area_ratio >= 0.08:
                    split_bonus = 0.58 * recall_dst
                if recall_src > 0.62 and ov >= 8.0 and area_ratio > 1.15 and ra.depth == rb.depth:
                    split_bonus = max(split_bonus, 0.52 * recall_src)
            geom_sim = 0.42 * rel_sim + 0.28 * area_sim + 0.15 * comp_sim + 0.15 * asp_sim
            flow_term = max(iou, split_bonus)
            score = (0.72 * flow_term + 0.28 * geom_sim * (0.35 + 0.65 * min(1.0, flow_term * 2.5))) * depth_sim
            if is_disocc:
                score *= 0.08
            if ov == 0.0:
                abs_d = math.hypot(ra.cx - rb.cx, ra.cy - rb.cy) / max(1.0, diag)
                score = 0.34 * rel_sim * area_sim * (0.5 + 0.5 * comp_sim) * depth_sim * math.exp(-abs_d / 0.20)
                if is_disocc:
                    score *= 0.08
            if score >= 0.05:
                cand.append(TransitionEdge(r, s, score, iou, recall_dst, is_disocc, recall_src))
        bg_ov_r = float(ov_flat[base])
        if bg_ov_r >= 8.0 and not (kbc_a and any((r, nb_r) in kbc_a for nb_r in ra.neighbors)):
            fg_ov_r = float(row_sums[r] - ov_flat[base]) if row_sums[r] > ov_flat[base] else 0.0
            denom_r = max(ra_s, bg_ov_r + fg_ov_r)
            bg_frac_r = bg_ov_r / denom_r
            fg_frac_r = fg_ov_r / denom_r
            if bg_frac_r >= 0.52 and fg_frac_r < 0.28:
                sc_r = min(0.92, 0.75 * bg_frac_r + 0.17)
                cand.append(TransitionEdge(r, 0, sc_r, bg_frac_r, bg_frac_r, False, bg_frac_r))
        cand.sort(key=lambda e: e.score, reverse=True)
        edges_out[r] = cand[:6]
    return edges_out


def _precompute_relock(frames: list[FrameAnalysis], width: int, height: int, backend: str = "auto"):
    T = len(frames)
    diag = math.hypot(width, height)
    fr0 = frames[0]
    kf0_objs = [o for o in fr0.objects if o.area >= 0.04 * fr0.fg_area and len(o.region_ids) >= 1]
    kf0_multi = [(idx, o) for idx, o in enumerate(fr0.objects) if o.area >= 0.04 * fr0.fg_area and len(o.region_ids) >= 3]
    out: list[list[tuple[int, int, dict[int, int], float, float]]] = [[] for _ in range(T)]
    if not kf0_multi:
        return out
    lib = None if backend == "python" else _try_load_c_accel()
    obj0_vel = {o.comp_id: (0.0, 0.0) for o in kf0_objs}
    obj0_last = {o.comp_id: (0, o.cx, o.cy) for o in kf0_objs}
    for t in range(1, min(6, T)):
        ft = frames[t]
        if len(ft.objects) < len(kf0_objs):
            break
        for o0 in kf0_objs:
            lt, lcx, lcy = obj0_last[o0.comp_id]
            best_ot, best_d = None, 1e9
            for ot in ft.objects:
                if abs(math.log(max(1.0, ot.area) / max(1.0, o0.area))) > 0.55:
                    continue
                d = math.hypot(ot.cx - lcx, ot.cy - lcy)
                if d < best_d and d < 0.25 * diag:
                    best_d, best_ot = d, ot
            if best_ot is not None:
                dt = max(1, t - lt)
                vx, vy = (best_ot.cx - lcx) / dt, (best_ot.cy - lcy) / dt
                if lt == 0:
                    obj0_vel[o0.comp_id] = (vx, vy)
                else:
                    pvx, pvy = obj0_vel[o0.comp_id]
                    obj0_vel[o0.comp_id] = (0.5 * vx + 0.5 * pvx, 0.5 * vy + 0.5 * pvy)
                obj0_last[o0.comp_id] = (t, best_ot.cx, best_ot.cy)

    # Pre-pack Frame 0 object feature arrays once for C99 relock acceleration
    z_packed: list[tuple] = []
    if lib is not None:
        max_r0_id = fr0.n_regions - 1
        for _o0_idx, o0 in kf0_multi:
            r0s = list(o0.region_ids)
            n0 = len(r0s)
            z_rx = array("d", (fr0.regions[r].rel_x for r in r0s))
            z_ry = array("d", (fr0.regions[r].rel_y for r in r0s))
            z_lra = array("d", (math.log(max(1e-5, fr0.regions[r].rel_area)) for r in r0s))
            z_comp = array("d", (fr0.regions[r].compactness for r in r0s))
            z_asp = array("d", (fr0.regions[r].aspect for r in r0s))
            z_dep = array("i", (fr0.regions[r].depth for r in r0s))
            z_pid = array("i", (0 if fr0.regions[r].parent_id <= 0 else fr0.regions[r].parent_id for r in r0s))
            z_rids = array("i", r0s)
            z_nb_off = array("i", [0])
            z_nb_id = array("i")
            z_nb_frac = array("d")
            for r in r0s:
                for nb, fv in fr0.regions[r].neighbors.items():
                    z_nb_id.append(nb)
                    z_nb_frac.append(fv)
                z_nb_off.append(len(z_nb_id))
            if len(z_nb_id) == 0:
                z_nb_id.append(0)
                z_nb_frac.append(0.0)
            z_packed.append((n0, z_rx, z_ry, z_lra, z_comp, z_asp, z_dep, z_pid, z_rids, z_nb_off, z_nb_id, z_nb_frac, max_r0_id))

    for t in range(1, T):
        ft = frames[t]
        cand_objs = [(idx, o) for idx, o in enumerate(ft.objects) if o.area >= 0.04 * ft.fg_area and len(o.region_ids) >= 3]
        if not cand_objs:
            continue
        obj_cost = [[0.0] * len(kf0_multi) for _ in range(len(cand_objs))]
        obj_maps: dict[tuple[int, int], tuple[dict[int, int], float]] = {}
        t_packed: list[tuple | None] = [None] * len(cand_objs)
        for i, (_oi_idx, ot) in enumerate(cand_objs):
            for j, (_o0_idx, o0) in enumerate(kf0_multi):
                cnt_ratio = float(len(ot.region_ids)) / max(1.0, float(len(o0.region_ids)))
                area_diff = abs(math.log(max(1.0, ot.area) / max(1.0, o0.area)))
                if cnt_ratio < 0.55 or cnt_ratio > 1.75 or area_diff > 1.15:
                    obj_cost[i][j] = 10.0
                    continue
                vx0, vy0 = obj0_vel[o0.comp_id]
                d_ball = math.hypot(ot.cx - (o0.cx + vx0 * t), ot.cy - (o0.cy + vy0 * t)) / diag
                r0s, rts = list(o0.region_ids), list(ot.region_ids)
                if lib is not None:
                    if t_packed[i] is None:
                        nt = len(rts)
                        rt_to_slot = {rt: sl for sl, rt in enumerate(rts)}
                        t_rx = array("d", (ft.regions[r].rel_x for r in rts))
                        t_ry = array("d", (ft.regions[r].rel_y for r in rts))
                        t_lra = array("d", (math.log(max(1e-5, ft.regions[r].rel_area)) for r in rts))
                        t_comp = array("d", (ft.regions[r].compactness for r in rts))
                        t_asp = array("d", (ft.regions[r].aspect for r in rts))
                        t_dep = array("i", (ft.regions[r].depth for r in rts))
                        t_pslot = array("i", (
                            0 if ft.regions[r].parent_id <= 0 else (rt_to_slot[ft.regions[r].parent_id] + 1 if ft.regions[r].parent_id in rt_to_slot else -1)
                            for r in rts
                        ))
                        t_nb_off = array("i", [0])
                        t_nb_slot = array("i")
                        t_nb_frac = array("d")
                        for r in rts:
                            for nb, fv in ft.regions[r].neighbors.items():
                                if nb == 0:
                                    t_nb_slot.append(0)
                                elif nb in rt_to_slot:
                                    t_nb_slot.append(rt_to_slot[nb] + 1)
                                else:
                                    t_nb_slot.append(-1)
                                t_nb_frac.append(fv)
                            t_nb_off.append(len(t_nb_slot))
                        if len(t_nb_slot) == 0:
                            t_nb_slot.append(-1)
                            t_nb_frac.append(0.0)
                        t_packed[i] = (nt, t_rx, t_ry, t_lra, t_comp, t_asp, t_dep, t_pslot, t_nb_off, t_nb_slot, t_nb_frac)
                    nt, t_rx, t_ry, t_lra, t_comp, t_asp, t_dep, t_pslot, t_nb_off, t_nb_slot, t_nb_frac = t_packed[i]  # type: ignore[misc]
                    n0, z_rx, z_ry, z_lra, z_comp, z_asp, z_dep, z_pid, z_rids, z_nb_off, z_nb_id, z_nb_frac, max_r0_id = z_packed[j]
                    out_r0 = array("i", [-1]) * nt
                    qual = float(lib.cf_relock_object_pair(
                        nt, n0,
                        _f64_ptr(t_rx), _f64_ptr(t_ry), _f64_ptr(t_lra), _f64_ptr(t_comp), _f64_ptr(t_asp),
                        _i32_ptr(t_dep), _i32_ptr(t_pslot), _i32_ptr(t_nb_off), _i32_ptr(t_nb_slot), _f64_ptr(t_nb_frac),
                        _f64_ptr(z_rx), _f64_ptr(z_ry), _f64_ptr(z_lra), _f64_ptr(z_comp), _f64_ptr(z_asp),
                        _i32_ptr(z_dep), _i32_ptr(z_pid), _i32_ptr(z_rids), _i32_ptr(z_nb_off), _i32_ptr(z_nb_id), _f64_ptr(z_nb_frac),
                        max_r0_id, _i32_ptr(out_r0),
                    ))
                    rmap: dict[int, int] = {rts[ri_i]: out_r0[ri_i] for ri_i in range(nt) if out_r0[ri_i] >= 0}
                else:
                    cost = [[0.0] * len(r0s) for _ in range(len(rts))]
                    for ri_i, rt in enumerate(rts):
                        a = ft.regions[rt]
                        log_ra = math.log(max(1e-5, a.rel_area))
                        for rj_j, r0 in enumerate(r0s):
                            b = fr0.regions[r0]
                            log_rb = math.log(max(1e-5, b.rel_area))
                            d_dep = 0.0 if a.depth == b.depth else (0.55 if abs(a.depth - b.depth) == 1 else 1.6)
                            cost[ri_i][rj_j] = (
                                2.6 * math.hypot(a.rel_x - b.rel_x, a.rel_y - b.rel_y)
                                + 0.70 * abs(log_ra - log_rb)
                                + 0.90 * abs(a.compactness - b.compactness)
                                + 0.35 * abs(a.aspect - b.aspect) + d_dep
                            )
                    assign = _hungarian(cost, backend="python")
                    init_r0 = {rts[ri_i]: r0s[rj_j] for ri_i, rj_j in enumerate(assign) if rj_j >= 0 and cost[ri_i][rj_j] < 1.35}
                    cost2 = [[0.0] * len(r0s) for _ in range(len(rts))]
                    for ri_i, rt in enumerate(rts):
                        a = ft.regions[rt]
                        nb_mapped: dict[int, float] = {}
                        for nb, frac in a.neighbors.items():
                            m0 = 0 if nb == 0 else init_r0.get(nb, -1)
                            if m0 >= 0:
                                nb_mapped[m0] = nb_mapped.get(m0, 0.0) + frac
                        p_m0 = 0 if a.parent_id <= 0 else init_r0.get(a.parent_id, -1)
                        for rj_j, r0 in enumerate(r0s):
                            b = fr0.regions[r0]
                            p0 = 0 if b.parent_id <= 0 else b.parent_id
                            parent_pen = 0.0 if (p_m0 < 0 or p_m0 == p0) else 0.70
                            inter = sum(min(fv, b.neighbors.get(k_r0, 0.0)) for k_r0, fv in nb_mapped.items())
                            cost2[ri_i][rj_j] = cost[ri_i][rj_j] + 0.85 * (1.0 - inter) + parent_pen
                    assign2 = _hungarian(cost2, backend="python")
                    rmap = {}
                    qual_sum = 0.0
                    for ri_i, rj_j in enumerate(assign2):
                        if rj_j >= 0 and cost[ri_i][rj_j] < 1.55:
                            rmap[rts[ri_i]] = r0s[rj_j]
                            qual_sum += math.exp(-cost[ri_i][rj_j] * 0.75)
                        else:
                            best_j = min(range(len(r0s)), key=lambda jj: cost2[ri_i][jj])
                            if cost[ri_i][best_j] < 1.65:
                                rmap[rts[ri_i]] = r0s[best_j]
                                qual_sum += math.exp(-cost[ri_i][best_j] * 0.75) * 0.8
                    qual = qual_sum / max(1, len(rts))
                obj_maps[(i, j)] = (rmap, qual)
                multi_w = 2.6 if len(kf0_multi) >= 2 else 0.35
                area_w = 1.4 if len(kf0_multi) >= 2 else 0.30
                obj_cost[i][j] = (1.0 - qual) * 2.5 + multi_w * d_ball + area_w * area_diff + 0.35 * abs(math.log(cnt_ratio))
        for i, j in enumerate(_hungarian(obj_cost, backend=backend)):
            if j >= 0 and (i, j) in obj_maps:
                rmap, qual = obj_maps[(i, j)]
                if qual >= 0.55 and obj_cost[i][j] <= 2.3:
                    out[t].append((cand_objs[i][0], kf0_multi[j][0], rmap, qual, obj_cost[i][j]))
    return out


def _build_shot_cache(frames: list[FrameAnalysis], max_gap_px: int, ink_threshold: int, denoise_mode: int, sliver_max_area: int, backend: str) -> ShotGraphCache:
    T = len(frames)
    W, H = frames[0].width, frames[0].height
    fwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    bwd_edges: list[list[list[TransitionEdge]]] = [[] for _ in range(T)]
    fwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]
    bwd_in: list[list[list[tuple[int, float, float]]]] = [[[] for _ in range(f.n_regions)] for f in frames]

    lib = None if backend == "python" else _try_load_c_accel()
    flow_pyrs: list[bytearray] | None = None
    if lib is not None and T > 1:
        pbytes = int(lib.cf_flow_pyr_bytes(W, H))
        if pbytes > 0:
            flow_pyrs = []
            for f in frames:
                pb = bytearray(pbytes)
                lib.cf_build_flow_pyr(_i32_ptr(f.edt_sq), W, H, _u8_ptr(pb))
                flow_pyrs.append(pb)

    W4, H4 = (W + 3) >> 2, (H + 3) >> 2
    for t in range(T - 1):
        fa, fb = frames[t], frames[t + 1]
        if fa.n_fg_objects == 1 and fb.n_fg_objects == 1:
            init_dx4 = int(math.floor(((fb.fg_bbox[0] + fb.fg_bbox[2]) - (fa.fg_bbox[0] + fa.fg_bbox[2])) * 0.125 + 0.5))
            init_dy4 = int(math.floor(((fb.fg_bbox[1] + fb.fg_bbox[3]) - (fa.fg_bbox[1] + fa.fg_bbox[3])) * 0.125 + 0.5))
        else:
            init_dx4 = init_dy4 = 0
        if flow_pyrs is not None and lib is not None:
            fx = array("f", [0.0]) * (W4 * H4)
            fy = array("f", [0.0]) * (W4 * H4)
            lib.cf_compute_coarse_flow_pyr(
                _u8_ptr(flow_pyrs[t]), _u8_ptr(flow_pyrs[t + 1]),
                _f32_ptr(fx), _f32_ptr(fy), W, H, int(init_dx4), int(init_dy4),
            )
            fe = _build_pair_transitions(fa, fb, fx, fy, backend)
            fx_b = array("f", [0.0]) * (W4 * H4)
            fy_b = array("f", [0.0]) * (W4 * H4)
            lib.cf_compute_coarse_flow_pyr(
                _u8_ptr(flow_pyrs[t + 1]), _u8_ptr(flow_pyrs[t]),
                _f32_ptr(fx_b), _f32_ptr(fy_b), W, H, int(-init_dx4), int(-init_dy4),
            )
            be = _build_pair_transitions(fb, fa, fx_b, fy_b, backend)
        else:
            fx, fy = _dispatch_coarse_flow(fa.edt_sq, fb.edt_sq, W, H, init_dx4, init_dy4, backend)
            fe = _build_pair_transitions(fa, fb, fx, fy, backend)
            fx_b, fy_b = _dispatch_coarse_flow(fb.edt_sq, fa.edt_sq, W, H, -init_dx4, -init_dy4, backend)
            be = _build_pair_transitions(fb, fa, fx_b, fy_b, backend)

        fwd_w: dict[tuple[int, int], float] = {}
        bwd_w: dict[tuple[int, int], float] = {}
        fwd_iou: dict[tuple[int, int], float] = {}
        bwd_iou: dict[tuple[int, int], float] = {}
        fe_disocc = {(r, e.dst) for r, elist in enumerate(fe) for e in elist if e.is_disocclusion}
        be_disocc = {(e.dst, s) for s, elist in enumerate(be) for e in elist if e.is_disocclusion}
        for r, elist in enumerate(fe):
            for e in elist:
                k = (r, e.dst)
                cov_s = min(1.0, max(e.iou, e.recall_dst) / 0.15)
                b_damp = 0.08 if k in be_disocc else 1.0
                fwd_w[k] = fwd_w.get(k, 0.0) + 0.55 * e.score * cov_s
                bwd_w[k] = bwd_w.get(k, 0.0) + 0.55 * e.score * b_damp
                cur_iou = max(e.iou, 0.0 if e.is_disocclusion else 0.65 * e.recall_dst)
                fwd_iou[k] = max(fwd_iou.get(k, 0.0), cur_iou * cov_s)
                bwd_iou[k] = max(bwd_iou.get(k, 0.0), cur_iou * b_damp)
        for s, elist in enumerate(be):
            for e in elist:
                k = (e.dst, s)
                cov_r = min(1.0, max(e.iou, e.recall_dst) / 0.15)
                f_damp = 0.08 if k in fe_disocc else 1.0
                fwd_w[k] = fwd_w.get(k, 0.0) + 0.55 * e.score * f_damp
                bwd_w[k] = bwd_w.get(k, 0.0) + 0.55 * e.score * cov_r
                cur_iou = max(e.iou, 0.0 if e.is_disocclusion else 0.65 * e.recall_dst)
                fwd_iou[k] = max(fwd_iou.get(k, 0.0), cur_iou * f_damp)
                bwd_iou[k] = max(bwd_iou.get(k, 0.0), cur_iou * cov_r)
        for (r, s), w in fwd_w.items():
            if w >= 0.02:
                fwd_in[t + 1][s].append((r, w, fwd_iou[(r, s)]))
        for (r, s), w in bwd_w.items():
            if w >= 0.02:
                bwd_in[t][r].append((s, w, bwd_iou[(r, s)]))
        fwd_edges[t] = fe
        bwd_edges[t + 1] = be

    obj_relock = _precompute_relock(frames, W, H, backend=backend)
    return ShotGraphCache(
        W, H, frames, fwd_edges, bwd_edges, fwd_in, bwd_in, obj_relock,
        max_gap_px, ink_threshold, denoise_mode, sliver_max_area, backend,
    )


def _extract_mask_components(bar_mask: bytearray, W: int, H: int) -> list[list[tuple[int, int]]]:
    """Extract 8-connected pixel coordinate lists from a binary barrier mask."""
    seen = bytearray(W * H)
    comps: list[list[tuple[int, int]]] = []
    d8 = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
    for i, v in enumerate(bar_mask):
        if not v or seen[i]:
            continue
        q = [i]
        seen[i] = 1
        pts: list[tuple[int, int]] = []
        qh = 0
        while qh < len(q):
            cur = q[qh]
            qh += 1
            cx, cy = cur % W, cur // W
            pts.append((cx, cy))
            for dx, dy in d8:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < W and 0 <= ny < H:
                    ni = ny * W + nx
                    if bar_mask[ni] and not seen[ni]:
                        seen[ni] = 1
                        q.append(ni)
        comps.append(pts)
    return comps


def _warp_barrier_components_by_flow(
    comps: list[list[tuple[int, int]]],
    prev_ink: bytearray,
    cur_ink: bytearray,
    edt_a: array,
    edt_b: array,
    W: int,
    H: int,
    backend: str = "auto",
) -> tuple[bytearray, list[list[tuple[int, int]]]]:
    """Advect held barrier stroke components frame-to-frame via EDT flow + local ink-anchor alignment."""
    sx_a = sy_a = ca = 0.0
    sx_b = sy_b = cb = 0.0
    for y in range(0, H, 4):
        row = y * W
        for x in range(0, W, 4):
            if prev_ink[row + x]:
                sx_a += x
                sy_a += y
                ca += 1.0
            if cur_ink[row + x]:
                sx_b += x
                sy_b += y
                cb += 1.0
    gdx4 = int(round(((sx_b / max(1.0, cb)) - (sx_a / max(1.0, ca))) / 4.0))
    gdy4 = int(round(((sy_b / max(1.0, cb)) - (sy_a / max(1.0, ca))) / 4.0))
    fx4, fy4 = _dispatch_coarse_flow(edt_a, edt_b, W, H, gdx4, gdy4, backend)
    W4, H4 = (W + 3) >> 2, (H + 3) >> 2

    long_edge = W if W > H else H
    search = max(8, min(16, int(round(8.0 * long_edge / 1280.0)))) if long_edge > 1280 else 8
    snap_rad = search
    snap_rad_sq = snap_rad * snap_rad

    out = bytearray(W * H)
    next_comps: list[list[tuple[int, int]]] = []
    for pts in comps:
        if not pts:
            continue
        dxs = sorted(fx4[min(H4 - 1, y >> 2) * W4 + min(W4 - 1, x >> 2)] * 4.0 for x, y in pts)
        dys = sorted(fy4[min(H4 - 1, y >> 2) * W4 + min(W4 - 1, x >> 2)] * 4.0 for x, y in pts)
        base_dx = int(round(dxs[len(dxs) // 2]))
        base_dy = int(round(dys[len(dys) // 2]))

        anchors = [(x, y) for (x, y) in pts if edt_a[y * W + x] <= 25]
        if not anchors:
            anchors = pts[:: max(1, len(pts) // 24)]
        elif len(anchors) > 48:
            anchors = anchors[:: max(1, len(anchors) // 48)]

        best_dx, best_dy, best_cost = base_dx, base_dy, 1e18
        for ody in range(-search, search + 1, 2):
            for odx in range(-search, search + 1, 2):
                tdx, tdy = base_dx + odx, base_dy + ody
                cost = 0.05 * (odx * odx + ody * ody)
                for ax, ay in anchors:
                    nx = W - 1 if ax + tdx >= W else (0 if ax + tdx < 0 else ax + tdx)
                    ny = H - 1 if ay + tdy >= H else (0 if ay + tdy < 0 else ay + tdy)
                    e2 = edt_b[ny * W + nx]
                    cost += math.sqrt(2500 if e2 > 2500 else e2)
                if cost < best_cost:
                    best_cost, best_dx, best_dy = cost, tdx, tdy
        b2x, b2y = best_dx, best_dy
        for ody in (-1, 0, 1):
            for odx in (-1, 0, 1):
                tdx, tdy = b2x + odx, b2y + ody
                cost = 0.05 * ((tdx - base_dx) ** 2 + (tdy - base_dy) ** 2)
                for ax, ay in anchors:
                    nx = W - 1 if ax + tdx >= W else (0 if ax + tdx < 0 else ax + tdx)
                    ny = H - 1 if ay + tdy >= H else (0 if ay + tdy < 0 else ay + tdy)
                    e2 = edt_b[ny * W + nx]
                    cost += math.sqrt(2500 if e2 > 2500 else e2)
                if cost < best_cost:
                    best_cost, best_dx, best_dy = cost, tdx, tdy

        shifted: list[tuple[int, int]] = []
        for x, y in pts:
            nx, ny = x + best_dx, y + best_dy
            if 0 <= nx < W and 0 <= ny < H:
                out[ny * W + nx] = 1
                shifted.append((nx, ny))
        if shifted:
            next_comps.append(shifted)

        # Bridge each warped ink-contact anchor to nearest cur_ink within snap_rad so moving gaps stay sealed
        for ax, ay in anchors:
            nx, ny = ax + best_dx, ay + best_dy
            if not (0 <= nx < W and 0 <= ny < H):
                continue
            d2 = edt_b[ny * W + nx]
            if 0 < d2 <= snap_rad_sq:
                rad = int(math.ceil(math.sqrt(d2))) + 1
                bx = by = -1
                bd = 100000
                y0 = 0 if ny - rad < 0 else ny - rad
                y1 = H if ny + rad + 1 > H else ny + rad + 1
                x0 = 0 if nx - rad < 0 else nx - rad
                x1 = W if nx + rad + 1 > W else nx + rad + 1
                for sy in range(y0, y1):
                    row = sy * W
                    for sx in range(x0, x1):
                        if cur_ink[row + sx]:
                            dd = (sx - nx) ** 2 + (sy - ny) ** 2
                            if dd < bd:
                                bd = dd
                                bx, by = sx, sy
                if bx >= 0:
                    _draw_barrier_line(out, W, H, nx, ny, bx, by)
    return out, next_comps


def analyze_shot_rgba(
    rgba_frames: list[bytes | bytearray],
    width: int,
    height: int,
    *,
    max_gap_px: int = 8,
    ink_threshold: int = 96,
    chroma_thresh: int = 42,
    kage_mask_flags: int = 7,
    absorb_kage_sen: bool = True,
    denoise_mode: int = 1,
    sliver_max_area: int = 24,
    barrier_masks: dict[int, bytearray] | None = None,
    held_barrier_frames: set[int] | None = None,
    backend: str = "auto",
) -> ShotGraphCache:
    if not rgba_frames:
        raise ValueError("analyze_shot_rgba requires at least one frame")
    if not _dims_ok(width, height):
        raise ValueError(f"Invalid frame dimensions {width}x{height}")

    if not held_barrier_frames or not barrier_masks:
        frames = [
            analyze_frame_rgba(
                buf, width, height,
                max_gap_px=max_gap_px, ink_threshold=ink_threshold, chroma_thresh=chroma_thresh,
                kage_mask_flags=kage_mask_flags, absorb_kage_sen=absorb_kage_sen,
                denoise_mode=denoise_mode, sliver_max_area=sliver_max_area,
                barrier_mask=barrier_masks.get(idx) if barrier_masks else None,
                backend=backend,
            )
            for idx, buf in enumerate(rgba_frames)
        ]
        return _build_shot_cache(frames, max_gap_px, ink_threshold, denoise_mode, sliver_max_area, backend)

    frames: list[FrameAnalysis] = []
    active_comps: list[list[tuple[int, int]]] = []
    prev_ink: bytearray | None = None
    prev_edt: array | None = None
    expected_rgba = width * height * 4
    expected_mask = width * height

    for idx, raw_buf in enumerate(rgba_frames):
        buf = raw_buf if isinstance(raw_buf, bytearray) else bytearray(raw_buf)
        if len(buf) != expected_rgba:
            raise ValueError(f"Expected {expected_rgba} RGBA bytes, got {len(buf)}")
        if not absorb_kage_sen:
            gray = rgba_to_gray_over_white(buf, width, height, backend=backend)
            seg_alpha, is_wall = _dispatch_extract_ink(gray, width, height, ink_threshold, denoise_mode, backend)
            disp_ink = seg_alpha
            kt: bytearray | None = None
        else:
            disp_ink, seg_alpha, is_wall, kt = _dispatch_extract_kage_sen(
                buf, width, height, ink_threshold, chroma_thresh, kage_mask_flags, backend
            )

        eff_barrier: bytearray | None = None
        if idx in held_barrier_frames:
            if active_comps and prev_ink is not None:
                if prev_edt is None:
                    prev_edt = _dispatch_edt_sq(prev_ink, width, height, backend)
                cur_edt = _dispatch_edt_sq(is_wall, width, height, backend)
                eff_barrier, active_comps = _warp_barrier_components_by_flow(
                    active_comps, prev_ink, is_wall, prev_edt, cur_edt, width, height, backend
                )
                prev_edt = cur_edt
            else:
                prev_edt = None
        else:
            explicit = barrier_masks.get(idx)
            if explicit is not None:
                if len(explicit) != expected_mask:
                    raise ValueError(f"Expected {expected_mask} barrier_mask bytes, got {len(explicit)}")
                if any(explicit):
                    eff_barrier = explicit
                    active_comps = _extract_mask_components(explicit, width, height)
                else:
                    active_comps = []
            else:
                active_comps = []
            prev_edt = None

        frames.append(
            _finish_frame(
                is_wall, seg_alpha, disp_ink, width, height,
                max_gap_px, sliver_max_area, eff_barrier, kt, backend, ink_threshold,
            )
        )
        prev_ink = is_wall

    return _build_shot_cache(frames, max_gap_px, ink_threshold, denoise_mode, sliver_max_area, backend)


def analyze_shot_bgra(
    bgra_frames: list[bytes | bytearray],
    width: int,
    height: int,
    **kwargs,
) -> ShotGraphCache:
    if not bgra_frames:
        raise ValueError("analyze_shot_bgra requires at least one frame")
    be = str(kwargs.get("backend", "auto"))
    return analyze_shot_rgba([bgra_to_rgba(b, backend=be) for b in bgra_frames], width, height, **kwargs)


def _derive_anime_shade_hex(base_hex: str, role: str) -> str:
    s = base_hex.strip().lstrip("#")
    if _HEX_RE.match(s):
        if len(s) == 3:
            r, g, b = int(s[0] * 2, 16), int(s[1] * 2, 16), int(s[2] * 2, 16)
        else:
            r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    else:
        r, g, b = 180, 180, 180
    if role == "highlight":
        nr = min(255, int(math.floor(r + (255 - r) * 0.36 + 0.5)))
        ng = min(255, int(math.floor(g + (252 - g) * 0.34 + 0.5)))
        nb = min(255, int(math.floor(b + (240 - b) * 0.24 + 0.5)))
    elif role == "deep_shadow":
        nr = max(0, int(math.floor(r * 0.56 + 0.5)))
        ng = max(0, int(math.floor(g * 0.52 + 0.5)))
        nb = max(0, int(math.floor(b * 0.64 + 0.5)))
    else:
        nr = max(0, int(math.floor(r * 0.74 + 0.5)))
        ng = max(0, int(math.floor(g * 0.70 + 0.5)))
        nb = max(0, int(math.floor(b * 0.80 + 0.5)))
    return f"#{nr:02x}{ng:02x}{nb:02x}"


def auto_seed_kage_regions(
    frame: FrameAnalysis,
    seed_edits: dict[int, int],
    swatches: list[Swatch],
    *,
    channel_roles: dict[int, str] | None = None,
) -> tuple[dict[int, int], list[Swatch]]:
    roles = channel_roles or {1: "highlight", 2: "shadow", 3: "deep_shadow"}
    role_suffix = {"highlight": "Highlight", "shadow": "Shadow", "deep_shadow": "Deep Shadow"}
    base_edits = dict(seed_edits)
    edits = dict(seed_edits)
    out_swatches = list(swatches)
    if not frame.kage_border_channels or not base_edits:
        return edits, out_swatches
    sw_by_id = {sw.id: sw for sw in out_swatches}
    region_root_base = dict(base_edits)
    derived_cache: dict[tuple[int, str], int] = {}
    next_id = max((sw.id for sw in out_swatches), default=0) + 1

    for pass_idx in range(2):
        src_map = base_edits if pass_idx == 0 else dict(edits)
        new_assigns: list[tuple[int, int, int]] = []
        for r in range(1, frame.n_regions):
            if r in edits:
                continue
            best_root = best_ch = 0
            best_frac = 0.0
            for nb_r, frac in frame.regions[r].neighbors.items():
                if nb_r <= 0 or nb_r not in src_map:
                    continue
                ch = frame.kage_border_channels.get((r, nb_r), 0)
                if ch > 0 and frac > best_frac:
                    root_lbl = region_root_base.get(nb_r, src_map[nb_r])
                    if root_lbl in sw_by_id:
                        best_frac, best_root, best_ch = frac, root_lbl, ch
            if pass_idx == 0 and best_root > 0:
                defer = False
                for nb_r, frac in frame.regions[r].neighbors.items():
                    if nb_r > 0 and nb_r not in src_map and frame.kage_border_channels.get((r, nb_r), 0) > 0:
                        if frame.regions[nb_r].area > frame.regions[r].area and frac > best_frac:
                            defer = True
                            break
                if defer:
                    continue
            if best_root > 0 and best_ch > 0:
                new_assigns.append((r, best_root, best_ch))
        for r, root_lbl, ch in new_assigns:
            role = roles.get(ch, "shadow")
            ckey = (root_lbl, role)
            if ckey not in derived_cache:
                bsw = sw_by_id[root_lbl]
                nsw = Swatch(next_id, f"{bsw.name} {role_suffix.get(role, 'Shadow')}", _derive_anime_shade_hex(bsw.hex, role))
                out_swatches.append(nsw)
                sw_by_id[next_id] = nsw
                derived_cache[ckey] = next_id
                next_id += 1
            edits[r] = derived_cache[ckey]
            region_root_base[r] = root_lbl
    return edits, out_swatches


def propagate_labels(
    cache: ShotGraphCache,
    keyframe_edits: dict[int, dict[int, int]],
) -> PropagationResult:
    T = len(cache.frames)
    all_labels: set[int] = {0}
    for ed in keyframe_edits.values():
        for lbl in ed.values():
            all_labels.add(int(lbl))
    labels_sorted = sorted(all_labels)
    lbl_to_idx = {lbl: idx for idx, lbl in enumerate(labels_sorted)}
    C = len(labels_sorted)
    bg_idx = lbl_to_idx[0]

    probs = [[[0.0] * C for _ in range(f.n_regions)] for f in cache.frames]
    conf = [[0.0] * f.n_regions for f in cache.frames]
    locked = [[False] * f.n_regions for f in cache.frames]

    for t in range(T):
        probs[t][0][bg_idx] = 1.0
        conf[t][0] = 1.0
        locked[t][0] = True

    later_clicks: list[tuple[int, int, int]] = []
    for t, ed in keyframe_edits.items():
        if t < 0 or t >= T:
            continue
        nr = cache.frames[t].n_regions
        for rid, lbl in ed.items():
            if 0 <= rid < nr:
                li = lbl_to_idx[int(lbl)]
                probs[t][rid] = [0.0] * C
                probs[t][rid][li] = 1.0
                conf[t][rid] = 1.0
                locked[t][rid] = True
                if t > 0 and rid > 0:
                    later_clicks.append((t, rid, li))

    fr0 = cache.frames[0]
    fwd_in = cache.fwd_in
    bwd_in = cache.bwd_in
    bg_decay = 0.02

    def _sweep_step(target_t: int, src_t: int, in_edges, min_edge: float) -> None:
        nr = cache.frames[target_t].n_regions
        src_p, src_c = probs[src_t], conf[src_t]
        dst_p, dst_c, dst_lock = probs[target_t], conf[target_t], locked[target_t]
        for s in range(1, nr):
            if dst_lock[s]:
                continue
            elist = in_edges[s]
            if not elist:
                continue
            best_w = 0.0
            best_mi = 0.0
            best_src_c = 0.0
            for r, w, mi in elist:
                sc = src_c[r]
                if sc <= 0.05:
                    continue
                if w > best_w:
                    best_w, best_mi, best_src_c = w, mi, sc
            if best_w < min_edge and best_mi < min_edge:
                continue
            if best_w >= 0.42 or best_mi >= 0.45:
                new_c = min(0.98, best_src_c * 0.996)
            else:
                new_c = min(best_src_c * 0.85, best_src_c * (0.25 + 1.05 * best_w))
            if new_c <= dst_c[s] + 0.02:
                continue
            acc = [0.0] * C
            min_vote_w = (0.28 * best_w) if best_w >= 0.45 else 0.0
            for r, w, _mi in elist:
                if w < min_vote_w:
                    continue
                sc = src_c[r]
                if sc <= 0.05:
                    continue
                wt = (w * w) * sc
                row_r = src_p[r]
                for c in range(C):
                    acc[c] += wt * row_r[c]
            raw_tot = sum(acc)
            if raw_tot <= 1e-6:
                continue
            if acc[bg_idx] < 0.55 * raw_tot:
                acc[bg_idx] *= bg_decay
            tot = sum(acc)
            if tot <= 1e-6:
                continue
            dst_p[s] = [v / tot for v in acc]
            dst_c[s] = new_c

    lbl0 = [max(range(C), key=lambda c: probs[0][r][c]) for r in range(fr0.n_regions)]
    relocked_bg: list[set[int]] = [set() for _ in range(T)]
    for t in range(1, T):
        _sweep_step(t, t - 1, fwd_in[t], 0.26)
        ft_p1 = cache.frames[t]
        for ot_idx, _o0_idx, rmap, qual, _obj_cost in cache.obj_relock_geom[t]:
            if qual < 0.70:
                continue
            ot_p1 = ft_p1.objects[ot_idx]
            for r in ot_p1.region_ids:
                if locked[t][r] or r not in rmap:
                    continue
                r0 = rmap[r]
                if lbl0[r0] != bg_idx:
                    continue
                rt_info = ft_p1.regions[r]
                r0_info = fr0.regions[r0]
                if rt_info.depth != r0_info.depth:
                    continue
                if abs(math.log(max(1.0, float(rt_info.area)) / max(1.0, float(r0_info.area)))) > 0.35:
                    continue
                if math.hypot(rt_info.rel_x - r0_info.rel_x, rt_info.rel_y - r0_info.rel_y) > 0.08:
                    continue
                has_bg_pred = False
                has_large_fg_pred = False
                for pr, pw, pmi in fwd_in[t][r]:
                    if pw < 0.20 and pmi < 0.25:
                        continue
                    pl = max(range(C), key=lambda c: probs[t - 1][pr][c])
                    if pl == bg_idx:
                        if pr == 0 or conf[t - 1][pr] >= 0.50:
                            has_bg_pred = True
                    elif cache.frames[t - 1].regions[pr].area >= 0.60 * rt_info.area:
                        has_large_fg_pred = True
                if has_bg_pred and not has_large_fg_pred:
                    if max(range(C), key=lambda c: probs[t][r][c]) != bg_idx:
                        probs[t][r] = [0.0] * C
                        probs[t][r][bg_idx] = 1.0
                        conf[t][r] = 0.98
                    relocked_bg[t].add(r)

    kf0_adj_pairs: set[tuple[int, int]] = set()
    for r in range(1, fr0.n_regions):
        la = lbl0[r]
        for nb in fr0.regions[r].neighbors:
            lb = lbl0[nb]
            kf0_adj_pairs.add((la, lb))
            kf0_adj_pairs.add((lb, la))

    for t in range(1, T):
        entries = cache.obj_relock_geom[t]
        if not entries:
            continue
        ft = cache.frames[t]
        for ot_idx, _o0_idx, rmap, qual, _obj_cost in entries:
            ot = ft.objects[ot_idx]
            tot_a = max(1, sum(ft.regions[r].area for r in ot.region_ids))
            low_a = sum(ft.regions[r].area for r in ot.region_ids if conf[t][r] < 0.72)
            cur_l = [max(range(C), key=lambda c: probs[t][r][c]) for r in range(ft.n_regions)]
            has_illegal_adj = False
            for r in ot.region_ids:
                if conf[t][r] < 0.50:
                    continue
                lr = cur_l[r]
                if lr == bg_idx:
                    continue
                for nb, frac in ft.regions[r].neighbors.items():
                    if nb > 0 and frac >= 0.12 and conf[t][nb] >= 0.50:
                        ln = cur_l[nb]
                        if ln != bg_idx and lr != ln and (lr, ln) not in kf0_adj_pairs:
                            has_illegal_adj = True
                            break
                if has_illegal_adj:
                    break
            disagree_a = sum(
                ft.regions[r].area for r in ot.region_ids
                if r in rmap and not (cur_l[r] == bg_idx and conf[t][r] >= 0.60)
                and (conf[t][r] < 0.50 or cur_l[r] != lbl0[rmap[r]])
            )
            needs_relock = (
                (low_a > 0.10 * tot_a)
                or (has_illegal_adj and qual >= 0.62 and disagree_a > 0.08 * tot_a)
                or (qual >= 0.70 and disagree_a > 0.14 * tot_a)
            )
            if not needs_relock:
                continue
            relock_all = (
                (low_a > 0.25 * tot_a)
                or (has_illegal_adj and disagree_a > 0.08 * tot_a)
                or (qual >= 0.70 and disagree_a > 0.14 * tot_a)
            )
            relock_c = min(0.95, 0.78 + 0.20 * qual)
            for r in ot.region_ids:
                if locked[t][r] or r not in rmap:
                    continue
                if cur_l[r] == bg_idx and conf[t][r] >= 0.60:
                    continue
                if relock_all or conf[t][r] < 0.72:
                    li = lbl0[rmap[r]]
                    if li != bg_idx:
                        probs[t][r] = [0.0] * C
                        probs[t][r][li] = 1.0
                        conf[t][r] = relock_c

    for _ in range(2):
        for t in range(T - 2, 0, -1):
            _sweep_step(t, t + 1, bwd_in[t], 0.26)
        for t in range(1, T):
            _sweep_step(t, t - 1, fwd_in[t], 0.26)

    for ct, crid, cli in later_clicks:
        cur_t, cur_r = ct, crid
        while cur_t > 1:
            elist = fwd_in[cur_t][cur_r]
            if not elist:
                break
            br, bw, bmi = max(elist, key=lambda x: x[1])
            if (bw < 0.45 and bmi < 0.48) or locked[cur_t - 1][br] or br in relocked_bg[cur_t - 1]:
                break
            cur_a = max(1, cache.frames[cur_t].regions[cur_r].area)
            br_a = max(1, cache.frames[cur_t - 1].regions[br].area)
            if br_a > 2.2 * cur_a or cur_a > 2.2 * br_a:
                break
            out_e = bwd_in[cur_t - 1][br]
            if not out_e or max(out_e, key=lambda x: x[1])[0] != cur_r:
                break
            if max(range(C), key=lambda c: probs[cur_t - 1][br][c]) == cli:
                break
            probs[cur_t - 1][br] = [0.0] * C
            probs[cur_t - 1][br][cli] = 1.0
            conf[cur_t - 1][br] = 0.99
            cur_t, cur_r = cur_t - 1, br

        cur_t, cur_r = ct, crid
        while cur_t < T - 1:
            elist = bwd_in[cur_t][cur_r]
            if not elist:
                break
            bs, bw, bmi = max(elist, key=lambda x: x[1])
            if (bw < 0.45 and bmi < 0.48) or locked[cur_t + 1][bs] or bs in relocked_bg[cur_t + 1]:
                break
            cur_a = max(1, cache.frames[cur_t].regions[cur_r].area)
            bs_a = max(1, cache.frames[cur_t + 1].regions[bs].area)
            if bs_a > 2.2 * cur_a or cur_a > 2.2 * bs_a:
                break
            in_e = fwd_in[cur_t + 1][bs]
            if not in_e or max(in_e, key=lambda x: x[1])[0] != cur_r:
                break
            if max(range(C), key=lambda c: probs[cur_t + 1][bs][c]) == cli:
                break
            probs[cur_t + 1][bs] = [0.0] * C
            probs[cur_t + 1][bs][cli] = 1.0
            conf[cur_t + 1][bs] = 0.99
            cur_t, cur_r = cur_t + 1, bs

    inst_protos = []
    for r in range(1, fr0.n_regions):
        li = lbl0[r]
        if li == bg_idx:
            continue
        ri = fr0.regions[r]
        p_li = lbl0[ri.parent_id] if ri.parent_id >= 0 else bg_idx
        nb_h: dict[int, float] = {}
        for nb_r, frac in ri.neighbors.items():
            nl = lbl0[nb_r]
            nb_h[nl] = nb_h.get(nl, 0.0) + frac
        inst_protos.append((li, ri.depth, p_li, ri.rel_x, ri.rel_y, ri.log_area, ri.compactness, ri.aspect, nb_h))

    for t in range(1, T):
        fr = cache.frames[t]
        for _ in range(2):
            cur_lbl = [max(range(C), key=lambda c: probs[t][r][c]) for r in range(fr.n_regions)]
            any_c = False
            for r in range(1, fr.n_regions):
                if locked[t][r] or conf[t][r] >= 0.45:
                    continue
                ri = fr.regions[r]
                p_li = cur_lbl[ri.parent_id] if (ri.parent_id >= 0 and conf[t][ri.parent_id] >= 0.50) else -1
                nb_h: dict[int, float] = {}
                for nb_r, frac in ri.neighbors.items():
                    if conf[t][nb_r] >= 0.50:
                        nl = cur_lbl[nb_r]
                        nb_h[nl] = nb_h.get(nl, 0.0) + frac
                best_per = [0.0] * C
                for li, edep, epli, erx, ery, elog_a, ecomp, easp, enb_h in inst_protos:
                    pos_s = math.exp(-math.hypot(ri.rel_x - erx, ri.rel_y - ery) / 0.25)
                    area_s = math.exp(-abs(ri.log_area - elog_a) / 0.95)
                    shape_s = math.exp(-abs(ri.compactness - ecomp) / 0.32) * math.exp(-abs(ri.aspect - easp) / 0.95)
                    depth_s = 1.0 if ri.depth == edep else (0.60 if abs(ri.depth - edep) == 1 else 0.25)
                    parent_s = 1.0 if (p_li < 0 or p_li == epli) else 0.30
                    nb_sim = 0.45
                    if nb_h and enb_h:
                        inter = sum(min(fv, enb_h.get(k_l, 0.0)) for k_l, fv in nb_h.items())
                        nb_sim = 0.12 + 0.88 * inter
                    sv = (0.44 * nb_sim + 0.22 * pos_s + 0.20 * area_s + 0.14 * shape_s) * depth_s * parent_s
                    if sv > best_per[li]:
                        best_per[li] = sv
                for pr_r, pw, _pmi in fwd_in[t][r]:
                    sc = conf[t - 1][pr_r]
                    if pw >= 0.14 and sc >= 0.50:
                        wsc = 0.45 * pw * sc
                        row_p = probs[t - 1][pr_r]
                        for c in range(C):
                            best_per[c] += wsc * row_p[c]
                if t + 1 < T:
                    for nx_r, nw, _nmi in bwd_in[t][r]:
                        sc = conf[t + 1][nx_r]
                        if nw >= 0.14 and sc >= 0.50:
                            wsc = 0.45 * nw * sc
                            row_p = probs[t + 1][nx_r]
                            for c in range(C):
                                best_per[c] += wsc * row_p[c]
                best_per[bg_idx] = 0.0
                mx_s = max(best_per)
                if mx_s > 0.05:
                    cubes = [v * v * v for v in best_per]
                    s_c = sum(cubes)
                    probs[t][r] = [v / s_c for v in cubes]
                    conf[t][r] = min(0.75, 0.45 + 0.30 * mx_s)
                    any_c = True
            if not any_c:
                break

    hard_idx = [[max(range(C), key=lambda c: probs[t][r][c]) for r in range(cache.frames[t].n_regions)] for t in range(T)]
    for t in range(1, T - 1):
        for r in range(1, cache.frames[t].n_regions):
            if locked[t][r] or not fwd_in[t][r] or not bwd_in[t][r]:
                continue
            pr, pw, _ = max(fwd_in[t][r], key=lambda x: x[1])
            nr_id, nw, _ = max(bwd_in[t][r], key=lambda x: x[1])
            if pw >= 0.42 and nw >= 0.42:
                lp, ln = hard_idx[t - 1][pr], hard_idx[t + 1][nr_id]
                if lp == ln and lp != bg_idx and hard_idx[t][r] != lp:
                    hard_idx[t][r] = lp

    out_labels: list[list[int]] = []
    out_conf: list[list[float]] = []
    min_open_u2 = max(16, int(math.floor(cache.width * cache.height * 0.00034 + 0.5)))
    for t in range(T):
        fr = cache.frames[t]
        nr = fr.n_regions
        out_labels.append([labels_sorted[hard_idx[t][r]] for r in range(nr)])
        rc = [0.0] * nr
        u2_lost: set[int] = set()
        if t > 0:
            prev_fr = cache.frames[t - 1]
            prev_oa = prev_fr.open_areas if prev_fr.open_areas else [ri.area for ri in prev_fr.regions]
            prev_fe = cache.fwd_edges[t - 1]
            for r_prev in range(1, prev_fr.n_regions):
                if hard_idx[t - 1][r_prev] == bg_idx or prev_oa[r_prev] < min_open_u2:
                    continue
                elist = prev_fe[r_prev]
                if elist and elist[0].dst > 0 and elist[0].recall_src >= 0.55:
                    u2_lost.add(elist[0].dst)
        kbc = fr.kage_border_channels
        for r in range(nr):
            if locked[t][r]:
                rc[r] = 1.0
                continue
            if C >= 2:
                sp = sorted(probs[t][r], reverse=True)
                margin = sp[0] - sp[1]
            else:
                margin = 1.0
            base_c = margin * conf[t][r]
            li = hard_idx[t][r]
            if li == bg_idx:
                has_kage = bool(kbc and any((r, nb) in kbc for nb in fr.regions[r].neighbors))
                if has_kage:
                    rc[r] = 0.15
                elif t == 0:
                    rc[r] = 0.20
                elif r in u2_lost and r not in relocked_bg[t]:
                    rc[r] = 0.25
                else:
                    has_interior_empty = False
                    has_ext_air = False
                    for pr, pw, pmi in fwd_in[t][r]:
                        if hard_idx[t - 1][pr] == bg_idx and (pw >= 0.35 or pmi >= 0.35):
                            if pr == 0:
                                has_ext_air = True
                            elif out_conf[t - 1][pr] >= 0.50 and (
                                pmi >= 0.45 or fr.regions[r].area >= 0.55 * cache.frames[t - 1].regions[pr].area
                            ):
                                has_interior_empty = True
                                break
                    if has_interior_empty:
                        rc[r] = max(0.75, base_c)
                    elif has_ext_air:
                        rc[r] = 0.55
                    else:
                        rc[r] = 0.20
                continue
            best_pr = -1
            best_pw = -1.0
            best_pmi = 0.0
            best_ref_t = -1
            merge_conflict = False
            same_lbl_cnt = 0
            same_lbl_area = 0
            same_lbl_mi = 0.0
            same_lbl_max_c = -1.0
            if t > 0:
                lbl_max_a: dict[int, int] = {}
                for pr, pw, pmi in fwd_in[t][r]:
                    if pr <= 0:
                        continue
                    pli = hard_idx[t - 1][pr]
                    if pli == li:
                        if pw > best_pw:
                            best_pw, best_pr, best_pmi, best_ref_t = pw, pr, pmi, t - 1
                        if pw >= 0.15:
                            same_lbl_cnt += 1
                            same_lbl_area += cache.frames[t - 1].regions[pr].area
                            same_lbl_mi += pmi
                            pc_val = float(out_conf[t - 1][pr])
                            if pc_val > same_lbl_max_c:
                                same_lbl_max_c = pc_val
                    if pw >= 0.25 and pli != bg_idx:
                        pa = cache.frames[t - 1].regions[pr].area
                        if pa > lbl_max_a.get(pli, 0):
                            lbl_max_a[pli] = pa
                if len(lbl_max_a) >= 2:
                    a_win = lbl_max_a.get(li, max(lbl_max_a.values()))
                    a_other = max((a for k, a in lbl_max_a.items() if k != li), default=0)
                    if a_other >= 0.30 * max(1, a_win):
                        merge_conflict = True
            if best_pr < 0 and t + 1 < T:
                for nr_id, nw, nmi in bwd_in[t][r]:
                    if nr_id > 0 and (t == 0 or locked[t + 1][nr_id]) and hard_idx[t + 1][nr_id] == li and nw > best_pw:
                        best_pw, best_pr, best_pmi, best_ref_t = nw, nr_id, nmi, t + 1
            if best_pr < 0:
                rc[r] = min(base_c, 0.35)
            elif merge_conflict:
                rc[r] = min(base_c, 0.42)
            else:
                ra = cache.frames[best_ref_t].regions[best_pr]
                rb = fr.regions[r]
                if best_ref_t == t - 1 and same_lbl_cnt >= 2:
                    geom_iou = min(1.0, same_lbl_mi)
                    ref_area = float(same_lbl_area)
                else:
                    geom_iou = best_pmi
                    ref_area = float(ra.area)
                area_fit = math.exp(-abs(math.log(max(1.0, float(rb.area)) / max(1.0, ref_area))) / 0.65)
                eff_area_fit = max(area_fit, min(1.0, geom_iou / 0.65)) if rb.area <= ref_area else area_fit
                shift_fit = math.exp(-math.hypot(rb.rel_x - ra.rel_x, rb.rel_y - ra.rel_y) / 0.14)
                geom_score = 0.45 * min(1.0, geom_iou) + 0.30 * eff_area_fit + 0.25 * shift_fit
                prev_c = (
                    same_lbl_max_c
                    if (best_ref_t == t - 1 and same_lbl_cnt >= 2 and same_lbl_max_c >= 0.0)
                    else (out_conf[best_ref_t][best_pr] if best_ref_t == t - 1 else 1.0)
                )
                eff_base = max(base_c, margin * min(0.98, prev_c * 0.996)) if (best_ref_t == t - 1 and same_lbl_cnt >= 2) else base_c
                if prev_c <= 0.361:
                    rc[r] = min(eff_base, 0.36)
                elif geom_iou >= 0.72 and eff_area_fit >= 0.75 and shift_fit >= 0.75 and margin >= 0.85:
                    rc[r] = max(eff_base, min(0.95, 0.75 + 0.20 * geom_score))
                elif geom_score < 0.55:
                    rc[r] = min(eff_base, 0.15 + 0.75 * geom_score)
                else:
                    rc[r] = min(eff_base, 0.30 + 0.70 * geom_score)
        out_conf.append(rc)
    return PropagationResult(out_labels, out_conf, cache.frames, locked)


# ---------------------------------------------------------------------------
# Pure-Stdlib Seed Extraction & BGRA/RGBA Rasterizers (Zero NumPy, Zero PIL!)
# ---------------------------------------------------------------------------

def hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    s = str(hex_str or "").strip().lstrip("#")
    try:
        if len(s) == 3:
            return (int(s[0] * 2, 16), int(s[1] * 2, 16), int(s[2] * 2, 16))
        if len(s) >= 6:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        pass
    return (0, 0, 0)


def extract_seeds_from_bgra(
    frame: FrameAnalysis,
    seed_bgra: bytes | bytearray,
    palette_map: dict[tuple[int, int, int], int],
    swatches: list[Swatch],
    backend: str = "auto",
) -> dict[int, int]:
    """Extract painted flat-color seed regions from Krita 8-bit BGRA buffer (zero NumPy!)."""
    rm = frame.region_map
    edt = frame.edt_sq
    N = frame.width * frame.height
    if len(seed_bgra) != N * 4:
        raise ValueError(f"Seed buffer size {len(seed_bgra)} != {N * 4}")
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and frame.n_regions > 1 and N > 0:
        oa_arr = array("i", frame.open_areas) if frame.open_areas and len(frame.open_areas) >= frame.n_regions else None
        oa_ptr = _i32_ptr(oa_arr) if oa_arr is not None else ctypes.POINTER(ctypes.c_int32)()
        cap = frame.n_regions
        out_rid = array("i", [0]) * cap
        out_qk = array("i", [0]) * cap
        out_rgb = array("i", [0]) * cap
        cnt = int(lib.cf_extract_seeds_bgra(
            _i32_ptr(rm), _i32_ptr(edt), _ro_ptr(seed_bgra), oa_ptr,
            frame.n_regions, N, _i32_ptr(out_rid), _i32_ptr(out_qk), _i32_ptr(out_rgb), cap,
        ))
        if cnt < 0 and cnt != -2147483648:
            cap = -cnt
            out_rid = array("i", [0]) * cap
            out_qk = array("i", [0]) * cap
            out_rgb = array("i", [0]) * cap
            cnt = int(lib.cf_extract_seeds_bgra(
                _i32_ptr(rm), _i32_ptr(edt), _ro_ptr(seed_bgra), oa_ptr,
                frame.n_regions, N, _i32_ptr(out_rid), _i32_ptr(out_qk), _i32_ptr(out_rgb), cap,
            ))
        if cnt >= 0:
            edits: dict[int, int] = {}
            for k in range(cnt):
                r = out_rid[k]
                top_q = out_qk[k]
                rgb_pk = out_rgb[k]
                q_key = ((top_q >> 16) & 255, (top_q >> 8) & 255, top_q & 255)
                rgb = ((rgb_pk >> 16) & 255, (rgb_pk >> 8) & 255, rgb_pk & 255)
                if q_key not in palette_map:
                    new_id = len(swatches) + 1
                    palette_map[q_key] = new_id
                    swatches.append(Swatch(new_id, f"Color {new_id}", f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"))
                edits[r] = palette_map[q_key]
            return edits
    # Accumulate quantized color histogram per region; ignore ink-wall pixels (edt_sq == 0) so brush AA cannot bleed across ink.
    interior_counts: dict[int, dict[int, list[int]]] = {}
    wall_counts: dict[int, dict[int, list[int]]] = {}
    for i in range(N):
        off = i * 4
        if seed_bgra[off + 3] < 128:
            continue
        r = rm[i]
        if r <= 0:
            continue
        b, g, red = seed_bgra[off], seed_bgra[off + 1], seed_bgra[off + 2]
        qk = ((red & 0xFC) << 16) | ((g & 0xFC) << 8) | (b & 0xFC)
        target_map = interior_counts if edt[i] > 0 else wall_counts
        bins = target_map.get(r)
        if bins is None:
            bins = {}
            target_map[r] = bins
        acc = bins.get(qk)
        if acc is None:
            bins[qk] = [1, red, g, b]
        else:
            acc[0] += 1
            acc[1] += red
            acc[2] += g
            acc[3] += b

    oa = frame.open_areas
    all_r = sorted(set(interior_counts) | {r for r in wall_counts if oa and r < len(oa) and oa[r] == 0})
    edits = {}
    for r in all_r:
        bins = interior_counts.get(r) or wall_counts[r]
        top_q, acc = max(bins.items(), key=lambda kv: kv[1][0])
        cnt, sr, sg, sb = acc
        q_key = ((top_q >> 16) & 255, (top_q >> 8) & 255, top_q & 255)
        rgb = (sr // cnt, sg // cnt, sb // cnt)
        if q_key not in palette_map:
            new_id = len(swatches) + 1
            palette_map[q_key] = new_id
            swatches.append(Swatch(new_id, f"Color {new_id}", f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"))
        edits[r] = palette_map[q_key]
    return edits


def _build_swatch_lut_bgra(swatches: list[Swatch]) -> tuple[bytearray, int]:
    max_id = max((sw.id for sw in swatches if sw.id > 0), default=0)
    lut_len = max_id + 1
    lut = bytearray(lut_len * 4)
    for sw in swatches:
        if sw.id > 0:
            r, g, b = hex_to_rgb(sw.hex)
            o = sw.id * 4
            lut[o] = b
            lut[o + 1] = g
            lut[o + 2] = r
            lut[o + 3] = 255
    return lut, lut_len


def render_flat_bgra_from_regions(
    region_map: array, region_labels: list[int], swatches: list[Swatch], backend: str = "auto"
) -> bytes:
    """Fused region_map -> BGRA rasterizer (zero intermediate label-frame allocation)."""
    N = len(region_map)
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and N > 0 and len(region_labels) > 0:
        lut, lut_len = _build_swatch_lut_bgra(swatches)
        rl_arr = array("i", region_labels)
        out = bytearray(N * 4)
        lib.cf_render_flat_bgra_from_regions(
            _i32_ptr(region_map), _i32_ptr(rl_arr), len(rl_arr), _u8_ptr(lut), lut_len, N, _u8_ptr(out)
        )
        return bytes(out)
    lbls = array("i", (region_labels[r] for r in region_map))
    return render_flat_bgra(lbls, swatches, backend="python")


def render_flat_bgra(labels: array, swatches: list[Swatch], backend: str = "auto") -> bytes:
    """Fast BGRA rasterizer for Krita setPixelData()."""
    N = len(labels)
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and N > 0:
        lut, lut_len = _build_swatch_lut_bgra(swatches)
        out = bytearray(N * 4)
        lib.cf_render_flat_bgra(_i32_ptr(labels), _u8_ptr(lut), lut_len, N, _u8_ptr(out))
        return bytes(out)
    lut_d: dict[int, bytes] = {}
    for sw in swatches:
        r, g, b = hex_to_rgb(sw.hex)
        lut_d[sw.id] = bytes((b, g, r, 255))
    zero = b"\x00\x00\x00\x00"
    out = bytearray(N * 4)
    for i, lbl in enumerate(labels):
        if lbl > 0:
            px = lut_d.get(lbl, zero)
            off = i * 4
            out[off:off + 4] = px
    return bytes(out)


def render_shadow_bgra(shadow_alpha: bytearray, tint_hex: str = "#584c7a", backend: str = "auto") -> bytes:
    r, g, b = hex_to_rgb(tint_hex)
    N = len(shadow_alpha)
    out = bytearray(N * 4)
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and N > 0:
        lib.cf_render_shadow_bgra(_ro_ptr(shadow_alpha), N, r, g, b, _u8_ptr(out))
        return bytes(out)
    for i, a in enumerate(shadow_alpha):
        if a > 0:
            off = i * 4
            out[off] = b
            out[off + 1] = g
            out[off + 2] = r
            out[off + 3] = a
    return bytes(out)


def render_clean_ink_bgra(ink_alpha: bytearray, backend: str = "auto") -> bytes:
    """Render kage-sen-stripped crisp black ink layer (transparent background) as Krita BGRA."""
    N = len(ink_alpha)
    out = bytearray(N * 4)
    lib = None if backend == "python" else _try_load_c_accel()
    if lib is not None and N > 0:
        lib.cf_render_clean_ink_bgra(_ro_ptr(ink_alpha), N, _u8_ptr(out))
        return bytes(out)
    for i, a in enumerate(ink_alpha):
        if a > 0:
            off = i * 4
            out[off] = 18
            out[off + 1] = 18
            out[off + 2] = 18
            out[off + 3] = a
    return bytes(out)
