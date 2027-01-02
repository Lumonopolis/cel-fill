#!/usr/bin/env python3
"""Build self-contained zero-pip 1-click plugin ZIPs for Krita 5.2+/5.3+ and Blender 4.3+/5.x.

Syncs python/cel_fill/standalone.py and python/cel_fill/_accel.c into both plugin _engine/
packages and writes deterministic ZIP archives to dist/:
  - dist/krita-cel-fill-v0.4.1.zip   (includes explicit directory entries required by Krita PluginImporter!)
  - dist/blender-cel-fill-v0.4.1.zip (Blender 4.2+/4.3+/5.x Extension format with blender_manifest.toml)
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def _read_version() -> str:
    txt = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', txt, flags=re.MULTILINE)
    if not m:
        raise RuntimeError("Could not parse version from pyproject.toml")
    return m.group(1)


VERSION = _read_version()

ENGINE_SOURCES = [
    ROOT / "python" / "cel_fill" / "standalone.py",
    ROOT / "python" / "cel_fill" / "_accel.c",
]

_SKIP_NAMES = {".DS_Store", "Thumbs.db"}


def _should_skip(p: Path) -> bool:
    if p.is_dir() or "__pycache__" in p.parts:
        return True
    if p.name in _SKIP_NAMES or p.name.startswith("._") or p.name.endswith("~"):
        return True
    if p.suffix in (".pyc", ".pyo", ".so", ".dylib", ".dll", ".swp", ".swo"):
        return True
    return False


def _sync_engine(target_dir: Path) -> None:
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "__init__.py").write_text("", encoding="utf-8")
    for src in ENGINE_SOURCES:
        shutil.copy2(src, target_dir / src.name)


def _add_dir_entry(zf: zipfile.ZipFile, arcdir: str) -> None:
    if not arcdir.endswith("/"):
        arcdir += "/"
    info = zipfile.ZipInfo(arcdir, date_time=(2026, 1, 1, 0, 0, 0))
    info.external_attr = 0o40755 << 16
    zf.writestr(info, b"")


def _add_file_entry(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
    info = zipfile.ZipInfo(arcname, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    zf.writestr(info, src.read_bytes())


def build_krita_zip(dist_dir: Path) -> Path:
    plugin_root = ROOT / "plugins" / "krita-cel-fill"
    pkg_dir = plugin_root / "krita_cel_fill"
    _sync_engine(pkg_dir / "_engine")

    out_zip = dist_dir / f"krita-cel-fill-v{VERSION}.zip"
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _add_file_entry(zf, plugin_root / "krita_cel_fill.desktop", "krita_cel_fill.desktop")
        # Krita's PluginImporter requires explicit trailing-slash directory entries and copies package contents!
        _add_dir_entry(zf, "krita_cel_fill/")
        _add_dir_entry(zf, "krita_cel_fill/_engine/")
        _add_file_entry(zf, plugin_root / "README.md", "krita_cel_fill/README.md")
        for p in sorted(pkg_dir.rglob("*")):
            if _should_skip(p):
                continue
            rel = p.relative_to(plugin_root).as_posix()
            _add_file_entry(zf, p, rel)
    return out_zip


def build_blender_zip(dist_dir: Path, blender_bin: str | None = None) -> Path:
    import subprocess
    import tempfile

    plugin_root = ROOT / "plugins" / "blender-cel-fill"
    _sync_engine(plugin_root / "_engine")

    out_zip = dist_dir / f"blender-cel-fill-v{VERSION}.zip"
    blender = blender_bin or shutil.which("blender")
    if not blender and Path("/Applications/Blender.app/Contents/MacOS/Blender").exists():
        blender = "/Applications/Blender.app/Contents/MacOS/Blender"

    if blender and Path(blender).exists():
        if out_zip.exists():
            out_zip.unlink()
        subprocess.run(
            [
                blender,
                "--command",
                "extension",
                "build",
                "--source-dir",
                str(plugin_root),
                "--output-filepath",
                str(out_zip),
            ],
            check=True,
        )
        return out_zip

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _add_dir_entry(zf, "_engine/")
        for p in sorted(plugin_root.rglob("*")):
            if _should_skip(p):
                continue
            rel = p.relative_to(plugin_root).as_posix()
            _add_file_entry(zf, p, rel)
    return out_zip


def main() -> int:
    dist_dir = ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    kz = build_krita_zip(dist_dir)
    bz = build_blender_zip(dist_dir)
    print(f"Built {kz.name}: {kz.stat().st_size:,} bytes")
    print(f"Built {bz.name}: {bz.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
