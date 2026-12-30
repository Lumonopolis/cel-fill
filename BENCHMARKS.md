# `cel-fill` Benchmarks & Parity Verification

All runs execute CPU-only (`nice -n 10`, Apple Silicon host, zero GPU/MPS, zero ML weights).

## 1. Single-Frame 1080p Gap Closing & Thin Geometry (`1920×1080`)

Baselines:
- **Naive Flood:** connected-component flood fill without gap closing.
- **Morph Close:** binary morphological closing (`r = 2..5 px` matched to gap width) + flood fill.
- **`cel-fill`:** ridge-gated hysteresis ink continuity (preserves tapered 1–2 px brush tips without bloating AA fringes) + active-list Zhang-Suen skeleton endpoint bridging (mutual tip-to-tip, T-junction raycast, and canvas-border closure for cropped shots) + trapped-ball exterior background guard (`r_guard = (max_gap_px + 1) / 2` with monotonic V-notch descent) + foreground-priority Voronoi under-stroke overfill + 1-px AA-fringe cleanup.

| Case (`1920×1080`) | Gap | Naive IoU | Morph IoU | **`cel-fill` IoU** | **`cel-fill` Bleed** | **`cel-fill` AA Halo** | Python/C99 Time |
|---|---:|---:|---:|---:|---:|---:|---:|
| `gap_2px_std` | 2 px | 0.947 | 0.998 | **0.9991** | 0.01% | 0.00% | 100.3 ms |
| `gap_2px_thin_fingers_hair` | 2 px | 0.941 | 0.998 | **0.9987** | 0.01% | 0.19% | 100.6 ms |
| `gap_4px_std` | 4 px | 0.439 | 0.995 | **0.9987** | 0.01% | 0.00% | 97.6 ms |
| `gap_4px_thin_fingers_hair` | 4 px | 0.519 | 0.995 | **0.9957** | 0.08% | 0.20% | 99.8 ms |
| `gap_6px_std` | 6 px | 0.439 | 0.989 | **0.9986** | 0.01% | 0.02% | 99.0 ms |
| `gap_6px_thin_fingers_hair` | 6 px | 0.502 | 0.986 | **0.9955** | 0.08% | 0.17% | 101.0 ms |
| `gap_8px_std` | 8 px | 0.439 | 0.734 | **0.9982** | 0.01% | 0.02% | 99.0 ms |
| `gap_8px_thin_fingers_hair` | 8 px | 0.501 | 0.741 | **0.9950** | 0.08% | 0.20% | 103.3 ms |
| **Mean (8 cases)** | **2–8 px** | **0.5909** | **0.9295** | **0.9974** | **0.03%** | **0.10%** | **100.1 ms** |

Targets (`≥0.96` IoU, `≤0.5%` bleed, `≤0.2%` AA halo, `≤120 ms/f`): **ALL PASS**. Morphological closing collapses to `0.734–0.741` at `8 px` (pinching thin fingers and leaking through sleeve gaps), while `cel-fill` stays at `0.995–0.999`.

## 2. Multi-Frame Articulated Propagation (13 Shots vs 3 Baselines)

Baselines:
- **A (Naive+Cent):** Naive flood segmentation + nearest-centroid tracking.
- **B (Morph+Cent):** Morphological closing + nearest-centroid tracking.
- **C (FlowMV):** Flow-warped pixel majority vote using `cel-fill`'s own segmentation (isolates graph/tree solver value).
- **`cel-fill 1-KF`:** Single Keyframe 0 seeded; all remaining frames solved deterministically.
- **`cel-fill Int`:** Interactive correction budget of `≤1` click per 8 frames.

| Shot | Res / Frames | Naive (A) | Morph (B) | FlowMV (C) | **`cel-fill` 1-KF** | **FG Acc** | **Flip** | **`cel-fill` Int** |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `01_walk_clean` | `960×540` / 16f | 0.862 | 0.697 | 0.989 | **0.994** | 1.000 | 0.02% | **0.994** (0c) |
| `02_walk_gaps_4px` | `960×540` / 16f | 0.462 | 0.696 | 0.984 | **0.993** | 0.999 | 0.03% | **0.993** (0c) |
| `03_thin_hair_fingers_6px` | `960×540` / 12f | 0.440 | 0.558 | 0.954 | **0.977** | 0.994 | 0.30% | **0.977** (1c) |
| `04_thin_hair_fingers_8px` | `960×540` / 12f | 0.443 | 0.475 | 0.947 | **0.975** | 0.993 | 0.16% | **0.972** (1c) |
| `05_smear_jump_45px` | `960×540` / 12f | 0.262 | 0.257 | 0.658 | **0.957** | 0.946 | 0.05% | **0.972** (1c) |
| `06_full_occlusion_reentry` | `960×540` / 18f | 0.379 | 0.484 | 0.520 | **0.877** | 0.986 | 0.03% | **0.898** (2c) |
| `07_sketchy_double_strokes` | `960×540` / 14f | 0.805 | 0.719 | 0.910 | **0.983** | 0.992 | 0.31% | **0.985** (1c) |
| `08_arm_splits_torso` | `960×540` / 16f | 0.590 | 0.669 | 0.926 | **0.960** | 0.992 | 0.16% | **0.967** (1c) |
| `09_head_turn_blink` | `960×540` / 16f | 0.430 | 0.784 | 0.885 | **0.984** | 0.998 | 0.02% | **0.984** (1c) |
| `10_scan_grain_aa_brush` | `960×540` / 14f | 0.440 | 0.623 | 0.987 | **0.989** | 0.998 | 0.02% | **0.989** (0c) |
| `11_cape_billow_scale` | `960×540` / 16f | 0.394 | 0.576 | 0.703 | **0.905** | 0.909 | 0.89% | **0.925** (1c) |
| `12_two_char_crossing` | `960×540` / 16f | 0.403 | 0.535 | 0.669 | **0.890** | 0.954 | 0.23% | **0.892** (1c) |
| `13_full_24f_1080p_stress` | `1920×1080` / 24f | 0.307 | 0.267 | 0.450 | **0.855** | 0.968 | 0.30% | **0.863** (2c) |
| **Mean (13 shots)** | — | **0.478** | **0.565** | **0.814** | **0.9492** | **0.9791** | **0.19%** | **0.9548** |

Targets (`≥0.88` FG Acc, `≥0.82` 1-KF Macro-IoU, `≥+10 pts` vs FlowMV on occlusion/re-entry, `≤2.0%` flip, `≥0.95` interactive): **ALL PASS**.
- Occlusion/re-entry (`06`): **`+35.7 pts`** over FlowMV (`0.877` vs `0.520`).
- Large smear jump (`05`): **`+29.9 pts`** over FlowMV (`0.957` vs `0.658`).
- Full 24f 1080p combined stress (`13`): **`+40.5 pts`** over FlowMV (`0.855` vs `0.450`).
- Two crossing characters (`12`): **`+22.1 pts`** over FlowMV (`0.890` vs `0.669`), zero identity swap on exit.

## 3. 3-Way Parity (Python/C99 ↔ 37 KB WASM ↔ Pure-TS) & Speed

Verified by `pytest -s tests/test_cel_fill.py` comparing `python/cel_fill` (C99 `_accel.c`), `packages/cel-fill-core` with freestanding `37 KB` `cel_fill_accel.wasm`, and pure zero-dep TypeScript (`pixel.ts`) across `region_map`, 1-KF render, post-click ripple, Barrier-Pen single-frame updates, and 2.5D SDF cel shadows:

| Shot | Pixels Checked (×3 planes) | WASM Diffs | Pure-TS Diffs | Py/C99 (`an` / `rip`) | **WASM (`an` / `rip`)** | Pure-TS (`an` / `rip`) |
|---|---:|---:|---:|---:|---:|---:|
| `03_thin_hair_fingers_6px` | 18.7M | **0** | **0** | 31.9 ms/f · 3.6 ms | **28.7 ms/f · 1.4 ms** | 60.8 ms/f · 1.5 ms |
| `05_smear_jump_45px` | 18.7M | **0** | **0** | 29.4 ms/f · 2.3 ms | **26.3 ms/f · 1.0 ms** | 61.9 ms/f · 0.9 ms |
| `06_full_occlusion_reentry` | 28.0M | **0** | **0** | 31.4 ms/f · 2.1 ms | **28.4 ms/f · 0.7 ms** | 70.3 ms/f · 0.7 ms |
| `07_sketchy_double_strokes` | 21.8M | **0** | **0** | 29.4 ms/f · 2.1 ms | **26.4 ms/f · 0.7 ms** | 54.0 ms/f · 0.7 ms |
| `10_scan_grain_aa_brush` | 21.8M | **0** | **0** | 30.1 ms/f · 1.8 ms | **31.6 ms/f · 0.6 ms** | 56.2 ms/f · 0.6 ms |
| `12_two_char_crossing` | 24.9M | **0** | **0** | 32.8 ms/f · 4.3 ms | **29.7 ms/f · 1.5 ms** | 60.9 ms/f · 1.6 ms |
| `13_full_24f_1080p_stress` | **149.3M** | **0** | **0** | 119.1 ms/f · 6.9 ms | **111.6 ms/f · 2.0 ms** | 203.7 ms/f · 2.0 ms |

- **Exact 3-way parity:** `0` pixel diffs across **283.2 million** checked pixels (Python/C99 = WASM = Pure-TS).
- **1080p one-time shot load (`≤120 ms/f` target):** **`111.6 ms/f`** in Node WASM, **`95.7 ms/f`** directly inside Chromium WASM (`117.5–119.1 ms/f` in native Python/C99).
- **24f 1080p artist click ripple (`<50 ms` target):** **`2.0 ms`** total in WASM/TS (`25×` faster than 50 ms target) and **`6.9 ms`** in Python.

## 4. Real Human-Drawn Production Line-Art Evaluation (`Ochy-Bala Ep.1`, CC-BY 4.0)

`cel-fill` was tested cold on real human-drawn studio cleanup TIFF sequences from *Ochy-Bala — Episode 1* (Anastasia Maizhegisheva / Morevna Project, **CC-BY 4.0**, `https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01`) plus traditional graphite pencil-on-paper animation (*Chacma baboon*, Andrei Llacuna, **CC-BY 3.0**). Running cold on real production line art exposed **three real-world failure modes** hidden by synthetic Bézier puppets, all fixed cleanly across C99, WASM, Python, and pure TS with exact 0-pixel-diff parity and a **+0.42% Macro-IoU gain** on the 13-shot multi-frame benchmark:

1. **Tapered thin brush / hairline breaks (`cf_extract_ink`):** Hard single-threshold extraction (`ink_alpha >= 96`) broke thin tapered anime bangs and fine collar strokes (`alpha 36..95`). Fixed via **ridge-gated hysteresis ink continuity** (integer-only 1–2 px local ridge detection flood-connected from strong ink — preserves tapered tips without bloating thick AA edges or triggering on scan grain).
2. **Cropped-shot canvas-border leaks (`cf_bridge_gaps_internal`):** In medium/bust shots, strokes heading out the bottom/top frame edge often taper off `4–12 px` short of the canvas border, leaking skirts/torsos into exterior background. Fixed via **outward-aligned canvas-border ray bridging** (`out_dot >= 0.45`).
3. **Micro-sliver confidence poisoning (`analyze_shot` & `propagate_labels`):** Real hand-drawn boil produces tiny disappearing slivers (`<0.3%` area) merging into large stable regions (`IoU = 1.000`). Undirected `pair_w` pooling let a 30-px sliver drop a 104,704-px body's confidence from `0.99` to `0.53`. Fixed via **directed destination-coverage gating (`cov = min(1, max(iou, recall_dst) / 0.15)`) + quadratic dominant-vote sharpening**, slashing false-positive uncertainty by >85% on real footage while keeping true ambiguity (such as newly-appearing transformation armor) cleanly flagged.

| Real Production Shot (`768×480`, CC-BY 4.0) | Frames | Gap | WASM Analyze | WASM Ripple | BG Leakage | Visual Audit Outcome |
|---|---:|---:|---:|---:|---:|---|
| `ochy` (*Ochy-Bala*, Scene `014/C`) | 12 | 12 px | 31.8 ms/f | **1.8 ms** | **0/12 frames** | Helmet, hair, face, pauldrons, tunic, medallion, cuffs, both 5-finger hands, sword hilt stay cohesive across all 12f. |
| `morph` (*Armor Morph*, Scene `092/A`) | 9 | 10 px | 22.1 ms/f | **0.8 ms** | **0/9 frames** | Civilian tunic tracks cleanly (`0?` on F1–F2); Confidence Heatmap flags newly emerging helmet/pauldrons/hair locks on F4–F9 for 1-click ripple. |
| `warrior` (*Altai Warrior*, Scene `089/A`) | 12 | 12 px | 23.4 ms/f | **0.9 ms** | **0/12 frames** | Tracks tunic, crimson sash, indigo trousers, russet boots, beard, and both 5-finger hands across a >150 px sweeping arm arc. |
| `bull` (*Steppe Bull*, Scene `016-2/E`) | 12 | 8 px | 28.7 ms/f | **0.8 ms** | **0/12 frames** | Closes back-mane gap cleanly at `8 px` while preserving all 18 individual horn bands, hooves, eyes, and muscles (`1?` only on whipping tail tip). |

*Honest limitation observed on rough unclosed pencil scans (`Chacma baboon`, CC-BY 3.0):* where an animator leaves torso outlines intentionally open 40 px above the bottom paper margin (unfinished rough sketch rather than closed cleanup line art), deterministic flood-fill cleanly flats closed regions (head, jaws, tongue, teeth) while leaving the 120-px open torso background-connected until the artist drops a closing stroke.

## 5. Browser Studio Playwright QA, Export Validation & Independent Audit

Verified via `tests/playwright_studio_qa.py`, `packages/cel-fill-core/tests/core.test.ts` (8/8 tests), and `tests/test_exporters_and_krita.py`:
- **Desktop (`1280×900`) & Mobile (`390×844`, touch):** `wasm` backend active inside off-main-thread ES-module Web Worker (`web/worker.js`, `window.__celFillWorkerActive === true`), `0` console errors, `0` page errors, `0` failed requests, `0` overflowing elements (including readable untruncated demo titles, `jumpConfBtn`, non-overlapping CC-BY credit/zoom pills, and viewport-clamped Light Puck popover at `390×844`), `≥40 px` mobile touch targets, drift-free `12 / 24 fps` `requestAnimationFrame` playback, dual (`t-1` cyan / `t+1` emerald) onion skin, interactive Invisible Gap-Barrier Pen (`B`) sealing wide `24 px` open breaks with zero uncolored slit and Undo/Clear/Gap-preservation, interactive 2D Light Puck + Auto Cel Shadows (`S`), Live Linked Style Palette recoloring (`<5 ms`), zoom/pan HUD, Escape & arrow-key menu focus restoration, and live PNG sequence upload verified.
- **Exporters (0-byte-diff `.psd` Python ↔ TS, plus `.ora`, PNGs, Mattes, Spritesheet, CLI & Krita plugin):** All 6 real Chromium downloads validated programmatically (`psd`, `psd-zip`, `flat-zip` with `shadows/` mattes, `mattes-zip`, OpenRaster `.ora` with `svg:multiply` `Cel Shadows` + uncompressed entry-0 `mimetype` + `stack.xml` + thumbnail, `spritesheet-zip` + JSON manifest). Zero-dep PackBits-RLE Adobe PSD v1 files verified by BOTH Pillow `Image.open()` (0-pixel-diff RGBA roundtrip) AND a strict byte-to-EOF PSD v1 binary parser (validating `8BPS`, negative `layerCount`, `flags == 0` visible, `mul ` blend mode, non-BMP UTF-16BE `luni` + Pascal names, streamed single-layer RLE encoding with zero per-layer RGBA frame allocation, and 0-byte-diff Python ↔ TS identity).
- **Independent Code & UX Audits:** Three fresh zero-context audits across Gate 2, Depth Pass #1, and `v0.2.0` surfaced and resolved every Blocker, Important, and Minor item — including in `v0.2.0`: serialized `batchUpdateFrames` worker queue eliminating multi-frame `state.cache` vs `workerCache` desync, atomic shot commits during async demo/upload load, Python `.ora` double-quote XML escaping, non-BMP emoji PSD Pascal byte parity, finite `NaN` opacity & `1e40` float32 overflow guards, non-finite Barrier Pen infinite-loop guard, Light Puck `NaN` vector guard, WASM `cf_heap_ptr` save/restore in all kernels, `object-fit: contain` exact content-rect hit-testing for portrait uploads, streamed low-RAM PSD layer encoding, ARIA `dialog` menu compliance, and strict CLI argument validation. Live Krita 5.x GUI runtime remains a community validation item.

## 6. Visual Contact-Sheet Audit Findings

All 9 generated contact sheets (`01_gap_closing_thin_geom_1080p.png` and `sheet_{03,05,06,07,08,09,10,12,13}.png`) were inspected directly:
- **Thin geometry (`01`, `03`):** All 5 waving fingers and hair tips fill cleanly at `6–8 px` gaps where Morph leaves fingers white and floods the left sleeve. One tiny hairline wedge between a waving hair strand and the right upper sleeve remains (`~0.1–0.2%`).
- **Occlusion & blink recovery (`06`, `09`):** Zero pillar color bleed on `06` and `13`; character recovers 100% cleanly on full re-entry, and white sclera + teal pupils snap back cleanly after multi-frame eye blink on `09` (both Morph and FlowMV turn the eyes peach). Remaining imperfection: on `06` mid-occlusion while the arm is clipped against the exiting pillar, the face transiently mislabels for 1 frame before recovering on full exit.
- **Crossing characters (`12`):** Zero character identity swap on crossing or exit; one minor transient shoe mislabel during mid-touch overlap.
- **Combined 24f 1080p stress (`13`):** Zero pillar bleed (vs FlowMV turning the whole character solid brown); minor remaining error on the final exiting frame where the red scarf bleeds onto the right cape flap and hair color touches the clipped wrist, cleaned up by interactive clicks.
- **Sketchy double-strokes (`07`) & scan grain (`10`):** Visually clean across all sampled frames.

## 7. `v0.4.0` Anime `Kage-Sen` & Native Host Plugins (Tested on Krita 5.3 & Blender 5.2)

Verified via `tests/test_v04_plugins_and_kage_sen.py` (`20/20` Python tests across the full suite) and `packages/cel-fill-core/tests/core.test.ts` (`9/9` TypeScript/WASM tests, with `tsconfig.tests.json` typechecking both `src/` and `tests/`), plus independent native host runs on **Krita 5.3.3** and **Blender 5.2.1 LTS**, CPU-only (`nice -n 10`):

- **5-Way Bit-Exact `Kage-Sen`, Empty-Merge & Shadow Parity (`0` pixel diffs):** Red (highlight), Blue/Cyan (1st shadow), and Green (2nd deep shadow) subtractive separation (`cf_extract_kage_sen`) with channel-gated 2-ring AA fringe removal (`kage_mask_flags`), black T-junction preservation, high-luminance cyan barrier sealing, fraction-gated majority-vote `kage_border_channels`, half-up `deriveAnimeShadeHex`, 2-pass `auto_seed_kage_regions`, Key-0 empty-merge recovery (`relocked_bg` + Phase 3B `2.2×` area-ratio guard), and IEEE float32-matched pure-Python cel shadows (`_py_compute_cel_shadow`) match identically (`0` pixel diffs; max confidence diff `0.0000001` across 12 full-res frames) across all 5 backends: Python/C99, `43 KB` freestanding WASM (`0` imports), Pure TypeScript, Standalone C99 (`ctypes`), and Standalone Pure Python stdlib. Gate 1 13-shot mean Macro-IoU remains **`0.9477`**.
- **Native Acceptance on *Ochy-Bala* `014` (Prepared, Closed Drawings — 12 Keys, Gap 8, Krita 5.3 & Blender 5.2):**
  - **Untouched (Key-0-only seeds + barriers):** `11/12` keys pass (`>= 99.0%` base, `<= 0.20%` spill) in both apps; only drawing `012` falls below `99%` (`98.8400%` Krita 5.3 / `98.6780%` Blender 5.2; Key-0-only oracle ceiling `98.9882%`), and `Check` flags both unpainted braid pockets on `012`.
  - **With one `Check`-prompted `#20222d` dab on `012` (`Lower only`, `Upper only`, or `Both`):** **`12/12` keys pass in all three corrected cases across both Krita 5.3 and Blender 5.2 (`72/72` corrected drawings passing)**. `Both` reaches `99.5312%` (Krita) / `99.3750%` (Blender) on `012`, worst spill across all keys is `0.1910%` / `0.1892%`, and keys `023–118` stay bit-identical to the untouched empty elbow reference (zero elbow flood).
  - **`Check` single-region stepping & honest precision caveat:** Across all 52 `Check` steps (`8 / 7 / 6 / 5` per host), each press highlights exactly one distinct flagged region (exact Krita selection masks; Blender `SpaceView3D` `POLYLINE_UNIFORM_COLOR` contour overlays `min IoU 0.936`, verified live in a Blender 5.2.1 LTS Metal GPU GUI viewport with `--debug-gpu` and zero Python/GPU errors). Solvable `>500 px` error recall is `100%` (excluding the Key-8 skirt where production paint departs from ink), while precision is `62.5%` (Krita) / `50.0%` (Blender) before edits and drops to `40%` / `20%` after fixing drawing `012` as true errors clear while 3–4 conservative flags remain. Do not make a blanket post-edit precision claim.
  - **Host health & packaging:**
    - **Krita 5.3 (`dist/krita-cel-fill-v0.4.0.zip`, `57.9 KB`):** Verified via Krita 5.3.3 `PluginImporter` and isolated live GUI runs; exits `0` on both window close and `File > Quit` with zero residual tile leaks or blue trace residue.
    - **Blender 5.2 (`dist/blender-cel-fill-v0.4.0.zip`, `76.8 KiB`):** Verified via Blender 5.2.1 LTS `--command extension validate`, `package_install_files`, live Metal GPU GUI `SpaceView3D` `Check` overlay (`--debug-gpu`, `0` errors), automatic `768 -> 1200` `raster_long_edge` schema migration on saved files, `use_lights=False` color fidelity, and `520` opaque bottom-row (`y=1183`) pixels preserved at frame `000`.
- **Non-Gating Open-Ink Stress Test (*Ochy-Bala* `007`, Unprepared Open Boundaries):** Six exposures (`8, 12, 16, 21, 25, 29`) seeded from Key 0 only with no barriers or mid-shot paint score **`20.4896%` pixel-weighted base** and **`1` spill pixel out of `1,719,016` (`0.000058%`)** because open/missing outlines leave regions unenclosed (failing safe without bleeding). Release claims stay strictly scoped to prepared, closed drawings with artist review.
- **Known Limitations:** Empty-merge recovery restores empty air only when a merged region returns to its Key-0 empty shape (mid-shot air openings with no Key-0 counterpart are not auto-restored).
