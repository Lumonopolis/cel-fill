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

const els = {
  demoSelect: document.getElementById("demoSelect"),
  openBtn: document.getElementById("openBtn"),
  openBtnMobile: document.getElementById("openBtnMobile"),
  fileInput: document.getElementById("fileInput"),
  toolPaintBtn: document.getElementById("toolPaintBtn"),
  toolBarrierBtn: document.getElementById("toolBarrierBtn"),
  toolToggleMobile: document.getElementById("toolToggleMobile"),
  clearBarriersBtn: document.getElementById("clearBarriersBtn"),
  clearBarriersBtnMobile: document.getElementById("clearBarriersBtnMobile"),
  gapSlider: document.getElementById("gapSlider"),
  gapVal: document.getElementById("gapVal"),
  gapSliderMobile: document.getElementById("gapSliderMobile"),
  gapValMobile: document.getElementById("gapValMobile"),
  onionBtn: document.getElementById("onionBtn"),
  onionBtnMobile: document.getElementById("onionBtnMobile"),
  bgBtn: document.getElementById("bgBtn"),
  bgBtnMobile: document.getElementById("bgBtnMobile"),
  shadowBtn: document.getElementById("shadowBtn"),
  shadowMenu: document.getElementById("shadowMenu"),
  shadowEnabledBtn: document.getElementById("shadowEnabledBtn"),
  lightPuck: document.getElementById("lightPuck"),
  lightAngleVal: document.getElementById("lightAngleVal"),
  shadowWidthSlider: document.getElementById("shadowWidthSlider"),
  shadowWidthVal: document.getElementById("shadowWidthVal"),
  shadowOpacitySlider: document.getElementById("shadowOpacitySlider"),
  shadowOpacityVal: document.getElementById("shadowOpacityVal"),
  confBtn: document.getElementById("confBtn"),
  jumpConfBtn: document.getElementById("jumpConfBtn"),
  jumpConfText: document.getElementById("jumpConfText"),
  undoBtn: document.getElementById("undoBtn"),
  undoBtnMobile: document.getElementById("undoBtnMobile"),
  redoBtn: document.getElementById("redoBtn"),
  redoBtnMobile: document.getElementById("redoBtnMobile"),
  resetBtn: document.getElementById("resetBtn"),
  resetBtnMobile: document.getElementById("resetBtnMobile"),
  moreBtn: document.getElementById("moreBtn"),
  moreMenu: document.getElementById("moreMenu"),
  exportBtn: document.getElementById("exportBtn"),
  exportMenu: document.getElementById("exportMenu"),
  stage: document.getElementById("stage"),
  canvasFrame: document.getElementById("canvasFrame"),
  canvas: document.getElementById("celCanvas"),
  artCredit: document.getElementById("artCredit"),
  zoomOutBtn: document.getElementById("zoomOutBtn"),
  zoomResetBtn: document.getElementById("zoomResetBtn"),
  zoomInBtn: document.getElementById("zoomInBtn"),
  dropVeil: document.getElementById("dropVeil"),
  toast: document.getElementById("toast"),
  styleColorLabel: document.getElementById("styleColorLabel"),
  styleColorInput: document.getElementById("styleColorInput"),
  styleColorDot: document.getElementById("styleColorDot"),
  styleColorHex: document.getElementById("styleColorHex"),
  resetPaletteBtn: document.getElementById("resetPaletteBtn"),
  paletteRow: document.getElementById("paletteRow"),
  prevBtn: document.getElementById("prevBtn"),
  playBtn: document.getElementById("playBtn"),
  playIcon: document.getElementById("playIcon"),
  nextBtn: document.getElementById("nextBtn"),
  fpsBtn: document.getElementById("fpsBtn"),
  framesStrip: document.getElementById("framesStrip"),
};

const ctx = els.canvas.getContext("2d", { willReadFrequently: false });
const puckCtx = els.lightPuck.getContext("2d");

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
  hoverRid: -1,
  showOnion: false,
  showConf: false,
  checkerBg: false,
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

let toastTimer = 0;
function showToast(msg, ms = 1800) {
  els.toast.textContent = msg;
  els.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    els.toast.hidden = true;
  }, ms);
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
  els.toolToggleMobile.setAttribute("aria-pressed", String(isBar));
  els.canvas.classList.toggle("barrier-mode", isBar);
  const frameBars = state.barriers.get(state.currentFrame)?.length ?? 0;
  els.clearBarriersBtn.hidden = frameBars === 0;
  els.clearBarriersBtnMobile.hidden = frameBars === 0;
}

function setTool(nextTool) {
  cancelActiveBarrier();
  state.tool = nextTool === "barrier" ? "barrier" : "paint";
  state.hoverRid = -1;
  syncToolUI();
  updateStatsGlobal();
  renderCanvas();
}

function syncStyleColorUI() {
  const sw = state.palette.find((s) => s.id === state.activeSwatchId);
  if (!sw) {
    els.styleColorLabel.classList.add("is-disabled");
    els.styleColorInput.disabled = true;
    els.styleColorInput.setAttribute("aria-label", "Eraser active — select a color swatch to edit");
    els.styleColorDot.style.backgroundColor = "";
    els.styleColorHex.textContent = "erase";
    els.styleColorLabel.title = "Select a color swatch to edit linked style color";
  } else {
    const hx = normalizeHex6(sw.hex) || "#000000";
    els.styleColorLabel.classList.remove("is-disabled");
    els.styleColorInput.disabled = false;
    if (els.styleColorInput.value.toLowerCase() !== hx) els.styleColorInput.value = hx;
    els.styleColorInput.setAttribute("aria-label", `Edit linked ${sw.name} color (${hx}) across all frames`);
    els.styleColorDot.style.backgroundColor = hx;
    els.styleColorHex.textContent = hx;
    els.styleColorLabel.title = `Edit linked "${sw.name}" color (${hx}) across all frames`;
  }
  els.resetPaletteBtn.hidden = !isPaletteModified();
}

function updateActiveSwatchUI() {
  state.recolorDragActive = null;
  for (const child of els.paletteRow.children) {
    if (!(child instanceof HTMLButtonElement) || !child.dataset.swatchId) continue;
    child.setAttribute("aria-checked", String(Number(child.dataset.swatchId) === state.activeSwatchId));
  }
  syncStyleColorUI();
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

function patchSwatchChipColor(swatchId, hex) {
  for (const child of els.paletteRow.children) {
    if (child instanceof HTMLButtonElement && Number(child.dataset.swatchId) === swatchId) {
      const chip = child.querySelector(".swatch-chip");
      if (chip) chip.style.backgroundColor = hex;
      break;
    }
  }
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
    patchSwatchChipColor(swatchId, normalized);
    syncStyleColorUI();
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
        showToast(`Linked "${sw.name}" → ${sw.hex} (${nFrames}f · ${state.lastRecolorMs.toFixed(1)}ms)`, 2000);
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
    els.jumpConfText.textContent = `${unc.length}?`;
    els.jumpConfBtn.title = `Jump to next uncertain frame (${unc.length} to check)`;
  } else {
    els.jumpConfBtn.hidden = true;
  }
}

function drawLightPuck() {
  const c = els.lightPuck;
  const W = c.width;
  const H = c.height;
  const cx = W * 0.5;
  const cy = H * 0.5;
  const outerR = 52;
  const sphereR = 23;
  const lx = state.celShadow.lightX;
  const ly = state.celShadow.lightY;
  const active = state.celShadow.enabled;

  puckCtx.clearRect(0, 0, W, H);

  puckCtx.save();
  puckCtx.beginPath();
  puckCtx.arc(cx, cy, outerR, 0, Math.PI * 2);
  puckCtx.fillStyle = "#12151d";
  puckCtx.fill();
  puckCtx.lineWidth = 1.5;
  puckCtx.strokeStyle = active ? "rgba(59, 130, 246, 0.55)" : "#2a2f3d";
  puckCtx.stroke();

  puckCtx.strokeStyle = "rgba(147, 155, 176, 0.16)";
  puckCtx.lineWidth = 1;
  puckCtx.beginPath();
  puckCtx.moveTo(cx - outerR + 6, cy);
  puckCtx.lineTo(cx + outerR - 6, cy);
  puckCtx.moveTo(cx, cy - outerR + 6);
  puckCtx.lineTo(cx, cy + outerR - 6);
  puckCtx.stroke();
  puckCtx.beginPath();
  puckCtx.arc(cx, cy, 38, 0, Math.PI * 2);
  puckCtx.stroke();

  const [tr, tg, tb] = hexToRgb(state.celShadow.tintHex);
  const op = state.celShadow.opacity;
  const baseR = 238;
  const baseG = 216;
  const baseB = 198;
  const shR = Math.round(baseR * (1 - op) + ((baseR * tr) / 255) * op);
  const shG = Math.round(baseG * (1 - op) + ((baseG * tg) / 255) * op);
  const shB = Math.round(baseB * (1 - op) + ((baseB * tb) / 255) * op);

  puckCtx.beginPath();
  puckCtx.arc(cx, cy, sphereR, 0, Math.PI * 2);
  puckCtx.fillStyle = `rgb(${shR}, ${shG}, ${shB})`;
  puckCtx.fill();

  puckCtx.save();
  puckCtx.beginPath();
  puckCtx.arc(cx, cy, sphereR, 0, Math.PI * 2);
  puckCtx.clip();
  puckCtx.beginPath();
  puckCtx.arc(cx + lx * 8.5, cy + ly * 8.5, sphereR * 0.92, 0, Math.PI * 2);
  puckCtx.fillStyle = `rgb(${baseR}, ${baseG}, ${baseB})`;
  puckCtx.fill();
  puckCtx.restore();

  puckCtx.beginPath();
  puckCtx.arc(cx, cy, sphereR, 0, Math.PI * 2);
  puckCtx.strokeStyle = "rgba(18, 18, 24, 0.7)";
  puckCtx.lineWidth = 1.5;
  puckCtx.stroke();

  const hx = cx + lx * 40;
  const hy = cy + ly * 40;
  puckCtx.beginPath();
  puckCtx.moveTo(cx + lx * (sphereR + 2), cy + ly * (sphereR + 2));
  puckCtx.lineTo(cx + lx * 32, cy + ly * 32);
  puckCtx.strokeStyle = active ? "rgba(251, 191, 36, 0.78)" : "rgba(147, 155, 176, 0.45)";
  puckCtx.lineWidth = 2;
  puckCtx.stroke();

  puckCtx.beginPath();
  puckCtx.arc(hx, hy, 7.5, 0, Math.PI * 2);
  puckCtx.fillStyle = active ? "#fbbf24" : "#64748b";
  puckCtx.fill();
  puckCtx.lineWidth = 2;
  puckCtx.strokeStyle = "#ffffff";
  puckCtx.stroke();
  puckCtx.restore();

  const deg = Math.round((Math.atan2(ly, lx) * 180) / Math.PI);
  const degTxt = `${deg}°`;
  els.lightAngleVal.textContent = degTxt;
  els.lightPuck.setAttribute("aria-valuenow", String(deg));
  els.lightPuck.setAttribute("aria-valuetext", degTxt);
}

function syncShadowUI() {
  const cs = state.celShadow;
  els.shadowBtn.setAttribute("aria-pressed", String(cs.enabled));
  els.shadowEnabledBtn.setAttribute("aria-pressed", String(cs.enabled));
  els.shadowEnabledBtn.textContent = cs.enabled ? "On" : "Off";
  els.shadowWidthSlider.value = String(cs.widthPx);
  els.shadowWidthVal.textContent = `${cs.widthPx}px`;
  const pct = Math.round(cs.opacity * 100);
  els.shadowOpacitySlider.value = String(pct);
  els.shadowOpacityVal.textContent = `${pct}%`;
  for (const btn of els.shadowMenu.querySelectorAll("[data-shadow-tint]")) {
    btn.setAttribute("aria-checked", String(btn.dataset.shadowTint.toLowerCase() === cs.tintHex.toLowerCase()));
  }
  drawLightPuck();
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

function setLightDirectionFromVector(dx, dy) {
  const len = Math.hypot(dx, dy);
  if (!Number.isFinite(len) || len < 1e-4) return;
  state.celShadow.lightX = dx / len;
  state.celShadow.lightY = dy / len;
  if (!state.celShadow.enabled) state.celShadow.enabled = true;
  syncShadowUI();
  scheduleShadowRender();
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
  els.paletteRow.textContent = "";

  for (let i = 0; i < state.palette.length; i++) {
    const sw = state.palette[i];
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "swatch-btn";
    btn.setAttribute("role", "radio");
    btn.setAttribute("aria-checked", String(state.activeSwatchId === sw.id));
    btn.title = `${sw.name} (${i + 1})`;
    btn.dataset.swatchId = String(sw.id);

    const chip = document.createElement("span");
    chip.className = "swatch-chip";
    chip.style.backgroundColor = sw.hex;
    const nameEl = document.createElement("span");
    nameEl.className = "swatch-name";
    nameEl.textContent = sw.name;

    btn.appendChild(chip);
    btn.appendChild(nameEl);
    btn.addEventListener("click", () => {
      selectActiveSwatch(sw.id);
    });
    btn.addEventListener("dblclick", () => {
      selectActiveSwatch(sw.id);
      els.styleColorInput.click();
    });
    els.paletteRow.appendChild(btn);
  }

  const erase = document.createElement("button");
  erase.type = "button";
  erase.className = "swatch-btn";
  erase.setAttribute("role", "radio");
  erase.setAttribute("aria-checked", String(state.activeSwatchId === 0));
  erase.title = "Erase to transparent (0)";
  erase.dataset.swatchId = "0";
  const eChip = document.createElement("span");
  eChip.className = "swatch-chip eraser";
  const eName = document.createElement("span");
  eName.className = "swatch-name";
  eName.textContent = "Erase";
  erase.appendChild(eChip);
  erase.appendChild(eName);
  erase.addEventListener("click", () => {
    selectActiveSwatch(0);
  });
  els.paletteRow.appendChild(erase);

  const wrap = document.createElement("div");
  wrap.className = "add-swatch-wrap";
  const addBtn = document.createElement("button");
  addBtn.type = "button";
  addBtn.className = "swatch-btn";
  addBtn.title = "Add color swatch";
  addBtn.setAttribute("aria-label", "Add color swatch");
  addBtn.textContent = "+";
  const picker = document.createElement("input");
  picker.type = "color";
  picker.className = "add-swatch-input";
  picker.value = "#7c5cbf";
  picker.setAttribute("aria-label", "Pick custom color");
  picker.addEventListener("change", () => {
    state.recolorDragActive = null;
    pushUndoSnapshot();
    const nextId = state.palette.reduce((mx, s) => Math.max(mx, s.id), 0) + 1;
    state.palette.push({ id: nextId, name: `Custom ${nextId}`, hex: picker.value });
    state.activeSwatchId = nextId;
    state.paletteRev++;
    renderPalette();
    updateStatsGlobal();
  });
  wrap.appendChild(addBtn);
  wrap.appendChild(picker);
  els.paletteRow.appendChild(wrap);
  syncStyleColorUI();
}

function renderTimeline() {
  if (!state.cache) return;
  const T = state.cache.frames.length;
  const uncSet = new Set(findUncertainFrames().map((u) => u.t));
  if (els.framesStrip.childElementCount !== T) {
    els.framesStrip.textContent = "";
    for (let t = 0; t < T; t++) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "frame-pill";
      btn.setAttribute("role", "tab");
      btn.textContent = String(t + 1);
      btn.addEventListener("click", () => {
        stopPlayback();
        setFrame(t);
      });
      els.framesStrip.appendChild(btn);
    }
  }
  for (let t = 0; t < T; t++) {
    const pill = els.framesStrip.children[t];
    pill.setAttribute("aria-selected", String(t === state.currentFrame));
    const hasKey = (state.edits.get(t)?.size ?? 0) > 0;
    const hasBar = (state.barriers.get(t)?.length ?? 0) > 0;
    pill.classList.toggle("has-key", hasKey);
    pill.classList.toggle("has-barrier", hasBar);
    pill.classList.toggle("low-conf", uncSet.has(t));
  }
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
  const checker = state.checkerBg;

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
    } else if (checker) {
      alpha = 0;
    }

    if (showConf && rid > 0 && frame.regions[rid].area >= MIN_TRIAGE_AREA && rConf[rid] < LOW_CONF_THRESH) {
      const tint = Math.min(0.68, 0.42 + (LOW_CONF_THRESH - rConf[rid]) * 2.0);
      r = Math.round(r * (1 - tint) + 236 * tint);
      g = Math.round(g * (1 - tint) + 46 * tint);
      b = Math.round(b * (1 - tint) + 153 * tint);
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
    ctx.setLineDash([]);
    ctx.strokeStyle = live ? "rgba(15, 23, 42, 0.85)" : isBarTool ? "rgba(15, 23, 42, 0.65)" : "rgba(15, 23, 42, 0.35)";
    ctx.lineWidth = live ? 4.2 : 3.4;
    ctx.stroke();

    ctx.setLineDash(live ? [6, 4] : [5, 4]);
    ctx.strokeStyle = live ? "#38bdf8" : isBarTool ? "rgba(56, 189, 248, 0.92)" : "rgba(56, 189, 248, 0.55)";
    ctx.lineWidth = live ? 2.2 : 1.7;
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
  const key = `${t}|${state.resultRev}|${state.showOnion}|${state.showConf}|${state.checkerBg}|${state.palette.length}|${state.paletteRev}|${shKey}`;
  if (baseFrameKey !== key) {
    rebuildBaseFramePixels(t);
    baseFrameKey = key;
  }

  const data = imgDataCache.data;
  data.set(basePixels);

  const frame = state.cache.frames[t];
  if (state.tool === "paint" && state.hoverRid > 0 && state.hoverRid < frame.nRegions) {
    const reg = frame.regions[state.hoverRid];
    const [x0, y0, x1, y1] = reg.bbox;
    const rm = frame.regionMap;
    const rid = state.hoverRid;
    for (let y = y0; y <= y1; y++) {
      const row = y * W;
      for (let x = x0; x <= x1; x++) {
        if (rm[row + x] === rid) {
          const off = (row + x) << 2;
          if (data[off + 3] === 0) {
            data[off] = 59;
            data[off + 1] = 130;
            data[off + 2] = 246;
            data[off + 3] = 48;
          } else {
            data[off] = Math.round(data[off] * 0.85 + 59 * 0.15);
            data[off + 1] = Math.round(data[off + 1] * 0.85 + 130 * 0.15);
            data[off + 2] = Math.round(data[off + 2] * 0.85 + 246 * 0.15);
          }
        }
      }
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
      ctx.strokeStyle = "#06b6d4";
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
  state.hoverRid = -1;
  syncToolUI();
  renderTimeline();
  renderCanvas();
  updateStatsGlobal();
  if (!state.playing) {
    const pill = els.framesStrip.children[state.currentFrame];
    if (pill) pill.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
}

function syncHistoryButtons() {
  const noUndo = state.undoStack.length === 0;
  const noRedo = state.redoStack.length === 0;
  els.undoBtn.disabled = noUndo;
  els.undoBtnMobile.disabled = noUndo;
  els.redoBtn.disabled = noRedo;
  els.redoBtnMobile.disabled = noRedo;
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
  runPropagation();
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
      showToast(`Analyzing ${lineGrays.length}f…`, 15000);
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
          showToast(`${announceLabel} · ${(state.lastBarrierUpdateMs + state.lastRippleMs).toFixed(1)}ms`, 1800);
        }
        return;
      } catch (err) {
        if (shotTok !== state.shotToken) return;
        if (isDeterministicCoreError(err)) {
          showToast(`Barrier error: ${err.message}`, 3200);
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
      showToast(`${announceLabel} · ${(state.lastBarrierUpdateMs + state.lastRippleMs).toFixed(1)}ms`, 1800);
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
  const oldCust = els.demoSelect.querySelector('option[value="__upload__"]');
  if (oldCust) oldCust.remove();
  els.demoSelect.value = demo.id;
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
  els.fpsBtn.textContent = `${state.fps}fps`;
  if (els.artCredit) {
    if (demo.creditShort && isSafeHttpUrl(demo.sourceUrl)) {
      els.artCredit.textContent = demo.creditShort;
      els.artCredit.href = demo.sourceUrl;
      els.artCredit.title = demo.credit || demo.creditShort;
      els.artCredit.hidden = false;
    } else {
      els.artCredit.hidden = true;
    }
  }
  renderPalette();
  runPropagation();
}

async function loadUploadedFiles(fileList) {
  try {
    const files = Array.from(fileList)
      .filter((f) => f.type.startsWith("image/"))
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
    if (files.length === 0) {
      showToast("No image files selected", 2200);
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
    if (els.artCredit) els.artCredit.hidden = true;
    state.shotName = sanitizeFilename(files[0].name.replace(/\.[^.]+$/, ""));
    let custOpt = els.demoSelect.querySelector('option[value="__upload__"]');
    if (!custOpt) {
      custOpt = document.createElement("option");
      custOpt.value = "__upload__";
      els.demoSelect.appendChild(custOpt);
    }
    custOpt.textContent = `${state.shotName} (${grays.length}f)`;
    els.demoSelect.value = "__upload__";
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

    syncHistoryButtons();
    syncToolUI();
    renderPalette();
    runPropagation();

    const suffix = paddedCount > 0 ? ` (${paddedCount} fitted to ${W}×${H})` : "";
    showToast(`Loaded ${grays.length}f · ${W}×${H}${suffix}`, 2400);
  } catch (err) {
    console.error(err);
    showToast(`Load error: ${err?.message || err}`, 3600);
  }
}

function syncGapUI() {
  els.gapSlider.value = String(state.gapPx);
  els.gapVal.textContent = `${state.gapPx}px`;
  els.gapSliderMobile.value = String(state.gapPx);
  els.gapValMobile.textContent = `${state.gapPx}px`;
}

function toggleOnion() {
  state.showOnion = !state.showOnion;
  els.onionBtn.setAttribute("aria-pressed", String(state.showOnion));
  els.onionBtnMobile.setAttribute("aria-checked", String(state.showOnion));
  renderCanvas();
}

function toggleChecker() {
  state.checkerBg = !state.checkerBg;
  els.bgBtn.setAttribute("aria-pressed", String(state.checkerBg));
  els.bgBtnMobile.setAttribute("aria-checked", String(state.checkerBg));
  els.canvasFrame.classList.toggle("checker", state.checkerBg);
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
  invalidateFrameRenderCache();
  renderCanvas();
  state.lastRecolorMs = performance.now() - t0;
  updateStatsGlobal();
  showToast(`Palette reset (${state.lastRecolorMs.toFixed(1)}ms)`, 1800);
}

function doClearCurrentBarriers() {
  const t = state.currentFrame;
  if (!(state.barriers.get(t)?.length > 0)) return;
  stopPlayback();
  cancelActiveBarrier();
  pushUndoSnapshot();
  state.barriers.delete(t);
  syncToolUI();
  void enqueueBarrierFramesUpdate([t], "Barriers cleared");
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
  els.playIcon.innerHTML = `<path d="M7 5v14l12-7-12-7Z"/>`;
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
  els.playIcon.innerHTML = `<rect x="6" y="5" width="4" height="14"/><rect x="14" y="5" width="4" height="14"/>`;
  renderCanvas();
  updateStatsGlobal();
  state.playRafId = window.requestAnimationFrame(playStep);
}

function closeMenus(restoreFocus = false) {
  const wasExport = !els.exportMenu.hidden;
  const wasMore = !els.moreMenu.hidden;
  const wasShadow = !els.shadowMenu.hidden;
  els.exportMenu.hidden = true;
  els.exportBtn.setAttribute("aria-expanded", "false");
  els.moreMenu.hidden = true;
  els.moreBtn.setAttribute("aria-expanded", "false");
  els.shadowMenu.hidden = true;
  els.shadowBtn.setAttribute("aria-expanded", "false");
  if (restoreFocus) {
    if (wasExport) els.exportBtn.focus();
    else if (wasShadow) els.shadowBtn.focus();
    else if (wasMore) els.moreBtn.focus();
  }
}

function triggerDownload(bytes, filename, mime) {
  const blob = new Blob([bytes], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function handleExport(kind) {
  if (!state.cache || !state.result || state.exportBusy) return;
  closeMenus(true);
  state.exportBusy = true;
  els.exportBtn.disabled = true;
  showToast("Exporting…", 10000);
  await new Promise((r) => window.requestAnimationFrame(() => r()));
  try {
    const base = sanitizeFilename(state.shotName);
    const palSnapshot = clonePalette(state.palette);
    const shadowOpts = getCelShadowOptions();
    if (kind === "psd") {
      const bytes = exportLayeredPsd(state.cache, state.result, palSnapshot, state.currentFrame, shadowOpts);
      triggerDownload(bytes, `${base}_f${state.currentFrame + 1}.psd`, "image/vnd.adobe.photoshop");
      showToast(`Exported ${base}_f${state.currentFrame + 1}.psd`);
    } else if (kind === "psd-zip") {
      const bytes = exportPsdSequenceZip(state.cache, state.result, palSnapshot, shadowOpts);
      triggerDownload(bytes, `${base}_psd.zip`, "application/zip");
      showToast(`Exported ${base}_psd.zip`);
    } else if (kind === "flat-zip") {
      const bytes = await exportFlatPngSequenceZip(state.cache, state.result, palSnapshot, false, shadowOpts);
      triggerDownload(bytes, `${base}_flats.zip`, "application/zip");
      showToast(`Exported ${base}_flats.zip`);
    } else if (kind === "mattes-zip") {
      const bytes = await exportColorMattesZip(state.cache, state.result, palSnapshot);
      triggerDownload(bytes, `${base}_mattes.zip`, "application/zip");
      showToast(`Exported ${base}_mattes.zip`);
    } else if (kind === "ora") {
      const bytes = await exportLayeredOra(state.cache, state.result, palSnapshot, state.currentFrame, shadowOpts);
      triggerDownload(bytes, `${base}_f${state.currentFrame + 1}.ora`, "image/openraster");
      showToast(`Exported ${base}_f${state.currentFrame + 1}.ora`);
    } else if (kind === "spritesheet-zip") {
      const { zipBytes } = await exportSpritesheetBundle(
        state.cache,
        state.result,
        palSnapshot,
        state.fps,
        shadowOpts
      );
      triggerDownload(zipBytes, `${base}_spritesheet.zip`, "application/zip");
      showToast(`Exported ${base}_spritesheet.zip`);
    }
  } catch (err) {
    console.error(err);
    showToast(`Export failed: ${err?.message || err}`, 3600);
  } finally {
    state.exportBusy = false;
    els.exportBtn.disabled = false;
  }
}

function bindEvents() {
  els.demoSelect.addEventListener("change", () => {
    const demo = state.demos.find((d) => d.id === els.demoSelect.value);
    if (demo) {
      void loadDemo(demo).catch((err) => {
        console.error(err);
        showToast(`Load error: ${err?.message || err}`, 3600);
      });
    }
  });

  els.openBtn.addEventListener("click", () => els.fileInput.click());
  els.openBtnMobile.addEventListener("click", () => {
    closeMenus();
    els.fileInput.click();
  });
  els.fileInput.addEventListener("change", () => {
    if (els.fileInput.files?.length) void loadUploadedFiles(els.fileInput.files);
    els.fileInput.value = "";
  });

  els.toolPaintBtn.addEventListener("click", () => setTool("paint"));
  els.toolBarrierBtn.addEventListener("click", () => setTool("barrier"));
  els.toolToggleMobile.addEventListener("click", () => setTool(state.tool === "barrier" ? "paint" : "barrier"));
  els.clearBarriersBtn.addEventListener("click", doClearCurrentBarriers);
  els.clearBarriersBtnMobile.addEventListener("click", () => {
    closeMenus();
    doClearCurrentBarriers();
  });

  const onGapInput = (val) => {
    state.gapPx = Number(val);
    syncGapUI();
  };
  const onGapCommit = () => {
    void analyzeCurrentSequence()
      .then((applied) => {
        if (applied) showToast(`Gap ${state.gapPx}px`);
      })
      .catch((err) => {
        console.error(err);
        showToast(`Analyze error: ${err?.message || err}`, 3600);
      });
  };
  els.gapSlider.addEventListener("input", (e) => onGapInput(e.target.value));
  els.gapSlider.addEventListener("change", onGapCommit);
  els.gapSliderMobile.addEventListener("input", (e) => onGapInput(e.target.value));
  els.gapSliderMobile.addEventListener("change", onGapCommit);

  els.onionBtn.addEventListener("click", toggleOnion);
  els.onionBtnMobile.addEventListener("click", toggleOnion);
  els.bgBtn.addEventListener("click", toggleChecker);
  els.bgBtnMobile.addEventListener("click", toggleChecker);
  els.confBtn.addEventListener("click", toggleConf);

  // Cel Shadow popover + Light Puck controls
  els.shadowBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = els.shadowMenu.hidden;
    closeMenus();
    if (open) {
      if (!state.celShadow.enabled) toggleCelShadow(true);
      els.shadowMenu.hidden = false;
      els.shadowBtn.setAttribute("aria-expanded", "true");
      drawLightPuck();
    }
  });
  els.shadowMenu.addEventListener("click", (e) => e.stopPropagation());
  els.shadowEnabledBtn.addEventListener("click", () => toggleCelShadow());

  let puckDragging = false;
  const updatePuckFromEvent = (e) => {
    const r = els.lightPuck.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    const dx = e.clientX - (r.left + r.width * 0.5);
    const dy = e.clientY - (r.top + r.height * 0.5);
    setLightDirectionFromVector(dx, dy);
  };
  els.lightPuck.addEventListener("pointerdown", (e) => {
    puckDragging = true;
    try {
      els.lightPuck.setPointerCapture(e.pointerId);
    } catch (_) {
      // ignore synthetic events
    }
    updatePuckFromEvent(e);
  });
  els.lightPuck.addEventListener("pointermove", (e) => {
    if (puckDragging) updatePuckFromEvent(e);
  });
  els.lightPuck.addEventListener("pointerup", () => {
    puckDragging = false;
  });
  els.lightPuck.addEventListener("pointercancel", () => {
    puckDragging = false;
  });
  els.lightPuck.addEventListener("keydown", (e) => {
    if (e.key === "Home") {
      e.preventDefault();
      setLightDirectionFromVector(-Math.SQRT1_2, -Math.SQRT1_2);
      return;
    }
    if (e.key === "End") {
      e.preventDefault();
      setLightDirectionFromVector(Math.SQRT1_2, Math.SQRT1_2);
      return;
    }
    let step = 0;
    if (e.key === "ArrowRight" || e.key === "ArrowUp") step = 15;
    else if (e.key === "ArrowLeft" || e.key === "ArrowDown") step = -15;
    if (step !== 0) {
      e.preventDefault();
      const ang = Math.atan2(state.celShadow.lightY, state.celShadow.lightX) + (step * Math.PI) / 180;
      setLightDirectionFromVector(Math.cos(ang), Math.sin(ang));
    }
  });

  els.shadowWidthSlider.addEventListener("input", (e) => {
    state.celShadow.widthPx = Number(e.target.value);
    if (!state.celShadow.enabled) state.celShadow.enabled = true;
    syncShadowUI();
    scheduleShadowRender();
  });
  els.shadowOpacitySlider.addEventListener("input", (e) => {
    state.celShadow.opacity = Number(e.target.value) / 100;
    if (!state.celShadow.enabled) state.celShadow.enabled = true;
    syncShadowUI();
    scheduleShadowRender();
  });
  for (const btn of els.shadowMenu.querySelectorAll("[data-shadow-tint]")) {
    btn.addEventListener("click", () => {
      state.celShadow.tintHex = btn.dataset.shadowTint;
      if (!state.celShadow.enabled) state.celShadow.enabled = true;
      syncShadowUI();
      scheduleShadowRender();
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
  els.undoBtnMobile.addEventListener("click", () => {
    doUndo();
    closeMenus(true);
  });
  els.redoBtn.addEventListener("click", doRedo);
  els.redoBtnMobile.addEventListener("click", () => {
    doRedo();
    closeMenus(true);
  });
  els.resetBtn.addEventListener("click", doResetEdits);
  els.resetBtnMobile.addEventListener("click", () => {
    closeMenus(true);
    doResetEdits();
  });

  els.styleColorInput.addEventListener("input", (e) => {
    if (state.activeSwatchId > 0) applyLinkedPaletteColor(state.activeSwatchId, e.target.value, false);
  });
  els.styleColorInput.addEventListener("change", (e) => {
    if (state.activeSwatchId > 0) applyLinkedPaletteColor(state.activeSwatchId, e.target.value, true);
  });
  els.styleColorInput.addEventListener("blur", () => {
    state.recolorDragActive = null;
  });
  els.resetPaletteBtn.addEventListener("click", doResetPalette);

  els.zoomInBtn.addEventListener("click", () => setZoom(state.zoom + 0.5));
  els.zoomOutBtn.addEventListener("click", () => setZoom(state.zoom - 0.5));
  els.zoomResetBtn.addEventListener("click", () => setZoom(1));

  els.exportBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = els.exportMenu.hidden;
    closeMenus();
    els.exportMenu.hidden = !open;
    els.exportBtn.setAttribute("aria-expanded", String(open));
    if (open) {
      const firstItem = els.exportMenu.querySelector('[role="menuitem"]');
      if (firstItem instanceof HTMLElement) firstItem.focus();
    }
  });
  els.exportMenu.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-export]");
    if (btn) void handleExport(btn.dataset.export);
  });
  els.exportMenu.addEventListener("keydown", (e) => {
    const items = Array.from(els.exportMenu.querySelectorAll('[role="menuitem"]'));
    const cur = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown") {
      e.preventDefault();
      items[(cur + 1) % items.length]?.focus();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      items[(cur - 1 + items.length) % items.length]?.focus();
    }
  });

  els.moreBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = els.moreMenu.hidden;
    closeMenus();
    els.moreMenu.hidden = !open;
    els.moreBtn.setAttribute("aria-expanded", String(open));
    if (open) {
      const firstItem = els.moreMenu.querySelector("button:not([hidden])");
      if (firstItem instanceof HTMLElement) firstItem.focus();
    }
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".menu-wrap")) closeMenus();
  });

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
    els.fpsBtn.textContent = `${state.fps}fps`;
    state.playAccumMs = 0;
    updateStatsGlobal();
  });

  // Pointer handling: single-pointer Barrier Pen drawing OR Paint bucket + zoom pan
  let dragStart = null;
  let didDrag = false;

  els.canvas.addEventListener("pointerdown", (e) => {
    if (e.button === 2 || e.altKey) {
      paintAtCanvasPoint(e.clientX, e.clientY, true);
      return;
    }
    if (state.tool === "barrier" && e.button !== 1) {
      if (state.barrierPointerId !== null) return;
      const pt = clientToCanvasXY(e.clientX, e.clientY, true);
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
    if (state.tool !== "paint" || e.pointerType !== "mouse" || !state.cache) return;
    const pt = clientToCanvasXY(e.clientX, e.clientY, false);
    const nextRid = pt ? state.cache.frames[state.currentFrame].regionMap[pt[1] * state.width + pt[0]] : -1;
    if (nextRid !== state.hoverRid) {
      state.hoverRid = nextRid;
      renderCanvas();
    }
  });

  els.canvas.addEventListener("pointerup", (e) => {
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
          void enqueueBarrierFramesUpdate([t], "Barrier sealed");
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
    if (state.barrierPointerId === e.pointerId) {
      cancelActiveBarrier();
      renderCanvas();
    }
    dragStart = null;
    didDrag = false;
  });
  els.canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  els.canvas.addEventListener("pointerleave", () => {
    if (state.hoverRid !== -1) {
      state.hoverRid = -1;
      renderCanvas();
    }
  });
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
    els.dropVeil.hidden = false;
  });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) els.dropVeil.hidden = true;
  });
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    els.dropVeil.hidden = true;
    if (e.dataTransfer?.files?.length) void loadUploadedFiles(e.dataTransfer.files);
  });

  window.addEventListener("keydown", (e) => {
    if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) {
      if (e.key === "Escape") {
        closeMenus(true);
        return;
      }
      if (e.target === els.styleColorInput && (e.metaKey || e.ctrlKey)) {
        const k = e.key.toLowerCase();
        if (k === "z" && e.shiftKey) { e.preventDefault(); doRedo(); return; }
        if (k === "y") { e.preventDefault(); doRedo(); return; }
        if (k === "z") { e.preventDefault(); doUndo(); return; }
      }
      return;
    }
    if (e.key === "Escape") {
      closeMenus(true);
    } else if (e.key === " ") {
      e.preventDefault();
      togglePlayback();
    } else if (e.key === "ArrowLeft" || e.key === ",") {
      if (e.target === els.lightPuck) return;
      stopPlayback();
      setFrame(state.currentFrame - 1);
    } else if (e.key === "ArrowRight" || e.key === ".") {
      if (e.target === els.lightPuck) return;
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

  els.demoSelect.textContent = "";
  for (const d of state.demos) {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.title;
    els.demoSelect.appendChild(opt);
  }
  if (state.demos.length > 0) {
    await loadDemo(state.demos[0]);
  }
}

boot().catch((err) => {
  console.error(err);
  showToast(String(err.message || err), 5000);
});
