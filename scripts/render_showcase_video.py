#!/usr/bin/env python3
"""Film the cel-fill Studio on the CC-BY Ochy-Bala animation using its own tools."""
from __future__ import annotations

import io
import json
import math
import subprocess
import tempfile
from argparse import ArgumentParser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

from render_hero_showcase import _load_demo_frames, analyze_shot

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
ASSETS = ROOT / "docs" / "assets"
FPS = 30
VIDEO = ASSETS / "cel-fill-showcase.mp4"
POSTER = ASSETS / "studio-hero-ochy.png"
SHOTS = [
    (0, "stage"), (1.2, "pots"), (1.8, "close"), (3.2, "desk"), (7, "stage"),
    (10, "shadow"), (11.2, "desk"), (13.6, "top"), (14.4, "gap"), (18.6, "stage"),
    (21, "ship"), (22.6, "desk"),
]
CUTS = {round(t * FPS): name for t, name in SHOTS}
TOTAL = round(24.6 * FPS)
MIDPOINTS = [round((a + b) / 2) for a, b in zip(CUTS, [*list(CUTS)[1:], TOTAL])]
DETAILS = [42, 57, 90, 138, 180, 207, 273, 318, 367, 408, 441, 459, 483, 492, 510, 564, 639, 711]


def prepare(work: Path) -> dict:
    manifest = json.loads((WEB / "demos/demos.json").read_text())
    demo = next(d for d in manifest["demos"] if d["id"] == "ochy")
    grays, _, _ = _load_demo_frames(demo)
    cache = analyze_shot(grays[:1], max_gap_px=demo["defaultGapPx"])
    regions = cache.frames[0].region_map
    chest = int(regions[353, 352])
    edge = []
    for y in range(285, 392):
        xs = np.flatnonzero(regions[y, 440:540] == chest)
        if xs.size:
            x = int(xs[-1]) + 440
            if regions[y, x + 8] == 0:
                edge.append((x, y))
    mid = len(edge) // 2
    gap = edge[mid - 13:mid + 14]
    assert len(gap) == 27
    for x, y in gap:
        grays[0][y-2:y+3, x-7:x+8] = 255
    p, q = np.array(gap[0]), np.array(gap[-1])
    ext = 7 * (q - p) / math.dist(p, q)
    seal = [(p - ext).tolist(), (q + ext).tolist()]
    for i, gray in enumerate(grays):
        Image.fromarray(gray).save(work / f"ochy_rough_26px_{i+1:02}.png")
    return dict(demo=demo, seal=seal)


def paint_order(demo: dict) -> list[dict]:
    ordered = []
    for color in demo["palette"]:
        group = [p for p in demo["seedPoints0"] if p["label"] == color["id"]]
        point = group[0]
        while group:
            point = min(group, key=lambda p: (p["x"]-point["x"])**2 + (p["y"]-point["y"])**2)
            ordered.append(point)
            group.remove(point)
    assert len(ordered) == 49
    return ordered


def capture(page, inputs: dict, work: Path, output) -> dict:
    demo = inputs["demo"]
    seeds = paint_order(demo)
    film = page.evaluate(Path(__file__).with_name("showcase_camera.js").read_text())
    click_frames = {(57 + n*3 if n < 12 else 98 + (n-12)*3): n for n in range(49)}
    record = dict(cameras=film, cuts=list(CUTS), fills=click_frames, seeds=seeds, seal=inputs["seal"], playback={})
    review = set(MIDPOINTS + DETAILS)
    stats = lambda: page.evaluate("window.__celFillStats")
    go = lambda name: page.evaluate("name => camera.go(name)", name)
    point = lambda xy: page.evaluate("xy => camera.point(xy)", xy)
    click = lambda selector: page.evaluate("s => document.querySelector(s).click()", selector)
    rest = lambda: page.mouse.move(1279, 899)

    def tap(selector):
        page.mouse.click(*page.evaluate("s => camera.center(s)", selector))
        rest()

    def pick(label):
        tap(f'[data-swatch-id="{label}"] .paint-jar')

    def pause_clock():
        page.clock.pause_at((page.evaluate("Date.now()") + 100) / 1000)

    def paint(seed):
        page.mouse.click(*point([seed["x"], seed["y"]]))

    def load_rough():
        with page.expect_file_chooser() as chooser:
            tap("#openBtn")
        chooser.value.set_files(sorted(work.glob("ochy_rough_*.png")))
        page.wait_for_function("window.__celFillStats.shotName.startsWith('ochy_rough_26px_')")

    def prepare_paint():
        go("desk")
        for color in demo["palette"]:
            pick(color["id"])
            page.evaluate("hex => camera.color(hex)", color["hex"])
            for seed in seeds:
                if seed["label"] == color["id"] and seed != chest:
                    paint(seed)
        pick(4)
        rest()

    def ship():
        with page.expect_download() as export:
            tap('[data-export="psd-zip"]')
        download = export.value
        with ZipFile(download.path()) as archive:
            names = [n for n in archive.namelist() if n.endswith(".psd")]
            assert len(names) == demo["frames"]
            for name in names:
                with Image.open(io.BytesIO(archive.read(name))) as image:
                    assert image.format == "PSD" and image.size == (768, 480)
        record["download"] = download.suggested_filename
        assert page.locator("#shipped").text_content() == download.suggested_filename

    chest = next(p for p in seeds if p["x"] == 352 and p["y"] == 353)
    canonical = page.evaluate("document.querySelector('#celCanvas').toDataURL()")
    click("#resetBtn")
    click('[data-swatch-id="0"]')
    first = stats()["resultRev"]
    png = None
    for i in range(TOTAL):
        changed = i in CUTS
        if i == 432:
            prepare_paint()
        if i in CUTS:
            go(CUTS[i])
        if i == 42:
            pick(1)
            changed = True
        if 54 <= i < 210:
            if i + 2 in click_frames:
                n = click_frames[i + 2]
                label = seeds[n]["label"]
                if n and label != seeds[n-1]["label"]:
                    if i < 96:
                        page.keyboard.press(str(label))
                    else:
                        pick(label)
                    changed = True
            if i + 1 in click_frames:
                seed = seeds[click_frames[i + 1]]
                page.mouse.move(*point([seed["x"], seed["y"]]))
                changed = True
            if i in click_frames:
                n = click_frames[i]
                paint(seeds[n])
                if stats()["resultRev"] != first + n + 1:
                    raise RuntimeError(f"Missed region {n+1} at frame {i}")
                changed = True
            if i == 207:
                rest()
                assert page.evaluate("document.querySelector('#celCanvas').toDataURL()") == canonical
                changed = True
        if i in (210, 558):
            pause_clock()
            start, elapsed, current = i, 0, 0
            click("#playBtn")
        if 210 <= i <= 300 or 558 <= i <= 630:
            frame = (i - start) * 12 // FPS % 12
            tick = round((i - start) * 1000 / FPS)
            if tick > elapsed:
                page.clock.run_for(tick - elapsed)
                elapsed = tick
            if stats()["currentFrame"] != frame:
                page.clock.run_for(16)
                elapsed += 16
            if stats()["currentFrame"] != frame:
                raise RuntimeError(f"Playback at {i}: expected cel {frame+1}")
            record["playback"][i] = frame
            changed |= frame != current
            current = frame
            if i in (300, 630):
                click("#playBtn")
                page.clock.resume()
        if i == 306:
            tap("#shadowEnabledBtn")
            changed = True
        if 318 <= i <= 399:
            q = max(0, (i - 339) / 60)
            angle = -135 + 105*q*q*(3-2*q) if q else -135 - 9 * math.sin(math.pi * (i-318)/21)**2
            page.mouse.move(*page.evaluate("deg => camera.sun(deg)", angle))
            if i == 318:
                page.mouse.down()
            if i == 399:
                page.mouse.up()
                rest()
            page.evaluate("() => new Promise(requestAnimationFrame)")
            if i in (339, 399):
                measured = stats()["lightAngle"]
                assert measured == round(angle)
                record.setdefault("sun", []).append(measured)
            changed = True
        if i == 414:
            load_rough()
            changed = True
        if i == 441:
            pause_clock()
            rev = stats()["resultRev"]
            paint(chest)
            assert stats()["resultRev"] == rev
            record["warning"] = page.locator("#message").text_content()
            assert stats()["openRegion"] and "OPEN REGION" in record["warning"].upper()
            changed = True
        if i == 459:
            rest()
            click("#toolBarrierBtn")
            assert not stats()["openRegion"] and not page.locator("#message").text_content()
            page.clock.resume()
            changed = True
        if 474 <= i <= 492:
            a, b = np.array(inputs["seal"])
            page.mouse.move(*point((a + (b-a) * ((i-474)/18)).tolist()))
            if i == 474:
                page.mouse.down()
            if i == 492:
                rev = stats()["resultRev"]
                page.mouse.up()
                page.wait_for_function("""rev => window.__celFillStats.barrierCount === 1 &&
                    window.__celFillStats.resultRev > rev""", arg=rev)
            changed = True
        if i == 504:
            click("#toolPaintBtn")
            changed = True
        if i == 510:
            rev = stats()["resultRev"]
            paint(chest)
            assert stats()["resultRev"] == rev + 1
            record["chest"] = page.evaluate("""() => Array.from(document.querySelector('#celCanvas')
                .getContext('2d').getImageData(352, 353, 1, 1).data)""")
            assert record["chest"] == [176, 174, 204, 255]
            changed = True
        if i == 518:
            rest()
            changed = True
        if i == 639:
            ship()
            changed = True
        if i == 681:
            tap("[data-demo=ochy]")
            page.wait_for_function("window.__celFillStats.shotName === 'ochy'")
            assert stats()["celShadowEnabled"]
            assert page.locator("#shipped").text_content() == record["download"]
            changed = True
        if output or i in review:
            if changed or png is None or not output:
                png = page.screenshot(type="png", clip=dict(x=0, y=0, width=1280, height=720))
            if i == MIDPOINTS[-1]:
                (work / POSTER.name).write_bytes(png)
            if output:
                output.write(png)
            else:
                (work / f"{i}.png").write_bytes(png)
        if i % 100 == 0:
            print(f"Frame {i}", flush=True)
    record["final"] = stats()
    return record


def review(dest: Path, work: Path, record: dict, video: Path | None):
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "film.json").write_text(json.dumps(record, indent=2))
    frames = sorted(set(MIDPOINTS + DETAILS))
    if video:
        select = "+".join(f"eq(n,{i})" for i in frames)
        subprocess.run([
            "ffmpeg", "-v", "error", "-i", str(video), "-vf", f"select='{select}'",
            "-fps_mode", "passthrough", "-start_number", "0", str(work / "shot-%d.png"),
        ], check=True)
    font = ImageFont.load_default(size=16)
    w, h = 560, 315
    for name, picks in [("shots", MIDPOINTS), ("details", DETAILS)]:
        board = Image.new("RGB", (3 * (w + 4), math.ceil(len(picks) / 3) * (h + 30)), "#17181a")
        draw = ImageDraw.Draw(board)
        for j, i in enumerate(picks):
            path = work / (f"shot-{frames.index(i)}.png" if video else f"{i}.png")
            x, y = j % 3 * (w + 4), j // 3 * (h + 30)
            with Image.open(path) as image:
                board.paste(image.resize((w, h), Image.Resampling.LANCZOS), (x, y))
                image.save(dest / f"frame-{i}.png")
            shot = sum(start <= i for start in CUTS)
            label = f"Shot {shot:02}    |    {i / FPS:05.2f} s    |    Frame {i}"
            draw.text((x + 4, y + h + 5), label, font=font, fill="#FBFBF7")
        board.save(dest / f"{name}.jpg", quality=95, subsampling=0)


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--review-dir", type=Path, help="Save timed frames and interaction results")
    parser.add_argument("--preview", action="store_true", help="Capture only the review frames")
    args = parser.parse_args()
    if args.preview and not args.review_dir:
        parser.error("--preview requires --review-dir")
    ASSETS.mkdir(parents=True, exist_ok=True)
    serve = partial(SimpleHTTPRequestHandler, directory=str(WEB))
    with tempfile.TemporaryDirectory(dir=ASSETS) as tmp, ThreadingHTTPServer(("127.0.0.1", 0), serve) as httpd:
        work = Path(tmp)
        inputs = prepare(work)
        video = work / VIDEO.name
        Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 1280, "height": 900})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("requestfailed", lambda r: errors.append(f"{r.url}: {r.failure}"))
                page.clock.install()
                page.goto(f"http://127.0.0.1:{httpd.server_port}/")
                page.wait_for_function("window.__celFillStats?.frames === 12")
                page.evaluate("document.fonts.ready")
                if args.preview:
                    record = capture(page, inputs, work, None)
                else:
                    with subprocess.Popen([
                        "ffmpeg", "-v", "error", "-f", "image2pipe", "-vcodec", "png", "-framerate", str(FPS),
                        "-i", "-", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={TOTAL / FPS}",
                        "-c:v", "libx264", "-profile:v", "main", "-level:v", "4.0", "-pix_fmt", "yuv420p",
                        "-crf", "17", "-preset", "medium", "-c:a", "aac", "-b:a", "192k",
                        "-metadata", "artist=Anastasia Maizhegisheva",
                        "-metadata", "description=adapted from Ochy-Bala (Morevna Project, CC-BY 4.0); 26 px break added for the demo",
                        "-metadata", "comment=" + inputs["demo"]["sourceUrl"] + " · " + inputs["demo"]["licenseUrl"],
                        "-movflags", "+faststart", str(video),
                    ], stdin=subprocess.PIPE) as ff:
                        record = capture(page, inputs, work, ff.stdin)
                        ff.stdin.close()
                        if ff.wait(timeout=120):
                            raise RuntimeError(f"FFmpeg exited with status {ff.returncode}")
                if errors:
                    raise RuntimeError(errors)
                browser.close()
        finally:
            httpd.shutdown()
        if args.review_dir:
            review(args.review_dir, work, record, None if args.preview else video)
        if not args.preview:
            video.replace(VIDEO)
            (work / POSTER.name).replace(POSTER)
        print(json.dumps(record["final"], indent=2))


if __name__ == "__main__":
    main()
