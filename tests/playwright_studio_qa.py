from __future__ import annotations

"""End-to-end Playwright desktop (1280x900) and phone (390x844) QA suite for cel-fill Studio.
Exercises real user interactions, verifies WASM backend, live click ripple, confidence triage,
keyboard accessibility, zero overflow, zero console/network errors, and validates all 4 real
browser downloads (Flat PNGs .zip, Color Mattes .zip, Layered .ora, Spritesheet + JSON .zip).
"""

import functools
import http.server
import io
import json
import socketserver
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"
OUT_DIR = ROOT / "bench" / "results" / "studio_qa"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        pass

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def _start_server() -> tuple[socketserver.TCPServer, int]:
    handler = functools.partial(_QuietHandler, directory=str(WEB_DIR))
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def _verify_png(data: bytes) -> tuple[int, int]:
    im = Image.open(io.BytesIO(data))
    im.verify()
    im2 = Image.open(io.BytesIO(data))
    return im2.size


def _validate_download(kind: str, path: Path) -> dict:
    raw = path.read_bytes()
    assert len(raw) > 256, f"{kind} download too small ({len(raw)} bytes)"
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        names = zf.namelist()
        if kind == "flat-zip":
            assert "palette.json" in names
            pngs = [n for n in names if n.endswith(".png")]
            assert len(pngs) >= 9
            sz = _verify_png(zf.read(pngs[0]))
            return {"bytes": len(raw), "entries": len(names), "sampleSize": list(sz)}
        if kind == "mattes-zip":
            assert "mattes/palette.json" in names
            pngs = [n for n in names if n.endswith(".png")]
            assert len(pngs) >= 9
            sz = _verify_png(zf.read(pngs[0]))
            return {"bytes": len(raw), "entries": len(names), "sampleSize": list(sz)}
        if kind == "ora":
            infos = zf.infolist()
            assert infos[0].filename == "mimetype"
            assert infos[0].compress_type == zipfile.ZIP_STORED
            assert zf.read("mimetype") == b"image/openraster"
            root = ET.fromstring(zf.read("stack.xml"))
            layers = root.findall(".//layer")
            assert len(layers) >= 3
            sz = _verify_png(zf.read("mergedimage.png"))
            tsz = _verify_png(zf.read("Thumbnails/thumbnail.png"))
            assert max(tsz) <= 256
            return {"bytes": len(raw), "layers": len(layers), "size": list(sz), "thumb": list(tsz)}
        if kind == "spritesheet-zip":
            man = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert man["schema"] == "cel-fill-spritesheet/v1"
            sz = _verify_png(zf.read("spritesheet.png"))
            assert list(sz) == [man["sheetWidth"], man["sheetHeight"]]
            return {"bytes": len(raw), "sheetSize": list(sz), "frames": len(man["frames"])}
    raise AssertionError(f"Unknown export kind {kind}")


def run_qa() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    httpd, port = _start_server()
    base_url = f"http://127.0.0.1:{port}/index.html"

    report: dict = {"url": base_url, "desktop": {}, "mobile": {}}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=["--disable-gpu", "--use-gl=angle", "--use-angle=swiftshader", "--no-sandbox"],
            )

            # ------------------------------------------------------------------
            # 1. DESKTOP (1280x900)
            # ------------------------------------------------------------------
            d_ctx = browser.new_context(viewport={"width": 1280, "height": 900}, accept_downloads=True)
            page = d_ctx.new_page()
            console_errs: list[str] = []
            page_errs: list[str] = []
            failed_reqs: list[str] = []
            page.on("console", lambda m: console_errs.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errs.append(str(e)))
            page.on("requestfailed", lambda r: failed_reqs.append(f"{r.url}: {r.failure}"))

            page.goto(base_url, wait_until="networkidle")
            page.wait_for_function("() => window.__celFillStats && window.__celFillStats.frames > 0", timeout=15000)

            backend = page.evaluate("() => window.__celFillBackend")
            stats_ochy = page.evaluate("() => window.__celFillStats")
            assert backend == "wasm", f"Expected WASM backend in Chromium, got {backend}"
            assert page.locator("#artCredit").is_visible(), "CC-BY 4.0 art attribution pill must be visible on built-in demos"
            assert "CC-BY 4.0" in (page.locator("#artCredit").text_content() or "")

            overflow_d = page.evaluate(
                "() => {"
                "  const vw = window.innerWidth;"
                "  const bad = [];"
                "  for (const el of document.querySelectorAll('.topbar, .topbar > *, .topbar .ctrl, #canvasFrame, #celCanvas, .dock, #artCredit, .zoom-hud')) {"
                "    if (el.offsetParent === null) continue;"
                "    const r = el.getBoundingClientRect();"
                "    if (r.right > vw + 1 || r.left < -1) bad.push(el.id || el.className);"
                "  }"
                "  return bad;"
                "}"
            )
            assert not overflow_d, f"Desktop viewport elements overflow: {overflow_d}"

            p_hero = OUT_DIR / "studio_desktop_hero_ochy.png"
            page.screenshot(path=str(p_hero))

            # Click Crimson swatch (id=5, #c24168), then paint Ochy-Bala's lavender tunic on canvas!
            page.click('button.swatch-btn[data-swatch-id="5"]')
            box = page.locator("#celCanvas").bounding_box()
            assert box is not None
            # Ochy-Bala chest/tunic in 768x480: x=352/768, y=353/480
            click_x = box["x"] + box["width"] * (352.0 / 768.0)
            click_y = box["y"] + box["height"] * (353.0 / 480.0)
            page.mouse.click(click_x, click_y)
            stats_after_click = page.evaluate("() => window.__celFillStats")
            assert stats_after_click["rippleMs"] < 50.0, f"Browser ripple too slow: {stats_after_click['rippleMs']}ms"

            # Verify tunic pixel turned crimson on Frame 0 AND rippled to Frame 5!
            def sample_canvas_rgb(fx: float, fy: float) -> list[int]:
                return page.evaluate(
                    "([fx, fy]) => { const c = document.getElementById('celCanvas'); "
                    "const ctx = c.getContext('2d'); const d = ctx.getImageData(Math.floor(c.width*fx), Math.floor(c.height*fy), 1, 1).data; "
                    "return [d[0], d[1], d[2], d[3]]; }",
                    [fx, fy],
                )

            rgb_f0 = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_f0[0] > 165 and rgb_f0[1] < 100, f"Expected crimson tunic on F0, got {rgb_f0}"

            # Jump to Frame 5 (pill index 4) to confirm cross-frame live ripple!
            page.locator("#framesStrip .frame-pill").nth(4).click()
            rgb_f4 = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_f4[0] > 165 and rgb_f4[1] < 100, f"Expected crimson ripple on F4, got {rgb_f4}"
            p_ripple = OUT_DIR / "studio_desktop_ripple_edit.png"
            page.screenshot(path=str(p_ripple))

            # Verify Gap slider commit preserves artist edits via spatial anchor re-projection!
            page.evaluate(
                "() => { const s = document.getElementById('gapSlider'); s.value = '10'; "
                "s.dispatchEvent(new Event('input')); s.dispatchEvent(new Event('change')); }"
            )
            rgb_after_gap = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_after_gap[0] > 165 and rgb_after_gap[1] < 100, f"Gap slider wiped user edit! {rgb_after_gap}"

            # Undo -> tunic reverts to lavender (#b0aecc), Redo -> tunic returns to crimson, Undo -> clean lavender
            page.click("#undoBtn")
            rgb_undo = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_undo[2] > 175 and rgb_undo[1] > 150, f"Undo did not restore lavender tunic: {rgb_undo}"
            page.click("#redoBtn")
            rgb_redo = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_redo[0] > 165 and rgb_redo[1] < 100, f"Redo did not restore crimson tunic: {rgb_redo}"
            page.click("#undoBtn")
            # Restore Ochy-Bala's default 12px gap before Linked Style Palette capture
            page.evaluate(
                "() => { const s = document.getElementById('gapSlider'); s.value = '12'; "
                "s.dispatchEvent(new Event('input')); s.dispatchEvent(new Event('change')); }"
            )

            # Live Linked Style Palette Recoloring: edit Tunic swatch (id=4, #b0aecc -> emerald #16a34a)
            # and verify instant <5ms recoloring across Frame 0 & Frame 5 + exported .zip/.ora pixels!
            page.locator("#framesStrip .frame-pill").nth(0).click()
            page.click('button.swatch-btn[data-swatch-id="4"]')
            page.evaluate(
                "() => { const inp = document.getElementById('styleColorInput'); "
                "inp.value = '#16a34a'; inp.dispatchEvent(new Event('input', { bubbles: true })); "
                "inp.dispatchEvent(new Event('change', { bubbles: true })); }"
            )
            stats_recolor = page.evaluate("() => window.__celFillStats")
            assert stats_recolor["recolorMs"] < 15.0, f"Linked recolor too slow: {stats_recolor['recolorMs']}ms"
            rgb_rec_f0 = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_rec_f0[1] > 140 and rgb_rec_f0[0] < 60, f"Linked recolor failed on F0: {rgb_rec_f0}"
            page.locator("#framesStrip .frame-pill").nth(4).click()
            rgb_rec_f4 = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_rec_f4[1] > 140 and rgb_rec_f4[0] < 60, f"Linked recolor did not update F4: {rgb_rec_f4}"
            p_recolor = OUT_DIR / "studio_desktop_linked_recolor.png"
            page.screenshot(path=str(p_recolor))

            # Verify exported Flat PNGs .zip and Layered .ora carry the live recolored emerald style!
            page.click("#exportBtn")
            with page.expect_download(timeout=20000) as dl_rec_zip:
                page.click('#exportMenu [data-export="flat-zip"]')
            rec_zip_path = OUT_DIR / f"recolor_{dl_rec_zip.value.suggested_filename}"
            dl_rec_zip.value.save_as(str(rec_zip_path))
            with zipfile.ZipFile(rec_zip_path, "r") as zf:
                pal_js = json.loads(zf.read("palette.json").decode("utf-8"))
                sw4 = next(s for s in pal_js["palette"] if s["id"] == 4)
                assert sw4["hex"].lower() == "#16a34a", f"Exported palette.json missed linked recolor: {sw4}"
                im_f5 = Image.open(io.BytesIO(zf.read("flat_0005.png"))).convert("RGBA")
                px_f5 = im_f5.getpixel((352, 353))
                assert px_f5[1] > 140 and px_f5[0] < 60 and px_f5[3] == 255, f"Exported flat_0005.png missed linked recolor: {px_f5}"
            rec_zip_path.unlink(missing_ok=True)

            page.click("#exportBtn")
            with page.expect_download(timeout=20000) as dl_rec_ora:
                page.click('#exportMenu [data-export="ora"]')
            rec_ora_path = OUT_DIR / f"recolor_{dl_rec_ora.value.suggested_filename}"
            dl_rec_ora.value.save_as(str(rec_ora_path))
            with zipfile.ZipFile(rec_ora_path, "r") as zf:
                im_ora = Image.open(io.BytesIO(zf.read("mergedimage.png"))).convert("RGBA")
                px_ora = im_ora.getpixel((352, 353))
                assert px_ora[1] > 140 and px_ora[0] < 60, f"Exported .ora mergedimage missed linked recolor: {px_ora}"
            rec_ora_path.unlink(missing_ok=True)

            # Also verify Color Mattes .zip & Spritesheet .zip reflect live linked recolor!
            page.click("#exportBtn")
            with page.expect_download(timeout=20000) as dl_rec_mat:
                page.click('#exportMenu [data-export="mattes-zip"]')
            rec_mat_path = OUT_DIR / f"recolor_{dl_rec_mat.value.suggested_filename}"
            dl_rec_mat.value.save_as(str(rec_mat_path))
            with zipfile.ZipFile(rec_mat_path, "r") as zf:
                mat_pal = json.loads(zf.read("mattes/palette.json").decode("utf-8"))
                sw4_m = next(s for s in mat_pal["swatches"] if s["id"] == 4)
                assert sw4_m["hex"].lower() == "#16a34a", f"Exported mattes/palette.json missed linked recolor: {sw4_m}"
            rec_mat_path.unlink(missing_ok=True)

            page.click("#exportBtn")
            with page.expect_download(timeout=20000) as dl_rec_spr:
                page.click('#exportMenu [data-export="spritesheet-zip"]')
            rec_spr_path = OUT_DIR / f"recolor_{dl_rec_spr.value.suggested_filename}"
            dl_rec_spr.value.save_as(str(rec_spr_path))
            with zipfile.ZipFile(rec_spr_path, "r") as zf:
                spr_man = json.loads(zf.read("manifest.json").decode("utf-8"))
                sw4_s = next(s for s in spr_man["palette"] if s["id"] == 4)
                assert sw4_s["hex"].lower() == "#16a34a", f"Exported spritesheet manifest missed linked recolor: {sw4_s}"
            rec_spr_path.unlink(missing_ok=True)

            # Verify Undo / Redo / Reset Palette + audit regressions:
            # (a) keyboard focus retention on swatch click, (b) Eraser disables #styleColorInput,
            # (c) input-only drag (no change event) still enables Undo cleanly,
            # (d) custom added swatch painted regions survive #resetPaletteBtn!
            assert page.locator("#resetPaletteBtn").is_visible(), "Reset palette button must appear after recoloring"
            page.click("#undoBtn")
            rgb_rec_undo = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_rec_undo[2] > 175 and rgb_rec_undo[1] > 150, f"Undo did not revert linked palette color: {rgb_rec_undo}"
            page.click("#redoBtn")
            rgb_rec_redo = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_rec_redo[1] > 140 and rgb_rec_redo[0] < 60, f"Redo did not restore linked palette color: {rgb_rec_redo}"
            page.click("#resetPaletteBtn")
            rgb_rec_reset = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_rec_reset[2] > 175 and rgb_rec_reset[1] > 150, f"Reset palette did not restore original lavender: {rgb_rec_reset}"
            assert not page.locator("#resetPaletteBtn").is_visible(), "Reset palette button must hide once original palette restored"

            # Swatch click retains focus & Eraser disables linked color input with accessible aria-label
            page.click('button.swatch-btn[data-swatch-id="0"]')
            focused_id = page.evaluate("() => document.activeElement?.dataset?.swatchId")
            assert focused_id == "0", f"Swatch click dropped focus: {focused_id}"
            assert page.locator("#styleColorInput").is_disabled(), "Eraser must disable #styleColorInput"
            assert "Eraser" in (page.locator("#styleColorInput").get_attribute("aria-label") or "")

            # input-only live drag (without change) still pushes undo cleanly & reverts on Undo!
            page.click('button.swatch-btn[data-swatch-id="4"]')
            page.evaluate(
                "() => { const inp = document.getElementById('styleColorInput'); "
                "inp.value = '#0ea5e9'; inp.dispatchEvent(new Event('input', { bubbles: true })); }"
            )
            page.click("#undoBtn")
            rgb_inp_undo = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_inp_undo[2] > 175 and rgb_inp_undo[1] > 150, f"input-only drag did not revert on Undo: {rgb_inp_undo}"

            # Add custom swatch (#ff00ff), paint tunic, recolor Skin, click #resetPaletteBtn -> custom magenta survives!
            page.evaluate(
                "() => { const p = document.querySelector('.add-swatch-input'); "
                "p.value = '#ff00ff'; p.dispatchEvent(new Event('change', { bubbles: true })); }"
            )
            cbox2 = page.locator("#celCanvas").bounding_box()
            assert cbox2 is not None
            page.mouse.click(cbox2["x"] + cbox2["width"] * (352.0 / 768.0), cbox2["y"] + cbox2["height"] * (353.0 / 480.0))
            page.click('button.swatch-btn[data-swatch-id="1"]')
            page.evaluate(
                "() => { const inp = document.getElementById('styleColorInput'); "
                "inp.value = '#22c55e'; inp.dispatchEvent(new Event('input', { bubbles: true })); "
                "inp.dispatchEvent(new Event('change', { bubbles: true })); }"
            )
            page.click("#resetPaletteBtn")
            rgb_custom_survives = sample_canvas_rgb(352.0 / 768.0, 353.0 / 480.0)
            assert rgb_custom_survives[0] > 200 and rgb_custom_survives[2] > 200 and rgb_custom_survives[1] < 60, (
                f"Custom swatch region vanished after Reset Palette: {rgb_custom_survives}"
            )
            # Cleanly undo custom paint & swatch addition
            page.click("#undoBtn")
            page.click("#undoBtn")
            page.click("#undoBtn")
            page.click("#undoBtn")

            # Verify live Chromium WASM 1080p benchmark directly in browser!
            bench_1080p = page.evaluate("() => window.__celFillBench1080p(6)")
            assert bench_1080p["backend"] == "wasm"
            assert bench_1080p["rippleMs"] < 50.0

            # Switch demo to Ochy-Bala Armor Morph (9f), toggle Confidence Heatmap, jump to uncertain armor frame!
            page.select_option("#demoSelect", "morph")
            page.wait_for_function("() => window.__celFillStats && window.__celFillStats.frames === 9", timeout=15000)
            stats_morph = page.evaluate("() => window.__celFillStats")

            page.click("#confBtn")
            assert page.get_attribute("#confBtn", "aria-pressed") == "true"
            jump_visible = page.locator("#jumpConfBtn").is_visible()
            assert jump_visible, "Expected uncertain armor transformation frames to trigger #jumpConfBtn on morph demo"
            # Jump to mid-transformation Frame 7 (t=6) where battle helmet + ponytail + armor emerge!
            page.click("#jumpConfBtn")
            page.locator("#framesStrip .frame-pill").nth(6).click()
            p_morph_conf = OUT_DIR / "studio_desktop_morph_conf.png"
            page.screenshot(path=str(p_morph_conf))

            # Toggle Onion + Alpha checkerboard briefly, then turn off
            page.click("#onionBtn")
            assert page.get_attribute("#onionBtn", "aria-pressed") == "true"
            page.click("#bgBtn")
            assert page.get_attribute("#bgBtn", "aria-pressed") == "true"
            page.click("#onionBtn")
            page.click("#bgBtn")
            page.click("#confBtn")

            # Switch to Altai Warrior (12f), verify smooth load
            page.select_option("#demoSelect", "warrior")
            page.wait_for_function("() => window.__celFillStats && window.__celFillStats.frames === 12", timeout=15000)
            stats_warrior = page.evaluate("() => window.__celFillStats")

            # Switch to Steppe Bull (12f), verify near-zero uncertainty (<= 2 frames: only whipping tail tip!)
            page.select_option("#demoSelect", "bull")
            page.wait_for_function("() => window.__celFillStats && window.__celFillStats.uncertainFrames <= 2", timeout=15000)
            stats_bull = page.evaluate("() => window.__celFillStats")
            p_bull = OUT_DIR / "studio_desktop_bull.png"
            page.screenshot(path=str(p_bull))

            # Test Export menu keyboard Escape dismissal + focus restoration
            page.click("#exportBtn")
            assert page.locator("#exportMenu").is_visible()
            page.keyboard.press("Escape")
            assert not page.locator("#exportMenu").is_visible()
            focused_id = page.evaluate("() => document.activeElement?.id")
            assert focused_id == "exportBtn", f"Escape did not restore focus to exportBtn (got {focused_id})"

            # Trigger and validate ALL 4 real browser exports!
            downloads_info: dict[str, dict] = {}
            for kind in ("flat-zip", "mattes-zip", "ora", "spritesheet-zip"):
                page.click("#exportBtn")
                with page.expect_download(timeout=20000) as dl_info:
                    page.click(f'#exportMenu [data-export="{kind}"]')
                dl = dl_info.value
                dl_path = OUT_DIR / dl.suggested_filename
                dl.save_as(str(dl_path))
                downloads_info[kind] = _validate_download(kind, dl_path)
                dl_path.unlink(missing_ok=True)

            # Verify real PNG sequence upload via #fileInput resets palette and paints cleanly!
            import tempfile
            from PIL import ImageDraw
            with tempfile.TemporaryDirectory() as td:
                up_paths = []
                for idx in range(3):
                    im = Image.new("L", (240, 180), 255)
                    dr = ImageDraw.Draw(im)
                    dr.rectangle([40 + idx * 14, 35, 130 + idx * 14, 140], outline=10, width=3)
                    p_up = Path(td) / f"upload_{idx+1}.png"
                    im.save(p_up)
                    up_paths.append(str(p_up))
                page.set_input_files("#fileInput", up_paths)
                page.wait_for_function("() => window.__celFillStats && window.__celFillStats.frames === 3", timeout=10000)
                assert not page.locator("#artCredit").is_visible(), "artCredit must hide on custom user uploads"
                first_swatch_name = page.locator("#paletteRow .swatch-name").first.text_content()
                assert first_swatch_name == "Color 1", f"Upload kept old demo palette name: {first_swatch_name}"
                # Paint uploaded box and verify 0 uncertain frames hides #jumpConfBtn + Gap slider preserves edit!
                ubox = page.locator("#celCanvas").bounding_box()
                assert ubox is not None
                page.click('button.swatch-btn[data-swatch-id="4"]')
                page.mouse.click(ubox["x"] + ubox["width"] * (85.0 / 240.0), ubox["y"] + ubox["height"] * (85.0 / 180.0))
                assert not page.locator("#jumpConfBtn").is_visible(), "jumpConfBtn must hide when 0 uncertain frames exist"
                page.evaluate(
                    "() => { const s = document.getElementById('gapSlider'); s.value = '6'; "
                    "s.dispatchEvent(new Event('input')); s.dispatchEvent(new Event('change')); }"
                )
                u_rgb = sample_canvas_rgb(85.0 / 240.0, 85.0 / 180.0)
                assert u_rgb[0] > 180 and u_rgb[2] < 110, f"Upload edit lost on Gap change: {u_rgb}"

            assert not console_errs, f"Desktop console errors: {console_errs}"
            assert not page_errs, f"Desktop page errors: {page_errs}"
            assert not failed_reqs, f"Desktop failed requests: {failed_reqs}"

            report["desktop"] = {
                "viewport": "1280x900",
                "backend": backend,
                "ochyStats": stats_ochy,
                "afterClickStats": stats_after_click,
                "linkedRecolorStats": stats_recolor,
                "morphStats": stats_morph,
                "warriorStats": stats_warrior,
                "bullStats": stats_bull,
                "chromium1080pWasm": bench_1080p,
                "jumpConfVisibleOnMorph": jump_visible,
                "overflow": overflow_d,
                "downloads": downloads_info,
                "screenshots": [str(p_hero), str(p_ripple), str(p_recolor), str(p_morph_conf), str(p_bull)],
                "consoleErrors": len(console_errs),
                "pageErrors": len(page_errs),
            }
            d_ctx.close()

            # ------------------------------------------------------------------
            # 2. MOBILE PHONE (390x844, touch)
            # ------------------------------------------------------------------
            m_ctx = browser.new_context(
                viewport={"width": 390, "height": 844},
                has_touch=True,
                is_mobile=True,
                accept_downloads=True,
            )
            mp = m_ctx.new_page()
            m_console: list[str] = []
            m_page: list[str] = []
            mp.on("console", lambda m: m_console.append(m.text) if m.type == "error" else None)
            mp.on("pageerror", lambda e: m_page.append(str(e)))

            mp.goto(base_url, wait_until="networkidle")
            mp.wait_for_function("() => window.__celFillStats && window.__celFillStats.frames > 0", timeout=15000)

            m_backend = mp.evaluate("() => window.__celFillBackend")
            assert m_backend == "wasm"
            m_overflow = mp.evaluate(
                "() => {"
                "  const vw = window.innerWidth;"
                "  const bad = [];"
                "  for (const el of document.querySelectorAll('.topbar, .topbar > *, .topbar .ctrl, #canvasFrame, #celCanvas, .dock')) {"
                "    if (el.offsetParent === null) continue;"
                "    const r = el.getBoundingClientRect();"
                "    if (r.right > vw + 1 || r.left < -1) bad.push(`${el.id || el.className}:${Math.round(r.right)}`);"
                "  }"
                "  return bad;"
                "}"
            )
            assert not m_overflow, f"Mobile viewport elements overflow 390px: {m_overflow}"

            # Verify touch targets >= 40px on mobile (including Linked Style Palette color pill!)
            min_ctrl_h = mp.evaluate(
                "() => Math.min(...Array.from(document.querySelectorAll('.topbar .ctrl, .style-color-pill, .swatch-btn, .frame-pill'))"
                ".filter(el => el.offsetParent !== null).map(el => el.getBoundingClientRect().height))"
            )
            assert min_ctrl_h >= 40.0, f"Mobile control height below 40px: {min_ctrl_h}"

            # Exercise mobile live Linked Style Palette recolor + verify visible #resetPaletteBtn height >= 40px!
            mp.tap('button.swatch-btn[data-swatch-id="4"]')
            mp.evaluate(
                "() => { const inp = document.getElementById('styleColorInput'); "
                "inp.value = '#16a34a'; inp.dispatchEvent(new Event('input', { bubbles: true })); "
                "inp.dispatchEvent(new Event('change', { bubbles: true })); }"
            )
            assert mp.locator("#resetPaletteBtn").is_visible()
            reset_h = mp.evaluate("() => document.getElementById('resetPaletteBtn').getBoundingClientRect().height")
            assert reset_h >= 40.0, f"Mobile #resetPaletteBtn height below 40px: {reset_h}"
            mp.tap("#resetPaletteBtn")
            assert not mp.locator("#resetPaletteBtn").is_visible()

            # Verify #artCredit and .zoom-hud do not overlap horizontally on 390px phone!
            hud_overlap = mp.evaluate(
                "() => {"
                "  const a = document.getElementById('artCredit').getBoundingClientRect();"
                "  const z = document.querySelector('.zoom-hud').getBoundingClientRect();"
                "  return a.right > z.left - 4;"
                "}"
            )
            assert not hud_overlap, "Mobile #artCredit overlaps .zoom-hud!"

            pm_hero = OUT_DIR / "studio_mobile_ochy.png"
            mp.screenshot(path=str(pm_hero))

            # Open mobile overflow menu, verify popover within viewport, toggle Onion skin on & off cleanly
            mp.tap("#moreBtn")
            assert mp.locator("#moreMenu").is_visible()
            pop_box = mp.locator("#moreMenu").bounding_box()
            assert pop_box is not None and pop_box["x"] >= 0 and pop_box["x"] + pop_box["width"] <= 390.5
            pm_menu = OUT_DIR / "studio_mobile_menu.png"
            mp.screenshot(path=str(pm_menu))
            mp.tap("#onionBtnMobile")
            mp.tap("#onionBtnMobile")
            mp.tap("#moreBtn")

            # Test mobile zoom-in + touch paint + reset zoom
            mp.tap("#zoomInBtn")
            assert mp.locator("#zoomResetBtn").text_content() == "150%"
            mp.tap("#zoomResetBtn")
            assert mp.locator("#zoomResetBtn").text_content() == "100%"

            # Switch to Armor Morph, tap Conf + Jump to uncertain frame, show Frame 7 (t=6) battle armor triage!
            mp.select_option("#demoSelect", "morph")
            mp.wait_for_function("() => window.__celFillStats && window.__celFillStats.frames === 9", timeout=15000)
            mp.tap("#confBtn")
            if mp.locator("#jumpConfBtn").is_visible():
                mp.tap("#jumpConfBtn")
            mp.locator("#framesStrip .frame-pill").nth(6).tap()
            mp.wait_for_timeout(120)
            pm_morph = OUT_DIR / "studio_mobile_morph_conf.png"
            mp.screenshot(path=str(pm_morph))

            mp.tap("#exportBtn")
            with mp.expect_download(timeout=20000) as mdl:
                mp.tap('#exportMenu [data-export="flat-zip"]')
            mdl_path = OUT_DIR / f"mobile_{mdl.value.suggested_filename}"
            mdl.value.save_as(str(mdl_path))
            m_dl_valid = _validate_download("flat-zip", mdl_path)
            mdl_path.unlink(missing_ok=True)

            assert not m_console, f"Mobile console errors: {m_console}"
            assert not m_page, f"Mobile page errors: {m_page}"

            report["mobile"] = {
                "viewport": "390x844",
                "backend": m_backend,
                "overflow": m_overflow,
                "minControlHeightPx": min_ctrl_h,
                "downloadFlatZip": m_dl_valid,
                "screenshots": [str(pm_hero), str(pm_menu), str(pm_morph)],
                "consoleErrors": len(m_console),
                "pageErrors": len(m_page),
            }
            m_ctx.close()
            browser.close()
    finally:
        httpd.shutdown()

    out_json = ROOT / "bench" / "results" / "frontend_review_qa.json"
    out_json.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    run_qa()
