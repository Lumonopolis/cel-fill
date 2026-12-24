import {
  analyzeShot,
  exportColorMattesZip,
  exportFlatPngSequenceZip,
  exportLayeredOra,
  exportSpritesheetBundle,
  getActiveBackend,
  hexToRgb,
  initWasm,
  propagateLabels,
} from "./vendor/cel-fill-core/index.js";

const LOW_CONF_THRESH = 0.12;
const MIN_TRIAGE_AREA = 350;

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
  fileInput: document.getElementById("fileInput"),
  gapSlider: document.getElementById("gapSlider"),
  gapVal: document.getElementById("gapVal"),
  gapSliderMobile: document.getElementById("gapSliderMobile"),
  gapValMobile: document.getElementById("gapValMobile"),
  onionBtn: document.getElementById("onionBtn"),
  onionBtnMobile: document.getElementById("onionBtnMobile"),
  bgBtn: document.getElementById("bgBtn"),
  bgBtnMobile: document.getElementById("bgBtnMobile"),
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

const state = {
  demos: [],
  activeDemo: null,
  shotName: "shot",
  width: 768,
  height: 480,
  lineGrays: [],
  gapPx: 8,
  fps: 12,
  palette: [],
  defaultPalette: [],
  paletteRev: 0,
  swatchRgbMap: new Map(),
  activeSwatchId: 1,
  recolorDragActive: null, // { swatchId: number, origHex: string } | null
  cache: null,
  result: null,
  // Spatial anchors survive Gap-slider re-segmentation cleanly on both demos and uploads!
  anchors: [], // Array<{ frame: number, x: number, y: number, label: number }>
  edits: new Map(), // Map<frameIdx, Map<rid, labelId>> derived from anchors
  undoStack: [], // Array<{ anchors, palette }>
  redoStack: [],
  currentFrame: 0,
  hoverRid: -1,
  showOnion: false,
  showConf: false,
  checkerBg: false,
  playing: false,
  playTimer: 0,
  zoom: 1,
  panX: 0,
  panY: 0,
  exportBusy: false,
  loadToken: 0,
  lastRippleMs: 0,
  lastRecolorMs: 0,
  lastAnalyzeMsPerFrame: 0,
};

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

function captureHistorySnapshot() {
  return {
    anchors: cloneAnchors(state.anchors),
    palette: clonePalette(state.palette),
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

function selectActiveSwatch(nextId) {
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
    analyzeMsPerFrame: Number(state.lastAnalyzeMsPerFrame.toFixed(2)),
    rippleMs: Number(state.lastRippleMs.toFixed(2)),
    recolorMs: Number(state.lastRecolorMs.toFixed(2)),
    paletteRev: state.paletteRev,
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

  // If a drag is active for a different swatch, finalize it cleanly first
  if (state.recolorDragActive && state.recolorDragActive.swatchId !== swatchId) {
    state.recolorDragActive = null;
  }

  if (curHex !== normalized) {
    // Push baseline undo entry on first drag tick so Undo works immediately even without a change event!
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
        // User dragged away and returned to original hex before releasing -> drop no-op undo entry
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

// Cached base pixels for current frame (avoids full W*H loop on desktop mouse hover!)
let baseFrameKey = "";
let basePixels = null;
let imgDataCache = null;

function invalidateFrameRenderCache() {
  baseFrameKey = "";
}

function runPropagation() {
  if (!state.cache) return;
  state.edits = projectAnchorsToEdits();
  const t0 = performance.now();
  state.result = propagateLabels(state.cache, state.edits);
  state.lastRippleMs = performance.now() - t0;
  invalidateFrameRenderCache();
  updateStatsGlobal();
  updateConfidenceJump();
  renderTimeline();
  renderCanvas();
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

  // Eraser (background = 0)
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

  // Add custom swatch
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
    pill.classList.toggle("has-key", hasKey);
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
  const frame = state.cache.frames[t];
  const rm = frame.regionMap;
  const ink = frame.inkAlpha;
  const rLabels = state.result.regionLabels[t];
  const rConf = state.result.regionConf[t];
  const pal = state.swatchRgbMap;
  const prevInk = state.showOnion && t > 0 ? state.cache.frames[t - 1].inkAlpha : null;
  const showConf = state.showConf;
  const checker = state.checkerBg;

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
    } else if (checker) {
      alpha = 0;
    }

    // Electric magenta heatmap tint pops cleanly against warm skin, orange scarves, and red posts
    if (showConf && rid > 0 && frame.regions[rid].area >= MIN_TRIAGE_AREA && rConf[rid] < LOW_CONF_THRESH) {
      const tint = Math.min(0.68, 0.42 + (LOW_CONF_THRESH - rConf[rid]) * 2.0);
      r = Math.round(r * (1 - tint) + 236 * tint);
      g = Math.round(g * (1 - tint) + 46 * tint);
      b = Math.round(b * (1 - tint) + 153 * tint);
      alpha = 255;
    }

    // Previous-frame onion skin cyan-blue ghost
    if (prevInk && prevInk[i] > 28) {
      const oa = (prevInk[i] / 255) * 0.32;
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

    if (ia > 0) {
      const a = ia / 255;
      if (alpha === 0) {
        r = 18;
        g = 18;
        b = 24;
        alpha = ia;
      } else {
        const inv = 1 - a;
        r = Math.round(r * inv + 18 * a);
        g = Math.round(g * inv + 18 * a);
        b = Math.round(b * inv + 24 * a);
      }
    }

    basePixels[off] = r;
    basePixels[off + 1] = g;
    basePixels[off + 2] = b;
    basePixels[off + 3] = alpha;
  }
}

function renderCanvas() {
  if (!state.cache || !state.result) return;
  const t = state.currentFrame;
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

  const key = `${t}|${state.showOnion}|${state.showConf}|${state.checkerBg}|${state.palette.length}|${state.paletteRev}`;
  if (baseFrameKey !== key) {
    rebuildBaseFramePixels(t);
    baseFrameKey = key;
  }

  const data = imgDataCache.data;
  data.set(basePixels);

  // Fast localized bbox hover highlight (touches only hovered region bbox, zero 1080p stutter!)
  const frame = state.cache.frames[t];
  if (state.hoverRid > 0 && state.hoverRid < frame.nRegions) {
    const reg = frame.regions[state.hoverRid];
    const [x0, y0, x1, y1] = reg.bbox;
    const rm = frame.regionMap;
    const rid = state.hoverRid;
    for (let y = y0; y <= y1; y++) {
      const row = y * W;
      for (let x = x0; x <= x1; x++) {
        if (rm[row + x] === rid) {
          const off = (row + x) << 2;
          data[off] = Math.round(data[off] * 0.85 + 59 * 0.15);
          data[off + 1] = Math.round(data[off + 1] * 0.85 + 130 * 0.15);
          data[off + 2] = Math.round(data[off + 2] * 0.85 + 246 * 0.15);
          data[off + 3] = 255;
        }
      }
    }
  }

  ctx.putImageData(imgDataCache, 0, 0);

  // High-contrast dual-stroke cyan/white focus ring on largest uncertain region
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
  const T = state.cache.frames.length;
  state.currentFrame = ((t % T) + T) % T;
  state.hoverRid = -1;
  renderTimeline();
  renderCanvas();
  const pill = els.framesStrip.children[state.currentFrame];
  if (pill) pill.scrollIntoView({ block: "nearest", inline: "nearest" });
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

function paintAtCanvasPoint(clientX, clientY, eyedropper = false) {
  if (!state.cache || !state.result) return;
  state.recolorDragActive = null;
  const rect = els.canvas.getBoundingClientRect();
  const x = Math.floor(((clientX - rect.left) / rect.width) * state.width);
  const y = Math.floor(((clientY - rect.top) / rect.height) * state.height);
  if (x < 0 || x >= state.width || y < 0 || y >= state.height) return;

  const t = state.currentFrame;
  const rid = state.cache.frames[t].regionMap[y * state.width + x];
  if (rid <= 0) return;

  if (eyedropper) {
    selectActiveSwatch(state.result.regionLabels[t][rid]);
    return;
  }

  pushUndoSnapshot();
  // Replace any prior anchor inside the same region on the same frame to keep anchors lean
  const rm = state.cache.frames[t].regionMap;
  const W = state.width;
  state.anchors = state.anchors.filter((a) => !(a.frame === t && rm[a.y * W + a.x] === rid));
  state.anchors.push({ frame: t, x, y, label: state.activeSwatchId });
  runPropagation();
}

function analyzeCurrentSequence() {
  if (state.lineGrays.length === 0) return;
  const t0 = performance.now();
  state.cache = analyzeShot(state.lineGrays, state.width, state.height, {
    maxGapPx: state.gapPx,
  });
  state.lastAnalyzeMsPerFrame = (performance.now() - t0) / state.lineGrays.length;
  runPropagation();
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
  setZoom(1);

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

  state.activeDemo = demo;
  state.shotName = demo.id;
  state.width = demo.width;
  state.height = demo.height;
  state.fps = demo.fps;
  state.gapPx = demo.defaultGapPx;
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
  syncHistoryButtons();
  syncGapUI();
  els.fpsBtn.textContent = `${state.fps}fps`;
  if (els.artCredit) {
    if (demo.creditShort && demo.sourceUrl) {
      els.artCredit.textContent = demo.creditShort;
      els.artCredit.href = demo.sourceUrl;
      els.artCredit.title = demo.credit || demo.creditShort;
      els.artCredit.hidden = false;
    } else {
      els.artCredit.hidden = true;
    }
  }
  renderPalette();
  analyzeCurrentSequence();
}

async function loadUploadedFiles(fileList) {
  const token = ++state.loadToken;
  try {
    const files = Array.from(fileList)
      .filter((f) => f.type.startsWith("image/"))
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
    if (files.length === 0) {
      showToast("No image files selected", 2200);
      return;
    }

    stopPlayback();
    setZoom(1);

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
        // Aspect-preserving center fit (never distort mismatched frames)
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

    state.activeDemo = null;
    if (els.artCredit) els.artCredit.hidden = true;
    state.shotName = files[0].name.replace(/\.[^.]+$/, "");
    state.width = W;
    state.height = H;
    state.lineGrays = grays;
    state.currentFrame = 0;
    state.palette = DEFAULT_UPLOAD_PALETTE.map((s) => ({ ...s }));
    state.defaultPalette = clonePalette(state.palette);
    state.paletteRev++;
    state.lastRecolorMs = 0;
    state.recolorDragActive = null;
    state.activeSwatchId = 1;
    state.anchors = [];
    state.undoStack = [];
    state.redoStack = [];
    syncHistoryButtons();
    renderPalette();
    analyzeCurrentSequence();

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

function doUndo() {
  if (state.undoStack.length === 0) return;
  state.recolorDragActive = null;
  state.redoStack.push(captureHistorySnapshot());
  const snap = state.undoStack.pop();
  const anchorsChanged = !anchorsEqual(snap.anchors, state.anchors);
  state.anchors = snap.anchors;
  state.palette = snap.palette;
  state.paletteRev++;
  if (state.activeSwatchId !== 0 && !state.palette.some((s) => s.id === state.activeSwatchId)) {
    state.activeSwatchId = state.palette[0]?.id ?? 0;
  }
  syncHistoryButtons();
  renderPalette();
  if (anchorsChanged) {
    runPropagation();
  } else {
    invalidateFrameRenderCache();
    renderCanvas();
    updateStatsGlobal();
  }
}

function doRedo() {
  if (state.redoStack.length === 0) return;
  state.recolorDragActive = null;
  state.undoStack.push(captureHistorySnapshot());
  const snap = state.redoStack.pop();
  const anchorsChanged = !anchorsEqual(snap.anchors, state.anchors);
  state.anchors = snap.anchors;
  state.palette = snap.palette;
  state.paletteRev++;
  if (state.activeSwatchId !== 0 && !state.palette.some((s) => s.id === state.activeSwatchId)) {
    state.activeSwatchId = state.palette[0]?.id ?? 0;
  }
  syncHistoryButtons();
  renderPalette();
  if (anchorsChanged) {
    runPropagation();
  } else {
    invalidateFrameRenderCache();
    renderCanvas();
    updateStatsGlobal();
  }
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

function doResetEdits() {
  if (state.anchors.length === 0) return;
  state.recolorDragActive = null;
  pushUndoSnapshot();
  state.anchors = [];
  runPropagation();
}

function stopPlayback() {
  state.playing = false;
  clearInterval(state.playTimer);
  els.playBtn.setAttribute("aria-label", "Play");
  els.playIcon.innerHTML = `<path d="M7 5v14l12-7-12-7Z"/>`;
}

function togglePlayback() {
  if (!state.cache || state.cache.frames.length <= 1) return;
  if (state.playing) {
    stopPlayback();
    return;
  }
  state.playing = true;
  els.playBtn.setAttribute("aria-label", "Pause");
  els.playIcon.innerHTML = `<rect x="6" y="5" width="4" height="14"/><rect x="14" y="5" width="4" height="14"/>`;
  state.playTimer = window.setInterval(() => {
    setFrame(state.currentFrame + 1);
  }, Math.round(1000 / state.fps));
}

function closeMenus(restoreFocus = false) {
  const wasExport = !els.exportMenu.hidden;
  const wasMore = !els.moreMenu.hidden;
  els.exportMenu.hidden = true;
  els.exportBtn.setAttribute("aria-expanded", "false");
  els.moreMenu.hidden = true;
  els.moreBtn.setAttribute("aria-expanded", "false");
  if (restoreFocus) {
    if (wasExport) els.exportBtn.focus();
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
  closeMenus();
  state.exportBusy = true;
  els.exportBtn.disabled = true;
  showToast("Exporting…", 10000);
  // Yield one paint tick so busy state & toast render before heavy encoding
  await new Promise((r) => window.requestAnimationFrame(() => r()));
  try {
    const base = state.shotName || "cel-fill";
    const palSnapshot = clonePalette(state.palette);
    if (kind === "flat-zip") {
      const bytes = await exportFlatPngSequenceZip(state.cache, state.result, palSnapshot, false);
      triggerDownload(bytes, `${base}_flats.zip`, "application/zip");
      showToast(`Exported ${base}_flats.zip`);
    } else if (kind === "mattes-zip") {
      const bytes = await exportColorMattesZip(state.cache, state.result, palSnapshot);
      triggerDownload(bytes, `${base}_mattes.zip`, "application/zip");
      showToast(`Exported ${base}_mattes.zip`);
    } else if (kind === "ora") {
      const bytes = await exportLayeredOra(state.cache, state.result, palSnapshot, state.currentFrame);
      triggerDownload(bytes, `${base}_f${state.currentFrame + 1}.ora`, "image/openraster");
      showToast(`Exported ${base}_f${state.currentFrame + 1}.ora`);
    } else if (kind === "spritesheet-zip") {
      const { zipBytes } = await exportSpritesheetBundle(state.cache, state.result, palSnapshot, state.fps);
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
    if (demo) void loadDemo(demo);
  });

  els.openBtn.addEventListener("click", () => els.fileInput.click());
  els.fileInput.addEventListener("change", () => {
    if (els.fileInput.files?.length) void loadUploadedFiles(els.fileInput.files);
    els.fileInput.value = "";
  });

  const onGapInput = (val) => {
    state.gapPx = Number(val);
    syncGapUI();
  };
  const onGapCommit = () => {
    // Re-segment with new gap radius and cleanly re-project ALL user spatial anchors!
    analyzeCurrentSequence();
    showToast(`Gap ${state.gapPx}px`);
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
    closeMenus();
  });
  els.redoBtn.addEventListener("click", doRedo);
  els.redoBtnMobile.addEventListener("click", () => {
    doRedo();
    closeMenus();
  });
  els.resetBtn.addEventListener("click", doResetEdits);
  els.resetBtnMobile.addEventListener("click", () => {
    doResetEdits();
    closeMenus();
  });

  // Live Linked Style Palette recoloring (<5 ms across all frames!)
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
  });
  els.exportMenu.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-export]");
    if (btn) void handleExport(btn.dataset.export);
  });

  els.moreBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = els.moreMenu.hidden;
    closeMenus();
    els.moreMenu.hidden = !open;
    els.moreBtn.setAttribute("aria-expanded", String(open));
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".menu-wrap")) closeMenus();
  });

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
    if (state.playing) {
      stopPlayback();
      togglePlayback();
    }
  });

  // Pointer pan (when zoomed > 1x and dragged > 6px) + click/tap paint
  let dragStart = null;
  let didDrag = false;
  els.canvas.addEventListener("pointerdown", (e) => {
    if (e.button === 2 || e.altKey) {
      paintAtCanvasPoint(e.clientX, e.clientY, true);
      return;
    }
    dragStart = { x: e.clientX, y: e.clientY, px: state.panX, py: state.panY };
    didDrag = false;
    if (state.zoom > 1) els.canvas.setPointerCapture(e.pointerId);
  });
  els.canvas.addEventListener("pointermove", (e) => {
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
    if (e.pointerType !== "mouse" || !state.cache) return;
    const rect = els.canvas.getBoundingClientRect();
    const x = Math.floor(((e.clientX - rect.left) / rect.width) * state.width);
    const y = Math.floor(((e.clientY - rect.top) / rect.height) * state.height);
    const nextRid =
      x >= 0 && x < state.width && y >= 0 && y < state.height
        ? state.cache.frames[state.currentFrame].regionMap[y * state.width + x]
        : -1;
    if (nextRid !== state.hoverRid) {
      state.hoverRid = nextRid;
      renderCanvas();
    }
  });
  els.canvas.addEventListener("pointerup", (e) => {
    if (dragStart && !didDrag && e.button !== 2 && !e.altKey) {
      paintAtCanvasPoint(e.clientX, e.clientY, false);
    }
    dragStart = null;
    didDrag = false;
  });
  els.canvas.addEventListener("pointercancel", () => {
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
      stopPlayback();
      setFrame(state.currentFrame - 1);
    } else if (e.key === "ArrowRight" || e.key === ".") {
      stopPlayback();
      setFrame(state.currentFrame + 1);
    } else if (e.key.toLowerCase() === "c") {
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

// Expose deterministic browser benchmark hook for Playwright 1080p WASM verification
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

async function boot() {
  bindEvents();
  try {
    await initWasm("./vendor/cel-fill-core/cel_fill_accel.wasm");
  } catch (err) {
    console.warn("WASM init failed; falling back to pure-TS pixel core:", err);
  }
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
