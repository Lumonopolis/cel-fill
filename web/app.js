import { mountPots, mountGauge, mountBall } from "./paint.js";
import {
  analyzeShot,
  computeCelShadow,
  exportColorMattesZip,
  exportFlatPngSequenceZip,
  exportLayeredOra,
  exportLayeredPsd,
  exportPsdSequenceZip,
  exportSpritesheetBundle,
  getActiveBackend,
  hexToRgb,
  initWasm,
  propagateLabels,
  rasterizeBarrierStrokes,
  updateFrameInShot,
} from "./vendor/cel-fill-core/index.js";

const LOW_CONF_THRESH = 0.12;
const MIN_TRIAGE_AREA = 350;
const MAX_SHADOW_CACHE_ENTRIES = 24;

const DEFAULT_UPLOAD_PALETTE = [
  { id: 1, name: "Color 1", hex: "#2d3559" },
  { id: 2, name: "Color 2", hex: "#fde2cf" },
  { id: 3, name: "Color 3", hex: "#34699a" },
  { id: 4, name: "Color 4", hex: "#d94552" },
  { id: 5, name: "Color 5", hex: "#eb9c2d" },
  { id: 6, name: "Color 6", hex: "#388c6e" },
  { id: 7, name: "Color 7", hex: "#f4efe4" },
  { id: 8, name: "Color 8", hex: "#6d598a" },
];

const els = Object.fromEntries(Array.from(document.querySelectorAll("[id]"), el => [el.id, el]));
els.canvas = els.celCanvas;
const exportsList = document.querySelectorAll("[data-export]");
const tintButtons = document.querySelectorAll("[data-shadow-tint]");
const ctx = els.canvas.getContext("2d", { willReadFrequently: false });

const state = {
  demos: [],
  activeDemo: null,
  shotName: "shot",
  width: 768,
  height: 480,
  lineGrays: [],
  gapPx: 8,
  fps: 12,
  tool: "paint", // "paint" | "barrier"
  barriers: new Map(), // Map<frameIdx, Array<{ points: Array<[number, number]> }>>
  activeBarrierStroke: null,
  barrierPointerId: null,
  celShadow: {
    enabled: false,
    lightX: -Math.SQRT1_2,
    lightY: -Math.SQRT1_2,
    widthPx: 12,
    softness: 0.15,
    opacity: 0.42,
    tintHex: "#584c7a",
  },
  palette: [],
  defaultPalette: [],
  paletteRev: 0,
  resultRev: 0,
  swatchRgbMap: new Map(),
  activeSwatchId: 1,
  recolorDragActive: null,
  cache: null,
  result: null,
  anchors: [],
  edits: new Map(),
  undoStack: [],
  redoStack: [],
  currentFrame: 0,

  showOnion: false,
  showConf: false,
  velvet: false,
  playing: false,
  playRafId: 0,
  playLastTs: 0,
  playAccumMs: 0,
  zoom: 1,
  panX: 0,
  panY: 0,
  exportBusy: false,
  loadToken: 0,
  shotToken: 0,
  workerActive: false,
  lastRippleMs: 0,
  lastRecolorMs: 0,
  lastAnalyzeMsPerFrame: 0,
  lastBarrierUpdateMs: 0,
  lastShadowMs: 0,
};

// Off-main-thread WASM Web Worker RPC bridge + serialized barrier-update queue
let workerInst = null;
let workerNextId = 1;
const workerPending = new Map();
let barrierQueue = Promise.resolve();

function teardownWorker() {
  state.workerActive = false;
  window.__celFillWorkerActive = false;
  for (const [, p] of workerPending) {
    const err = new Error("Worker terminated");
    err.name = "WorkerCrashError";
    p.reject(err);
  }
  workerPending.clear();
  if (workerInst) {
    try {
      workerInst.terminate();
    } catch (_) {
      // ignore
    }
    workerInst = null;
  }
}

function workerCall(payload, transfer = []) {
  if (!workerInst) {
    const err = new Error("Worker unavailable");
    err.name = "WorkerCrashError";
    return Promise.reject(err);
  }
  return new Promise((resolve, reject) => {
    const id = workerNextId++;
    workerPending.set(id, { resolve, reject });
    workerInst.postMessage({ ...payload, id }, transfer);
  });
}

async function initWorkerBridge() {
  if (typeof Worker === "undefined") {
    state.workerActive = false;
    window.__celFillWorkerActive = false;
    return false;
  }
  try {
    workerInst = new Worker("./worker.js", { type: "module" });
    workerInst.onmessage = (ev) => {
      const msg = ev.data;
      if (!msg || typeof msg !== "object") return;
      const p = workerPending.get(msg.id);
      if (!p) return;
      workerPending.delete(msg.id);
      if (msg.type === "error") {
        const err = new Error(msg.message || "Worker error");
        err.name = msg.name || "Error";
        p.reject(err);
      } else {
        p.resolve(msg);
      }
    };
    workerInst.onerror = (err) => {
      console.warn("cel-fill Web Worker error; using main-thread WASM:", err?.message || err);
      teardownWorker();
    };
    const res = await workerCall({ type: "init" });
    state.workerActive = true;
    window.__celFillWorkerActive = true;
    return res.backend === "wasm";
  } catch (err) {
    console.warn("cel-fill Web Worker unavailable; using main-thread WASM:", err);
    teardownWorker();
    return false;
  }
}

function isDeterministicCoreError(err) {
  return err && (err.name === "RangeError" || err.name === "TypeError");
}

function sanitizeFilename(name) {
  const cleaned = String(name || "")
    .replace(/[<>:"/\\|?*\x00-\x1f]+/g, "_")
    .replace(/^\.+/, "")
    .trim();
  return cleaned || "cel-fill";
}

function isSafeHttpUrl(raw) {
  try {
    const u = new URL(String(raw || ""), window.location.href);
    return u.protocol === "https:" || u.protocol === "http:";
  } catch (_) {
    return false;
  }
}

let messageTimer;
let openRegion = false;
function message(text) {
  clearTimeout(messageTimer);
  els.message.textContent = text;
  if (text && !openRegion && !els.stage.classList.contains("dragging")) {
    messageTimer = window.setTimeout(() => { els.message.textContent = ""; }, 2500);
  }
}

function warnOpenRegion(enabled) {
  openRegion = enabled;
  els.stage.classList.toggle("warning", enabled);
  updateStatsGlobal();
  message(enabled ? "OPEN REGION · SEAL THE GAP" : "");
  renderCanvas();
}

function cloneAnchors(anchors) {
  return anchors.map((a) => ({ ...a }));
}

function clonePalette(pal) {
  return pal.map((s) => ({ ...s }));
}

function cloneBarriers(barriers) {
  const out = new Map();
  for (const [f, strokes] of barriers) {
    if (strokes.length === 0) continue;
    out.set(
      f,
      strokes.map((st) => ({ points: st.points.map(([x, y]) => [x, y]) }))
    );
  }
  return out;
}

function barriersFrameEqual(a, b) {
  const sa = a || [];
  const sb = b || [];
  if (sa.length !== sb.length) return false;
  for (let i = 0; i < sa.length; i++) {
    const pa = sa[i].points;
    const pb = sb[i].points;
    if (pa.length !== pb.length) return false;
    for (let j = 0; j < pa.length; j++) {
      if (pa[j][0] !== pb[j][0] || pa[j][1] !== pb[j][1]) return false;
    }
  }
  return true;
}

function changedBarrierFrames(mapA, mapB) {
  const keys = new Set([...mapA.keys(), ...mapB.keys()]);
  const diff = [];
  for (const k of keys) {
    if (!barriersFrameEqual(mapA.get(k), mapB.get(k))) diff.push(k);
  }
  return diff;
}

function captureHistorySnapshot() {
  return {
    anchors: cloneAnchors(state.anchors),
    palette: clonePalette(state.palette),
    barriers: cloneBarriers(state.barriers),
  };
}

function normalizeHex6(raw) {
  const s = String(raw || "").trim().toLowerCase();
  if (/^#[0-9a-f]{6}$/.test(s)) return s;
  if (/^#[0-9a-f]{3}$/.test(s)) {
    return `#${s[1]}${s[1]}${s[2]}${s[2]}${s[3]}${s[3]}`;
  }
  return null;
}

function anchorsEqual(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (a[i].frame !== b[i].frame || a[i].x !== b[i].x || a[i].y !== b[i].y || a[i].label !== b[i].label) {
      return false;
    }
  }
  return true;
}

function isPaletteModified() {
  const defById = new Map(state.defaultPalette.map((s) => [s.id, normalizeHex6(s.hex) || s.hex.toLowerCase()]));
  for (const sw of state.palette) {
    const defHex = defById.get(sw.id);
    if (defHex !== undefined && (normalizeHex6(sw.hex) || sw.hex.toLowerCase()) !== defHex) {
      return true;
    }
  }
  return false;
}

function getCelShadowOptions() {
  if (!state.celShadow.enabled) return null;
  return {
    enabled: true,
    lightX: state.celShadow.lightX,
    lightY: state.celShadow.lightY,
    widthPx: state.celShadow.widthPx,
    softness: state.celShadow.softness,
    opacity: state.celShadow.opacity,
    tintHex: state.celShadow.tintHex,
  };
}

function countAllBarriers() {
  let tot = 0;
  for (const [, st] of state.barriers) tot += st.length;
  return tot;
}

function cancelActiveBarrier() {
  state.activeBarrierStroke = null;
  state.barrierPointerId = null;
}

function syncToolUI() {
  const isBar = state.tool === "barrier";
  els.toolPaintBtn.setAttribute("aria-checked", String(!isBar));
  els.toolBarrierBtn.setAttribute("aria-checked", String(isBar));
  els.brush.classList.toggle("marker", isBar);
  els.canvas.classList.toggle("barrier-mode", isBar);
  const frameBars = state.barriers.get(state.currentFrame)?.length ?? 0;
  els.clearBarriersBtn.hidden = frameBars === 0;
}

function setTool(nextTool) {
  cancelActiveBarrier();
  state.tool = nextTool === "barrier" ? "barrier" : "paint";

  syncToolUI();
  updateStatsGlobal();
  renderCanvas();
}

function syncStyleColorUI() {
  drawPots(state.palette, state.activeSwatchId);
  els.resetPaletteBtn.hidden = !isPaletteModified();
  const color = state.palette.find(s => s.id === state.activeSwatchId);
  els.brush.style.setProperty("--paint", color?.hex || "#fff");
}

function updateActiveSwatchUI() {
  state.recolorDragActive = null;
  syncStyleColorUI();
  updateStatsGlobal();
}

function selectActiveSwatch(nextId, keepTool = false) {
  if (!keepTool && state.tool === "barrier") setTool("paint");
  if (state.activeSwatchId === nextId) {
    state.recolorDragActive = null;
    return;
  }
  state.activeSwatchId = nextId;
  updateActiveSwatchUI();
}

function updateStatsGlobal() {
  if (!state.cache) return;
  window.__celFillStats = {
    activeSwatchId: state.activeSwatchId,
    shotName: state.shotName,
    resultRev: state.resultRev,
    lightAngle: lightAngle(),
    gapPx: state.gapPx,
    zoom: state.zoom,
    shadowWidth: state.celShadow.widthPx,
    shadowDepth: Math.round(state.celShadow.opacity * 100),
    openRegion,
    backend: getActiveBackend().name,
    workerActive: state.workerActive,
    analyzeMsPerFrame: Number(state.lastAnalyzeMsPerFrame.toFixed(2)),
    rippleMs: Number(state.lastRippleMs.toFixed(2)),
    recolorMs: Number(state.lastRecolorMs.toFixed(2)),
    barrierUpdateMs: Number(state.lastBarrierUpdateMs.toFixed(2)),
    shadowMs: Number(state.lastShadowMs.toFixed(2)),
    celShadowEnabled: state.celShadow.enabled,
    tool: state.tool,
    barrierCount: countAllBarriers(),
    paletteRev: state.paletteRev,
    currentFrame: state.currentFrame,
    fps: state.fps,
    playing: state.playing,
    frames: state.cache.frames.length,
    width: state.width,
    height: state.height,
    uncertainFrames: findUncertainFrames().length,
  };
}

function applyLinkedPaletteColor(swatchId, nextHex, isCommit = false) {
  const normalized = normalizeHex6(nextHex);
  if (!normalized) return;
  const sw = state.palette.find((s) => s.id === swatchId);
  if (!sw) return;
  const curHex = normalizeHex6(sw.hex) || sw.hex.toLowerCase();

  if (state.recolorDragActive && state.recolorDragActive.swatchId !== swatchId) {
    state.recolorDragActive = null;
  }

  if (curHex !== normalized) {
    if (!state.recolorDragActive) {
      pushUndoSnapshot();
      state.recolorDragActive = { swatchId, origHex: curHex };
    }
    const t0 = performance.now();
    sw.hex = normalized;
    state.paletteRev++;
    rebuildSwatchRgbMap();
    invalidateFrameRenderCache();
    syncStyleColorUI();
    renderTimeline();
    renderCanvas();
    state.lastRecolorMs = performance.now() - t0;
    updateStatsGlobal();
  }

  if (isCommit) {
    const active = state.recolorDragActive;
    state.recolorDragActive = null;
    if (active && active.swatchId === swatchId) {
      if ((normalizeHex6(sw.hex) || sw.hex.toLowerCase()) === active.origHex) {
        state.undoStack.pop();
        syncHistoryButtons();
      } else {
        const nFrames = state.cache ? state.cache.frames.length : 0;
        message(`Linked "${sw.name}" → ${sw.hex} (${frameCount(nFrames)} · ${state.lastRecolorMs.toFixed(1)} ms)`);
      }
    }
  }
}

function rebuildSwatchRgbMap() {
  const m = new Map();
  for (const sw of state.palette) m.set(sw.id, hexToRgb(sw.hex));
  state.swatchRgbMap = m;
}

function projectAnchorsToEdits() {
  const edits = new Map();
  if (!state.cache) return edits;
  const W = state.width;
  const H = state.height;
  const T = state.cache.frames.length;
  for (const a of state.anchors) {
    if (a.frame < 0 || a.frame >= T) continue;
    const x = Math.max(0, Math.min(W - 1, a.x | 0));
    const y = Math.max(0, Math.min(H - 1, a.y | 0));
    const rid = state.cache.frames[a.frame].regionMap[y * W + x];
    if (rid <= 0) continue;
    let fm = edits.get(a.frame);
    if (!fm) {
      fm = new Map();
      edits.set(a.frame, fm);
    }
    fm.set(rid, a.label);
  }
  return edits;
}

function isRegionUncertain(frame, r, conf) {
  return frame.regions[r].area >= MIN_TRIAGE_AREA && conf[r] < LOW_CONF_THRESH;
}

function findUncertainFrames() {
  if (!state.result || !state.cache) return [];
  const scored = [];
  for (let t = 0; t < state.result.regionConf.length; t++) {
    const frame = state.cache.frames[t];
    const conf = state.result.regionConf[t];
    let uncArea = 0;
    for (let r = 1; r < conf.length; r++) {
      if (isRegionUncertain(frame, r, conf)) {
        uncArea += frame.regions[r].area;
      }
    }
    if (uncArea > 0) scored.push({ t, uncArea });
  }
  return scored;
}

// Per-frame cel-shadow LRU cache (capped at MAX_SHADOW_CACHE_ENTRIES frames)
let shadowCacheKey = "";
const shadowAlphaCache = new Map();

function getFrameShadowAlpha(t) {
  if (!state.celShadow.enabled || !state.result || !state.cache) return null;
  const cs = state.celShadow;
  const key = `${state.resultRev}|${cs.lightX.toFixed(4)}|${cs.lightY.toFixed(4)}|${cs.widthPx}|${cs.softness}`;
  if (shadowCacheKey !== key) {
    shadowAlphaCache.clear();
    shadowCacheKey = key;
  }
  let sh = shadowAlphaCache.get(t);
  if (sh) {
    shadowAlphaCache.delete(t);
    shadowAlphaCache.set(t, sh);
    return sh;
  }
  const t0 = performance.now();
  const lbl = state.result.renderFrame(t);
  sh = computeCelShadow(lbl, state.width, state.height, {
    lightX: cs.lightX,
    lightY: cs.lightY,
    widthPx: cs.widthPx,
    softness: cs.softness,
  });
  state.lastShadowMs = performance.now() - t0;
  shadowAlphaCache.set(t, sh);
  if (shadowAlphaCache.size > MAX_SHADOW_CACHE_ENTRIES) {
    const oldestKey = shadowAlphaCache.keys().next().value;
    if (oldestKey !== undefined) shadowAlphaCache.delete(oldestKey);
  }
  return sh;
}

let baseFrameKey = "";
let basePixels = null;
let imgDataCache = null;

function invalidateFrameRenderCache() {
  baseFrameKey = "";
}

function syncTransportButtons() {
  const singleFrame = !state.cache || state.cache.frames.length <= 1;
  els.playBtn.disabled = singleFrame;
  els.prevBtn.disabled = singleFrame;
  els.nextBtn.disabled = singleFrame;
}

function runPropagation() {
  if (!state.cache) return;
  state.edits = projectAnchorsToEdits();
  const t0 = performance.now();
  state.result = propagateLabels(state.cache, state.edits);
  state.lastRippleMs = performance.now() - t0;
  state.resultRev++;
  shadowAlphaCache.clear();
  invalidateFrameRenderCache();
  updateConfidenceJump();
  syncToolUI();
  syncTransportButtons();
  renderTimeline();
  renderCanvas();
  updateStatsGlobal();
}

function updateConfidenceJump() {
  const unc = findUncertainFrames();
  if (unc.length > 0) {
    els.jumpConfBtn.hidden = false;
    els.jumpConfText.textContent = String(unc.length);
    els.jumpConfBtn.title = `Jump to next uncertain frame (${unc.length} to check)`;
  } else {
    els.jumpConfBtn.hidden = true;
  }
}

const drawPots = mountPots(els.paletteRow, {
  select: selectActiveSwatch,
  remix: applyLinkedPaletteColor,
  add: () => els.newColor.click(),
});

const drawGap = mountGauge(els.gapSlider, {
  label: "Gap", kind: "gap", min: 0, max: 30,
  change(value, commit) {
    state.gapPx = value;
    drawGap(value);
    if (commit) void analyzeCurrentSequence()
      .then(applied => { if (applied) message("Gap " + value + " px"); })
      .catch(err => message("Analysis failed · " + err.message));
  },
});

const drawWidth = mountGauge(els.shadowWidthSlider, {
  label: "Width", kind: "width", min: 4, max: 28,
  change(value) { state.celShadow.widthPx = value; enableShadow(); },
});
const drawDepth = mountGauge(els.shadowOpacitySlider, {
  label: "Depth", kind: "depth", min: 15, max: 75,
  change(value) { state.celShadow.opacity = value / 100; enableShadow(); },
});
const drawBall = mountBall(els.lightPuck, angle => {
  const radians = angle * Math.PI / 180;
  state.celShadow.lightX = Math.cos(radians);
  state.celShadow.lightY = Math.sin(radians);
  enableShadow();
});

function lightAngle() {
  return Math.round(Math.atan2(state.celShadow.lightY, state.celShadow.lightX) * 180 / Math.PI);
}

function syncShadowUI() {
  const cs = state.celShadow;
  els.shadowEnabledBtn.setAttribute("aria-pressed", String(cs.enabled));
  els.shadowOffBtn.setAttribute("aria-pressed", String(!cs.enabled));
  for (const button of tintButtons) {
    button.setAttribute("aria-checked", String(button.dataset.shadowTint === cs.tintHex));
  }
  drawWidth(cs.widthPx);
  drawDepth(Math.round(cs.opacity * 100));
  drawBall(lightAngle(), cs.tintHex, cs.opacity, cs.widthPx);
}

function enableShadow() {
  state.celShadow.enabled = true;
  syncShadowUI();
  scheduleShadowRender();
}

let shadowRenderRaf = 0;
function scheduleShadowRender() {
  if (shadowRenderRaf) return;
  shadowRenderRaf = window.requestAnimationFrame(() => {
    shadowRenderRaf = 0;
    invalidateFrameRenderCache();
    renderCanvas();
    updateStatsGlobal();
  });
}

function toggleCelShadow(forceState) {
  state.celShadow.enabled = typeof forceState === "boolean" ? forceState : !state.celShadow.enabled;
  syncShadowUI();
  invalidateFrameRenderCache();
  renderCanvas();
  updateStatsGlobal();
}

function renderPalette() {
  rebuildSwatchRgbMap();
  syncStyleColorUI();
}

function drawFlat(canvas, t) {
  const {width, height, cache, result, swatchRgbMap} = state;
  const {regionMap, inkAlpha} = cache.frames[t];
  const labels = result.regionLabels[t];
  const w = canvas.width, h = canvas.height;
  const g = canvas.getContext("2d");
  const image = g.createImageData(w,h);
  const pixels = image.data;
  for (let y = 0; y < h; ++y) {
    const row = Math.floor((y + .5) * height / h) * width;
    for (let x = 0; x < w; ++x) {
      const idx = row + Math.floor((x + .5) * width / w);
      const swatch = swatchRgbMap.get(labels[regionMap[idx]]);
      const alpha = inkAlpha[idx] / 255;
      const off = (y*w + x)*4;
      for (let k = 0; k < 3; k++) pixels[off+k] = (swatch?.[k] ?? 255) * (1-alpha);
      pixels[off+3] = 255;
    }
  }
  g.putImageData(image,0,0);
}

let thumbnailKey;
function renderTimeline() {
  if (!state.cache || !state.result) return;
  const strip = els.framesStrip;
  const count = state.cache.frames.length;
  const key = state.resultRev + "/" + state.paletteRev;
  els.frameNumber.textContent = state.currentFrame + 1;
  const file = state.filenames?.[state.currentFrame];
  if (file) els.filename.textContent = els.filename.title = file;
  if (strip.childElementCount !== count) {
    strip.replaceChildren();
    for (let t = 0; t < count; ++t) {
      const button = document.createElement("button");
      button.className = "frame";
      button.setAttribute("role", "tab");
      button.dataset.frame = t;
      const thumb = document.createElement("canvas");
      const marker = document.createElement("span");
      marker.className = "mk";
      marker.textContent = t + 1;
      button.append(thumb, marker);
      button.addEventListener("click", () => { stopPlayback(); setFrame(t); });
      strip.append(button);
    }
  }
  const check = new Set(findUncertainFrames().map(u => u.t));
  for (let t = 0; t < count; ++t) {
    const button = strip.children[t];
    button.setAttribute("aria-selected", String(t === state.currentFrame));
    button.tabIndex = t === state.currentFrame ? 0 : -1;
    if (key === thumbnailKey) continue;
    button.classList.toggle("low-conf", check.has(t));
    button.setAttribute("aria-label", "Frame " + (t + 1) + (check.has(t) ? ", to check" : ""));
    const thumb = button.firstElementChild;
    const scale = Math.min(160/state.width, 108/state.height);
    thumb.width = Math.max(1, Math.round(state.width * scale));
    thumb.height = Math.max(1, Math.round(state.height * scale));
    drawFlat(thumb,t);
  }
  thumbnailKey = key;
}

function rebuildBaseFramePixels(t) {
  const W = state.width;
  const H = state.height;
  const N = W * H;
  if (!basePixels || basePixels.length !== N * 4) {
    basePixels = new Uint8ClampedArray(N * 4);
  }
  const T = state.cache.frames.length;
  const frame = state.cache.frames[t];
  const rm = frame.regionMap;
  const ink = frame.inkAlpha;
  const rLabels = state.result.regionLabels[t];
  const rConf = state.result.regionConf[t];
  const pal = state.swatchRgbMap;
  const prevInk = state.showOnion && t > 0 ? state.cache.frames[t - 1].inkAlpha : null;
  const nextInk = state.showOnion && t + 1 < T ? state.cache.frames[t + 1].inkAlpha : null;
  const showConf = state.showConf;
  const velvet = state.velvet;

  const shAlpha = getFrameShadowAlpha(t);
  const shOp = state.celShadow.opacity;
  const [tr, tg, tb] = shAlpha ? hexToRgb(state.celShadow.tintHex) : [0, 0, 0];

  for (let i = 0; i < N; i++) {
    const rid = rm[i];
    const lbl = rLabels[rid];
    const ia = ink[i];
    const off = i << 2;

    let r = 255;
    let g = 255;
    let b = 255;
    let alpha = 255;

    const rgb = lbl > 0 ? pal.get(lbl) : undefined;
    if (rgb) {
      r = rgb[0];
      g = rgb[1];
      b = rgb[2];
      if (shAlpha && shAlpha[i] > 0 && shOp > 0) {
        const m = (shAlpha[i] / 255) * shOp;
        const invM = 1 - m;
        r = Math.floor(r * invM + ((r * tr) / 255) * m + 0.5);
        g = Math.floor(g * invM + ((g * tg) / 255) * m + 0.5);
        b = Math.floor(b * invM + ((b * tb) / 255) * m + 0.5);
      }
    } else if (velvet) {
      alpha = 0;
    }

    if (showConf && rid > 0 && frame.regions[rid].area >= MIN_TRIAGE_AREA && rConf[rid] < LOW_CONF_THRESH) {
      const tint = Math.min(0.68, 0.42 + (LOW_CONF_THRESH - rConf[rid]) * 2.0);
      r = Math.round(r * (1 - tint) + 216 * tint);
      g = Math.round(g * (1 - tint) + 52 * tint);
      b = Math.round(b * (1 - tint) + 42 * tint);
      alpha = 255;
    }

    // Dual animator onion skin: previous frame cyan-blue (#3b82f6), next frame mint-emerald (#10b981)
    if (prevInk && prevInk[i] > 28) {
      const oa = (prevInk[i] / 255) * 0.3;
      if (alpha === 0) {
        r = 59;
        g = 130;
        b = 246;
        alpha = Math.round(oa * 255);
      } else {
        r = Math.round(r * (1 - oa) + 59 * oa);
        g = Math.round(g * (1 - oa) + 130 * oa);
        b = Math.round(b * (1 - oa) + 246 * oa);
      }
    }
    if (nextInk && nextInk[i] > 28) {
      const oa = (nextInk[i] / 255) * 0.24;
      if (alpha === 0) {
        r = 16;
        g = 185;
        b = 129;
        alpha = Math.round(oa * 255);
      } else {
        r = Math.round(r * (1 - oa) + 16 * oa);
        g = Math.round(g * (1 - oa) + 185 * oa);
        b = Math.round(b * (1 - oa) + 129 * oa);
      }
    }

    if (ia > 0) {
      const a = ia / 255;
      if (alpha === 0) {
        r = 18;
        g = 18;
        b = 24;
        alpha = ia;
      } else {
        const inv = 1 - a;
        r = Math.floor(r * inv + 18 * a + 0.5);
        g = Math.floor(g * inv + 18 * a + 0.5);
        b = Math.floor(b * inv + 24 * a + 0.5);
      }
    }

    basePixels[off] = r;
    basePixels[off + 1] = g;
    basePixels[off + 2] = b;
    basePixels[off + 3] = alpha;
  }
}

function drawBarrierGuides(t) {
  if (state.playing) return;
  const saved = state.barriers.get(t) || [];
  const active = state.activeBarrierStroke;
  if (saved.length === 0 && !active) return;

  const isBarTool = state.tool === "barrier";
  ctx.save();
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  const drawPoly = (pts, live) => {
    if (!pts || pts.length === 0) return;
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    if (pts.length === 1) {
      ctx.lineTo(pts[0][0] + 0.5, pts[0][1] + 0.5);
    } else {
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);

    }
    ctx.setLineDash([0.5, 5]);
    ctx.strokeStyle = "#d8342a";
    ctx.globalAlpha = live || isBarTool ? 1 : .68;
    ctx.lineWidth = live ? 3 : 2;
    ctx.stroke();
  };

  for (const st of saved) drawPoly(st.points, false);
  if (active) drawPoly(active, true);
  ctx.restore();
}

function renderCanvas() {
  if (!state.cache || !state.result) return;
  const t = state.currentFrame;
  if (t < 0 || t >= state.cache.frames.length) return;
  const W = state.width;
  const H = state.height;
  if (els.canvas.width !== W || els.canvas.height !== H) {
    els.canvas.width = W;
    els.canvas.height = H;
    els.canvasFrame.style.setProperty("--canvas-ar", `${W} / ${H}`);
    imgDataCache = ctx.createImageData(W, H);
    invalidateFrameRenderCache();
  }
  if (!imgDataCache) imgDataCache = ctx.createImageData(W, H);

  const cs = state.celShadow;
  const shKey = cs.enabled
    ? `1|${cs.lightX.toFixed(4)}|${cs.lightY.toFixed(4)}|${cs.widthPx}|${cs.opacity.toFixed(3)}|${cs.tintHex}`
    : "0";
  const key = `${t}|${state.resultRev}|${state.showOnion}|${state.showConf}|${state.velvet}|${state.palette.length}|${state.paletteRev}|${shKey}`;
  if (baseFrameKey !== key) {
    rebuildBaseFramePixels(t);
    baseFrameKey = key;
  }

  const data = imgDataCache.data;
  data.set(basePixels);

  const frame = state.cache.frames[t];
  if (openRegion && !state.playing) {
    for (let i = 0; i < frame.regionMap.length; i++) {
      if (frame.regionMap[i] !== 0 || frame.inkAlpha[i] > 30 || (i%W + Math.floor(i/W))%10 >= 3) continue;
      const off = i*4;
      const base = data[off+3] / 255 * .65;
      const alpha = base + .35;
      data[off] = (data[off]*base + 216*.35)/alpha;
      data[off+1] = (data[off+1]*base + 52*.35)/alpha;
      data[off+2] = (data[off+2]*base + 42*.35)/alpha;
      data[off+3] = 255*alpha;
    }
  }
  ctx.putImageData(imgDataCache, 0, 0);
  drawBarrierGuides(t);

  if (state.showConf) {
    const rConf = state.result.regionConf[t];
    let worstR = -1;
    let worstScore = 0;
    for (let r = 1; r < rConf.length; r++) {
      const area = frame.regions[r].area;
      if (area < MIN_TRIAGE_AREA || rConf[r] >= LOW_CONF_THRESH) continue;
      const sc = area * (LOW_CONF_THRESH - rConf[r]);
      if (sc > worstScore) {
        worstScore = sc;
        worstR = r;
      }
    }
    if (worstR > 0) {
      const reg = frame.regions[worstR];
      ctx.save();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 4.5;
      ctx.beginPath();
      ctx.arc(reg.cx, reg.cy, 20, 0, Math.PI * 2);
      ctx.stroke();
      ctx.strokeStyle = "#d8342a";
      ctx.lineWidth = 2.5;
      ctx.setLineDash([6, 4]);
      ctx.beginPath();
      ctx.arc(reg.cx, reg.cy, 20, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
  }
}

function applyZoomTransform() {
  if (state.zoom <= 1.001) {
    state.zoom = 1;
    state.panX = 0;
    state.panY = 0;
  }
  els.canvasFrame.style.transform = `translate(${state.panX}px, ${state.panY}px) scale(${state.zoom})`;
  els.zoomResetBtn.textContent = `${Math.round(state.zoom * 100)}%`;
  els.canvasFrame.classList.toggle("pannable", state.zoom > 1);
  updateStatsGlobal();
}

function setZoom(nextZoom) {
  state.zoom = Math.max(1, Math.min(4, Number(nextZoom.toFixed(2))));
  applyZoomTransform();
}

function setFrame(t) {
  if (!state.cache) return;
  cancelActiveBarrier();
  const T = state.cache.frames.length;
  state.currentFrame = ((t % T) + T) % T;

  syncToolUI();
  renderTimeline();
  renderCanvas();
  updateStatsGlobal();
  const strip = els.framesStrip;
  const tab = strip.children[state.currentFrame];
  if (!tab) return;
  if (strip.scrollWidth > strip.clientWidth) {
    const left = tab.offsetLeft;
    strip.scrollLeft = Math.max(left + tab.offsetWidth - strip.clientWidth, Math.min(left, strip.scrollLeft));
  }
  if (strip.scrollHeight > strip.clientHeight) {
    const top = tab.offsetTop;
    strip.scrollTop = Math.max(top + tab.offsetHeight + 4 - strip.clientHeight, Math.min(top - 12, strip.scrollTop));
  }
  if (!state.playing && strip.contains(document.activeElement)) tab.focus({ preventScroll: true });
}

function syncHistoryButtons() {
  const noUndo = state.undoStack.length === 0;
  const noRedo = state.redoStack.length === 0;
  els.undoBtn.disabled = noUndo;

  els.redoBtn.disabled = noRedo;

}

function pushUndoSnapshot() {
  state.undoStack.push(captureHistorySnapshot());
  if (state.undoStack.length > 50) state.undoStack.shift();
  state.redoStack = [];
  syncHistoryButtons();
}

/** Exact object-fit: contain rendered content rect so portrait/tall images map 1:1. */
function getCanvasContentRect() {
  const rect = els.canvas.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0 || state.width <= 0 || state.height <= 0) return null;
  const boxAr = rect.width / rect.height;
  const imgAr = state.width / state.height;
  let drawW = rect.width;
  let drawH = rect.height;
  let offX = 0;
  let offY = 0;
  if (boxAr > imgAr) {
    drawW = rect.height * imgAr;
    offX = (rect.width - drawW) * 0.5;
  } else if (boxAr < imgAr) {
    drawH = rect.width / imgAr;
    offY = (rect.height - drawH) * 0.5;
  }
  return { left: rect.left + offX, top: rect.top + offY, width: drawW, height: drawH };
}

function clientToCanvasXY(clientX, clientY, clamp = true) {
  const cr = getCanvasContentRect();
  if (!cr || cr.width <= 0 || cr.height <= 0) return null;
  const fx = ((clientX - cr.left) / cr.width) * state.width;
  const fy = ((clientY - cr.top) / cr.height) * state.height;
  if (!Number.isFinite(fx) || !Number.isFinite(fy)) return null;
  const x = Math.floor(fx);
  const y = Math.floor(fy);
  if (!clamp && (x < 0 || x >= state.width || y < 0 || y >= state.height)) return null;
  return [Math.max(0, Math.min(state.width - 1, x)), Math.max(0, Math.min(state.height - 1, y))];
}

function paintAtCanvasPoint(clientX, clientY, eyedropper = false) {
  if (!state.cache || !state.result) return;
  state.recolorDragActive = null;
  const pt = clientToCanvasXY(clientX, clientY, false);
  if (!pt) return;
  const [x, y] = pt;

  const t = state.currentFrame;
  const rid = state.cache.frames[t].regionMap[y * state.width + x];
  if (rid === 0 && !eyedropper && state.activeSwatchId) warnOpenRegion(true);
  if (rid <= 0) return;

  if (eyedropper) {
    selectActiveSwatch(state.result.regionLabels[t][rid], true);
    return;
  }

  pushUndoSnapshot();
  const rm = state.cache.frames[t].regionMap;
  const W = state.width;
  state.anchors = state.anchors.filter((a) => !(a.frame === t && rm[a.y * W + a.x] === rid));
  state.anchors.push({ frame: t, x, y, label: state.activeSwatchId });
  const previous = state.result.regionLabels;
  runPropagation();
  const followed = previous.filter((labels, index) => index !== t &&
    labels.some((label, i) => label !== state.result.regionLabels[index][i])).length;
  const action = state.activeSwatchId ? "painted" : "erased";
  const count = frameCount(followed);
  message(`Frame ${t + 1} ${action} · ${count} followed · ${state.lastRippleMs.toFixed(1)} ms`);
}

function buildBarrierMasksEntries(barriers, width, height) {
  const entries = [];
  for (const [f, strokes] of barriers) {
    if (!strokes || strokes.length === 0) continue;
    entries.push([f, rasterizeBarrierStrokes(strokes, width, height)]);
  }
  return entries;
}

async function runAnalyzeOnData(lineGrays, width, height, gapPx, barriers) {
  const barrierEntries = buildBarrierMasksEntries(barriers, width, height);
  if (state.workerActive && workerInst) {
    if (width * height * lineGrays.length >= 6_000_000) {
      message(`Analyzing ${frameCount(lineGrays.length)}…`);
    }
    try {
      const graysCopy = lineGrays.map((g) => g.slice());
      const transfer = graysCopy.map((g) => g.buffer);
      for (const [, m] of barrierEntries) transfer.push(m.buffer);
      const res = await workerCall(
        { type: "analyzeShot", lineGrays: graysCopy, width, height, maxGapPx: gapPx, barrierMasks: barrierEntries },
        transfer
      );
      return { cache: res.cache, msPerFrame: res.elapsedMs / lineGrays.length };
    } catch (err) {
      if (isDeterministicCoreError(err)) throw err;
      console.warn("Worker analyzeShot failed; falling back to main thread:", err);
      teardownWorker();
    }
  }
  const t0 = performance.now();
  const bmap = barrierEntries.length > 0 ? new Map(barrierEntries) : undefined;
  const cache = analyzeShot(lineGrays, width, height, { maxGapPx: gapPx, barrierMasks: bmap });
  return { cache, msPerFrame: (performance.now() - t0) / lineGrays.length };
}

async function analyzeCurrentSequence() {
  if (state.lineGrays.length === 0) return false;
  stopPlayback();
  const shotTok = ++state.shotToken;
  const res = await runAnalyzeOnData(state.lineGrays, state.width, state.height, state.gapPx, state.barriers);
  if (shotTok !== state.shotToken) return false;
  state.cache = res.cache;
  state.lastAnalyzeMsPerFrame = res.msPerFrame;
  runPropagation();
  return true;
}

function patchCacheFromBatch(deltas, objRelockGeom) {
  const c = state.cache;
  const frames = c.frames.slice();
  const fwdEdges = c.fwdEdges.slice();
  const bwdEdges = c.bwdEdges.slice();
  const fwdIn = c.fwdIn.slice();
  const bwdIn = c.bwdIn.slice();
  for (const d of deltas) {
    const idx = d.frameIdx;
    frames[idx] = d.frame;
    fwdEdges[idx] = d.curFwdEdges;
    bwdEdges[idx] = d.curBwdEdges;
    fwdIn[idx] = d.curFwdIn;
    bwdIn[idx] = d.curBwdIn;
    if (idx > 0 && d.prevFwdEdges !== null) {
      fwdEdges[idx - 1] = d.prevFwdEdges;
      bwdIn[idx - 1] = d.prevBwdIn;
    }
    if (idx < frames.length - 1 && d.nextBwdEdges !== null) {
      bwdEdges[idx + 1] = d.nextBwdEdges;
      fwdIn[idx + 1] = d.nextFwdIn;
    }
  }
  state.cache = {
    ...c,
    frames,
    fwdEdges,
    bwdEdges,
    fwdIn,
    bwdIn,
    objRelockGeom,
  };
}

/**
 * Serialized barrier-update queue: every batchUpdateFrames sent to the worker
 * for the active shotToken is applied FIFO to state.cache so main-thread and
 * workerCache can NEVER desync under rapid strokes, Undo, Redo, or Reset.
 */
function enqueueBarrierFramesUpdate(frameIdxs, announceLabel = null) {
  const shotTok = state.shotToken;
  const uniqueFrames = Array.from(new Set(frameIdxs)).filter(
    (idx) => idx >= 0 && idx < state.lineGrays.length
  );
  if (uniqueFrames.length === 0) return Promise.resolve();

  const job = async () => {
    if (shotTok !== state.shotToken || !state.cache) return;
    const tStart = performance.now();
    const updates = uniqueFrames.map((idx) => {
      const strokes = state.barriers.get(idx) || [];
      return {
        frameIdx: idx,
        lineGray: state.lineGrays[idx].slice(),
        barrierMask: strokes.length > 0 ? rasterizeBarrierStrokes(strokes, state.width, state.height) : null,
      };
    });

    if (state.workerActive && workerInst) {
      try {
        const transfer = [];
        for (const u of updates) {
          transfer.push(u.lineGray.buffer);
          if (u.barrierMask) transfer.push(u.barrierMask.buffer);
        }
        const res = await workerCall(
          { type: "batchUpdateFrames", updates, maxGapPx: state.gapPx },
          transfer
        );
        if (shotTok !== state.shotToken || !state.cache) return;
        patchCacheFromBatch(res.deltas, res.objRelockGeom);
        state.lastBarrierUpdateMs = performance.now() - tStart;
        runPropagation();
        if (announceLabel) {
          message(`${announceLabel} · ${Math.round(state.lastBarrierUpdateMs + state.lastRippleMs)} ms`);
        }
        return;
      } catch (err) {
        if (shotTok !== state.shotToken) return;
        if (isDeterministicCoreError(err)) {
          message(`Seal error: ${err.message}`);
          return;
        }
        console.warn("Worker batchUpdateFrames failed; falling back to main thread:", err);
        teardownWorker();
      }
    }

    for (const idx of uniqueFrames) {
      const strokes = state.barriers.get(idx) || [];
      const bmask = strokes.length > 0 ? rasterizeBarrierStrokes(strokes, state.width, state.height) : null;
      state.cache = updateFrameInShot(state.cache, idx, state.lineGrays[idx], {
        maxGapPx: state.gapPx,
        barrierMask: bmask,
      });
    }
    state.lastBarrierUpdateMs = performance.now() - tStart;
    runPropagation();
    if (announceLabel) {
      message(`${announceLabel} · ${Math.round(state.lastBarrierUpdateMs + state.lastRippleMs)} ms`);
    }
  };

  barrierQueue = barrierQueue.then(job, job);
  return barrierQueue;
}

async function loadImageElement(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(`Failed to decode image: ${src}`));
    img.src = src;
  });
}

function rgbaToWhiteCompositedGray(rgba, W, H) {
  const gray = new Uint8Array(W * H);
  for (let i = 0; i < W * H; i++) {
    const off = i << 2;
    const a = rgba[off + 3] / 255;
    const lum = 0.299 * rgba[off] + 0.587 * rgba[off + 1] + 0.114 * rgba[off + 2];
    gray[i] = Math.max(0, Math.min(255, Math.round(lum * a + 255 * (1 - a))));
  }
  return gray;
}

async function loadDemo(demo) {
  const token = ++state.loadToken;
  stopPlayback();
  cancelActiveBarrier();

  const img = await loadImageElement(`./${demo.sheet}`);
  if (token !== state.loadToken) return;

  const off = document.createElement("canvas");
  off.width = demo.width;
  off.height = demo.height;
  const octx = off.getContext("2d", { willReadFrequently: true });

  const grays = [];
  for (let t = 0; t < demo.frames; t++) {
    octx.clearRect(0, 0, demo.width, demo.height);
    octx.drawImage(img, 0, t * demo.height, demo.width, demo.height, 0, 0, demo.width, demo.height);
    const idata = octx.getImageData(0, 0, demo.width, demo.height);
    grays.push(rgbaToWhiteCompositedGray(idata.data, demo.width, demo.height));
  }
  if (token !== state.loadToken) return;

  const nextBarriers = new Map();
  const analyzed = await runAnalyzeOnData(grays, demo.width, demo.height, demo.defaultGapPx, nextBarriers);
  if (token !== state.loadToken) return;

  // Atomic commit: state.width/height/palette/barriers/anchors/cache update together!
  state.shotToken++;
  setZoom(1);
  state.activeDemo = demo;
  state.shotName = sanitizeFilename(demo.id);
  state.width = demo.width;
  state.height = demo.height;
  state.fps = demo.fps === 24 ? 24 : 12;
  state.gapPx = demo.defaultGapPx;
  state.barriers = nextBarriers;
  state.palette = demo.palette.map((s) => ({ ...s }));
  state.defaultPalette = clonePalette(state.palette);
  state.paletteRev++;
  state.lastRecolorMs = 0;
  state.recolorDragActive = null;
  state.activeSwatchId = state.palette[0]?.id ?? 1;
  state.currentFrame = 0;
  state.lineGrays = grays;
  state.anchors = (demo.seedPoints0 || []).map((sp) => ({
    frame: 0,
    x: sp.x,
    y: sp.y,
    label: sp.label,
  }));
  state.undoStack = [];
  state.redoStack = [];
  state.cache = analyzed.cache;
  state.lastAnalyzeMsPerFrame = analyzed.msPerFrame;

  syncHistoryButtons();
  syncGapUI();
  syncToolUI();
  els.fpsBtn.textContent = `${state.fps} fps`;
  syncShot();
  renderPalette();
  runPropagation();
}

function frameCount(count) {
  return count + (count === 1 ? " frame" : " frames");
}

function syncShot(filenames = null) {
  state.filenames = filenames;
  const demo = state.activeDemo;
  for (const btn of document.querySelectorAll("[data-demo]")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.demo === demo?.id));
  }
  els.artCredit.hidden = !demo?.creditShort || !isSafeHttpUrl(demo.sourceUrl);
  if (!els.artCredit.hidden) {
    const by = document.createElement("span");
    by.textContent = " · Morevna Project";
    els.artCredit.replaceChildren("Ochy-Bala", by, " · CC-BY 4.0");
    els.artCredit.href = demo.sourceUrl;
    els.artCredit.title = demo.credit || demo.creditShort;
  }
  els.filename.hidden = !filenames;
  els.dimensions.textContent = state.width + " × " + state.height + " · " + frameCount(state.lineGrays.length);
  els.framesStrip.scrollLeft = 0;
  openRegion = false;
  els.stage.classList.remove("warning");
  message("");
}

async function loadUploadedFiles(fileList) {
  try {
    const files = Array.from(fileList)
      .filter((f) => f.type.startsWith("image/"))
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
    if (files.length === 0) {
      message("No image files selected");
      return;
    }

    const token = ++state.loadToken;
    stopPlayback();
    cancelActiveBarrier();

    const bitmaps = [];
    for (const f of files) {
      const url = URL.createObjectURL(f);
      try {
        bitmaps.push(await loadImageElement(url));
      } finally {
        URL.revokeObjectURL(url);
      }
      if (token !== state.loadToken) return;
    }

    const W = bitmaps[0].naturalWidth;
    const H = bitmaps[0].naturalHeight;
    if (W <= 0 || H <= 0) throw new Error("Empty image dimensions");

    let paddedCount = 0;
    const off = document.createElement("canvas");
    off.width = W;
    off.height = H;
    const octx = off.getContext("2d", { willReadFrequently: true });

    const grays = [];
    for (const im of bitmaps) {
      octx.fillStyle = "#ffffff";
      octx.fillRect(0, 0, W, H);
      if (im.naturalWidth !== W || im.naturalHeight !== H) {
        paddedCount++;
        const scale = Math.min(W / im.naturalWidth, H / im.naturalHeight);
        const dw = Math.round(im.naturalWidth * scale);
        const dh = Math.round(im.naturalHeight * scale);
        octx.drawImage(im, Math.floor((W - dw) / 2), Math.floor((H - dh) / 2), dw, dh);
      } else {
        octx.drawImage(im, 0, 0, W, H);
      }
      const idata = octx.getImageData(0, 0, W, H);
      grays.push(rgbaToWhiteCompositedGray(idata.data, W, H));
    }
    if (token !== state.loadToken) return;

    const nextBarriers = new Map();
    const analyzed = await runAnalyzeOnData(grays, W, H, state.gapPx, nextBarriers);
    if (token !== state.loadToken) return;

    // Atomic commit after off-thread analysis finishes
    state.shotToken++;
    setZoom(1);
    state.activeDemo = null;
    state.shotName = sanitizeFilename(files[0].name.replace(/\.[^.]+$/, ""));
    state.width = W;
    state.height = H;
    state.lineGrays = grays;
    state.currentFrame = 0;
    state.barriers = nextBarriers;
    state.palette = DEFAULT_UPLOAD_PALETTE.map((s) => ({ ...s }));
    state.defaultPalette = clonePalette(state.palette);
    state.paletteRev++;
    state.lastRecolorMs = 0;
    state.recolorDragActive = null;
    state.activeSwatchId = 1;
    state.anchors = [];
    state.undoStack = [];
    state.redoStack = [];
    state.cache = analyzed.cache;
    state.lastAnalyzeMsPerFrame = analyzed.msPerFrame;

    syncShot(files.map(file => file.name));
    syncHistoryButtons();
    syncToolUI();
    renderPalette();
    runPropagation();

    const suffix = paddedCount > 0 ? ` (${paddedCount} fitted to ${W} × ${H})` : "";
    message(`Loaded ${frameCount(grays.length)} · ${W} × ${H}${suffix}`);
  } catch (err) {
    message(`Load error: ${err?.message || err}`);
  }
}

function syncGapUI() {
  drawGap(state.gapPx);
}

function toggleOnion() {
  state.showOnion = !state.showOnion;
  els.onionBtn.setAttribute("aria-pressed", String(state.showOnion));

  renderCanvas();
}

function toggleVelvet() {
  state.velvet = !state.velvet;
  els.bgBtn.setAttribute("aria-pressed", String(state.velvet));

  els.stage.classList.toggle("velvet", state.velvet);
  renderCanvas();
}

function toggleConf() {
  state.showConf = !state.showConf;
  els.confBtn.setAttribute("aria-pressed", String(state.showConf));
  renderCanvas();
}

function restoreHistorySnapshot(snap) {
  stopPlayback();
  cancelActiveBarrier();
  const anchorsChanged = !anchorsEqual(snap.anchors, state.anchors);
  const diffBarFrames = changedBarrierFrames(snap.barriers, state.barriers);
  state.anchors = snap.anchors;
  state.palette = snap.palette;
  state.barriers = snap.barriers;
  state.paletteRev++;
  if (state.activeSwatchId !== 0 && !state.palette.some((s) => s.id === state.activeSwatchId)) {
    state.activeSwatchId = state.palette[0]?.id ?? 0;
  }
  syncHistoryButtons();
  syncToolUI();
  renderPalette();
  if (diffBarFrames.length > 0) {
    void enqueueBarrierFramesUpdate(diffBarFrames, null);
  } else if (anchorsChanged) {
    runPropagation();
  } else {
    renderTimeline();
    invalidateFrameRenderCache();
    renderCanvas();
    updateStatsGlobal();
  }
}

function doUndo() {
  if (state.undoStack.length === 0) return;
  state.recolorDragActive = null;
  state.redoStack.push(captureHistorySnapshot());
  const snap = state.undoStack.pop();
  restoreHistorySnapshot(snap);
}

function doRedo() {
  if (state.redoStack.length === 0) return;
  state.recolorDragActive = null;
  state.undoStack.push(captureHistorySnapshot());
  const snap = state.redoStack.pop();
  restoreHistorySnapshot(snap);
}

function doResetPalette() {
  if (!isPaletteModified()) return;
  state.recolorDragActive = null;
  pushUndoSnapshot();
  const t0 = performance.now();
  const defById = new Map(state.defaultPalette.map((s) => [s.id, s.hex]));
  for (const sw of state.palette) {
    const defHex = defById.get(sw.id);
    if (defHex !== undefined) sw.hex = defHex;
  }
  state.paletteRev++;
  renderPalette();
  renderTimeline();
  invalidateFrameRenderCache();
  renderCanvas();
  state.lastRecolorMs = performance.now() - t0;
  updateStatsGlobal();
  message(`Palette reset (${state.lastRecolorMs.toFixed(1)} ms)`);
}

function doClearCurrentBarriers() {
  const t = state.currentFrame;
  if (!(state.barriers.get(t)?.length > 0)) return;
  stopPlayback();
  cancelActiveBarrier();
  pushUndoSnapshot();
  state.barriers.delete(t);
  syncToolUI();
  void enqueueBarrierFramesUpdate([t], "Seals cleared");
}

function doResetEdits() {
  if (state.anchors.length === 0 && countAllBarriers() === 0) return;
  stopPlayback();
  cancelActiveBarrier();
  state.recolorDragActive = null;
  pushUndoSnapshot();
  const hadBarFrames = Array.from(state.barriers.keys());
  state.anchors = [];
  state.barriers = new Map();
  syncToolUI();
  if (hadBarFrames.length > 0) {
    void enqueueBarrierFramesUpdate(hadBarFrames, null);
  } else {
    runPropagation();
  }
}

// Drift-free requestAnimationFrame 12 / 24 fps animator playback
function stopPlayback() {
  if (!state.playing) return;
  state.playing = false;
  if (state.playRafId) {
    window.cancelAnimationFrame(state.playRafId);
    state.playRafId = 0;
  }
  els.playBtn.setAttribute("aria-label", "Play");
  els.playBtn.setAttribute("aria-pressed", String(state.playing));
  els.playBtn.textContent = state.playing ? "❚❚" : "▶";
  els.brush.hidden = true;
  renderCanvas();
  updateStatsGlobal();
}

function playStep(now) {
  if (!state.playing || !state.cache) return;
  const dt = Math.min(100, Math.max(0, now - state.playLastTs));
  state.playLastTs = now;
  state.playAccumMs += dt;
  const frameDur = 1000 / state.fps;
  if (state.playAccumMs >= frameDur) {
    const steps = Math.floor(state.playAccumMs / frameDur);
    state.playAccumMs -= steps * frameDur;
    setFrame(state.currentFrame + steps);
  }
  state.playRafId = window.requestAnimationFrame(playStep);
}

function togglePlayback() {
  if (!state.cache || state.cache.frames.length <= 1) return;
  if (state.playing) {
    stopPlayback();
    return;
  }
  cancelActiveBarrier();
  state.playing = true;
  state.playLastTs = performance.now();
  state.playAccumMs = 0;
  els.playBtn.setAttribute("aria-label", "Pause");
  els.playBtn.setAttribute("aria-pressed", String(state.playing));
  els.playBtn.textContent = state.playing ? "❚❚" : "▶";
  els.brush.hidden = true;
  renderCanvas();
  updateStatsGlobal();
  state.playRafId = window.requestAnimationFrame(playStep);
}

function triggerDownload(bytes, filename, mime) {
  const blob = new Blob([bytes], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  els.shipped.textContent = els.shipped.title = filename;
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function handleExport(kind) {
  if (!state.cache || !state.result || state.exportBusy) return;
  state.exportBusy = true;
  for (const btn of exportsList) btn.disabled = true;
  message("Exporting…");
  await new Promise((r) => window.requestAnimationFrame(() => r()));
  try {
    const base = sanitizeFilename(state.shotName);
    const palSnapshot = clonePalette(state.palette);
    const shadowOpts = getCelShadowOptions();
    if (kind === "psd") {
      const bytes = exportLayeredPsd(state.cache, state.result, palSnapshot, state.currentFrame, shadowOpts);
      triggerDownload(bytes, `${base}_f${state.currentFrame + 1}.psd`, "image/vnd.adobe.photoshop");
      message(`Exported ${base}_f${state.currentFrame + 1}.psd`);
    } else if (kind === "psd-zip") {
      const bytes = exportPsdSequenceZip(state.cache, state.result, palSnapshot, shadowOpts);
      triggerDownload(bytes, `${base}_psd.zip`, "application/zip");
      message(`Exported ${base}_psd.zip`);
    } else if (kind === "flat-zip") {
      const bytes = await exportFlatPngSequenceZip(state.cache, state.result, palSnapshot, false, shadowOpts);
      triggerDownload(bytes, `${base}_flats.zip`, "application/zip");
      message(`Exported ${base}_flats.zip`);
    } else if (kind === "mattes-zip") {
      const bytes = await exportColorMattesZip(state.cache, state.result, palSnapshot);
      triggerDownload(bytes, `${base}_mattes.zip`, "application/zip");
      message(`Exported ${base}_mattes.zip`);
    } else if (kind === "ora") {
      const bytes = await exportLayeredOra(state.cache, state.result, palSnapshot, state.currentFrame, shadowOpts);
      triggerDownload(bytes, `${base}_f${state.currentFrame + 1}.ora`, "image/openraster");
      message(`Exported ${base}_f${state.currentFrame + 1}.ora`);
    } else if (kind === "spritesheet-zip") {
      const { zipBytes } = await exportSpritesheetBundle(
        state.cache,
        state.result,
        palSnapshot,
        state.fps,
        shadowOpts
      );
      triggerDownload(zipBytes, `${base}_spritesheet.zip`, "application/zip");
      message(`Exported ${base}_spritesheet.zip`);
    }
  } catch (err) {
    console.error(err);
    message(`Export failed: ${err?.message || err}`);
  } finally {
    state.exportBusy = false;
    for (const btn of exportsList) btn.disabled = false;
  }
}

function bindEvents() {
  function clearCaption() {
    if (openRegion) warnOpenRegion(false);
    else if (els.message.textContent) message("");
  }
  document.addEventListener("click", e => {
    if (e.target.closest("button")) clearCaption();
  }, true);
  for (const event of ["pointerdown", "keydown", "dragenter", "change", "wheel"]) {
    document.addEventListener(event, clearCaption, { capture: true, passive: true });
  }
  for (const button of document.querySelectorAll("[data-demo]")) {
    button.addEventListener("click", () => {
      const demo = state.demos.find(d => d.id === button.dataset.demo);
      if (demo) loadDemo(demo).catch(err => message("Load error · " + err.message));
    });
  }
  els.openBtn.addEventListener("click", () => els.fileInput.click());
  els.fileInput.addEventListener("change", () => {
    if (els.fileInput.files?.length) void loadUploadedFiles(els.fileInput.files);
    els.fileInput.value = "";
  });

  els.toolPaintBtn.addEventListener("click", () => setTool("paint"));
  els.toolBarrierBtn.addEventListener("click", () => setTool("barrier"));
  els.clearBarriersBtn.addEventListener("click", doClearCurrentBarriers);
  els.onionBtn.addEventListener("click", toggleOnion);
  els.bgBtn.addEventListener("click", toggleVelvet);
  els.confBtn.addEventListener("click", toggleConf);
  els.shadowEnabledBtn.addEventListener("click", () => toggleCelShadow(true));
  els.shadowOffBtn.addEventListener("click", () => toggleCelShadow(false));
  for (const button of tintButtons) {
    button.addEventListener("click", () => {
      state.celShadow.tintHex = button.dataset.shadowTint;
      enableShadow();
    });
  }
  els.jumpConfBtn.addEventListener("click", () => {
    stopPlayback();
    const unc = findUncertainFrames();
    if (unc.length === 0) return;
    if (!state.showConf) toggleConf();
    if (state.currentFrame === 0) {
      const top = unc.reduce((a, b) => (b.uncArea > a.uncArea ? b : a), unc[0]);
      setFrame(top.t);
    } else {
      const next = unc.find((u) => u.t > state.currentFrame) ?? unc[0];
      setFrame(next.t);
    }
  });

  els.undoBtn.addEventListener("click", doUndo);
  els.redoBtn.addEventListener("click", doRedo);
  els.resetBtn.addEventListener("click", doResetEdits);
  els.newColor.addEventListener("change", () => {
    state.recolorDragActive = null;
    pushUndoSnapshot();
    const nextId = state.palette.reduce((mx, s) => Math.max(mx, s.id), 0) + 1;
    state.palette.push({ id: nextId, name: `Custom ${nextId}`, hex: els.newColor.value });
    state.activeSwatchId = nextId;
    state.paletteRev++;
    renderPalette();
    updateStatsGlobal();
    setTool("paint");
  });
  for (const button of exportsList) {
    button.addEventListener("click", () => handleExport(button.dataset.export));
  }
  els.resetPaletteBtn.addEventListener("click", doResetPalette);

  els.zoomInBtn.addEventListener("click", () => setZoom(state.zoom + 0.5));
  els.zoomOutBtn.addEventListener("click", () => setZoom(state.zoom - 0.5));
  els.zoomResetBtn.addEventListener("click", () => setZoom(1));
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopPlayback();
  });
  window.addEventListener("pagehide", stopPlayback);

  els.prevBtn.addEventListener("click", () => {
    stopPlayback();
    setFrame(state.currentFrame - 1);
  });
  els.nextBtn.addEventListener("click", () => {
    stopPlayback();
    setFrame(state.currentFrame + 1);
  });
  els.playBtn.addEventListener("click", togglePlayback);
  els.fpsBtn.addEventListener("click", () => {
    state.fps = state.fps === 12 ? 24 : 12;
    els.fpsBtn.textContent = `${state.fps} fps`;
    state.playAccumMs = 0;
    updateStatsGlobal();
  });

  function moveBrush(e) {
    const gate = els.gate.getBoundingClientRect();
    els.brush.hidden = state.playing;
    els.brush.style.left = ((e.clientX - gate.left) * els.gate.clientWidth / gate.width) + "px";
    els.brush.style.top = ((e.clientY - gate.top) * els.gate.clientHeight / gate.height) + "px";
  }
  els.canvas.addEventListener("pointermove", moveBrush);
  els.canvas.addEventListener("pointerleave", () => { els.brush.hidden = true; });
  let dragStart = null;
  let didDrag = false;

  els.canvas.addEventListener("pointerdown", (e) => {
    if (!e.isPrimary || !state.cache) return;
    stopPlayback();
    moveBrush(e);
    if (e.button === 2 || e.altKey) {
      paintAtCanvasPoint(e.clientX, e.clientY, true);
      return;
    }
    if (state.tool === "barrier" && e.button !== 1) {
      if (state.barrierPointerId !== null) return;
      const pt = clientToCanvasXY(e.clientX, e.clientY, false);
      if (!pt) return;
      stopPlayback();
      state.barrierPointerId = e.pointerId;
      state.activeBarrierStroke = [pt];
      try {
        els.canvas.setPointerCapture(e.pointerId);
      } catch (_) {
        // ignore synthetic events
      }
      renderCanvas();
      return;
    }
    dragStart = { x: e.clientX, y: e.clientY, px: state.panX, py: state.panY };
    didDrag = false;
    if (state.zoom > 1) {
      try {
        els.canvas.setPointerCapture(e.pointerId);
      } catch (_) {
        // ignore
      }
    }
  });

  els.canvas.addEventListener("pointermove", (e) => {
    if (state.barrierPointerId !== null) {
      if (e.pointerId !== state.barrierPointerId || !state.activeBarrierStroke) return;
      const pt = clientToCanvasXY(e.clientX, e.clientY, true);
      if (!pt) return;
      const last = state.activeBarrierStroke[state.activeBarrierStroke.length - 1];
      if (Math.hypot(pt[0] - last[0], pt[1] - last[1]) >= 2.0) {
        state.activeBarrierStroke.push(pt);
        renderCanvas();
      }
      return;
    }
    if (dragStart && state.zoom > 1 && (e.buttons === 1 || e.pointerType === "touch")) {
      const dx = e.clientX - dragStart.x;
      const dy = e.clientY - dragStart.y;
      if (Math.hypot(dx, dy) > 6) didDrag = true;
      if (didDrag) {
        state.panX = Math.max(-420, Math.min(420, dragStart.px + dx));
        state.panY = Math.max(-320, Math.min(320, dragStart.py + dy));
        applyZoomTransform();
        return;
      }
    }
  });

  els.canvas.addEventListener("pointerup", (e) => {
    if (!e.isPrimary) return;
    if (e.pointerType !== "mouse") els.brush.hidden = true;
    if (state.barrierPointerId !== null) {
      if (e.pointerId !== state.barrierPointerId) return;
      const pts = state.activeBarrierStroke;
      cancelActiveBarrier();
      if (pts && pts.length >= 1) {
        const endPt = clientToCanvasXY(e.clientX, e.clientY, true);
        if (endPt) {
          const last = pts[pts.length - 1];
          if (endPt[0] !== last[0] || endPt[1] !== last[1]) pts.push(endPt);
        }
        const totalSpan = pts.length >= 2 ? Math.hypot(pts[pts.length - 1][0] - pts[0][0], pts[pts.length - 1][1] - pts[0][1]) : 0;
        if (pts.length >= 2 && (totalSpan >= 2.0 || pts.length > 2)) {
          pushUndoSnapshot();
          const t = state.currentFrame;
          const arr = state.barriers.get(t) ? state.barriers.get(t).slice() : [];
          arr.push({ points: pts });
          state.barriers.set(t, arr);
          syncToolUI();
          void enqueueBarrierFramesUpdate([t], "Sealed");
        } else {
          renderCanvas();
        }
      } else {
        renderCanvas();
      }
      return;
    }
    if (dragStart && !didDrag && e.button !== 2 && !e.altKey) {
      paintAtCanvasPoint(e.clientX, e.clientY, false);
    }
    dragStart = null;
    didDrag = false;
  });

  els.canvas.addEventListener("pointercancel", (e) => {
    els.brush.hidden = true;
    if (state.barrierPointerId === e.pointerId) {
      cancelActiveBarrier();
      renderCanvas();
    }
    dragStart = null;
    didDrag = false;
  });
  els.canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  els.stage.addEventListener(
    "wheel",
    (e) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        setZoom(state.zoom + (e.deltaY < 0 ? 0.25 : -0.25));
      }
    },
    { passive: false }
  );

  // Drag & drop PNGs directly onto canvas stage
  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => {
    e.preventDefault();
    dragDepth++;
    els.stage.classList.add("dragging");
    message("Drop frames");
  });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) { els.stage.classList.remove("dragging"); message(""); }
  });
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    els.stage.classList.remove("dragging");
    message("");
    if (e.dataTransfer?.files?.length) void loadUploadedFiles(e.dataTransfer.files);
  });

  window.addEventListener("keydown", (e) => {
    if (e.defaultPrevented) return;
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) {
      if (e.target.id === "styleColorInput" && (e.metaKey || e.ctrlKey)) {
        const k = e.key.toLowerCase();
        if (k === "z" && e.shiftKey) { e.preventDefault(); doRedo(); return; }
        if (k === "y") { e.preventDefault(); doRedo(); return; }
        if (k === "z") { e.preventDefault(); doUndo(); return; }
      }
      return;
    }
    if (els.framesStrip.contains(e.target) && ["Home", "End"].includes(e.key)) {
      e.preventDefault();
      stopPlayback();
      setFrame(e.key === "Home" ? 0 : -1);
      return;
    }
    if (e.key === "Escape") {
      cancelActiveBarrier();
      renderCanvas();
    } else if (e.key === " ") {
      e.preventDefault();
      togglePlayback();
    } else if (e.key === "ArrowLeft" || e.key === ",") {
      e.preventDefault();
      stopPlayback();
      setFrame(state.currentFrame - 1);
    } else if (e.key === "ArrowRight" || e.key === ".") {
      e.preventDefault();
      stopPlayback();
      setFrame(state.currentFrame + 1);
    } else if (e.key.toLowerCase() === "b") {
      setTool("barrier");
    } else if (e.key.toLowerCase() === "p") {
      setTool("paint");
    } else if (e.key.toLowerCase() === "s" && !e.metaKey && !e.ctrlKey) {
      toggleCelShadow();
    } else if (e.key.toLowerCase() === "c" && !e.metaKey && !e.ctrlKey) {
      toggleConf();
    } else if (e.key.toLowerCase() === "o") {
      toggleOnion();
    } else if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "z") {
      e.preventDefault();
      doRedo();
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "y") {
      e.preventDefault();
      doRedo();
    } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      doUndo();
    } else if (e.key === "+" || e.key === "=") {
      setZoom(state.zoom + 0.5);
    } else if (e.key === "-") {
      setZoom(state.zoom - 0.5);
    } else if (e.key === "0") {
      selectActiveSwatch(0);
    } else if (/^[1-9]$/.test(e.key)) {
      const idx = Number(e.key) - 1;
      if (state.palette[idx]) {
        selectActiveSwatch(state.palette[idx].id);
      }
    }
  });
}

window.__celFillBench1080p = (nFrames = 6) => {
  const W = 1920;
  const H = 1080;
  const frames = [];
  for (let t = 0; t < nFrames; t++) {
    const g = new Uint8Array(W * H).fill(255);
    const ox = t * 18;
    for (let x = 300 + ox; x <= 900 + ox; x++) {
      for (let d = 0; d < 3; d++) {
        g[(240 + d) * W + x] = 0;
        g[(820 + d) * W + x] = 0;
      }
    }
    for (let y = 240; y <= 820; y++) {
      for (let d = 0; d < 3; d++) {
        g[y * W + (300 + ox + d)] = 0;
        g[y * W + (900 + ox + d)] = 0;
      }
    }
    frames.push(g);
  }
  const t0 = performance.now();
  const c = analyzeShot(frames, W, H, { maxGapPx: 8 });
  const t1 = performance.now();
  const r0 = c.frames[0].regionMap[500 * W + 600];
  const t2 = performance.now();
  propagateLabels(c, { 0: { [r0]: 1 } });
  const t3 = performance.now();
  return {
    backend: getActiveBackend().name,
    width: W,
    height: H,
    frames: nFrames,
    analyzeMsPerFrame: Number(((t1 - t0) / nFrames).toFixed(2)),
    rippleMs: Number((t3 - t2).toFixed(2)),
  };
};

window.__celFillBench1080pWorker = async (nFrames = 6) => {
  if (!state.workerActive || !workerInst) {
    return { ...window.__celFillBench1080p(nFrames), worker: false };
  }
  const res = await workerCall({ type: "bench1080p", nFrames });
  return res.result;
};

async function boot() {
  bindEvents();
  syncShadowUI();
  syncToolUI();

  await Promise.all([
    initWasm("./vendor/cel-fill-core/cel_fill_accel.wasm").catch((err) => {
      console.warn("WASM init failed; falling back to pure-TS pixel core:", err);
    }),
    initWorkerBridge(),
  ]);
  window.__celFillBackend = getActiveBackend().name;

  const resp = await fetch("./demos/demos.json");
  if (!resp.ok) throw new Error(`Failed to load demos.json: HTTP ${resp.status}`);
  const manifest = await resp.json();
  state.demos = manifest.demos;

  if (state.demos.length > 0) {
    await loadDemo(state.demos[0]);
  }
}

boot().catch((err) => {
  console.error(err);
  message(String(err.message || err));
});
