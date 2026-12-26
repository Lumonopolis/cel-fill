import { computeCelShadow, hexToRgb } from "./vendor/cel-fill-core/index.js";

function jar(index, water, empty) {
  const id = "jar-" + index;
  return `<svg class="paint-jar" viewBox="-38 -38 76 76" aria-hidden="true">
    <defs>
      <linearGradient id="${id}-rim" x2=".55" y2="1">
        <stop stop-color="#fff"/><stop offset=".55" stop-color="#d6e5e2" stop-opacity=".62"/>
        <stop offset=".8" stop-color="#f6faf9"/><stop offset="1" stop-color="#c3ceca"/>
      </linearGradient>
      <radialGradient id="${id}-pool" cx=".38" cy=".34" r=".7">
        <stop stop-color="#fff" stop-opacity=".28"/>
        <stop offset=".55" stop-color="#fff" stop-opacity="0"/>
        <stop offset="1" stop-color="#17181a" stop-opacity=".28"/>
      </radialGradient>
    </defs>
    <ellipse cx="2" cy="4" rx="33" ry="32" fill="#1e3228" opacity=".22"/>
    <circle r="31" fill="url(#${id}-rim)" stroke="#283c3c" stroke-opacity=".4" stroke-width="1.2"/>
    <circle r="28.6" fill="none" stroke="#536d66" stroke-opacity=".38"/>
    <circle r="26" fill="${water ? "#d6e6e8" : empty ? "#b9d0c2" : "var(--paint)"}"/>
    <circle r="26" fill="url(#${id}-pool)" stroke="#fff" stroke-opacity=".8"/>
    <path d="M-17 -13A21 21 0 0 1 3 -20.5" fill="none" stroke="#fff" opacity=".87" stroke-width="3.6" stroke-linecap="round"/>
    <path d="M14 19A23 23 0 0 0 22 8" fill="none" stroke="#fff" opacity=".42" stroke-width="1.4" stroke-linecap="round"/>
    ${empty ? '<path d="M-9 0H9M0 -9V9" stroke="#5e6a64" stroke-width="2.4" stroke-linecap="round"/>' : ""}
    ${water ? '<g stroke="#fff" fill="none" stroke-width="1.2"><circle cx="12" cy="-10" r="3.4"/><circle cx="6" cy="-5" r="1.5"/></g>' : ""}
    <g class="pot-brush" transform="rotate(-38)" stroke-linejoin="round">
      <path d="M-45 -1H23L30 3L23 7H-45A4 4 0 0 1 -45 -1" opacity=".24" fill="#301f18"/>
      <path d="M-44 -3L14 -3.4V3.4L-44 3A3 3 0 0 1 -44 -3Z" fill="#c9a26b" stroke="#6e5536"/>
      <path d="M-44 -1.5H13" stroke="#f6d398"/>
      <path d="M-44 2H13" stroke="#aa7640"/>
      <path d="M21 -4Q29 -4 32 1Q29 0 26 3L21 4Z" fill="var(--paint)" stroke="#17181a"/>
      <path d="M22 -2Q27 -2 28 -.7" fill="none" stroke="#fff" opacity=".52"/>
      <rect x="11" y="-4" width="11" height="8" rx=".8" fill="#b9bcbc" stroke="#545553" stroke-width=".8"/>
      <path d="M12 -2.4H21" stroke="#fff"/>
      <path d="M12 2.4H21M13 -3.5V3.5M15 -3.5V3.5" stroke="#5e6a64" stroke-width=".7"/>
    </g>
  </svg>`;
}

export function mountPots(container, { select, remix, add }) {
  const mix = document.createElement("label");
  mix.id = "styleColorLabel";
  mix.innerHTML = '<span id="styleColorHex"></span><input id="styleColorInput" type="color">';
  const picker = mix.querySelector("input");
  const hex = mix.querySelector("span");
  let current, pending = false;
  let slots = [];
  picker.addEventListener("input", () => {
    pending = true;
    remix(current, picker.value, false);
  });
  function commit() {
    if (pending) {
      pending = false;
      remix(current, picker.value, true);
    }
  }
  picker.addEventListener("change", () => { pending = true; commit(); });
  picker.addEventListener("blur", commit);
  container.setAttribute("role", "group");

  function build(items) {
    const nodes = items.map(({ id, name }, i) => {
      const slot = document.createElement("div");
      slot.className = "paint-slot";
      const btn = document.createElement("button");
      btn.className = "paint-pot";
      btn.type = "button";
      const isNew = id === null;
      const label = id ? String(i + 1).padStart(2, "0") + " " + name.replace(/^(Color|Custom) \d+$/, "$1") : name;
      btn.innerHTML = jar(i, id === 0, isNew) + '<span class="dy"></span>';
      const tape = btn.querySelector(".dy");
      tape.textContent = label;
      if (isNew) {
        btn.id = "newPot";
        btn.title = "New paint color";
        btn.addEventListener("click", () => add());
      } else {
        btn.dataset.swatchId = id;
        btn.title = id ? `${name} (${i + 1})` : "Erase to transparent (0)";
        btn.addEventListener("click", () => select(id));
        if (id) btn.addEventListener("dblclick", () => picker.click());
      }
      slot.append(btn);
      return { id, name, slot, btn, tape };
    });
    container.replaceChildren(...nodes.map(n => n.slot));
    return nodes;
  }

  return (palette, activeId) => {
    const items = [...palette, { id: 0, name: "Erase", hex: "#d6e6e8" }, { id: null, name: "New" }];
    const rebuild = slots.length !== items.length || items.some((item, i) =>
      slots[i].id !== item.id || slots[i].name !== item.name);
    if (rebuild) slots = build(items);
    const active = slots.find(n => n.id === activeId && n.id !== null);
    for (const [i, node] of slots.entries()) {
      if (node.id === null) continue;
      const color = items[i].hex;
      if (node.color !== color) {
        node.btn.style.setProperty("--paint", color);
        node.color = color;
      }
      node.btn.setAttribute("aria-pressed", String(node === active));
      node.tape.classList.toggle("on", node === active);
    }
    mix.hidden = picker.disabled = !active?.id;
    if (!active?.id) picker.setAttribute("aria-label", "Eraser active — select a color swatch to edit");
    const home = active || slots.at(-1);
    if (mix.parentNode !== home.slot) home.slot.append(mix);
    if (active?.id) {
      const text = `Remix ${active.name} across all frames`;
      mix.title = text;
      picker.setAttribute("aria-label", text);
      if (picker.value !== active.color.toLowerCase()) picker.value = active.color;
      hex.textContent = active.color.toUpperCase();
    }
    if (rebuild || current !== activeId) {
      pending = false;
      const over = home.slot.getBoundingClientRect();
      const box = container.getBoundingClientRect();
      if (over.right > box.right || over.left < box.left) {
        container.scrollLeft += (over.left + over.right - box.left - box.right) * container.clientWidth / (2 * box.width);
      }
    }
    current = activeId;
  };
}

function slider(el, name, min, max, step, project, change, wrap = false) {
  el.tabIndex = 0;
  el.setAttribute("role", "slider");
  el.setAttribute("aria-label", name);
  el.setAttribute("aria-valuemin", min);
  el.setAttribute("aria-valuemax", max);
  const clamp = v => Math.max(min, Math.min(max, v));
  function read(e) {
    const value = project(e);
    if (value !== null) return clamp(Math.round(value));
    return Number(el.getAttribute("aria-valuenow"));
  }
  el.addEventListener("pointerdown", e => {
    if (e.button !== 0 || !e.isPrimary) return;
    el.setPointerCapture(e.pointerId);
    el.focus({ preventScroll: true });
    change(read(e), false);
  });
  el.addEventListener("pointermove", e => {
    if (el.hasPointerCapture(e.pointerId)) change(read(e), false);
  });
  el.addEventListener("pointerup", e => {
    if (el.hasPointerCapture(e.pointerId)) change(read(e), true);
  });
  el.addEventListener("pointercancel", () => change(Number(el.getAttribute("aria-valuenow")), true));
  el.addEventListener("keydown", e => {
    let v = Number(el.getAttribute("aria-valuenow"));
    switch (e.key) {
      case "Home": v = wrap ? -135 : min; break;
      case "End": v = wrap ? 45 : max; break;
      case "ArrowUp": case "ArrowRight": v += step; break;
      case "ArrowDown": case "ArrowLeft": v -= step; break;
      case "PageUp": v += step * 10; break;
      case "PageDown": v -= step * 10; break;
      default: return;
    }
    e.preventDefault();
    e.stopPropagation();
    if (wrap && (v > max || v < min)) v += v > max ? -360 : 360;
    change(clamp(v), true);
  });
}

function sample(kind, i) {
  if (kind === "gap") {
    const r = i * .56 + 1;
    return `<svg viewBox="-12 -8 24 16"><path d="M${-r-4} -6V6M${r+4} -6V6M${-r-4} 0h4M${r} 0h4" stroke="currentColor" stroke-width="2.2"/></svg>`;
  }
  if (kind === "width") {
    return `<svg viewBox="0 0 12 14"><path d="M0 0H12V14H0Z" fill="#cfcde0"/><path d="M${11-i*1.1} 0H12V14H${11-i*1.1}Z" fill="#6e6c92"/></svg>`;
  }
  return `<svg viewBox="0 0 14 14"><rect width="14" height="14" rx="1.5" fill="#3e3c6e" opacity="${.08+i*.08}"/></svg>`;
}

export function mountGauge(el, { label, kind, min, max, change }) {
  el.classList.add("paint-gauge");
  el.dataset.kind = kind;
  el.innerHTML = `<div class="gauge-caption"><span></span><span></span></div>
    <div class="paint-track"><div class="paint-samples">${Array.from({length:11}, (_,i) => sample(kind,i)).join("")}
      <div class="paint-window"></div></div></div>`;
  el.querySelector(".gauge-caption span").textContent = label;
  const valueLabel = el.querySelector(".gauge-caption span:last-child");
  const track = el.querySelector(".paint-samples");
  const handle = el.querySelector(".paint-window");
  slider(el, label, min, max, 1, e => {
    const r = track.getBoundingClientRect();
    return min + (max - min) * (e.clientX - r.left) / r.width;
  }, change);
  return value => {
    const text = value + (kind === "depth" ? "%" : " PX");
    valueLabel.textContent = text;
    handle.style.left = (value - min) / (max - min) * 100 + "%";
    el.setAttribute("aria-valuenow", value);
    el.setAttribute("aria-valuetext", text);
  };
}

function ticks(radius, length) {
  return Array.from({ length: 8 }, (_, i) =>
    `<path d="M${radius} 0h${length}" transform="rotate(${i*45})"/>`).join("");
}

function sphere(canvas) {
  const side = 120;
  const labels = new Int32Array(side * side);
  for (let i = 0; i < labels.length; i++) {
    const dx = (i % side) - (side - 1) / 2, dy = Math.floor(i / side) - (side - 1) / 2;
    if (dx * dx + dy * dy <= side * side / 4) labels[i] = 1;
  }
  const c = canvas.getContext("2d");
  const frame = c.createImageData(side, side);
  const base = [236, 220, 203];
  let mask, key;
  return (angle, color, opacity, width) => {
    const light = angle * Math.PI / 180;
    const next = angle + ":" + width;
    if (next !== key) {
      mask = computeCelShadow(labels, side, side, {
        lightX: Math.cos(light), lightY: Math.sin(light), widthPx: width * side / 74, softness: .15,
      });
      key = next;
    }
    const tint = hexToRgb(color);
    const dark = base.map((v, i) => v * (1 - tint[i] / 255) * opacity / 255);
    for (let i = 0; i < mask.length; i++) {
      const j = i * 4;
      frame.data[j] = base[0] - dark[0] * mask[i];
      frame.data[j+1] = base[1] - dark[1] * mask[i];
      frame.data[j+2] = base[2] - dark[2] * mask[i];
      frame.data[j+3] = 255;
    }
    c.putImageData(frame, 0, 0);
  };
}

export function mountBall(el, change) {
  el.innerHTML = `<canvas width="120" height="120" aria-hidden="true"></canvas>
    <svg viewBox="0 0 124 148" aria-hidden="true">
      <g transform="translate(62 62)" fill="none" stroke="currentColor">
        <circle r="54.5" stroke="#283c3c" stroke-width="1.2" stroke-opacity=".46" stroke-dasharray="2 4"/>
        <g stroke="#5e6a64" stroke-width="1.25">${ticks(49.5,10)}</g>
        <circle r="37" stroke-width="2"/>
        <g class="paint-sun" stroke-linecap="round">
          <circle r="10" fill="#ffd24a" stroke-width="2"/>
          <g stroke-width="1.65">${ticks(13,4)}</g>
        </g>
      </g>
      <text x="62" y="146" text-anchor="middle" fill="currentColor"></text>
    </svg>`;
  const paint = sphere(el.querySelector("canvas"));
  const sun = el.querySelector(".paint-sun");
  const caption = el.querySelector("text");
  const svg = el.querySelector("svg");
  slider(el, "Light direction", -180, 180, 5, e => {
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const dx = p.x - 62, dy = p.y - 62;
    return Math.hypot(dx, dy) < 3 ? null : Math.atan2(dy, dx) * 180 / Math.PI;
  }, change, true);
  return (angle, tint, opacity, width) => {
    const a = angle * Math.PI / 180;
    const degrees = Math.round(angle);
    paint(angle, tint, opacity, width);
    sun.setAttribute("transform", `translate(${54.5*Math.cos(a)} ${54.5*Math.sin(a)})`);
    el.setAttribute("aria-valuenow", degrees);
    el.setAttribute("aria-valuetext", degrees + "°");
    caption.textContent = degrees + "°";
  };
}
