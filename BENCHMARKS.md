# `cel-fill` Benchmarks & Parity Verification

All runs execute CPU-only (`nice -n 10`, Apple Silicon host, zero GPU/MPS, zero ML weights).

## 1. Single-Frame 1080p Gap Closing & Thin Geometry (`1920×1080`)

Baselines:
- **Naive Flood:** connected-component flood fill without gap closing.
- **Morph Close:** binary morphological closing (`r = 2..5 px` matched to gap width) + flood fill.
- **`cel-fill`:** ridge-gated hysteresis ink continuity (preserves tapered 1–2 px brush tips without bloating AA fringes) + active-list Zhang-Suen skeleton endpoint bridging (mutual tip-to-tip, T-junction raycast, and canvas-border closure for cropped shots) + trapped-ball exterior background guard (`r_guard = (max_gap_px + 1) / 2` with monotonic V-notch descent) + foreground-priority Voronoi under-stroke overfill + 1-px AA-fringe cleanup.

| Case (`1920×1080`) | Gap | Naive IoU | Morph IoU | **`cel-fill` IoU** | **`cel-fill` Bleed** | **`cel-fill` AA Halo** | C99 `v0.4.0` | **C99 Realtime** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gap_2px_std` | 2 px | 0.947 | 0.998 | **0.9991** | 0.01% | 0.00% | 100.3 ms | **11.9 ms** |
| `gap_2px_thin_fingers_hair` | 2 px | 0.941 | 0.998 | **0.9987** | 0.01% | 0.19% | 100.6 ms | **9.4 ms** |
| `gap_4px_std` | 4 px | 0.439 | 0.995 | **0.9987** | 0.01% | 0.00% | 97.6 ms | **8.4 ms** |
| `gap_4px_thin_fingers_hair` | 4 px | 0.519 | 0.995 | **0.9984** | 0.01% | 0.23% | 99.8 ms | **9.0 ms** |
| `gap_6px_std` | 6 px | 0.439 | 0.989 | **0.9986** | 0.01% | 0.02% | 99.0 ms | **8.4 ms** |
| `gap_6px_thin_fingers_hair` | 6 px | 0.502 | 0.986 | **0.9955** | 0.08% | 0.17% | 101.0 ms | **9.5 ms** |
| `gap_8px_std` | 8 px | 0.439 | 0.734 | **0.9041** | 0.01% | 0.02% | 99.0 ms | **8.4 ms** |
| `gap_8px_thin_fingers_hair` | 8 px | 0.501 | 0.741 | **0.9951** | 0.08% | 0.19% | 103.3 ms | **9.0 ms** |
| **Mean (8 cases)** | **2–8 px** | **0.5909** | **0.9295** | **0.9860** | **0.02%** | **0.10%** | **100.1 ms** | **9.2 ms (`10.8×`)** |

Mean targets (`≥0.96` mean IoU, `≤0.5%` mean bleed, `≤0.2%` mean AA halo, `≤20 ms/f`): **ALL PASS** (`0`-pixel-diff parity against `v0.4.0 @ c6a3cfe` across all 8 single-frame 1080p cases — `v0.4.0 @ c6a3cfe` itself yields `0.9041` on `gap_8px_std`, `0.23%` AA halo on `gap_4px_thin_fingers_hair`, and `0.9860` mean IoU; earlier `0.9974` figures came from pre-`v0.4.0` ridge hysteresis). Morphological closing collapses to `0.734–0.741` at `8 px` (pinching thin fingers and leaking through sleeve gaps), while `cel-fill` averages `0.9860` IoU in `9.2 ms/frame`.

## 2. Multi-Frame Articulated Propagation (13 Shots vs 3 Baselines)

Baselines:
- **A (Naive+Cent):** Naive flood segmentation + nearest-centroid tracking.
- **B (Morph+Cent):** Morphological closing + nearest-centroid tracking.
- **C (FlowMV):** Flow-warped pixel majority vote using `cel-fill`'s own segmentation (isolates graph/tree solver value).
- **`cel-fill 1-KF`:** Single Keyframe 0 seeded; all remaining frames solved deterministically.
- **`cel-fill Int`:** Interactive correction budget of `≤1` click per 8 frames.

| Shot | Res / Frames | Naive (A) | Morph (B) | FlowMV (C) | **`cel-fill` 1-KF** | **FG Acc** | **Flip** | **`cel-fill` Int** |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `01_walk_clean` | `960×540` / 16f | 0.862 | 0.697 | 0.989 | **0.992** | 0.996 | 0.02% | **0.994** (1c) |
| `02_walk_gaps_4px` | `960×540` / 16f | 0.462 | 0.696 | 0.984 | **0.990** | 0.996 | 0.03% | **0.993** (1c) |
| `03_thin_hair_fingers_6px` | `960×540` / 12f | 0.440 | 0.558 | 0.954 | **0.986** | 0.994 | 0.38% | **0.986** (1c) |
| `04_thin_hair_fingers_8px` | `960×540` / 12f | 0.443 | 0.475 | 0.953 | **0.984** | 0.996 | 0.06% | **0.985** (1c) |
| `05_smear_jump_45px` | `960×540` / 12f | 0.262 | 0.257 | 0.658 | **0.974** | 0.976 | 0.05% | **0.977** (1c) |
| `06_full_occlusion_reentry` | `960×540` / 18f | 0.379 | 0.484 | 0.520 | **0.897** | 0.984 | 0.03% | **0.918** (2c) |
| `07_sketchy_double_strokes` | `960×540` / 14f | 0.805 | 0.719 | 0.910 | **0.997** | 0.999 | 0.09% | **0.998** (1c) |
| `08_arm_splits_torso` | `960×540` / 16f | 0.590 | 0.669 | 0.926 | **0.973** | 0.998 | 0.03% | **0.970** (1c) |
| `09_head_turn_blink` | `960×540` / 16f | 0.430 | 0.784 | 0.885 | **0.984** | 0.998 | 0.02% | **0.984** (1c) |
| `10_scan_grain_aa_brush` | `960×540` / 14f | 0.440 | 0.623 | 0.986 | **0.990** | 0.998 | 0.02% | **0.990** (0c) |
| `11_cape_billow_scale` | `960×540` / 16f | 0.394 | 0.576 | 0.726 | **0.959** | 0.971 | 0.12% | **0.976** (1c) |
| `12_two_char_crossing` | `960×540` / 16f | 0.403 | 0.535 | 0.681 | **0.911** | 0.957 | 0.26% | **0.912** (1c) |
| `13_full_24f_1080p_stress` | `1920×1080` / 24f | 0.307 | 0.267 | 0.417 | **0.684** | 0.889 | 0.25% | **0.701** (2c) |
| **Mean (13 shots)** | — | **0.478** | **0.565** | **0.815** | **0.9477** | **0.9809** | **0.10%** | **0.9527** |

Targets (`≥0.88` FG Acc, `≥0.82` 1-KF Macro-IoU, `≥+10 pts` vs FlowMV on occlusion/re-entry, `≤2.0%` flip, `≥0.95` interactive): **ALL PASS** (matches `v0.4.0 @ c6a3cfe` bit-for-bit at `0.9477` 1-KF Macro-IoU / `0.9527` interactive).
- Occlusion/re-entry (`06`): **`+37.7 pts`** over FlowMV (`0.897` vs `0.520`).
- Large smear jump (`05`): **`+31.6 pts`** over FlowMV (`0.974` vs `0.658`).
- Full 24f 1080p combined stress (`13`): **`+26.7 pts`** over FlowMV (`0.684` vs `0.417`).
- Two crossing characters (`12`): **`+23.0 pts`** over FlowMV (`0.911` vs `0.681`), zero identity swap on exit.

## 3. 3-Way Parity (Python/C99 ↔ 41.6 KiB WASM-SIMD128 ↔ Pure-TS) & Realtime Speed

Verified by `pytest -s tests/test_cel_fill.py` comparing `python/cel_fill` (C99 `_accel.c`), `packages/cel-fill-core` with freestanding **`41.6 KiB` (`42,550 B`) WASM-SIMD128** `cel_fill_accel.wasm` (`0` imports), and pure zero-dep TypeScript (`pixel.ts`) across `region_map`, 1-KF render, post-click ripple, Barrier-Pen single-frame updates, and 2.5D SDF cel shadows.

Core algorithmic speedups (all bit-exact, `0` pixel diffs vs `c6a3cfe`):
- **WASM-SIMD128 (`v128`) + C99 vectorization:** `i8x16`/`i32x4` vectorized ink extraction, hysteresis ridge gating, Voronoi/EDF passes, active-list Zhang-Suen thinning (`cf_bridge_gaps_internal`), and `cf_extract_kage_sen`.
- **Linear-time integer Meijster EDT (`safe_i32`) + run-length CCL:** replaces iterative distance approximations and per-pixel union-find scans with exact `O(N)` Meijster parabolas and horizontal span-based connected-component labeling.
- **WASM-resident shot analysis (`analyzeShotResident`) + C99/WASM spatial-grid transitions & stats:** eliminates per-frame JS↔WASM buffer marshaling and moves frame stats, border adjacency, and cross-frame overlap counting directly into linear memory.

| Shot (cold `pytest -s tests/test_cel_fill.py`) | Pixels Checked (×3 planes) | WASM Diffs | Pure-TS Diffs | Py/C99 (`an` / `rip`) | **WASM-SIMD128 (`an` / `rip`)** | Pure-TS (`an` / `rip`) |
|---|---:|---:|---:|---:|---:|---:|
| `03_thin_hair_fingers_6px` | 18.7M | **0** | **0** | 4.7 ms/f · 4.2 ms | **6.3 ms/f · 1.6 ms** | 64.4 ms/f · 1.5 ms |
| `05_smear_jump_45px` | 18.7M | **0** | **0** | 4.0 ms/f · 2.8 ms | **5.3 ms/f · 1.2 ms** | 74.0 ms/f · 1.1 ms |
| `06_full_occlusion_reentry` | 28.0M | **0** | **0** | 4.2 ms/f · 2.9 ms | **5.4 ms/f · 1.0 ms** | 74.4 ms/f · 1.1 ms |
| `07_sketchy_double_strokes` | 21.8M | **0** | **0** | 3.8 ms/f · 2.4 ms | **5.0 ms/f · 0.7 ms** | 62.3 ms/f · 0.8 ms |
| `10_scan_grain_aa_brush` | 21.8M | **0** | **0** | 4.8 ms/f · 2.3 ms | **6.3 ms/f · 0.7 ms** | 72.4 ms/f · 0.8 ms |
| `12_two_char_crossing` | 24.9M | **0** | **0** | 5.5 ms/f · 5.3 ms | **6.9 ms/f · 1.7 ms** | 72.4 ms/f · 1.9 ms |
| `13_full_24f_1080p_stress` | **149.3M** | **0** | **0** | 13.3 ms/f · 8.3 ms | **16.9 ms/f · 2.9 ms** | 230.9 ms/f · 2.8 ms |

- **Exact 5-way parity:** `0` pixel diffs across **283.2 million** checked pixels (Python/C99 = WASM-SIMD128 = Pure-TS = Standalone C99 = Standalone Pure Python) and `0` pixel diffs vs `v0.4.0 @ c6a3cfe`.
- **Warmed `1920×1080` 24-frame shot analysis (`<= 20 ms/f`, `<= 480 ms` total target):**
  - **C99 (`_accel.c`):** **`11.77 ms/f` min / `12.61 ms/f` median** (**`282.6–302.7 ms`** for all 24 frames, **`9.4×`** faster than `119.1 ms/f`).
  - **WASM-SIMD128 (`42,550 B`):** **`14.90 ms/f` min / `15.10 ms/f` median** (**`357.5–362.5 ms`** for all 24 frames, **`7.4×`** faster than `111.6 ms/f`; confirmed `7.35×` apples-to-apples against `c6a3cfe` under identical load).
- **Warmed 24f 1080p artist click ripple (`<= 2.0 ms` target):** **`0.71 ms` min / `0.79 ms` median** in WASM-SIMD128 (`6.97 ms` median in Python).
- **WASM binary budget (`<= 42 KiB = 43,008 B`):** **`42,550 B` (`41.55 KiB`)**, freestanding with `0` imports.

## 4. Built-In Anime Studio Presets (`VRoid Studio CC0 1.0`, `768×480`)

Built-in Browser Studio presets (`web/demos/*_sheet.png`) use four 12-frame `768×480` anime sequences derived from official **VRoid Studio Sample Models** (*Sendagaya Shino*, *Sakurada Fumiriya*, *Vivi*, *Vita*, pixiv Inc., **CC0 1.0 Public Domain**). All timings are CPU-only (`nice -n 10`, Apple Silicon host, 5 warm runs, median `ms/f`):

| Anime Preset (`768×480`, CC0 1.0) | Frames | Default Gap | **C99 Median (`min`)** | **WASM-SIMD128 Median (`min`)** | **WASM Ripple** | BG Leakage | Visual Audit Outcome |
|---|---:|---:|---:|---:|---:|---:|---|
| `shino` (*Sendagaya Shino*) | 12 | 6 px | **`8.48 ms/f`** (`7.85 ms/f`) | **`7.69 ms/f`** (`7.53 ms/f`) | **`10.81 ms`** | **0/12 frames** | Windblown bangs, ribbon, hairpin, collar, sleeves, vest, and amber irises carry cleanly across the 12-frame turn. |
| `fumiriya` (*Sakurada Fumiriya*) | 12 | 22 px | **`6.54 ms/f`** (`6.18 ms/f`) | **`7.05 ms/f`** (`6.76 ms/f`) | **`3.89 ms`** | **0/12 frames** | Closes hair and sleeve gaps across head glance and blink with zero exterior paper bleed. |
| `vivi` (*Vivi*) | 12 | 24 px | **`8.60 ms/f`** (`7.83 ms/f`) | **`8.62 ms/f`** (`7.79 ms/f`) | **`2.91 ms`** | **0/12 frames** | Both waving sleeves, blouse, green dress, collar, ribbon, and cyan eyes stay sealed across all 12 frames. |
| `vita` (*Vita*) | 12 | 24 px | **`10.51 ms/f`** (`10.42 ms/f`) | **`11.63 ms/f`** (`11.22 ms/f`) | **`4.19 ms`** | **0/12 frames** | Tracks heterochromia green/blue irises, hair sweep, cyan suit panels, and navy sleeves across the 3/4 turn. |

Key real-world algorithmic fixes preserved bit-for-bit across all 5 backends (originally validated across studio line-art stress tests and contributing `+0.42%` Macro-IoU on the 13-shot multi-frame benchmark):
1. **Tapered thin brush / hairline breaks (`cf_extract_ink`):** ridge-gated hysteresis ink continuity preserves tapered anime hair tips without bloating AA edges or triggering on paper grain.
2. **Cropped-shot canvas-border leaks (`cf_bridge_gaps_internal`):** outward-aligned canvas-border ray bridging (`out_dot >= 0.45`) seals bust/half-body torso hems cleanly against the frame margin.
3. **Micro-sliver confidence poisoning (`analyze_shot` & `propagate_labels`):** directed destination-coverage gating + quadratic dominant-vote sharpening suppresses false-positive uncertainty spikes from vanishing boil slivers.

## 5. Browser Studio Playwright QA, Export Validation & Independent Audit

Verified via `tests/playwright_studio_qa.py`, `packages/cel-fill-core/tests/core.test.ts` (10/10 tests), and `tests/test_exporters_and_krita.py`:
- **Desktop (`1280×900`) & Mobile (`390×844`, touch):** `wasm` backend active inside off-main-thread ES-module Web Worker (`web/worker.js`, `window.__celFillWorkerActive === true`), `0` console errors, `0` page errors, `0` failed requests, `0` overflowing elements (including readable untruncated demo titles, `jumpConfBtn`, non-overlapping CC0 credit/zoom pills, and viewport-clamped Light Puck popover at `390×844`), `≥40 px` mobile touch targets, drift-free `12 / 24 fps` `requestAnimationFrame` playback, dual (`t-1` cyan / `t+1` emerald) onion skin, interactive Invisible Gap-Barrier Pen (`B`) sealing wide `24 px` open breaks with zero uncolored slit and Undo/Clear/Gap-preservation, interactive 2D Light Puck + Auto Cel Shadows (`S`), Live Linked Style Palette recoloring (`<5 ms`), zoom/pan HUD, Escape & arrow-key menu focus restoration, and live PNG sequence upload verified.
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

Verified via `tests/test_v04_plugins_and_kage_sen.py` (`20/20` Python tests across the full suite) and `packages/cel-fill-core/tests/core.test.ts` (`10/10` TypeScript/WASM tests, with `tsconfig.tests.json` typechecking both `src/` and `tests/`), plus independent native host runs on **Krita 5.3.3** and **Blender 5.2.1 LTS**, CPU-only (`nice -n 10`):

- **5-Way Bit-Exact `Kage-Sen`, Empty-Merge & Shadow Parity (`0` pixel diffs):** Red (highlight), Blue/Cyan (1st shadow), and Green (2nd deep shadow) subtractive separation (`cf_extract_kage_sen`) with channel-gated 2-ring AA fringe removal (`kage_mask_flags`), black T-junction preservation, high-luminance cyan barrier sealing, fraction-gated majority-vote `kage_border_channels`, half-up `deriveAnimeShadeHex`, 2-pass `auto_seed_kage_regions`, Key-0 empty-merge recovery (`relocked_bg` + Phase 3B `2.2×` area-ratio guard), and IEEE float32-matched pure-Python cel shadows (`_py_compute_cel_shadow`) match identically (`0` pixel diffs; max confidence diff `0.0000001` across 12 full-res frames) across all 5 backends: Python/C99, **`41.6 KiB` (`42,550 B`) freestanding WASM-SIMD128** (`0` imports), Pure TypeScript, Standalone C99 (`ctypes`), and Standalone Pure Python stdlib. Gate 1 13-shot mean Macro-IoU remains **`0.9477`**.
- **Native Acceptance on *Ochy-Bala* `014` (Prepared, Closed Drawings — 12 Keys, Gap 8, Krita 5.3 & Blender 5.2):**
  - **Untouched (Key-0-only seeds + barriers):** `11/12` keys pass (`>= 99.0%` base, `<= 0.20%` spill) in both apps; only drawing `012` falls below `99%` (`98.8400%` Krita 5.3 / `98.6780%` Blender 5.2; Key-0-only oracle ceiling `98.9882%`), and `Check` flags both unpainted braid pockets on `012`.
  - **With one `Check`-prompted `#20222d` dab on `012` (`Lower only`, `Upper only`, or `Both`):** **`12/12` keys pass in all three corrected cases across both Krita 5.3 and Blender 5.2 (`72/72` corrected drawings passing)**. `Both` reaches `99.5312%` (Krita) / `99.3750%` (Blender) on `012`, worst spill across all keys is `0.1910%` / `0.1892%`, and keys `023–118` stay bit-identical to the untouched empty elbow reference (zero elbow flood).
  - **`Check` single-region stepping & honest precision caveat:** Across all 52 `Check` steps (`8 / 7 / 6 / 5` per host), each press highlights exactly one distinct flagged region (exact Krita selection masks; Blender `SpaceView3D` `POLYLINE_UNIFORM_COLOR` contour overlays `min IoU 0.936`, verified live in a Blender 5.2.1 LTS Metal GPU GUI viewport with `--debug-gpu` and zero Python/GPU errors). Solvable `>500 px` error recall is `100%` (excluding the Key-8 skirt where production paint departs from ink), while precision is `62.5%` (Krita) / `50.0%` (Blender) before edits and drops to `40%` / `20%` after fixing drawing `012` as true errors clear while 3–4 conservative flags remain. Do not make a blanket post-edit precision claim.
  - **Host health & packaging:**
    - **Krita 5.3 (`dist/krita-cel-fill-v0.4.0.zip`, `72.0 KB`):** Verified via Krita 5.3.3 `PluginImporter` and isolated live GUI runs; exits `0` on both window close and `File > Quit` with zero residual tile leaks or blue trace residue.
    - **Blender 5.2 (`dist/blender-cel-fill-v0.4.0.zip`, `92.3 KB`):** Verified via Blender 5.2.1 LTS `--command extension validate`, `package_install_files`, live Metal GPU GUI `SpaceView3D` `Check` overlay (`--debug-gpu`, `0` errors), automatic `768 -> 1200` `raster_long_edge` schema migration on saved files, `use_lights=False` color fidelity, and `520` opaque bottom-row (`y=1183`) pixels preserved at frame `000`.
- **Non-Gating Open-Ink Stress Test (*Ochy-Bala* `007`, Unprepared Open Boundaries):** Six exposures (`8, 12, 16, 21, 25, 29`) seeded from Key 0 only with no barriers or mid-shot paint score **`20.4896%` pixel-weighted base** and **`1` spill pixel out of `1,719,016` (`0.000058%`)** because open/missing outlines leave regions unenclosed (failing safe without bleeding). Release claims stay strictly scoped to prepared, closed drawings with artist review.
- **Known Limitations:** Empty-merge recovery restores empty air only when a merged region returns to its Key-0 empty shape (mid-shot air openings with no Key-0 counterpart are not auto-restored).

## 8. Unseen Real Hand-Drawn Multi-Studio Comparison vs External CPU Rivals (Zero ML)

To evaluate zero-ML `cel-fill` against real external open-source CPU flatting tools on genuine unseen production line art (native uncropped studio resolutions, zero GPU, zero ML weights), we ran a local multi-studio benchmark covering **`38` real hand-drawn frames across `11` scenes from `3` studios**:
- *Ochy-Bala Ep.1* (`7` scenes / `24f`, `1920×1080`–`1920×2300`, CC-BY 4.0)
- Blender Studio `greasepencil-bike.blend` (`5f`, `960×540`)
- Blender Studio `blender-4.3-splash.blend` (`3` scenes / `9f`, `768×768`)

Two `Ochy-Bala 011-2` scenes are non-lineart edge cases (`011_DQ` is a solid black silhouette; `011_NL` is a lineless horse body with ink only on the legs), and `ochy_007_MQ` was previously used for open-rough gap inspection. All three denominators are reported: **All 11 (`38f`)**, **Clean 9 ink-outlined (`32f`)**, and **Clean 8 Unseen ink-outlined (`28f`)** (plus `20f` unseen Key-0-only multi-frame propagation targets). Every rival receives the exact same sparse deepest-EDT interior foreground and border background seeds:
- **Krita 5.3.3 `ColorizeMask`** (LazyBrush / Smart Coloring, `useEdgeDetection=True`, `edgeDetectionSize=4.0`, `cleanUpAmount=0.7`).
- **`hepesu/LineFiller`** (TrappedBall default `r=3,2,1` and wide `r=8,4,2,1`).
- **Marker-Controlled Watershed (`cv2.watershed`)**, **Morphological Closing (`r=4` ~8 px, `r=12` ~24 px)**, and **Naive Flood (`gap=0`)**.

### Single-Frame Open-Gap Flatting (Native Studio Resolution, CPU-Only)

| Method | All 11 (`38f`) mIoU | Clean 9 (`32f`) mIoU | **Clean 8 Unseen (`28f`) mIoU** | **Unseen FG Acc** | **Unseen BG Spill** | **Unseen Unfilled** | Median CPU ms/f |
|---|---:|---:|---:|---:|---:|---:|---:|
| Naive Flood (`gap=0`) | 23.72% | 27.82% | 30.84% | 43.55% | 0.06% | 47.52% | 9.1 ms |
| Morph Close `r=4` (~8 px) | 32.42% | 35.67% | 38.72% | 48.43% | 0.06% | 45.35% | 14.9 ms |
| Morph Close `r=12` (~24 px) | 24.63% | 25.13% | 26.20% | 36.64% | 0.07% | 58.30% | 30.2 ms |
| Marker Watershed (`cv2`) | 31.13% | 32.60% | 34.18% | 72.37% | 26.06% | 1.46% | 79.7 ms |
| **Krita 5.3.3 Colorize Mask** | 43.07% | 46.02% | 48.55% | **75.96%** | **19.87%** | **3.08%** | **7,426 ms** (up to 70.0 s) |
| **`hepesu/LineFiller` Def** | 39.07% | 43.06% | 47.00% | 61.08% | 0.08% | 30.81% | 14,188 ms |
| **`hepesu/LineFiller` Wide** | 40.25% | 44.43% | 48.35% | 66.51% | 0.12% | 24.18% | 17,138 ms |
| **`cel-fill` (`gap=8`, zero ML)** | 41.39% | 45.73% | **50.02%** | 63.97% | **0.08%** | 27.00% | 82.2 ms\* |
| **`cel-fill` (`gap=24`, zero ML)** | **46.04%** | **49.80%** | **50.48%** | **69.82%** | **0.12%** | **19.09%** | **72.6 ms\*** |

*\*Median CPU times shown above were recorded on the pre-SIMD128 `v0.4.0 @ c6a3cfe` engine (`102×` faster than Krita 5.3.3 Colorize Mask and `195–236×` faster than `hepesu/LineFiller`). The bit-exact realtime SIMD128 C99/WASM engine produces `0` pixel diffs while cutting single-frame and shot analysis latency a further `~5–10×`.*

### Multi-Frame Propagation (Key-0 Seeds Only -> Frames `1..T-1`)

| Method | All 11 (`27f`) mIoU | Clean 9 (`23f`) mIoU | **Clean 8 Unseen (`20f`) mIoU** | **Unseen FG Acc** | **Unseen BG Spill** |
|---|---:|---:|---:|---:|---:|
| Watershed + DIS Flow | 20.63% | 23.18% | 21.64% | 54.06% | 22.21% |
| `hepesu/LineFiller` Wide + DIS Flow | 24.61% | 28.90% | 31.17% | 45.32% | 0.23% |
| **`cel-fill` (`gap=8`, zero ML)** | 27.12% | 31.84% | **34.55%** | 49.56% | **0.43%** |
| **`cel-fill` (`gap=24`, zero ML)** | **29.77%** | **34.88%** | **34.81%** | **53.32%** | **0.61%** |

### Per-Scene Single-Frame Breakdown (`FG mIoU %`)

| Scene (Res / Frames) | Naive | Krita CM (BG Spill) | `LineFiller` Wide | **`cel-fill` `g8`** | **`cel-fill` `g24`** |
|---|---:|---:|---:|---:|---:|
| `ochy_005_CK` (`1920×1080` / 4f) | 7.1 | 27.7 (59.6%) | 27.4 | 22.1 | **28.5** |
| `ochy_007_MQ` (`1920×2300` / 4f) | 6.7 | 28.3 (70.8%) | 17.0 | 15.7 | **45.0** |
| `ochy_010_DF` (`1920×1080` / 4f) | 8.0 | 51.2 (0.4%) | 50.6 | 52.7 | **54.9** |
| `ochy_013_DK` (`1920×1080` / 3f) | 61.1 | **79.3** (0.0%) | 77.4 | 79.2 | 77.7 |
| `ochy_014_HW` (`1920×1700` / 3f) | 23.5 | 34.7 (50.2%) | **48.7** | 46.2 | 46.2 |
| `gpbike` (`960×540` / 5f) | 45.4 | 68.4 (5.3%) | 61.2 | **69.3** | 64.8 |
| `splash43_fishjump` (`768×768` / 3f) | 46.2 | **67.2** (0.1%) | 55.3 | 57.4 | 57.4 |
| `splash43_treecutter` (`768×768` / 3f) | 14.1 | 14.4 (2.3%) | 15.0 | **18.8** | 18.7 |
| `splash43_conveyor` (`768×768` / 3f) | 47.2 | 38.3 (43.9%) | 48.9 | 50.1 | **52.1** |
| *`ochy_011_DQ` (silhouette)* / *`011_NL` (lineless)* | 0.0 / 3.7 | 11.5 / 43.2 | 0.6 / 35.4 | 2.1 / 34.4 | 2.8 / **49.2** |

**Key takeaway:** On unseen real studio line art, Krita 5.3.3 Colorize Mask achieves higher raw foreground fill on open silhouettes (`75.96%` FG Acc) at the cost of heavy background paper flooding (`19.87%` mean BG spill, reaching `50–71%` on open hems/shoulders), `7.4–70.0 s` latency, and no cross-frame propagation. `hepesu/LineFiller` avoids paper spill (`0.12%`) but runs `14–17 s/frame` and trails `cel-fill` on both single-frame unseen mIoU (`48.35%` vs `50.48%`) and Key-0 multi-frame propagation (`31.17%` vs `34.81%`). Zero-ML `cel-fill` fails safe (`0.08–0.12%` BG spill) while leading unseen mIoU and running orders of magnitude faster.

## 9. Host-Plugin Wrapper Acceleration (`Blender 5.2.1 GPv3` & `Krita 5.3.3`, 24-Frame *Sendagaya Shino* `CC0 1.0`)

Profiling the live host plugins on the 24-drawing *Sendagaya Shino* (`CC0 1.0`) anime sequence revealed that **98–99.7%** of wall time sat in pure-Python host wrapper loops (`_trace_mask_loops` full-canvas per-region scans, `flagged_loops_2d` per-region `bytearray` allocations, per-point Blender RNA attribute writes, and `standalone.py` Python pixel/kage-border/relock loops), not the C99 segmentation core.

Moving host-only wrapper kernels into `#ifndef __wasm__` C99 (`cf_kage_borders`, `cf_extract_seeds_bgra`, `cf_relock_object_pair`, `cf_render_flat_bgra_from_regions`, `cf_raster_polyline_rgba`, `cf_raster_compound_polys_rgba`, `cf_trace_region_loops_bbox`, `cf_loop_has_self_intersection` — keeping the freestanding WASM-SIMD128 binary **byte-for-byte unchanged at `42,550 B` / `41.55 KiB`**), wiring Blender 5.2 bulk `foreach_get` / `foreach_set` GPv3 attributes, and switching Krita reads to `pixelDataAtTime` + daemon C99 cache pre-warming delivers:

| Host / Workload (24-Frame *Sendagaya Shino* `CC0 1.0`, `GAP=3`, CPU-only `nice -n 10`) | Baseline (`4fb31be`) | **Accelerated** | **Speedup** | **Parity & Exit Health** |
|---|---:|---:|---:|---|
| **Blender 5.2.1 GPv3** (`RES=800`, 24f, `3,513` fill polygons) | `119.06 s` | **`2.36–2.75 s`** | **`43–50.5×`** | `0` raster byte diffs, `0` raw crack-area diffs, `extension validate` PASS, `rc=0` |
| **Blender 5.2.1 GPv3** (`RES=1200`, 24f, `3,736` fill polygons) | `~260 s` | **`3.78 s`** | **`~68×`** | Exact bulk `foreach_get`/`foreach_set` GPv3 parity (`max_pt_diff = 0.0`) |
| **Krita 5.3.3 GUI** (`960×720`, 24f + `Cel Fill Clean Line Art`, installed ZIP) | `10.5–14.5 s` | **`1.67 s` first-click / `1.30 s` warm** | **`8.1–11.2×` warm (`8.7×` 1st-click vs `14.5 s`)** | **`0` byte diffs across 132.7M bytes** (`flats` + `clean_ink`, `SHA256 5f888325b1dc6f3a`), `rc=0` |
| **Krita 5.3.3 GUI** (live 24-frame linked-palette swatch recolor) | `~4.8 s` | **`0.23 s`** | **`~21×`** | Fused `cf_render_flat_bgra_from_regions` + per-frame `setCurrentTime` + `waitForDone` |
| **Standalone C99 Engine** (`960×720`, 24f full solve + render, headless) | `8.44 s` | **`0.66 s`** | **`12.9×`** | `0` byte diffs vs `4fb31be` (`SHA256 5f888325b1dc6f3a` exact match) |
