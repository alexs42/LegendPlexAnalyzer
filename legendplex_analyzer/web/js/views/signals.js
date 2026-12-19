// The Signals step: for one analyte, the reporter distributions of the standards as a rising staircase (C0 at the
// bottom), then one envelope per sample group that opens into its wells; beside it the plate as a heat map and the
// wells in the order of acquisition.
import { remPx, axisRoom } from "../display.js";
import { html, useState, useEffect, useRef, useMemo } from "../lib.js";
import { T } from "../lang.js";
import { analysis, sel, view, beadById, wellById, signalIndex, send, sessionId, state, sizes, confirmPlateEdit } from "../store.js";
import { getJSON } from "../api.js";
import { log, linear } from "../plot/scale.js";
import { Axis } from "../plot/axis.js";
import { useSize } from "../plot/size.js";
import { num, int, pct, ROW_LETTERS, COLS, wellName, dilutionText, shortenDistinct, textWidth, compact } from "../format.js";
import { sequential, theme, standardShade, inkOn, readsOn, heatTwoPart } from "../color.js";
import { BeadLabel, StatusIcon, Icon } from "./common.js";
import { toReporterScale } from "../plot/hist.js";

const cache = new Map();
function useRidges(bead) {
  const [d, setD] = useState(null);
  const key = `${sessionId.value}|${state.value?.rev}|${bead}`;
  useEffect(() => {
    if (!bead) return undefined;
    if (cache.has(key)) { setD({ key, value: cache.get(key) }); return undefined; }
    let live = true;
    getJSON(`/sessions/${sessionId.value}/ridges?bead=${encodeURIComponent(bead)}`).then((r) => { cache.set(key, r); if (live) setD({ key, value: r }); }).catch(() => {});
    return () => { live = false; };
  }, [key]);
  return d?.key === key ? d.value : null;
}

/** Area path of one density curve; `from`/`to` (log units) restrict it to the main population. */
function ridgePath(x, dens, sx, base, hgt, from = -Infinity, to = Infinity) {
  let d = "", started = false, lastX = 0;
  for (let i = 0; i < x.length; i++) {
    if (x[i] < from || x[i] > to) continue;
    const px = sx.lg(x[i]), py = base - dens[i] * hgt;
    if (!started) { d += `M${px.toFixed(1)},${base}L${px.toFixed(1)},${py.toFixed(1)}`; started = true; }
    else d += `L${px.toFixed(1)},${py.toFixed(1)}`;
    lastX = px;
  }
  return started ? d + `L${lastX.toFixed(1)},${base}Z` : "";
}

function Ridges({ data, bead }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const [open, setOpen] = useState(() => new Set());
  if (!data) return html`<div class="plot" ref=${box} style="height:100%"><div class="center-note"><p>${T.signals.loading}</p></div></div>`;
  const wells = data.wells;
  const levels = [...new Set(wells.filter((x) => x.type === "standard" || (x.type === "blank" && x.level === 0)).map((x) => x.level))].sort((a, b) => b - a);
  const groupsMap = new Map();
  for (const x of wells) {
    if (x.type !== "sample" && x.type !== "control") continue;
    // one envelope per group and dilution: dilutions are never pooled
    const key = [x.name && x.type === "control" ? x.name : x.group || x.name || T.types[x.type], x.type, x.dilution || 1].join("|");
    if (!groupsMap.has(key)) groupsMap.set(key, []);
    groupsMap.get(key).push(x);
  }
  const groups = [...groupsMap.entries()];
  const shortLabels = shortenDistinct(groups.map(([k]) => { const [g, , d] = k.split("|"); return `${g} ${dilutionText(Number(d))}`; }), 19);
  const rows = [];
  rows.push({ kind: "head", text: T.signals.standardsHead });
  for (const lv of levels) rows.push({ kind: "std", level: lv, wells: wells.filter((x) => (x.type === "standard" || x.type === "blank") && x.level === lv) });
  rows.push({ kind: "head", text: T.signals.samplesHead });
  for (const [key, ws] of groups) {
    const [gname, , gd] = key.split("|");
    rows.push({ kind: "group", key, label: `${gname} ${dilutionText(Number(gd))}`, wells: ws });
    if (open.has(key)) for (const x of ws) rows.push({ kind: "well", well: x });
  }
  // room below the last row for the tick labels and the axis title, whose box reaches 50 px below the rows
  // the label column, the room below and the smallest row grow with the type; a row is never lower than its
  // labels, and when the rows do not fit, the drawing grows and its panel scrolls
  const k = Math.max(1, remPx() / 16);
  const left = Math.round(210 * k), right = 16, top = 4, bottom = Math.max(Math.round(44 * k), axisRoom(24) + 2);
  const minRow = Math.min(Math.ceil(remPx() * 0.8125 * 1.32) + 2, h > 0 && h < 360 ? 17 : Math.ceil(remPx() * 0.8125 * 1.32) + 2);
  const nUnits = rows.filter((r) => r.kind !== "head").length + rows.filter((r) => r.kind === "head").length * 0.78;
  const availH = Math.max(0, h - top - bottom - 6);
  const rowH = Math.max(minRow, Math.min(72, availH / Math.max(1, nUnits)));
  const x0 = data.x[0], x1 = data.x[data.x.length - 1];
  const sx = log(x0, x1, left, Math.max(left + 10, w - right));
  let y = top;
  const out = [];
  const selW = sel.well.value;
  for (const r of rows) {
    if (r.kind === "head") {
      out.push(html`<text class="ridge-head" x=${8} y=${y + rowH * 0.62}>${r.text}</text>`);
      y += rowH * 0.78;
      continue;
    }
    const base = y + rowH, hgt = rowH * 1.55;
    const ws = r.kind === "well" ? [r.well] : r.wells;
    const lit = ws.some((x) => x.well === selW);
    if (r.kind === "group") {
      // envelope: the highest density of the group at each point
      const env = data.x.map((_, i) => Math.max(...ws.map((x) => x.density[i] || 0)));
      out.push(html`<path class="ridge-env" d=${ridgePath(data.x, env, sx, base, hgt)} />`);
    } else {
      for (const x of ws) {
        // the stronger shade marks the beads behind the reported signal, on the scale of the curves
        const win = usedWindow(x, bead, data.cofactor ?? 1, data.x);
        out.push(html`<path class="ridge-minor" d=${ridgePath(data.x, x.density, sx, base, hgt)} />`);
        if (win) out.push(html`<path class="ridge-main" d=${ridgePath(data.x, x.density, sx, base, hgt, win[0], win[1])} />`);
        out.push(html`<path class="ridge-line" d=${ridgePath(data.x, x.density, sx, base, hgt).replace(/Z$/, "")} fill="none" />`);
      }
    }
    for (const x of ws) {
      if (!(x.signal > 0)) continue;
      // the curves are drawn on the engine's reporter scale; the tick takes the signal on the same scale
      const px = x.signal_t != null ? sx.lg(x.signal_t) : sx(x.signal);
      out.push(html`<line class=${"ridge-tick" + (x.well === selW ? " sel" : "")} x1=${px} x2=${px} y1=${base - rowH * 0.9} y2=${base} />`);
    }
    out.push(html`<line x1=${left} x2=${w - right} y1=${base} y2=${base} class="ridge-base" />`);
    const label = r.kind === "std" ? null : r.kind === "group" ? r.label : `${r.well.well}`;
    const sub = r.kind === "std" ? ws.map((x) => x.well).join(" ") : r.kind === "group" ? T.signals.nWells(ws.length) : "";
    const chipH = Math.min(16, Math.max(13, Math.floor(rowH - 2)));
    out.push(html`<g class=${"ridge-label" + (lit ? " lit" : "")}>
      ${r.kind === "std" ? html`<g><rect x="6" y=${base - chipH - 1} width="30" height=${chipH} rx="3" fill=${standardShade(r.level, levels.length ? Math.max(...levels) : 7)} /><text x="21" y=${base - Math.round((chipH - 10) / 2) - 2} text-anchor="middle" class="mono chip-text" style=${`fill:${inkOn(standardShade(r.level, levels.length ? Math.max(...levels) : 7))}`}>C${r.level}</text><title>${T.levelName(r.level)}</title></g>`
        : html`<text x=${r.kind === "well" ? 22 : 8} y=${base - 4} class=${r.kind === "well" ? "mono strong" : "strong"}>${r.kind === "group" ? shortLabels.get(label) : label}<title>${label}</title></text>`}
      <text x=${left - 8} y=${base - 4} text-anchor="end" class="sub">${sub}</text>
      ${r.kind === "group" ? html`<rect x="0" y=${y} width=${left} height=${rowH} fill="transparent" style="cursor:pointer"
          onClick=${() => { const s = new Set(open); if (s.has(r.key)) s.delete(r.key); else s.add(r.key); setOpen(s); }}>
          <title>${open.has(r.key) ? T.signals.collapse : T.signals.expand}</title></rect>` : null}
      ${r.kind === "well" || r.kind === "std" ? html`<rect x="0" y=${y} width=${left} height=${rowH} fill="transparent" style="cursor:pointer" onClick=${() => { sel.well.value = ws[0].well; }} />` : null}
    </g>`);
    y += rowH;
  }
  // the rows scroll when they are taller than the room; the axis of the reporter signal stays in view below them
  return html`<div class="plot ridge-plot" ref=${box} style="height:100%;display:grid;grid-template-rows:minmax(0,1fr) auto">
    <div style="overflow:auto;min-height:0">
      <svg width=${w} height=${y + 6} role="img" aria-label=${T.signals.ridgesLabel(bead)}>${out}</svg>
    </div>
    <svg width=${w} height=${bottom} aria-hidden="true">
      ${w > 0 ? html`<${Axis} scale=${sx} orient="bottom" at=${2} title=${T.signalAxis(state.value?.session?.channels?.reporter ?? "")} titleOffset=${26} />` : null}
    </svg>
  </div>`;
}

const MEASURES = ["signal", "n", "cv", "drift_pct"];

/** Window of the reporter scale that holds the beads behind the reported signal of one well, or null. */
function usedWindow(x, bead, w, grid) {
  const r = signalIndex.value.get(`${x.well}|${bead}`);
  const d = Math.log10(3.2);
  if (r && (r.choice === "all" || (r.basis || "").startsWith("median of all") || (r.basis || "").startsWith("geometric mean"))) return [grid[0], grid[grid.length - 1]];
  if (r && (r.choice === "lower" || r.choice === "upper") && x.signal_t != null) return [x.signal_t - d, x.signal_t + d];
  const med = r?.median_all ?? x.signal;
  if (!(med > 0)) return null;
  const t = toReporterScale(med, w);
  return [t - d, t + d];
}

function HeatMap({ bead, measure }) {
  const box = useRef(null);
  const { w } = useSize(box);
  theme.value;
  const lab = 16, gap = 3;
  const cs = Math.max(14, Math.floor((w - lab - gap * 12) / 12));
  const ch = window.innerHeight <= 960 ? Math.max(14, Math.min(20, Math.round(cs * 0.6))) : Math.max(14, Math.round(cs * 0.72));
  const vals = [];
  for (const id of ROW_LETTERS.flatMap((r) => COLS.map((c) => `${r}${c}`))) {
    const r = signalIndex.value.get(`${id}|${bead}`);
    vals.push([id, r ? r[measure] : null]);
  }
  const finite = vals.map(([, v]) => v).filter((v) => v != null && Number.isFinite(v));
  const isLog = measure === "signal";
  const tr = (v) => (isLog ? Math.log10(Math.max(v, 1e-3)) : measure === "drift_pct" ? Math.abs(v) : v);
  const lo = Math.min(...finite.map(tr)), hi = Math.max(...finite.map(tr));
  const color = (v) => (v == null || !Number.isFinite(v) ? "var(--slate-well)" : heatTwoPart(measure === "signal" ? "amber" : "slate", hi > lo ? (tr(v) - lo) / (hi - lo) : 0.5));
  const fmtFull = (v) => (v == null ? "" : measure === "signal" ? num(v, 2) : measure === "n" ? int(v) : `${Math.round(v)}`);
  // in a narrow cell a large figure is written short (19K for 19,000, 1.6K for 1,550); the full figure stays in the title
  const cellFont = `500 ${(remPx() * 0.8125).toFixed(2)}px 'IBM Plex Sans'`;
  const heatCompact = (v, round1 = false) => {
    const a = Math.abs(v);
    const s = v < 0 ? "−" : "";
    if (a >= 1e6) return `${s}${round1 ? Math.round(a / 1e6) : Number((a / 1e6).toFixed(1))}M`;
    if (a >= 1e4 || (a >= 1e3 && round1)) return `${s}${Math.round(a / 1e3)}K`;
    if (a >= 1e3) return `${s}${(a / 1e3).toFixed(1).replace(/\.0$/, "")}K`;
    return fmtFull(v);
  };
  const fmt = (v) => {
    if (v == null) return "";
    const maxW = cs - 4;
    const t = fmtFull(v);
    if (textWidth(t, cellFont) <= maxW) return t;
    const c1 = heatCompact(v, false);
    if (textWidth(c1, cellFont) <= maxW) return c1;
    const c2 = heatCompact(v, true);
    if (textWidth(c2, cellFont) <= maxW) return c2;
    return "";
  };
  return html`<div ref=${box} class="heat">
    <div class="heat-grid" style=${`grid-template-columns:${lab}px repeat(12, ${cs}px);grid-auto-rows:${ch}px;gap:${gap}px`}>
      <span></span>${COLS.map((c) => html`<span class="sheet-lbl">${c}</span>`)}
      ${ROW_LETTERS.map((r) => html`<span class="sheet-lbl">${r}</span>${COLS.map((c) => {
        const id = `${r}${c}`;
        const v = vals.find(([k]) => k === id)[1];
        const cur = sel.well.value === id;
        const bg = color(v);
        const cellTxt = cs >= 30 && v != null ? fmt(v) : "";
        return html`<button class=${"heat-cell" + (cur ? " cur" : "")} style=${`background:${bg};color:${bg.startsWith("#") ? inkOn(bg) : "var(--ink)"}`} onClick=${() => { sel.well.value = id; }}
          title=${`${id}: ${v == null ? T.signals.noValue : fmtFull(v)}`} aria-label=${`${id}: ${v == null ? T.signals.noValue : fmtFull(v)}`}>
          ${cellTxt ? html`<span class=${bg.startsWith("#") && !readsOn(bg) ? "on-chip" : ""}>${cellTxt}</span>` : null}</button>`;
      })}`)}
    </div>
    <p class="heat-legend"><span>${T.signals.measureLow}</span><svg width="96" height="8" aria-hidden="true">${[0, 0.2, 0.4, 0.6, 0.8, 1].map((t, i) => html`<rect x=${i * 16} width="16" height="8" fill=${heatTwoPart(measure === "signal" ? "amber" : "slate", t)} />`)}</svg><span>${T.signals.measureHigh}</span>
      <span class="muted">${T.signals.measureUnits[measure]}</span></p>
  </div>`;
}

/** Bead count, scatter position and classification level of every well, in the order of acquisition. */
function OrderStrip({ bead }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const a = analysis.value;
  const b = beadById.value[bead];
  const wells = [...a.wells].filter((x) => x.order != null && x.type !== "empty").sort((p, q) => p.order - q.order);
  const series = [
    { key: "n", label: T.signals.orderBeads, get: (x) => signalIndex.value.get(`${x.well}|${bead}`)?.n },
    { key: "pos", label: T.signals.orderScatter, get: (x) => { const g = x.gates?.[b?.size]; return g?.shift ? g.shift[0] * 100 : null; } },
    { key: "cls", label: T.signals.orderClass, get: (x) => signalIndex.value.get(`${x.well}|${bead}`)?.class_shift_pct },
  ];
  const k = Math.max(1, remPx() / 16);
  // rows, labels and the well names below are measured in the type: a row holds its title, and its range when there
  // is room for a second line; the names of the wells sit in a band of their own height under the rows
  const fs = remPx() * 0.8125;
  const foot = Math.ceil(1.35 * fs) + 4;
  const left = Math.round(132 * k), right = 12;
  const minRowH = Math.ceil(1.3 * fs) + 4;
  const rowH = Math.max(minRowH, Math.min(56 * k, Math.floor(((h || 160) - foot - 2) / 3)));
  const twoLines = rowH >= 2.55 * fs + 6;
  const plotW = Math.max(10, w - right - left);
  const sx = linear(0, Math.max(1, wells.length - 1), left, left + plotW);
  const lblW = textWidth("E12", `${fs.toFixed(2)}px 'IBM Plex Sans'`) + 10;
  const maxLabels = Math.max(2, Math.floor(plotW / Math.max(1, lblW)));
  const lblStep = Math.max(12, Math.ceil(wells.length / maxLabels));
  const labelledWells = [];
  for (let i = 0; i < wells.length; i += lblStep) labelledWells.push([i, wells[i]]);
  return html`<div ref=${box} class="order-strip" style="height:100%;overflow:auto">
    <svg width=${w} height=${series.length * rowH + foot} role="img" aria-label=${T.signals.orderLabel}>
      ${w > 0 ? series.map((s, k) => {
        const vals = wells.map((x) => s.get(x));
        const fin = vals.filter((v) => v != null && Number.isFinite(v));
        if (!fin.length) return null;
        let lo = Math.min(...fin), hi = Math.max(...fin);
        if (s.key !== "n") { const m = Math.max(Math.abs(lo), Math.abs(hi), 2); lo = -m; hi = m; }
        if (hi === lo) hi = lo + 1;
        const y0 = k * rowH + 4, y1 = y0 + rowH - 8;
        const sy = linear(lo, hi, y1, y0);
        return html`<g>
          <text x="0" y=${y0 + 1.05 * fs} class="strong">${s.label}<title>${s.key === "n" ? `${int(lo)} to ${int(hi)}` : `${pct(lo)} to ${pct(hi)}`}</title></text>
          ${twoLines ? html`<text x="0" y=${y0 + 2.35 * fs} class="sub">${s.key === "n" ? `${int(lo)} to ${int(hi)}` : `${pct(lo)} to ${pct(hi)}`}</text>` : null}
          ${s.key !== "n" ? html`<line x1=${left} x2=${w - right} y1=${sy(0)} y2=${sy(0)} class="ridge-base" />` : null}
          <path d=${vals.map((v, i) => (v == null ? "" : `${i && vals[i - 1] != null ? "L" : "M"}${sx(i).toFixed(1)},${sy(v).toFixed(1)}`)).join("")} class="order-line" />
          ${vals.map((v, i) => (v == null ? null : html`<circle cx=${sx(i)} cy=${sy(v)} r=${wells[i].well === sel.well.value ? 4 : 2.25}
            class=${"order-dot" + (wells[i].well === sel.well.value ? " sel" : "")} onClick=${() => { sel.well.value = wells[i].well; }}><title>${wells[i].well}: ${s.key === "n" ? int(v) : pct(v, 1)}</title></circle>`))}
        </g>`;
      }) : null}
      ${w > 0 ? labelledWells.map(([i, x]) => html`<text x=${Math.min(w - lblW / 2 + 4, Math.max(left, sx(i)))} y=${series.length * rowH + foot - 0.3 * fs - 2} text-anchor="middle" class="mono sub">${x.well}</text>`) : null}
    </svg>
  </div>`;
}

function PopulationChoice({ well, bead }) {
  const r = signalIndex.value.get(`${well}|${bead}`);
  if (!r || !r.split) return null;
  const cur = r.choice || "main";
  return html`<div class="pop-choice" role="group" aria-label=${T.signals.popLabel(well)}>
    <span><${StatusIcon} status="decide" /> ${T.signals.popLead(well, pct((r.minority ?? 0) * 100))}</span>
    <span class="pop-scope">${T.signals.popScope(beadById.value[bead]?.analyte ?? bead, well)}</span>
    <div class="seg">${["main", "lower", "upper", "all"].map((k) => html`<button aria-pressed=${cur === k}
      onClick=${() => send([{ type: "choose_population", well, bead, which: k }], { reason: T.signals.popReason(well, k) })}>${T.signals.pops[k]}</button>`)}</div>
    <button class="btn" onClick=${() => confirmPlateEdit([{ type: "choose_population", well, bead: "all", which: cur }], T.signals.popAll(T.signals.pops[cur], well))}>${T.signals.popAll(T.signals.pops[cur], well)}</button>
  </div>`;
}

export function SignalsView() {
  const bead = sel.bead.value;
  const b = beadById.value[bead];
  const data = useRidges(bead);
  const [measure, setMeasure] = useState("signal");
  const w = sel.well.value;
  const splitWells = [...signalIndex.value.values()].filter((r) => r.bead === bead && r.split).map((r) => r.well);
  return html`<div class="toolbar">
      <span class="panel-title"><${BeadLabel} bead=${b} /></span>
      <span class="grow"></span>
      <span class="muted">${T.signals.basis(state.value?.session?.signal?.method)}${(() => {
        // a well whose population the operator chose says which group its signal now comes from
        const r = w ? signalIndex.value.get(`${w}|${bead}`) : null;
        return r && r.choice && r.choice !== "main" && r.basis ? ` ${T.signals.basisWell(w, r.basis)}` : "";
      })()}</span>
    </div>
    <div class="content signals-step">
      <section class="panel">
        <div class="panel-head"><span class="panel-title">${T.signals.ridgesTitle}</span><span class="panel-sub">${T.signals.ridgesSub}</span></div>
        <div class="panel-body signals-body">
          <div class="pop-list">${splitWells.map((x) => html`<${PopulationChoice} well=${x} bead=${bead} />`)}</div>
          <div style="min-height:0;height:100%;padding:0 8px;overflow:auto"><${Ridges} data=${data} bead=${bead} /></div>
        </div>
      </section>
      <div class="signals-side">
        <section class="panel">
          <div class="panel-head"><span class="panel-title">${T.signals.plateTitle}</span>
            <div class="seg" role="group" aria-label=${T.signals.measureLabel}>${MEASURES.map((m) => html`<button aria-pressed=${measure === m} onClick=${() => setMeasure(m)}>${T.signals.measures[m]}</button>`)}</div>
          </div>
          <div class="panel-body pad"><${HeatMap} bead=${bead} measure=${measure} /></div>
        </section>
        <section class="panel">
          <div class="panel-head"><span class="panel-title">${T.signals.orderTitle}</span></div>
          <div class="panel-body pad" style="min-height:0"><${OrderStrip} bead=${bead} /></div>
        </section>
      </div>
    </div>`;
}
