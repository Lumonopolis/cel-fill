"""Verify the production Studio, its worker and browser exports with mouse, keyboard and touch."""

from __future__ import annotations

import functools
import hashlib
import http.server
import io
import json
import re
import socketserver
import struct
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import Page, sync_playwright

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


def _verify_psd(raw: bytes, expect_shadow: bool = False) -> dict:
    assert raw[:4] == b"8BPS", f"Invalid PSD magic: {raw[:4]!r}"
    ver, _res, ch, H, W, depth, mode = struct.unpack_from(">H6sHIIHH", raw, 4)
    assert ver == 1 and ch == 4 and depth == 8 and mode == 3
    im = Image.open(io.BytesIO(raw))
    assert im.format == "PSD" and im.size == (W, H) and im.mode == "RGBA"
    im.load()
    pos = 26
    (cm_len,) = struct.unpack_from(">I", raw, pos)
    pos += 4 + cm_len
    (res_len,) = struct.unpack_from(">I", raw, pos)
    pos += 4 + res_len
    (lm_len,) = struct.unpack_from(">I", raw, pos)
    pos += 4
    assert lm_len > 0
    (li_len,) = struct.unpack_from(">I", raw, pos)
    pos += 4
    assert li_len % 2 == 0
    (cnt_s,) = struct.unpack_from(">h", raw, pos)
    pos += 2
    assert cnt_s < 0
    n_layers = -cnt_s
    names = []
    blends = []
    for _ in range(n_layers):
        _t, _l, _b, _r, nch = struct.unpack_from(">iiiiH", raw, pos)
        pos += 18 + nch * 6
        bkey = raw[pos + 4 : pos + 8].decode("ascii")
        flags = raw[pos + 10]
        assert flags == 0, f"Layer flags must be 0 (visible), got {flags}"
        blends.append(bkey)
        pos += 12
        (ex_len,) = struct.unpack_from(">I", raw, pos)
        pos += 4
        ex_end = pos + ex_len
        (ml,) = struct.unpack_from(">I", raw, pos)
        pos += 4 + ml
        (rl,) = struct.unpack_from(">I", raw, pos)
        pos += 4 + rl
        plen = raw[pos]
        nm = raw[pos + 1 : pos + 1 + plen].decode("ascii")
        names.append(nm)
        pos = ex_end
    assert names[-1] == "Line Art", f"Top PSD layer must be Line Art, got {names}"
    assert ("Cel Shadows" in names) == expect_shadow
    if expect_shadow:
        assert "Cel Shadows" in names and blends[names.index("Cel Shadows")] == "mul ", (
            f"Expected multiply Cel Shadows layer in PSD, got {list(zip(names, blends))}"
        )
    return {"bytes": len(raw), "size": [W, H], "layers": names}


def _validate_download(kind: str, path: Path, expect_shadow: bool = False) -> dict:
    raw = path.read_bytes()
    assert len(raw) > 256, f"{kind} download too small ({len(raw)} bytes)"
    if kind == "psd":
        return _verify_psd(raw, expect_shadow=expect_shadow)
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        assert zf.testzip() is None
        names = zf.namelist()
        if kind == "psd-zip":
            assert "palette.json" in names
            psds = [n for n in names if n.endswith(".psd")]
            assert len(psds) >= 9
            info0 = _verify_psd(zf.read(psds[0]), expect_shadow=expect_shadow)
            return {"bytes": len(raw), "entries": len(names), "samplePsd": info0}
        if kind == "flat-zip":
            assert "palette.json" in names
            pngs = [n for n in names if n.startswith("flat_") and n.endswith(".png")]
            assert len(pngs) >= 9
            sz = _verify_png(zf.read(pngs[0]))
            shs = [n for n in names if n.startswith("shadows/shadow_") and n.endswith(".png")]
            assert len(shs) == (len(pngs) if expect_shadow else 0)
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
            sh_l = [el for el in layers if el.attrib.get("name") == "Cel Shadows"]
            assert bool(sh_l) == expect_shadow
            if expect_shadow:
                assert len(sh_l) == 1 and sh_l[0].attrib.get("composite-op") == "svg:multiply"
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


FORMATS = ("psd-zip", "psd", "flat-zip", "mattes-zip", "ora", "spritesheet-zip")
VEST = (340, 360)
VEST_DEFAULT = [54, 62, 100, 255]
RIBBON_RGB = [36, 182, 236, 255]


def _layout(page: Page, mobile: bool) -> dict:
    result = page.evaluate("""() => {
      const doc = document.documentElement, clipped = [], blocked = [], sizes = {}
      const selectors = 'button,[role=slider],#celCanvas,#styleColorLabel,#artCredit'
      const original = scrollY
      for (const el of document.querySelectorAll(selectors)) {
        if (!el.checkVisibility() || !el.getClientRects().length) continue
        el.scrollIntoView({block:'center',behavior:'instant'})
        const {x,y,width,height,right,bottom} = el.getBoundingClientRect()
        const key = el.id || Object.entries(el.dataset).flat().join('-') || el.innerText
        sizes[key] = [Math.floor(width), Math.floor(height)]
        if (x < 0 || right > innerWidth || y < 0 || bottom > innerHeight) clipped.push(key)
        if (!el.disabled && !el.contains(document.elementFromPoint(x+width/2,y+height/2))) blocked.push(key)
      }
      scrollTo(0,original)
      const a = document.querySelector('#artCredit').getBoundingClientRect()
      const z = document.querySelector('#zoomOutBtn').getBoundingClientRect()
      return {scrollWidth:doc.scrollWidth, height:doc.scrollHeight, overflow:doc.scrollWidth > innerWidth,
              clipped,blocked,sizes, creditOverlap:a.width > 0 && a.right>z.left && a.bottom>z.top && a.top<z.bottom}
    }""")
    assert not result["overflow"] and not result["clipped"] and not result["blocked"], result
    assert not result["creditOverlap"]
    if mobile:
        small = {k: v for k, v in result["sizes"].items() if min(v) < 44}
        assert not small, small
    return result


def _drag(page: Page, selector: str, start: tuple, end: tuple, mobile: bool) -> None:
    el = page.locator(selector)
    el.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
    box = el.bounding_box()
    x, y = box["x"] + box["width"] * start[0], box["y"] + box["height"] * start[1]
    dx, dy = box["width"] * (end[0] - start[0]), box["height"] * (end[1] - start[1])
    if mobile:
        cdp = page.context.new_cdp_session(page)
        for i in range(9):
            cdp.send("Input.dispatchTouchEvent", {
                "type": "touchMove" if i else "touchStart",
                "touchPoints": [dict(x=x + dx * i / 8, y=y + dy * i / 8)],
            })
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()
    else:
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + dx, y + dy, steps=8)
        page.mouse.up()


def _make_frames(directory: Path) -> list[Path]:
    frames = []
    for idx in range(3):
        im = Image.new("L", (240, 180), 255)
        draw = ImageDraw.Draw(im)
        ox = idx * 14
        draw.rectangle([40 + ox, 35, 130 + ox, 140], outline=10, width=3)
        if idx == 0:
            draw.rectangle([73, 32, 97, 40], fill=255)
        frames.append(directory / f"upload_{idx+1}.png")
        im.save(frames[-1])
    return frames


def _check_recolor(kind: str, path: Path) -> None:
    with zipfile.ZipFile(path) as zf:
        sources = {"flat-zip": "palette.json", "mattes-zip": "mattes/palette.json", "spritesheet-zip": "manifest.json"}
        if kind in sources:
            data = json.loads(zf.read(sources[kind]))
            palette = data["swatches" if kind == "mattes-zip" else "palette"]
            assert next(s for s in palette if s["id"] == 4)["hex"].lower() == "#16a34a"
        if kind in ("flat-zip", "ora"):
            png = "flat_0005.png" if kind == "flat-zip" else "mergedimage.png"
            px = Image.open(io.BytesIO(zf.read(png))).convert("RGBA").getpixel(VEST)
            assert px == (22, 163, 74, 255), (kind, px)


def _exercise(page: Page, url: str, mobile: bool, tmp: Path) -> tuple[dict, dict, dict]:
    device = "mobile" if mobile else "desktop"
    steps, screens, errors = [], [], []
    activate = page.tap if mobile else page.click
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("requestfailed", lambda r: errors.append(f"{r.url}: {r.failure}"))
    page.on("response", lambda r: errors.append(f"{r.url}: {r.status}") if r.status >= 400 else None)
    page.set_default_timeout(15_000)
    canvas = page.locator("#celCanvas")

    def record(action, *assertions, **evidence):
        print(device, action, flush=True)
        steps.append(dict(action=action, assertions=list(assertions), status="pass", **evidence))

    def capture(label, full=False):
        page.evaluate("scrollTo(0,0)")
        path = OUT_DIR / f"studio_{device}_{label}.png"
        page.screenshot(path=path, full_page=full, animations="disabled")
        screens.append(path.relative_to(ROOT).as_posix())

    def stats(predicate="true"):
        page.wait_for_function(f"() => {{const s = window.__celFillStats; return s && ({predicate})}}")
        return page.evaluate("window.__celFillStats")

    def pixel(xy=VEST):
        return canvas.evaluate("(c,[x,y])=>[...c.getContext('2d').getImageData(x,y,1,1).data]", list(xy))

    def brightness():
        return canvas.evaluate("""c=>{
          const d = c.getContext('2d').getImageData(0,0,c.width,c.height).data
          let sum = 0
          for(let i=0;i<d.length;i+=16) sum += d[i]+d[i+1]+d[i+2]
          return sum
        }""")

    def canvas_fraction(x,y):
        rect = canvas.bounding_box()
        w, h = canvas.evaluate("c=>[c.width,c.height]")
        scale = min(rect["width"]/w, rect["height"]/h)
        return (.5 + (x-w/2)*scale/rect["width"], .5 + (y-h/2)*scale/rect["height"])

    def paint(xy=VEST):
        u, v = canvas_fraction(*xy)
        rect = canvas.bounding_box()
        activate("#celCanvas", position=dict(x=rect["width"]*u, y=rect["height"]*v))

    def swatch(i):
        activate(f"[data-swatch-id='{i}']")
        stats(f"s.activeSwatchId==={i}")

    def frame(i):
        activate(f"[data-frame='{i}']")
        stats(f"s.currentFrame==={i}")

    def select_demo(name, frames):
        activate(f"[data-demo={name}]")
        return stats(f"s.shotName==='{name}' && s.frames==={frames}")

    def download(kind):
        with page.expect_download(timeout=60_000) as event:
            activate(f"[data-export='{kind}']")
        dl = event.value
        name = dl.suggested_filename
        assert page.is_visible("#shipped") and name == page.text_content("#shipped"), name
        return name, dl.path()

    def verify_all(shadow):
        outputs = {}
        for kind in FORMATS:
            name, path = download(kind)
            outputs[kind] = dict(file=name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                 **_validate_download(kind, path, shadow))
        return outputs

    page.goto(url, wait_until="networkidle")
    page.evaluate("document.fonts.ready")
    shino = stats("s.frames===12 && s.shotName==='shino'")
    assert page.evaluate("window.__celFillBackend==='wasm' && window.__celFillWorkerActive")
    assert not shino["celShadowEnabled"] and 1 <= shino["uncertainFrames"] <= 12
    assert page.is_visible("#artCredit") and "CC0 1.0" in page.inner_text("#artCredit").upper()
    assert page.text_content("#dimensions") == "768 × 480 · 12 frames"
    assert not page.is_visible("#shipped") and not page.is_visible("#ship .record")
    assert f"{shino['uncertainFrames']} TO CHECK" in " ".join(page.locator("#jumpConfBtn span").all_inner_texts()).upper()
    hero = _layout(page, mobile)
    assert page.locator("[data-frame]").count() == 12
    assert page.locator("#paletteRow .paint-jar").evaluate_all(
        "els=>els.length===9 && els.every(el=>el.getBoundingClientRect().width>=58)"
    )
    assert tuple(page.locator("[data-export]").evaluate_all("els=>els.map(e=>e.dataset.export)")) == FORMATS
    if mobile:
        capture("shino")
        capture("full", full=True)
    else:
        assert hero["height"] <= 900
        capture("hero_shino")
    record("Open Shino", "Active WASM worker", "12 frames with CC0 1.0 attribution",
           f"{shino['uncertainFrames']} marked for review",
           "Controls fit and remain reachable", "All six exports inline", "Shipped hidden before first export")

    flat = brightness()
    outputs = {"off": verify_all(False)}
    activate("#shadowEnabledBtn")
    shadow = stats("s.celShadowEnabled")
    assert page.get_attribute("#shadowEnabledBtn", "aria-pressed") == "true"
    assert brightness() < flat - 5000
    capture("shadow_puck" if mobile else "cel_shadow_puck", full=mobile)
    outputs["on"] = verify_all(True)
    assert outputs["off"]["mattes-zip"] == outputs["on"]["mattes-zip"]
    record("Ship six formats with shadows off and on", "Files match shipped labels", "Canvas darkens",
           "PNG and sprite dimensions", "PSD and ORA multiply layer", "Unchanged mattes", formats=FORMATS)

    _drag(page, "#lightPuck svg", (.19, .16), (.81, .68), mobile)
    angle = int(page.get_attribute("#lightPuck", "aria-valuenow"))
    assert 35 < angle < 55
    stats(f"s.lightAngle==={angle}")
    page.press("#lightPuck", "ArrowRight")
    stats(f"s.lightAngle==={angle+5}")
    page.press("#lightPuck", "Home")
    stats("s.lightAngle===-135")
    for selector in ("#shadowWidthSlider", "#shadowOpacitySlider"):
        gauge = page.locator(selector)
        initial = int(gauge.get_attribute("aria-valuenow"))
        _drag(page, selector, (.25,.5), (.76,.5), mobile)
        changed = int(gauge.get_attribute("aria-valuenow"))
        assert changed > initial, (selector, initial, changed)
        gauge.press("ArrowLeft")
        assert int(gauge.get_attribute("aria-valuenow")) == changed - 1
    for tint in ("#7a4a44", "#485060", "#584c7a"):
        selector = f"[data-shadow-tint='{tint}']"
        activate(selector)
        assert page.get_attribute(selector, "aria-checked") == "true"
    activate("#shadowOffBtn")
    stats("!s.celShadowEnabled")
    record("Drag the sun, step it 5°, drag and step both shadow gauges and try all three tints",
           "Direction updates", "Width and depth step by one", "Tint radio selection", angle=angle)

    activate("#zoomInBtn")
    assert page.text_content("#zoomResetBtn") == "150%"
    activate("#zoomResetBtn")
    assert page.text_content("#zoomResetBtn") == "100%"
    activate("#nextBtn")
    stats("s.currentFrame===1")
    activate("#prevBtn")
    stats("s.currentFrame===0")
    activate("#playBtn")
    stats("s.playing && s.currentFrame!==0")
    activate("#fpsBtn")
    frame24 = stats("s.playing && s.fps===24")["currentFrame"]
    stats(f"s.currentFrame!=={frame24}")
    activate("#playBtn")
    stats("!s.playing")
    activate("#fpsBtn")
    frame(0)
    record("Zoom in, reset, step and play at 12 and 24 fps", "150% then 100%", "Frames advance at both rates")

    swatch(5)
    paint()
    if not mobile:
        assert page.is_visible("#brush")
    ripple = stats()
    assert ripple["rippleMs"] < 50 and pixel() == RIBBON_RGB, (ripple, pixel())
    caption = page.text_content("#message")
    assert re.fullmatch(r"Frame 1 painted · 11 frames followed · \d+\.\d ms", caption), caption
    if not mobile:
        capture("ripple_edit")
    activate("#playBtn")
    stats("s.playing")
    assert not page.text_content("#message")
    activate("#playBtn")
    stats("!s.playing")
    frame(4)
    assert pixel() == RIBBON_RGB, pixel()

    def gap(value):
        before = stats()
        gauge = page.locator("#gapSlider")
        assert gauge.get_attribute("role") == "slider"
        diff = value - int(gauge.get_attribute("aria-valuenow"))
        for _ in range(abs(diff)):
            gauge.press("ArrowRight" if diff > 0 else "ArrowLeft")
        stats(f"s.gapPx==={value} && s.resultRev>{before['resultRev']}")
        assert stats()["currentFrame"] == before["currentFrame"]

    _drag(page, "#gapSlider .paint-samples", (.2,.5), (.3333,.5), mobile)
    stats(f"s.gapPx===10 && s.resultRev>{ripple['resultRev']}")
    assert pixel() == RIBBON_RGB
    activate("#undoBtn")
    assert pixel() == VEST_DEFAULT
    activate("#redoBtn")
    assert pixel() == RIBBON_RGB
    activate("#undoBtn")
    gap(6)
    frame(0)
    record("Paint vest cyan, inspect frame 5, adjust GAP, undo, redo and restore",
           "Pixel matches on frames 1 and 5", "Gap retains the edit", "Undo restores navy",
           "Playback clears the paint caption", paintCaption=caption, rippleMs=ripple["rippleMs"])

    swatch(4)
    page.fill("#styleColorInput", "#16a34a")
    recolor = stats()
    assert recolor["recolorMs"] < 15 and pixel() == [22, 163, 74, 255], (recolor, pixel())
    frame(4)
    assert pixel() == [22, 163, 74, 255]
    assert page.is_visible("#resetPaletteBtn")
    _layout(page, mobile)
    if not mobile:
        capture("linked_recolor")
    for kind in ("flat-zip", "ora", "mattes-zip", "spritesheet-zip"):
        _, path = download(kind)
        _check_recolor(kind, path)
    page.keyboard.press("Control+z")
    assert pixel() == VEST_DEFAULT
    page.keyboard.press("Control+Shift+z")
    assert pixel() == [22, 163, 74, 255]
    activate("#resetPaletteBtn")
    assert pixel() == VEST_DEFAULT and not page.is_visible("#resetPaletteBtn")
    record("Remix Vest to emerald, ship four formats, undo, redo and reset colors",
           "Updated frames 1 and 5", "Exported palette, matte and sprite records", "Flat and ORA pixels",
           recolorMs=recolor["recolorMs"])

    swatch(0)
    assert page.evaluate("document.activeElement.dataset.swatchId") == "0"
    assert page.is_disabled("#styleColorInput")
    assert "Eraser" in page.get_attribute("#styleColorInput", "aria-label")
    swatch(4)
    page.locator("#styleColorInput").evaluate("""el=>{
        el.value='#0ea5e9'
        el.dispatchEvent(new Event('input',{bubbles:true}))
    }""")
    assert pixel() == [14, 165, 233, 255]
    activate("#undoBtn")
    assert pixel() == VEST_DEFAULT
    activate("#newPot")
    page.locator("#newColor").evaluate("""el=>{
        el.value='#ff00ff'
        el.dispatchEvent(new Event('change',{bubbles:true}))
    }""")
    stats("s.activeSwatchId===8")
    paint()
    swatch(1)
    page.fill("#styleColorInput", "#22c55e")
    activate("#resetPaletteBtn")
    assert pixel() == [255, 0, 255, 255], pixel()
    for _ in range(4):
        activate("#undoBtn")
    assert not page.locator("[data-swatch-id='8']").count()
    record("Select Erase, undo a live color change and add magenta",
           "Erase holds focus and disables remix", "Input-only edit undoable", "Custom paint survives palette reset")

    activate("#resetBtn")
    frame(0)
    assert min(pixel()[:3]) > 240
    activate("#undoBtn")
    assert pixel() == VEST_DEFAULT
    page.keyboard.press("s")
    stats("s.celShadowEnabled")
    fumiriya = select_demo("fumiriya", 12)
    activate("#confBtn")
    assert page.get_attribute("#confBtn", "aria-pressed") == "true"
    assert page.is_visible("#jumpConfBtn") and fumiriya["uncertainFrames"] > 0
    activate("#jumpConfBtn")
    stats("s.currentFrame!==0")
    frame(6)
    _layout(page, mobile)
    capture("fumiriya_conf", full=mobile)
    if mobile:
        _, path = download("psd")
        _validate_download("psd", path, True)
    for button in ("#onionBtn", "#bgBtn"):
        activate(button)
        assert page.get_attribute(button, "aria-pressed") == "true"
    for button in ("#onionBtn", "#bgBtn", "#confBtn"):
        activate(button)
        assert page.get_attribute(button, "aria-pressed") == "false"
    vivi = select_demo("vivi", 12)
    vita = select_demo("vita", 12)
    if not mobile:
        capture("vita")
        verify_all(True)
    page.keyboard.press("s")
    stats("!s.celShadowEnabled")
    record("Clear paint and undo, inspect Fumiriya, Onion and Velvet, then Vivi and Vita",
           "Fumiriya flags and jump", "12-frame Vivi", "12-frame Vita with shadows exported")

    def choose(files):
        with page.expect_file_chooser() as chooser:
            activate("#openBtn")
        assert chooser.value.element.get_attribute("id") == "fileInput"
        chooser.value.set_files(files)

    choose(dict(name="not-an-image.txt", mimeType="text/plain", buffer=b"invalid"))
    page.wait_for_function("/image|PNG|frames/i.test(document.querySelector('#message').textContent)")
    assert stats()["shotName"] == "vita"
    choose(dict(name="bad.png", mimeType="image/png", buffer=b"invalid"))
    page.wait_for_function("/failed|error|invalid|decode/i.test(document.querySelector('#message').textContent)")
    assert stats()["shotName"] == "vita"
    frames = _make_frames(tmp)
    if mobile:
        choose(frames)
    else:
        box = canvas.bounding_box()
        cdp = page.context.new_cdp_session(page)
        for event in ("dragEnter", "dragOver", "drop"):
            cdp.send("Input.dispatchDragEvent", {
                "type": event, "x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2,
                "data": {"items": [], "files": [str(p) for p in frames], "dragOperationsMask": 1},
            })
            if event == "dragOver":
                assert "DROP FRAMES" in page.inner_text("#message").upper()
                capture("drag_over")
        cdp.detach()
    upload = stats("s.frames===3 && s.width===240 && s.height===180")
    assert not page.is_visible("#artCredit")
    assert "Color 1" in page.get_attribute("[data-swatch-id='1']", "title")
    _layout(page, mobile)
    record("Reject a malformed PNG then load three frames by picker" if mobile else
           "Reject a malformed PNG then drop three frames on the board",
           "Bad upload preserves Vita", "Demo attribution removed", "Upload palette and dimensions")

    swatch(4)
    point = (85, 85)
    paint(point)
    stats("s.openRegion")
    assert "OPEN REGION" in page.inner_text("#message")
    assert page.is_disabled("#undoBtn")
    capture("open_region", full=mobile)
    if mobile:
        activate("#toolBarrierBtn")
    else:
        page.keyboard.press("b")
    stats("s.tool==='barrier' && !s.openRegion")
    assert min(pixel(point)[:3]) > 240, pixel(point)
    _drag(page, "#celCanvas", canvas_fraction(66,36), canvas_fraction(104,36), mobile)
    stats(f"s.barrierCount===1 && s.resultRev>{upload['resultRev']}")
    seal = page.text_content("#message")
    assert re.fullmatch(r"Sealed · \d+ ms", seal), seal
    assert page.is_visible("#clearBarriersBtn")
    _layout(page, mobile)
    activate("#toolPaintBtn")
    paint(point)
    assert pixel(point) == [217, 69, 82, 255], pixel(point)
    capture("barrier_sealed", full=mobile)
    for idx in (1, 2, 0):
        frame(idx)
        assert pixel(point) == [217, 69, 82, 255], (idx, pixel(point))
    gap(6)
    assert pixel(point) == [217, 69, 82, 255] and stats()["barrierCount"] == 1
    _, path = download("flat-zip")
    with zipfile.ZipFile(path) as zf:
        png = Image.open(io.BytesIO(zf.read("flat_0001.png"))).convert("RGBA")
        assert png.getpixel(point) == (217, 69, 82, 255)
        seam = {png.getpixel((85,y)) for y in range(32,41)}
        assert seam == {(0, 0, 0, 0), (217, 69, 82, 255)}, seam
    activate("#clearBarriersBtn")
    stats("s.barrierCount===0")
    activate("#undoBtn")
    stats("s.barrierCount===1")
    record("Try a leaking fill, seal the 24 px break, repaint, change GAP, export, clear seals and undo",
           "Open-region warning clears without painting", "Painted interior on all three frames",
           "Seal absent from exported flat", "Undo restores seal", sealCaption=seal)

    result = dict(backend="wasm", workerActive=True, shinoStats=shino, afterClickStats=ripple,
                  linkedRecolorStats=recolor, celShadowStats=shadow, fumiriyaStats=fumiriya, viviStats=vivi,
                  vitaStats=vita, layout=hero, screenshots=screens, consoleErrors=0, pageErrors=0, failedRequests=0)
    if not mobile:
        for suffix in ("", "Worker"):
            bench = page.evaluate(f"window.__celFillBench1080p{suffix}(6)")
            assert bench["backend"] == "wasm" and bench["rippleMs"] < 50, bench
            if suffix:
                assert bench["worker"] is True
            result["chromium1080p" + (suffix or "Wasm")] = bench
        record("Run six 1080p frames", "WASM main and worker ripple each below 50 ms")
    assert not errors, errors
    flow = dict(name=device, route="/index.html", viewport=page.viewport_size, dpr=page.evaluate("devicePixelRatio"),
                input="touch and keyboard" if mobile else "mouse, keyboard and file drop", status="pass", steps=steps)
    return result, flow, outputs


def run_qa() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    httpd, port = _start_server()
    report = dict(schema_version=1, runner="playwright", target="local-static-web", flows=[])
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--disable-gpu", "--use-gl=angle", "--use-angle=swiftshader"])
            for device, width, height in [("desktop", 1280, 900), ("mobile", 390, 844)]:
                mobile = device == "mobile"
                page = browser.new_page(viewport=dict(width=width, height=height), has_touch=mobile, is_mobile=mobile,
                                        device_scale_factor=3 if mobile else 1, accept_downloads=True)
                with tempfile.TemporaryDirectory() as td:
                    result, flow, downloads = _exercise(page, f"http://127.0.0.1:{port}/index.html", mobile, Path(td))
                assert report.setdefault("downloads", downloads) == downloads, downloads
                report[device] = result
                report["flows"].append(flow)
                page.close()
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
    report["identical_downloads_across_viewports"] = True
    out_json = ROOT / "bench" / "results" / "frontend_review_qa.json"
    out_json.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Desktop and touch verification passed. See {out_json.relative_to(ROOT)}")
    return report


if __name__ == "__main__":
    run_qa()
