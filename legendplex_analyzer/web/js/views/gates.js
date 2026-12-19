// The Gates step. Plate mode: the contact sheet of all wells. Well mode: one well in full detail.
import { remPx } from "../display.js";
import { html, useRef, useState, useEffect, useLayoutEffect, useMemo, signal } from "../lib.js";
import { getJSON } from "../api.js";
import { T } from "../lang.js";
import {
  analysis, state, sel, view, beads, beadById, sizes, wellById, signalIndex, reviewOpen, plateGates, plateBands,
  send, wellEvents, cachedWellEvents, eventsTick, eventGeneration, plateEvents, loadPlateEvents, inspected, brush, markInspectedAndNext,
  nextWellInOrder, channelNames, toggleMulti, clearMulti, replicatesOf, sessionId, confirmPlateEdit,
} from "../store.js";
import { ROW_LETTERS, COLS, wellName, int, num, compact, dilutionText, ALL_WELLS, wellRC, textWidth } from "../format.js";
import { linear, log } from "../plot/scale.js";
import { drawDensity, debrisTest } from "../plot/density.js";
import { containsFn, ellipsePath } from "../plot/geometry.js";
import { histLog, smooth, maxOf, histPath } from "../plot/hist.js";
import { useSize } from "../plot/size.js";
import { theme, beadColor } from "../color.js";
import { ScatterPlot, scatterDomain, countIn } from "./scatter.js";
import { ClassPanel, ReporterStrip } from "./classplot.js";
import { proposalPreview } from "./assistant.js";
import { StatusIcon, Icon, BeadLabel } from "./common.js";

export function chName(kind) {
  const ch = channelNames.value?.[kind];
  return ch ? `${T.channels[kind]} (${ch})` : T.channels[kind];
}

/** Events of all wells in one set of arrays, for the overlaid plot. */
const merged = { src: null, ev: null };
function mergedPlate() {
  const pe = plateEvents.value;
  if (!pe) return null;
  if (merged.src === pe) return merged.ev;
  const list = Object.values(pe);
  const n = list.reduce((s, e) => s + e.n, 0);
  const out = { n, fsc: new Float32Array(n), ssc: new Float32Array(n), cls: new Float32Array(n), rep: new Float32Array(n) };
  let o = 0;
  for (const e of list) {
    for (const f of ["fsc", "ssc", "cls", "rep"]) out[f].set(e[f], o);
    o += e.n;
  }
  merged.src = pe;
  merged.ev = out;
  return out;
}

function wellDescription(w) {
  if (!w) return "";
  if (w.label) return w.label;
  if (w.type === "standard" || w.type === "blank") return w.label || T.types[w.type];
  if (w.type === "empty") return T.types.empty;
  return [w.name, w.group, w.type === "sample" ? dilutionText(w.dilution) : ""].filter(Boolean).join(", ");
}

function wellsNeedingLook() {
  const out = new Map();
  for (const it of reviewOpen.value) {
    if (it.stage !== "gates" && it.stage !== "signals") continue;
    for (const w of it.wells ?? []) if (!out.has(w)) out.set(w, it);
  }
  for (const it of reviewOpen.value) for (const w of it.wells ?? []) if (!out.has(w) && wellById.value[w]?.status !== "ok") out.set(w, it);
  for (const w of analysis.value?.wells ?? []) {
    if ((w.status === "decide" || w.status === "look") && !out.has(w.well)) out.set(w.well, { severity: w.status, title: T.status[w.status] });
  }
  return [...out.entries()];
}

// ------------------------------------------------------------------ toolbar
/** Plate ovals proposed by the tightness slider while it moves, with the counts they would give. */
export const tightPreview = signal(null);

function median(v) {
  const s = [...v].sort((x, y) => x - y);
  return s.length ? s[Math.floor(s.length / 2)] : null;
}

function Tightness() {
  const st = state.value?.session?.gating?.tightness ?? analysis.value?.plate?.tightness ?? 0.2;
  const [v, setV] = useState(st);
  const timer = useRef(null);
  useEffect(() => { setV(st); tightPreview.value = null; }, [st]);
  const ask = (t) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      getJSON(`/sessions/${sessionId.value}/gate_counts?tightness=${t}`)
        .then((r) => { tightPreview.value = { tightness: t, ovals: r.ovals || r.gates || {}, wells: r.wells || r.counts || {} }; })
        .catch((e) => { if (!(e.status === 409 && e.body?.superseded)) tightPreview.value = null; });
    }, 140);
  };
  const p = tightPreview.value;
  const now = median((analysis.value?.wells ?? []).filter((w) => w.type !== "empty").map((w) => Object.values(w.gates || {}).reduce((n, g) => n + (g?.n ?? 0), 0)));
  const then = p ? median(Object.values(p.wells).map((c) => Object.values(c).reduce((n, x) => n + (x || 0), 0))) : null;
  return html`<label class="slider" title=${T.gates.tightnessHelp}>
    ${T.gates.tightness}
    <span class="tight-dir">${T.gates.wider}</span>
    <input type="range" min="0.05" max="0.5" step="0.05" value=${v} aria-describedby="tight-help"
      onInput=${(e) => { const t = parseFloat(e.target.value); setV(t); ask(t); }}
      onChange=${(e) => send([{ type: "set_gating", tightness: parseFloat(e.target.value) }])} />
    <span class="tight-dir">${T.gates.tighter}</span>
    <output>${v.toFixed(2)}</output>
    ${now != null ? html`<span class="tight-counts">${then != null && p.tightness !== st ? T.gates.tightCounts(int(then), int(now)) : T.gates.tightNow(int(now))}</span>` : null}
    <span id="tight-help" class="sr-only">${T.gates.tightnessHelp}</span>
  </label>`;
}

function GatesToolbar() {
  const modeV = view.gatesMode.value;
  const a = analysis.value;
  const used = a.wells.filter((w) => w.type !== "empty");
  const insp = [...inspected.value].filter((w) => wellById.value[w]?.type !== "empty").length;
  const w = wellById.value[sel.well.value];
  const go = (d) => {
    const list = used.map((x) => x.well).sort((p, q) => wellRC(p)[1] - wellRC(q)[1] || wellRC(p)[0] - wellRC(q)[0]);
    const i = list.indexOf(sel.well.value);
    sel.well.value = list[(i + d + list.length) % list.length];
  };
  return html`<div class="toolbar">
    <div class="seg" role="group" aria-label=${T.gates.modeLabel}>
      <button aria-pressed=${modeV === "plate"} onClick=${() => { view.gatesMode.value = "plate"; }}>${T.gates.plateMode}</button>
      <button aria-pressed=${modeV === "well"} onClick=${() => { view.gatesMode.value = "well"; }}>${T.gates.wellMode}</button>
    </div>
    ${modeV === "plate" ? html`
      <div class="seg" role="group" aria-label=${T.gates.thumbLabel}>
        <button aria-pressed=${view.thumbKind.value === "scatter"} onClick=${() => { view.thumbKind.value = "scatter"; }}>${T.gates.thumbScatter}</button>
        <button aria-pressed=${view.thumbKind.value === "bands"} onClick=${() => { view.thumbKind.value = "bands"; }}>${T.gates.thumbBands}</button>
      </div>
      <${Tightness} />
      <span class="grow"></span>
      <span class="count-note hide-narrow">${T.gates.inspected(insp, used.length)}</span>
    ` : html`
      <span style="display:inline-flex;gap:2px">
        <button class="icon-btn" onClick=${() => go(-1)} aria-label=${T.ui.prevWell}><${Icon} name="left" /></button>
        <button class="icon-btn" onClick=${() => go(1)} aria-label=${T.ui.nextWell}><${Icon} name="right" /></button>
      </span>
      <div class="well-title" style="flex:1 1 auto">
        <span class="w">${sel.well.value}</span>
        <span class="d">${wellDescription(w)}</span>
        ${w?.status === "decide" || w?.status === "look" ? html`<span class="status" title=${T.status[w.status]}><${StatusIcon} status=${w.status} /><span class="sr-only">${T.status[w.status]}</span></span>` : null}
      </div>
      <div class="seg" role="group" aria-label=${T.gates.scatterScope}>
        <button aria-pressed=${view.scatterScope.value === "well"} onClick=${() => { view.scatterScope.value = "well"; }}>${T.gates.thisWell}</button>
        <button aria-pressed=${view.scatterScope.value === "plate"} onClick=${() => { view.scatterScope.value = "plate"; loadPlateEvents(); }}>${T.gates.allWells}</button>
      </div>
      <span class="count-note hide-narrow">${T.gates.inspected(insp, used.length)}</span>
      <button class="btn" onClick=${markInspectedAndNext} title=${T.gates.markInspected}>${T.ui.markInspected} <kbd>${T.ui.spaceKey}</kbd></button>
    `}
  </div>`;
}

// ------------------------------------------------------------------ plate mode: contact sheet
function Filmstrip({ vertical = false }) {
  const box = useRef(null);
  const { w } = useSize(box);
  const items = wellsNeedingLook();
  let shown = items;
  if (!vertical && w > 0 && items.length) {
    const rem = remPx();
    const gap = Math.round(rem * 0.5);
    const font = `${rem.toFixed(1)}px 'IBM Plex Sans'`;
    const capW = Math.ceil(textWidth(T.gates.needsLook, font) + rem);
    const itemW = Math.ceil(16 * rem + gap);
    const allFit = Math.floor((w - capW) / itemW);
    if (items.length > allFit) {
      const moreW = Math.ceil(textWidth(`${items.length} more in To review`, font) + 2.5 * rem);
      const fitWithMore = Math.max(1, Math.floor((w - capW - moreW) / itemW));
      shown = items.slice(0, fitWithMore);
    }
  }
  const rest = items.length - shown.length;
  return html`<div class="filmstrip" ref=${box} aria-label=${T.gates.needsLook}>
    <span class="caption">${T.gates.needsLook}</span>
    ${items.length ? shown.map(([wl, it]) => html`<button class="film-item" title=${it.title} onClick=${(e) => { sel.well.value = wl; view.gatesMode.value = "well"; e.currentTarget.blur(); }}>
      <${StatusIcon} status=${it.severity} /><span class="w">${wl}</span><span class="t">${it.title}</span>
    </button>`) : html`<span class="muted" style="align-self:center">${T.gates.noneNeedsLook}</span>`}
    ${rest > 0 ? html`<button class="btn quiet film-more" onClick=${() => { view.leftTab.value = "review"; }}>${rest} more in To review</button>` : null}
  </div>`;
}

/** Half-extents of an oval along the two axes. */
function halfExtent(g) {
  const t = (g.angle * Math.PI) / 180, c = Math.cos(t), sn = Math.sin(t);
  return [Math.sqrt((g.rx * c) ** 2 + (g.ry * sn) ** 2), Math.sqrt((g.rx * sn) ** 2 + (g.ry * c) ** 2)];
}

/** One range around both plate ovals with a margin, used by every thumbnail so that drift between wells shows. */
export function sheetDomain(pg) {
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity, ex = 0, ey = 0;
  for (const g of Object.values(pg || {})) {
    if (!g) continue;
    const [hx, hy] = halfExtent(g);
    x0 = Math.min(x0, g.cx - hx); x1 = Math.max(x1, g.cx + hx);
    y0 = Math.min(y0, g.cy - hy); y1 = Math.max(y1, g.cy + hy);
    ex = Math.max(ex, hx); ey = Math.max(ey, hy);
  }
  if (!Number.isFinite(x0)) return null;
  const mx = Math.max(ex * 0.55, (x1 - x0) * 0.06), my = Math.max(ey * 0.55, (y1 - y0) * 0.06);
  return { x: [x0 - mx, x1 + mx], y: [y0 - my, y1 + my] };
}

/** Arrow at the edge of a thumbnail pointing to a cluster that lies outside the common range. */
function EdgeArrow({ px, py, w, h, label }) {
  const cx = w / 2, cy = h / 2;
  const dx = px - cx, dy = py - cy;
  const k = Math.min((w / 2 - 9) / Math.abs(dx || 1e-9), (h / 2 - 9) / Math.abs(dy || 1e-9));
  const ax = cx + dx * k, ay = cy + dy * k;
  const ang = (Math.atan2(dy, dx) * 180) / Math.PI;
  return html`<g transform=${`translate(${ax},${ay}) rotate(${ang})`}>
    <path d="M-7,-5 L3,0 L-7,5 Z" fill="var(--ink)" stroke="var(--surface)" stroke-width="1.5" paint-order="stroke" />
    <title>${label}</title>
  </g>`;
}

/** Pixel box of an oval (half-extents of the rotated ellipse, mapped through the scales). */
function ovalBox(g, sx, sy) {
  const a = (g.angle * Math.PI) / 180;
  const hx = Math.hypot(g.rx * Math.cos(a), g.ry * Math.sin(a)), hy = Math.hypot(g.rx * Math.sin(a), g.ry * Math.cos(a));
  const xs = [sx(g.cx - hx), sx(g.cx + hx)], ys = [sy(g.cy - hy), sy(g.cy + hy)];
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/**
 * The count of events beyond the edge, placed in a corner of the cell that no oval covers (the well name holds the
 * top left corner); a number that no corner can hold whole is written short ("5.3K outside").
 */
function EdgeCount({ text, short, W, H, boxes }) {
  const insetBoxes = boxes.map(([a0, b0, a1, b1]) => {
    const dx = (a1 - a0) * 0.14, dy = (b1 - b0) * 0.14;
    return [a0 + dx, b0 + dy, a1 - dx, b1 - dy];
  });
  const pick = (t) => {
    const fs = Math.max(12, remPx() * 0.8125);
    const tw = textWidth(t, `condensed 650 ${fs.toFixed(2)}px 'IBM Plex Sans'`) + 3, th = Math.ceil(fs * 1.1);
    const spots = [[W - 3, H - 3, "end"], [W - 3, 28, "end"], [3, H - 3, "start"], [W - 3, th + 2, "end"]];
    for (const [x, y, anchor] of spots) {
      const x0 = anchor === "end" ? x - tw : x, x1 = anchor === "end" ? x : x + tw, y0 = y - th + 2, y1 = y + 2;
      if (x0 < 0 || x1 > W || y0 < 0 || y1 > H) continue;
      if (insetBoxes.every(([a0, b0, a1, b1]) => x1 < a0 || x0 > a1 || y1 < b0 || y0 > b1)) return { x, y, anchor };
    }
    return null;
  };
  // the full count, a short one ("5.3K out"), or the number alone, whichever first finds a corner free of ovals
  const tiny = short.replace(/\s.*$/, "");
  for (const t of [text, short, tiny]) {
    const p = pick(t);
    if (p) return html`<text class="edge-count" x=${p.x} y=${p.y} text-anchor=${p.anchor}>${t}<title>${text}</title></text>`;
  }
  return null;
}

function Cell({ id, w, cw, ch, ev, domain, kind, selected, done, axes, multi }) {
  const canvas = useRef(null);
  const mode = theme.value;
  const W = cw - 2, H = ch - 2; // inside the 1 px border
  const sx = linear(domain.x[0], domain.x[1], 0, W);
  const sy = linear(domain.y[0], domain.y[1], H, 0);
  const gates = w?.gates ?? {};
  useLayoutEffect(() => {
    const c = canvas.current;
    if (!c) return;
    c.style.width = `${W}px`; c.style.height = `${H}px`;
    if (!ev || kind !== "scatter") { c.width = 1; c.height = 1; return; }
    const fs = Object.values(gates).filter(Boolean).map((g) => containsFn(g));
    drawDensity(c, {
      x: ev.fsc, y: ev.ssc, n: ev.n, width: W, height: H, mode, sx, sy, dot: 1, binPx: 2,
      inside: (i) => fs.some((f) => f(ev.fsc[i], ev.ssc[i])), debris: debrisTest(ev, gates),
    });
  }, [ev, cw, ch, mode, kind, w, domain]);

  let overlay = null;
  const tp = tightPreview.value;
  // events of a displaced cluster outside the common range: counted, so the arrow says how many lie beyond
  const beyond = useMemo(() => {
    if (!ev) return 0;
    let n = 0;
    for (let i = 0; i < ev.n; i++) if ((ev.fsc[i] > domain.x[1] || ev.ssc[i] > domain.y[1]) && ev.fsc[i] > domain.x[0] && ev.ssc[i] > domain.y[0]) n++;
    return n;
  }, [ev, domain]);
  if (ev && kind === "scatter") {
    const boxes = Object.values(gates).filter(Boolean).map((g) => ovalBox(g, sx, sy));
    overlay = Object.entries(gates).filter(([, g]) => g).map(([size, g]) => {
      const d = ellipsePath(g, sx, sy, 48);
      const p = g.displaced ?? [g.cx, g.cy];
      const out = p[0] < domain.x[0] || p[0] > domain.x[1] || p[1] < domain.y[0] || p[1] > domain.y[1];
      const n = g.outside?.n || beyond;
      return html`<path class="oval-thumb-halo" d=${d} /><path class="oval-thumb" d=${d} />
        ${out ? html`<${EdgeArrow} px=${sx(p[0])} py=${sy(p[1])} w=${W} h=${H} label=${T.gates.outsideRange(size, beyond)} />` : null}
        ${out && n ? html`<${EdgeCount} text=${T.gates.outsideCount(int(n))} short=${T.gates.outsideShort(n >= 1000 ? `${(n / 1000).toFixed(1)}K` : int(n))} W=${W} H=${H} boxes=${boxes} />` : null}
        ${tp?.ovals?.[size] ? html`<path class="oval-proposed" d=${ellipsePath(tp.ovals[size], sx, sy, 48)} />` : null}`;
    });
  } else if (ev && kind === "bands") {
    overlay = sizesHist(ev, gates, W, H, axes, w?.bands ?? {}, mode);
  }
  const status = w?.status;
  const cls = ["cell", status === "decide" ? "decide" : status === "look" ? "look" : "", selected ? "selected" : "", multi ? "multi" : "", !w || w.type === "empty" ? "empty" : "", done ? "inspected" : ""].join(" ");
  const label = `${id}, ${wellDescription(w)}${status === "decide" ? ", " + T.status.decide : status === "look" ? ", " + T.status.look : ""}`;
  return html`<button class=${cls} style=${`width:${cw}px;height:${ch}px`} aria-label=${label} title=${label}
      onClick=${(e) => {
        if (e.shiftKey || e.ctrlKey || e.metaKey) { toggleMulti(id); return; }
        sel.well.value = id;
        e.currentTarget.blur();
        if (w && w.type !== "empty") view.gatesMode.value = "well";
      }}>
    <canvas ref=${canvas} aria-hidden="true"></canvas>
    <svg class="cell-plot" width=${W} height=${H} aria-hidden="true">${overlay}</svg>
    <span class="cell-id">${id}${status === "decide" || status === "look" ? html` <${StatusIcon} status=${status} size=${10} />` : null}</span>
  </button>`;
}

function sizesHist(ev, gates, W, H, axes, bands, mode) {
  const out = [];
  const list = sizes.value;
  const rowH = (H - 18) / Math.max(1, list.length);
  const sx = log(axes.cls_log[0], axes.cls_log[1], 4, W - 4);
  list.forEach((size, k) => {
    const g = gates[size];
    if (!g) return;
    const f = containsFn(g);
    const h = smooth(histLog(ev.cls, ev.n, axes.cls_log[0], axes.cls_log[1], 80, (i) => f(ev.fsc[i], ev.ssc[i]), true), 1);
    const m = maxOf(h) || 1;
    const base = 18 + rowH * (k + 1) - 3;
    const vy = (c) => base - (c / m) * (rowH - 6);
    const pos = (i) => sx.lg(axes.cls_log[0] + (i / 80) * (axes.cls_log[1] - axes.cls_log[0]));
    for (const b of beads.value.filter((x) => x.size === size)) {
      const bd = bands[b.id];
      if (!bd) continue;
      out.push(html`<rect x=${sx(bd[0])} y=${base - rowH + 6} width=${Math.max(1, sx(bd[1]) - sx(bd[0]))} height=${rowH - 6} fill=${beadColor(b, mode)} opacity="0.4" />`);
    }
    out.push(html`<path d=${histPath(h, pos, vy, false, false)} fill="none" stroke="var(--ink-2)" stroke-width="1" />`);
    out.push(html`<text x=${W - 4} y=${base - rowH + 18} text-anchor="end" class="thumb-class">${size}</text>`);
  });
  return out;
}

function ContactSheet() {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const pe = plateEvents.value;
  useEffect(() => { loadPlateEvents(); }, [eventGeneration.value]);
  const a = analysis.value;
  const wells = wellById.value;
  const domain = useMemo(() => sheetDomain(plateGates.value) ?? scatterDomain(plateGates.value, a.axes.scatter_max), [plateGates.value]);
  const gap = 6, lab = 18;
  const cw = Math.floor((w - lab - gap * 12) / 12);
  const ch = Math.floor((h - lab - gap * 8) / 8);
  const kind = view.thumbKind.value;
  const insp = inspected.value;
  const multi = sel.wells.value;
  if (cw <= 8 || ch <= 8) return html`<div class="sheet" ref=${box}></div>`;
  return html`<div class="sheet" ref=${box}>
    <div class="sheet-grid" role="grid" aria-label=${T.ui.sheetLabel}
      style=${`grid-template-columns:${lab}px repeat(12, ${cw}px);grid-template-rows:${lab}px repeat(8, ${ch}px);gap:${gap}px;`}>
      <span></span>
      ${COLS.map((c) => html`<span class="sheet-lbl">${c}</span>`)}
      ${ROW_LETTERS.map((r, j) => html`
        <span class="sheet-lbl">${r}</span>
        ${COLS.map((c, i) => {
          const id = wellName(j, i);
          return html`<${Cell} id=${id} w=${wells[id]} cw=${cw} ch=${ch} ev=${pe?.[id]} domain=${domain} kind=${kind}
            selected=${sel.well.value === id} multi=${multi.has(id)} done=${insp.has(id)} axes=${a.axes} />`;
        })}`)}
    </div>
    ${!pe ? html`<div class="center-note" style="position:absolute;inset:0;pointer-events:none"><p>${T.gates.loading}</p></div>` : null}
  </div>`;
}

// ------------------------------------------------------------------ well mode
function WellView() {
  const a = analysis.value;
  const id = sel.well.value;
  const w = wellById.value[id];
  const scope = view.scatterScope.value;
  const [draft, setDraft] = useState(null); // {size, g}
  eventsTick.value;
  const ev = cachedWellEvents(id);
  useEffect(() => { if (id) wellEvents(id); }, [id, eventGeneration.value]);
  useEffect(() => { if (scope === "plate") loadPlateEvents(); }, [scope, eventGeneration.value]);
  useEffect(() => { setDraft(null); }, [a, id, scope]);
  const pinned = sel.pinned.value && sel.pinned.value !== id && scope === "well" ? sel.pinned.value : null;
  const pev = cachedWellEvents(pinned);
  useEffect(() => { if (pinned) wellEvents(pinned); }, [pinned, eventGeneration.value]);
  const pinWell = () => {
    if (sel.pinned.value) { sel.pinned.value = null; return; }
    sel.pinned.value = id;
    const reps = replicatesOf(id);
    if (reps.length) sel.well.value = reps[0];
  };
  const many = [...sel.wells.value].filter((x) => x !== id);
  const useForMany = () => {
    const edits = sizes.value.filter((s) => w?.gates?.[s]).map((s) => {
      const g = w.gates[s];
      return { type: "set_gate", scope: many, size: s, ellipse: { cx: g.cx, cy: g.cy, rx: g.rx, ry: g.ry, angle: g.angle } };
    });
    if (edits.length) send(edits, { reason: T.ui.gateUsedFor(id, many.join(", ")) }).then((r) => { if (r) clearMulti(); });
  };

  const pg = plateGates.value;
  const baseGates = scope === "plate" ? pg : (w?.gates ?? {});
  const gates = draft ? { ...baseGates, [draft.size]: draft.g } : baseGates;
  const bands = scope === "plate" ? plateBands.value : (w?.bands ?? {});
  const shownEv = scope === "plate" ? mergedPlate() : ev;
  const sv = a.axes.scatter_view;
  const base = sv ? { x: [...sv.fsc], y: [...sv.ssc] } : scatterDomain(pg, a.axes.scatter_max);
  // a displaced cluster is always inside the frame of its well
  const domain = { x: [...base.x], y: [...base.y] };
  for (const g of Object.values(w?.gates ?? {})) {
    for (const pt of [g?.displaced, g ? [g.cx, g.cy] : null]) {
      if (!pt) continue;
      const mx = (base.x[1] - base.x[0]) * 0.12, my = (base.y[1] - base.y[0]) * 0.12;
      domain.x[1] = Math.max(domain.x[1], pt[0] + mx); domain.y[1] = Math.max(domain.y[1], pt[1] + my);
      domain.x[0] = Math.min(domain.x[0], pt[0] - mx); domain.y[0] = Math.min(domain.y[0], pt[1] - my);
    }
  }
  const counts = useMemo(() => countIn(shownEv, gates), [shownEv, gates]);
  const editable = scope === "plate" || (w && w.type !== "empty");

  const commit = (size, g) => {
    setDraft({ size, g });
    const e = [{ type: "set_gate", scope: scope === "plate" ? "plate" : id, size, ellipse: g }];
    (scope === "plate" ? confirmPlateEdit(e, T.gates.movePlateOval(size)) : send(e)).finally(() => setDraft(null));
  };
  const commitBand = (bead, lo, hi) => {
    const e = [{ type: "set_band", scope: scope === "plate" ? "plate" : id, bead, lo: Math.round(lo * 10) / 10, hi: Math.round(hi * 10) / 10 }];
    return scope === "plate" ? confirmPlateEdit(e, T.gates.moveBandPlate(bead)) : send(e);
  };
  const setBrush = (b) => { brush.value = b; };
  const selBead = beadById.value[sel.bead.value];
  const sig = signalIndex.value.get(`${id}|${sel.bead.value}`);
  const totalShown = shownEv ? (scope === "plate" ? shownEv.n : ev?.nTotal ?? ev?.n) : null;

  if (!id) return html`<div class="center-note"><p>${T.gates.chooseWell}</p></div>`;
  if (w && w.type === "empty") return html`<div class="center-note"><p>${T.gates.emptyWell}</p></div>`;
  // a previewed action (of the Assistant, or of an item to review): its ovals and band edges are drawn dashed
  const prev = proposalPreview.value;
  const prevWell = prev?.analysis ? prev.analysis.wells?.find((x) => x.well === id) ?? null : null;
  const prevKind = prev?.source === "review" ? "review" : "assistant";
  return html`<div class=${"well-wrap" + (prev?.source === "review" && prevWell ? " with-bar" : "")}>${prev?.source === "review" && prevWell ? html`<div class="preview-bar" role="status">
      <span>${T.gates.previewBar(prev.label)}</span>
      <button class="btn primary" onClick=${async () => { const r = await send(prev.edits, { reason: prev.label }); if (r) proposalPreview.value = null; }}>${prev.label}</button>
      <button class="btn quiet" onClick=${() => { proposalPreview.value = null; }}>${T.gates.hidePreview}</button>
    </div>` : null}<div class="gates-well">
    <section class="panel" aria-label="Scatter">
      <div class="panel-head">
        <span class="panel-title">${scope === "plate" ? T.gates.allWells : T.ui.scatterOf(id)}</span>
        <span class="scope-note">${scope === "plate" ? T.gates.scopePlate : T.gates.scopeWell(id)}</span>
        <span class="counts">${sizes.value.map((s) => html`<span><span class="mono">${s}</span> <b>${counts[s] != null ? int(counts[s]) : "–"}</b> ${T.gates.inOval}</span>`)}
          ${totalShown != null ? html`<span>${T.ui.ofEvents(int(totalShown), scope === "plate")}</span>` : null}</span>
      </div>
      <div class="panel-body" style="display:grid;grid-template-rows:minmax(0,1fr) auto" title=${T.gates.dragHelp}>
        <div style=${pinned ? "display:grid;grid-template-columns:1fr 1fr;min-height:0" : "display:grid;min-height:0"}>
          ${pinned ? html`<${ScatterPlot} ev=${pev} gates=${wellById.value[pinned]?.gates ?? {}} ghosts=${pg} domain=${domain}
            xTitle=${chName("fsc")} yTitle=${chName("ssc")} caption=${`Pinned: ${pinned}`} />` : null}
          <${ScatterPlot} ev=${shownEv} gates=${gates} ghosts=${scope === "well" ? pg : null} domain=${domain}
            displaced=${scope === "well" ? Object.fromEntries(sizes.value.map((s) => [s, w?.gates?.[s]?.displaced]).filter(([, d]) => d)) : null}
            editable=${editable} onDraft=${(size, g) => setDraft(size ? { size, g } : null)} onCommit=${commit}
            brush=${brush.value} onLasso=${(b) => { brush.value = b; }} caption=${pinned ? id : null}
            proposed=${prevWell?.gates ?? null} proposedKind=${prevKind}
            xTitle=${chName("fsc")} yTitle=${chName("ssc")} />
        </div>
        <div class="actions" style="padding:0 var(--s4) var(--s3);margin-top:0;display:grid;gap:var(--s3)">
          ${scope === "well" ? html`<dl class="gate-facts">${sizes.value.map((s) => {
            const g = w?.gates?.[s];
            if (!g) return null;
            const [dx, dy] = g.shift ?? [0, 0];
            const f = (v) => (Math.abs(v * 100) < 0.05 ? "0.0%" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)}%`);
            return html`<dt class="mono">${s}</dt><dd>${T.gates.placement[g.placement] ?? g.placement}${g.placement === "cluster" ? `: ${T.gates.shiftText(f(dx), f(dy))}` : ""}</dd>`;
          })}</dl>` : null}
          <div style="display:flex;gap:var(--s2);flex-wrap:wrap">
          ${scope === "well" ? html`
            <button class="btn" onClick=${() => send(sizes.value.map((s) => ({ type: "refit_gate", scope: id, size: s })))}>${T.gates.fitWellIn(id)}</button>
            <button class="btn" onClick=${() => send(sizes.value.map((s) => ({ type: "clear_well_gate", well: id, size: s })))}>${T.gates.usePlateIn(id)}</button>
            <button class="btn quiet" onClick=${pinWell} aria-pressed=${!!sel.pinned.value}><${Icon} name="pin" size=${16} />${sel.pinned.value ? `${T.gates.unpin} ${sel.pinned.value}` : T.gates.pin}</button>
            ${many.length ? html`<button class="btn" onClick=${useForMany}>${T.gates.useForSelected} (${many.length})</button>` : null}` : html`
            <button class="btn" onClick=${() => confirmPlateEdit([{ type: "auto_gate" }], T.gates.autoAgainAll)}>${T.gates.autoAgainAll}</button>`}
          </div>
        </div>
      </div>
    </section>
    <div class="well-right">
      ${sizes.value.map((s) => html`<section class="panel" aria-label=${T.sizeName[s]}>
        <div class="panel-head"><span class="panel-title">${T.sizeName[s]}</span><span class="panel-sub">${counts[s] != null ? `${int(counts[s])} ${T.gates.inOval}` : ""}</span></div>
        <div class="panel-body">
          <${ClassPanel} size=${s} ev=${shownEv} gate=${gates[s]} bands=${bands} beadsOfSize=${beads.value.filter((b) => b.size === s)}
            selectedBead=${sel.bead.value} axes=${a.axes} chanCls=${channelNames.value.classification ?? ""} chanRep=${channelNames.value.reporter ?? ""}
            editable=${editable} onBandCommit=${commitBand} brush=${brush.value} setBrush=${setBrush}
            onSelectBead=${(b) => { sel.bead.value = b; }} proposedBands=${prevWell?.bands ?? null} proposedKind=${prevKind} />
        </div>
      </section>`)}
      <section class="panel" aria-label="Reporter">
        <div class="panel-head">
          <span class="panel-title">${T.channels.reporter}</span>
          ${selBead ? html`<span class="panel-sub" style="display:inline-flex;gap:6px;align-items:center"><${BeadLabel} bead=${selBead} /> in <span class="mono">${scope === "plate" ? "all wells" : id}</span></span>` : null}
        </div>
        <div class="panel-body">
          <${ReporterStrip} bead=${selBead} ev=${shownEv} gate=${selBead ? gates[selBead.size] : null} band=${selBead ? bands[selBead.id] : null}
            row=${scope === "well" ? sig : null} axes=${a.axes} chanRep=${channelNames.value.reporter ?? ""} well=${id} />
        </div>
      </section>
    </div>
  </div></div>`;
}

function PlateMode() {
  const box = useRef(null);
  const { w, h } = useSize(box);
  // on very wide screens the list of wells moves beside the sheet, which then still has room for wide cells
  const wide = w > 2000;
  return html`<div class=${"gates-plate" + (wide ? " wide" : "")} ref=${box}><${Filmstrip} vertical=${wide} /><${ContactSheet} /></div>`;
}

export function GatesView() {
  return html`
    <${GatesToolbar} />
    <div class="content">
      ${view.gatesMode.value === "plate" ? html`<${PlateMode} />` : html`<${WellView} />`}
    </div>`;
}
