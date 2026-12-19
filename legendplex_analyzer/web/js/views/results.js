// The Results step, in two views. Table: samples by analytes; every cell carries its number and a position on a
// track from LLOQ to ULOQ shared by the whole column (hatched below the range, an arrow above it), so that the cells
// of one analyte can be compared by eye. Plots: every analyte by group as small multiples; one of them enlarged with
// the samples that were measured at several dilutions.
import { remPx, axisRoom } from "../display.js";
import { html, useState, useRef, useMemo, useEffect, signal } from "../lib.js";
import { T } from "../lang.js";
import { analysis, sel, view, beads, beadById, concIndex, curveFor, unit, UNIT_FACTORS, unitShown, unitFactor, mixedText, sampleIdentity, identityExtra } from "../store.js";
import { num, dilutionText, shortenDistinct, textWidth, softHyphenate, FONT_MONO, FONT_TEXT, FONT_TEXT_BOLD } from "../format.js";
import { log } from "../plot/scale.js";
import { Axis } from "../plot/axis.js";
import { useSize } from "../plot/size.js";
import { Glyph, BeadLabel, Icon } from "./common.js";

const resultsMode = signal("table"); // "table" | "plots"
const enlarged = signal(false);      // the selected analyte shown large in the plots view
const per = signal("sample");

function tableIndex(t) {
  const out = new Map();
  if (!t?.columns) return out;
  for (const row of t.rows) {
    const o = Object.fromEntries(t.columns.map((c, i) => [c, row[i]]));
    out.set(`${o.key}|${o.bead}`, o);
  }
  return out;
}

/** Open a well whose bead identity is uncertain on Gates with Classification active. */
function openIdentityWell(wellId) {
  if (wellId) sel.well.value = wellId;
  view.thumbKind.value = "bands";
  view.gatesMode.value = "well";
  view.step.value = "gates";
}

/** The engine decides which wells contribute and whether a value can be reported. */
function cellValue(r, adjusted) {
  if (!r) return { v: null, status: "not reportable" };
  const v = adjusted ? r.adjusted : r.in_well;
  const bound = adjusted ? r.adjusted_bound : r.bound;
  return { v: v ?? null, bound: bound ?? null, status: r.status };
}

function Track({ v, status, lloq, uloq, dom, width = 60, height = 8 }) {
  if (!dom) return null;
  const x = (c) => Math.max(0, Math.min(width, ((Math.log10(c) - dom[0]) / (dom[1] - dom[0])) * width));
  const hasR = lloq > 0 && uloq > 0;
  const below = status === "below LOD" || status === "detected, below LLOQ";
  const above = status === "above ULOQ";
  const pos = v > 0 ? x(v) : below ? 1 : above ? width - 1 : null;
  // drawn in a box of 8 units high, stretched to the height asked for, so that the track grows with the figures
  const u = height / 8;
  return html`<svg class="track" width=${width} height=${height} viewBox=${`0 0 ${width} 8`} preserveAspectRatio="none" aria-hidden="true" style=${`--track-u:${u}`}>
    <line x1="0" x2=${width} y1="4" y2="4" class="track-line" vector-effect="non-scaling-stroke" />
    ${hasR ? html`<rect x=${x(lloq)} y="2" width=${Math.max(1, x(uloq) - x(lloq))} height="4" class="track-range" />
      <line x1=${x(lloq)} x2=${x(lloq)} y1="0" y2="8" class="track-lim" vector-effect="non-scaling-stroke" /><line x1=${x(uloq)} x2=${x(uloq)} y1="0" y2="8" class="track-lim" vector-effect="non-scaling-stroke" />` : null}
    ${below && hasR ? html`<rect x="0" y="2" width=${Math.max(1, x(lloq))} height="4" fill="url(#hatch)" />` : null}
    ${pos != null && !above ? html`<rect x=${pos - 1.5 * u} y="0" width=${3 * u} height="8" rx="1" class=${"track-mark" + (below ? " low" : "")} />` : null}
    ${above ? html`<path d=${`M${width - 7 * u},0 L${width},4 L${width - 7 * u},8 Z`} class="track-mark" />` : null}
  </svg>`;
}

/** The rows of the table: replicate means or single wells, grouped by group. */
function useRows(a, mode) {
  const sumIdx = useMemo(() => tableIndex(a.summary), [a]);
  const coll = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
  const samples = (a.samples ?? []).filter((s) => s.type === "sample" || s.type === "control")
    .sort((p, q) => coll.compare(p.group || "", q.group || "") || coll.compare(p.name || "", q.name || "") || coll.compare(p.matrix || "", q.matrix || "")
      || coll.compare(String(p.set ?? "1"), String(q.set ?? "1")) || (p.dilution || 1) - (q.dilution || 1));
  const rows = per.value === "sample" || mode === "plots"
    ? samples.map((s) => ({ key: s.key, s, label: s.name, wells: s.wells, get: (b) => sumIdx.get(`${s.key}|${b}`) }))
    : samples.flatMap((s) => s.wells.map((wl) => ({ key: `${s.key}|${wl}`, s, label: wl, sub: s.name, wells: [wl], get: (b) => concIndex.value.get(`${wl}|${b}`) })));
  return rows;
}

// ------------------------------------------------------------------ plots
/** Concentrations of one analyte by group. In the adjusted view the quantifiable range is drawn once per dilution. */
function GroupPlot({ bead, rows, adjusted, factor, unitName, small = false, onOpen }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const sets = new Set(rows.map((r) => r.s.set ?? "1"));
  const c = sets.size === 1 ? curveFor(bead.id, rows[0].s.set) : null;
  const lim = c?.limits ?? {};
  const catOf = (r) => `${r.s.type === "control" ? T.results.controls : r.s.group || r.s.name}|${r.s.dilution || 1}`;
  const groups = [...new Set(rows.map(catOf))];
  const dils = [...new Set(rows.map((r) => r.s.dilution || 1))].sort((x, y) => x - y);
  const hasLim = lim.lloq > 0 && lim.uloq > 0;
  const vals = rows.map((r) => (r.v > 0 ? r.v : r.bound)).filter((v) => v > 0);
  const lims = hasLim ? (adjusted ? dils.flatMap((d) => [lim.lloq * d, lim.uloq * d]) : [lim.lloq, lim.uloq]) : [];
  const all = [...vals, ...lims];
  if (!all.length) return html`<div class="plot" ref=${box} style="height:100%"><p class="muted pad-note">${T.results.noValues}</p></div>`;
  // room above the highest point and below the lowest, so that no mark touches the frame
  const l0 = Math.log10(Math.min(...all) * factor) - 0.3, l1 = Math.log10(Math.max(...all) * factor) + 0.35;
  const rangeW = adjusted && hasLim ? (small ? 8 : 22) * dils.length + 4 : 0;
  const kk = Math.max(1, remPx() / 16);
  const m0 = small ? { l: Math.round(48 * kk), r: 4 + rangeW, t: 8, b: Math.round(28 * kk) } : { l: Math.round(70 * kk), r: 14 + rangeW + (adjusted ? Math.round(74 * kk) : 0), t: 14, b: Math.max(Math.round(44 * kk), axisRoom(34)) };
  // group names are written in full, using condensed width on small tiles so single words stay unbroken
  const lblFont = small ? "condensed 12px 'IBM Plex Sans'" : `${(remPx() * 0.8125).toFixed(2)}px 'IBM Plex Sans'`;
  const spanOf = (k) => { const g = groups[k].split("|")[0]; const j = groups.slice(k).findIndex((x) => x.split("|")[0] !== g); return j < 0 ? groups.length - k : j; };
  const bw0 = (w - m0.l - m0.r) / Math.max(1, groups.length);
  const labelLines = groups.map((g, k) => (k === 0 || groups[k - 1].split("|")[0] !== g.split("|")[0] ? fitLines(g.split("|")[0], bw0 * spanOf(k) + (small ? 2 : -4), lblFont, !small) : null));
  const twoLine = labelLines.some((x) => x && x.length > 1);
  const m = { ...m0, b: m0.b + (twoLine ? Math.round(15 * kk) : 0) };
  const sy = log(l0, l1, h - m.b, m.t);
  const bw = (w - m.l - m.r) / Math.max(1, groups.length);
  const x1 = w - m.r;
  return html`<div class="plot" ref=${box} style="height:100%">
    <svg width=${w} height=${h} role="img" aria-label=${T.results.groupPlotLabel(bead.analyte)}>
      ${w > 0 && h > 0 ? html`
        <${Axis} scale=${sy} orient="left" at=${m.l} labels="numbers" gridTo=${x1} title=${small ? "" : `${adjusted ? T.results.adjusted : T.results.inWell} (${unitName})`} titleOffset=${58} />
        ${!adjusted && hasLim ? [["LLOQ", lim.lloq], ["ULOQ", lim.uloq]].map(([n, v]) => html`<line class="ref-line" x1=${m.l} x2=${x1} y1=${sy(v * factor)} y2=${sy(v * factor)} />
          ${small ? null : html`<text class="ref-label" x=${x1} y=${sy(v * factor) - 4} text-anchor="end">${n}</text>`}`) : null}
        ${adjusted && hasLim ? dils.map((d, k) => {
          const bx = x1 + 6 + k * (small ? 10 : 22);
          return html`<g><rect class="range-bar" x=${bx} y=${sy(lim.uloq * d * factor)} width=${small ? 5 : 8} height=${Math.max(1, sy(lim.lloq * d * factor) - sy(lim.uloq * d * factor))} rx="2"><title>${T.results.rangeAt(dilutionText(d))}</title></rect>
            ${small ? null : html`<text class="range-label" x=${bx + 12} y=${sy(lim.uloq * d * factor) + 4 + k * 0}>${T.results.rangeAt(dilutionText(d))}</text>`}</g>`;
        }) : null}
        ${groups.map((g, k) => {
          const cx = m.l + bw * (k + 0.5);
          const mine = rows.filter((r) => catOf(r) === g);
          const [gname, gd] = g.split("|");
          return html`<g>
            ${k > 0 && groups[k - 1].split("|")[0] !== gname ? html`<line x1=${m.l + bw * k} x2=${m.l + bw * k} y1=${m.t} y2=${h - m.b} class="group-sep" />` : null}
            ${labelLines[k] ? (() => {
              const n = spanOf(k);
              return html`<text class=${small ? "grp-lbl" : ""} x=${m.l + bw * (k + n / 2)} y=${h - m.b + (small ? 24 : 30)} text-anchor="middle">${labelLines[k].map((t, j) => html`<tspan x=${m.l + bw * (k + n / 2)} dy=${j ? 13 : 0}>${t}</tspan>`)}<title>${gname}</title></text>`;
            })() : null}
            ${bw >= 26 ? html`<text class=${small ? "mono grp-lbl" : "mono"} x=${cx} y=${h - m.b + (small ? 12 : 15)} text-anchor="middle">${dilutionText(Number(gd))}</text>` : null}
            ${mine.map((r, i) => {
              const jit = ((i % 9) - 4) * Math.min(small ? 3 : 6, bw / 18);
              const cls = "res-dot" + (r.s.wells?.includes(sel.well.value) ? " sel" : "") + (r.status === "quantifiable" ? "" : " out");
              const tip = `${r.s.name}, ${dilutionText(r.s.dilution)}: ${r.v > 0 ? num(r.v * factor) : r.bound > 0 ? `${r.status === "above ULOQ" ? ">" : "<"} ${num(r.bound * factor)}` : "–"} ${unitName}`;
              if (r.v > 0) return html`<circle class=${cls} cx=${cx + jit} cy=${sy(r.v * factor)} r=${small ? 2.75 : 4}><title>${tip}</title></circle>`;
              if (r.bound > 0) {
                const y = sy(r.bound * factor), up = r.status === "above ULOQ", s = small ? 3 : 4;
                return html`<path class="res-bound" d=${up ? `M${cx + jit - s},${y + 3} L${cx + jit},${y - s} L${cx + jit + s},${y + 3}` : `M${cx + jit - s},${y - 3} L${cx + jit},${y + s} L${cx + jit + s},${y - 3}`}><title>${tip}</title></path>`;
              }
              return null;
            })}
          </g>`;
        })}
        ${onOpen ? html`<rect x="0" y="0" width=${w} height=${h} fill="transparent" style="cursor:zoom-in" onClick=${onOpen} />` : null}
      ` : null}
    </svg>
  </div>`;
}

/**
 * Adjusted concentration against the dilution factor. Lines join only measured values inside the range; values
 * detected below the range are open circles; bounds are arrowheads; neither is joined, because nothing was measured.
 */
function DilutionPlot({ bead, factor, unitName, adjusted = true }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const series = (analysis.value?.dilutions ?? []).filter((d) => d.bead === bead.id && d.points?.length > 1);
  const meas = (p) => (adjusted ? p.adjusted : p.in_well);
  const bnd = (p) => (adjusted ? p.adjusted_bound : p.bound);
  const value = (p) => (meas(p) > 0 ? meas(p) : bnd(p) > 0 ? bnd(p) : null);
  const pts = series.flatMap((s) => s.points.map((p) => [p.dilution, value(p)]).filter(([, v]) => v > 0));
  if (!pts.length) return html`<div class="plot" ref=${box} style="height:100%"><p class="muted pad-note">${T.results.noDilutions}</p></div>`;
  const dx = pts.map((p) => p[0]), vy = pts.map((p) => p[1] * factor);
  const k = Math.max(1, remPx() / 16);
  const m = { l: Math.round(70 * k), r: 14, t: 10, b: Math.max(Math.round(44 * k), axisRoom(34)) };
  const sx = log(Math.log10(Math.min(...dx)) - 0.15, Math.log10(Math.max(...dx)) + 0.15, m.l, Math.max(m.l + 10, w - m.r));
  const sy = log(Math.log10(Math.min(...vy)) - 0.3, Math.log10(Math.max(...vy)) + 0.3, h - m.b, m.t);
  const kind = (p) => (p.status === "quantifiable" && meas(p) > 0 ? "in" : meas(p) > 0 ? "low" : bnd(p) > 0 ? "bound" : null);
  return html`<div class="plot" ref=${box} style="height:100%">
    <svg width=${w} height=${h} role="img" aria-label=${T.results.dilPlotLabel(bead.analyte)}>
      ${w > 0 && h > 0 ? html`
        <${Axis} scale=${sy} orient="left" at=${m.l} labels="numbers" gridTo=${w - m.r} title=${`${adjusted ? T.results.adjusted : T.results.inWell} (${unitName})`} titleOffset=${58} />
        <line x1=${m.l} x2=${w - m.r} y1=${h - m.b} y2=${h - m.b} stroke="var(--rule)" />
        ${[...new Set(dx)].map((d) => html`<g><line x1=${sx(d)} x2=${sx(d)} y1=${h - m.b} y2=${h - m.b + 5} stroke="var(--rule)" /><text x=${sx(d)} y=${h - m.b + 18} text-anchor="middle" class="mono">${dilutionText(d)}</text></g>`)}
        <text class="axis-title" x=${(m.l + w - m.r) / 2} y=${h - 6} text-anchor="middle">${T.results.dilutionAxis}</text>
        ${series.map((s) => {
          const ps = [...s.points].sort((p, q) => p.dilution - q.dilution);
          const segs = [];
          for (let i = 1; i < ps.length; i++) {
            if (kind(ps[i - 1]) === "in" && kind(ps[i]) === "in") segs.push(`M${sx(ps[i - 1].dilution).toFixed(1)},${sy(meas(ps[i - 1]) * factor).toFixed(1)}L${sx(ps[i].dilution).toFixed(1)},${sy(meas(ps[i]) * factor).toFixed(1)}`);
          }
          const tip = (p) => `${s.name}, ${s.group}, ${dilutionText(p.dilution)}: ${meas(p) > 0 ? num(meas(p) * factor) : `${p.status === "above ULOQ" ? ">" : "<"} ${num(bnd(p) * factor)}`} ${unitName}`;
          return html`<g>${segs.length ? html`<path class="dil-line" d=${segs.join("")} />` : null}
            ${ps.map((p) => {
              const k = kind(p);
              if (!k) return null;
              const x = sx(p.dilution);
              if (k === "bound") {
                const y = sy(bnd(p) * factor), up = p.status === "above ULOQ";
                return html`<path class="res-bound" d=${up ? `M${x - 4},${y + 3} L${x},${y - 4} L${x + 4},${y + 3}` : `M${x - 4},${y - 3} L${x},${y + 4} L${x + 4},${y - 3}`}><title>${tip(p)}</title></path>`;
              }
              return html`<circle class=${"res-dot" + (k === "in" ? "" : " out")} cx=${x} cy=${sy(meas(p) * factor)} r="3.5"><title>${tip(p)}</title></circle>`;
            })}</g>`;
        })}` : null}
    </svg>
  </div>`;
}

/**
 * A label in one or two lines no wider than `maxW`: split at a space, or at a syllable with a hyphen; a label that
 * fits in neither is shortened with an ellipsis on its second line.
 */
function fitLines(text, maxW, font = `${(remPx() * 0.8125).toFixed(2)}px 'IBM Plex Sans'`, allowHyphen = true) {
  const fits = (t) => textWidth(t, font) <= maxW;
  if (fits(text)) return [text];
  const words = text.split(" ");
  for (let i = words.length - 1; i > 0; i--) {
    const a = words.slice(0, i).join(" "), b = words.slice(i).join(" ");
    if (fits(a) && fits(b)) return [a, b];
  }
  if (allowHyphen) {
    const parts = softHyphenate(text).split("\u00ad");
    for (let i = parts.length - 1; i > 0; i--) {
      const a = `${parts.slice(0, i).join("")}-`, b = parts.slice(i).join("");
      if (fits(a) && fits(b)) return [a, b];
    }
  }
  if (!allowHyphen && words.length === 1) {
    let a = text;
    while (a.length > 2 && !fits(`${a}…`)) a = a.slice(0, -1);
    return [`${a}…`];
  }
  // the second line keeps as much as fits
  let a = words.length > 1 ? words[0] : text;
  while (a.length > 1 && !fits(a)) a = a.slice(0, -1);
  let b = text.slice(a.length).trim();
  while (b.length > 1 && !fits(`${b}…`)) b = b.slice(0, -1);
  return b ? [a, b.length < text.slice(a.length).trim().length ? `${b}…` : b] : [a];
}

/** One sentence that names the agreement of the dilution series in words. */
function dilutionWords(bead) {
  const series = (analysis.value?.dilutions ?? []).filter((d) => d.bead === bead.id && d.points?.length > 1);
  const usable = series.filter((s) => s.points.filter((p) => p.status === "quantifiable").length > 1);
  if (!usable.length) return T.results.dilNone;
  const off = usable.filter((s) => s.max_fold > 1.5).length;
  return T.results.dilWords(usable.length, off, series.length);
}

function DilutionLegend() {
  return html`<p class="dil-legend">
    <span><svg width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="3.5" class="res-dot" /></svg>${T.results.legIn}</span>
    <span><svg width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="3.5" class="res-dot out" /></svg>${T.results.legLow}</span>
    <span><svg width="10" height="10" aria-hidden="true"><path d="M1,3 L5,8 L9,3" class="res-bound" /></svg>${T.results.legBound}</span>
    <span>${T.results.legLine}</span>
  </p>`;
}

function PlotsView({ rows, adjusted, factor, unitName }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const list = beads.value;
  const big = enlarged.value ? beadById.value[sel.bead.value] ?? list[0] : null;
  const rowsFor = (b) => rows.map((r) => ({ s: r.s, ...cellValue(r.get(b.id), adjusted) }));
  if (big) {
    return html`<div class="plots-big">
      <section class="panel">
        <div class="panel-head"><button class="btn quiet" onClick=${() => { enlarged.value = false; }}><${Icon} name="left" size=${16} />${T.results.allAnalytes}</button>
          <span class="panel-title"><${BeadLabel} bead=${big} /></span><span class="panel-sub">${T.results.byGroup}</span></div>
        <div class="panel-body"><${GroupPlot} bead=${big} rows=${rowsFor(big)} adjusted=${adjusted} factor=${factor} unitName=${unitName} /></div>
      </section>
      <section class="panel">
        <div class="panel-head"><span class="panel-title">${T.results.dilTitle}</span></div>
        <p class="panel-note">${dilutionWords(big)}</p>
        <${DilutionLegend} />
        ${!adjusted ? html`<p class="panel-note">${T.results.dilInWellNote}</p>` : null}
        <div class="panel-body"><${DilutionPlot} bead=${big} factor=${factor} unitName=${unitName} adjusted=${adjusted} /></div>
      </section>
    </div>`;
  }
  const gap = h > 0 && h < 520 ? 10 : 12;
  const minTw = Math.round(remPx() * 10.5);
  const maxCols = w > 0 ? Math.max(1, Math.min(list.length, Math.floor((w + gap) / (minTw + gap)))) : list.length;
  let cols = 1, best = -1;
  for (let c = 1; c <= maxCols; c++) {
    const r = Math.ceil(list.length / c);
    const tw = (w - gap * (c - 1)) / c, th = (h - 8 - gap * (r - 1)) / r;
    const score = Math.min(tw / 1.25, th);
    if (score > best) { best = score; cols = c; }
  }
  const nrows = Math.ceil(list.length / cols);
  const tileH = Math.max(96, Math.floor((h - 8 - gap * (nrows - 1)) / nrows));
  return html`<div class="plots-grid-wrap">
    <div class="plots-note"><span class="muted">${adjusted ? T.results.plotsNoteAdjusted(unitName) : T.results.plotsNote(unitName)}</span>
      <span class="dil-legend inline">
        <span><svg width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="3" class="res-dot" /></svg>${T.results.legQuant}</span>
        <span><svg width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="3" class="res-dot out" /></svg>${T.results.legLow}</span>
        <span><svg width="10" height="10" aria-hidden="true"><path d="M1,7 L5,2 L9,7" class="res-bound" /></svg>${T.results.legAbove}</span>
        <span><svg width="10" height="10" aria-hidden="true"><path d="M1,3 L5,8 L9,3" class="res-bound" /></svg>${T.results.legBelowLod}</span>
      </span></div>
    <div class="curves-grid" ref=${box} style=${`grid-template-columns:repeat(${cols}, minmax(0,1fr));grid-auto-rows:${tileH}px;gap:${gap}px`}>
      ${list.map((b) => html`<div class=${"mini" + (sel.bead.value === b.id ? " cur" : "")} role="button" tabindex="0" style="cursor:zoom-in"
          aria-label=${T.results.enlarge(b.analyte)} onClick=${() => { sel.bead.value = b.id; enlarged.value = true; }}
          onKeyDown=${(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sel.bead.value = b.id; enlarged.value = true; } }}>
        <div class="mini-head"><${BeadLabel} bead=${b} /></div>
        <${GroupPlot} bead=${b} rows=${rowsFor(b)} adjusted=${adjusted} factor=${factor} unitName=${unitName} small=${true}
          onOpen=${() => { sel.bead.value = b.id; enlarged.value = true; }} />
      </div>`)}
    </div>
  </div>`;
}

// ------------------------------------------------------------------ table
/** Words of an analyte name for the table head: a word that fits on one line is kept whole, so that a name
 * such as "CXCL8 (IL-8)" breaks at the space and not at the hyphen. */
function headWords(name, colW) {
  const perLine = Math.floor((colW - 8) / 7.2);
  return String(name ?? "").split(" ").map((w, i) => html`${i ? " " : ""}${w.length <= perLine ? html`<span class="nobr">${w}</span>` : w}`);
}
/** Text, note and status of one cell of the table. */
function cellOf(r, b, adjusted, factor) {
  const row = r.get(b.id);
  const withheldWells = r.wells.filter((w) => concIndex.value.get(`${w}|${b.id}`)?.status === "identity uncertain");
  const c = cellValue(row, adjusted);
  if (c.status === "identity uncertain") {
    return { c: { v: null, bound: null, status: "identity uncertain" }, txt: T.identity.withheld, note: "", mixed: null, withheldWells: withheldWells.length ? withheldWells : r.wells };
  }
  const above = c.status === "above ULOQ";
  const censored = !(c.v > 0) && c.bound > 0;
  // what a replicate mean rests on: the wells used, and the bounds of wells that gave no number
  const ws = row?.wells ? (Array.isArray(row.wells) ? row.wells : String(row.wells).split(/[,\s]+/).filter(Boolean)) : r.wells;
  const nW = row?.n_wells ?? ws.length, nU = row?.n_used ?? (c.v > 0 ? ws.filter((x) => concIndex.value.get(`${x}|${b.id}`)?.in_well > 0).length : 0);
  const wellStat = ws.map((x) => concIndex.value.get(`${x}|${b.id}`)?.status);
  const nAbove = wellStat.filter((st) => st === "above ULOQ").length, nBelow = wellStat.filter((st) => st === "below LOD").length;
  let txt = c.v > 0 ? num(c.v * factor) : censored ? `${above ? ">" : "<"} ${num(c.bound * factor)}` : "–";
  if (c.status === "detected, below LLOQ" && c.v > 0) txt += "†";
  const note = per.value === "sample" && nW > 1 && nU < nW && c.v > 0 ? T.results.nOf(nU, nW) : "";
  // replicate wells with a number and a bound have no combined value: both are written, as in the workbook
  const mixed = per.value === "sample" && !(c.v > 0) && !censored ? mixedText(r.s, b.id, adjusted, factor) : null;
  if (mixed) txt = mixed;
  else if (!(c.v > 0) && !censored && (nAbove || nBelow)) txt = nAbove ? T.results.boundsOf(nAbove, nW, true) : T.results.boundsOf(nBelow, nW, false);
  return { c, txt, note, mixed, withheldWells };
}

/** The figures of the table grow with the type: about 18 px at the usual size on a large screen (0.9375rem). */
function tableFonts() {
  const r = remPx();
  const face = "'IBM Plex Sans'";
  return { k: Math.max(1, r / 16), num: `${(r * 0.9375).toFixed(2)}px ${face}`, note: `${(r * 0.8125).toFixed(2)}px ${face}`, head: `650 ${(r * 0.8125).toFixed(2)}px ${face}` };
}

/** Width a column needs so that none of its texts is cut: the longest number, note and word of the analyte name. */
function columnWidth(b, cells, f) {
  let wNum = 0, wNote = 0;
  for (const x of cells) {
    // a pair breaks at the space beside its slash, so its widest line counts
    const parts = x.mixed ? x.txt.split(/ (?=\/\u00a0)|(?<=\u00a0\/) /) : [x.txt];
    // the table sets its figures in equal widths, a little wider than the proportional ones measured here
    for (const t of parts) wNum = Math.max(wNum, textWidth(t, f.num) * 1.06);
    // a note may wrap between its words, so its longest word counts
    if (x.note) for (const t of x.note.split(" ")) wNote = Math.max(wNote, textWidth(t, f.note));
  }
  const wHead = Math.max(...String(b.analyte).split(" ").map((t) => textWidth(t, f.head)), textWidth(b.id, f.head) + 18 * f.k);
  return Math.ceil(Math.max(Math.round(68 * f.k), wNum, wNote, wHead) + 16);
}

function TableView({ rows, adjusted, factor, unitName }) {
  const list = beads.value;
  const box = useRef(null);
  const scroller = useRef(null);
  const { w } = useSize(box);
  const [more, setMore] = useState(false);
  const cells = rows.map((r) => list.map((b) => cellOf(r, b, adjusted, factor)));
  // every column as wide as its longest text; spare room is shared out, and a table wider than the panel scrolls
  // with a visible bar and a shaded edge, so that nothing is cut
  const fonts = tableFonts();
  const need = list.map((b, j) => columnWidth(b, cells.map((row) => row[j]), fonts));
  // the two fixed columns (sample and dilution) are 7rem and 3.25rem wide (see the table's style)
  const sticky = Math.round(remPx() * 10.25);
  // the room inside the scrolling area, without its vertical scroll bar
  const inner = scroller.current?.clientWidth || (w ? w - 2 : 1100);
  const room = Math.max(0, inner - sticky - 1);
  const spare = Math.max(0, room - need.reduce((a, x) => a + x, 0));
  const colW = need.map((x) => Math.min(Math.round(320 * fonts.k), Math.floor(x + spare / Math.max(1, list.length))));
  useEffect(() => {
    const el = scroller.current;
    if (!el) return undefined;
    const check = () => setMore(el.scrollLeft + el.clientWidth < el.scrollWidth - 2);
    check();
    el.addEventListener("scroll", check, { passive: true });
    return () => el.removeEventListener("scroll", check);
  }, [w, colW.join(",")]);
  const shortRow = shortenDistinct(rows.map((r) => r.label), 14);
  const groups = [];
  rows.forEach((r, i) => {
    const g = r.s.type === "control" ? T.results.controls : r.s.group || T.results.noGroup;
    let e = groups.find((x) => x.g === g);
    if (!e) groups.push((e = { g, rows: [] }));
    e.rows.push([r, i]);
  });
  const doms = {};
  for (const b of list) {
    const limits = rows.map((r) => {
      const lim = curveFor(b.id, r.s.set)?.limits;
      const d = adjusted ? r.s.dilution || 1 : 1;
      return lim?.lloq > 0 && lim.uloq > 0 ? [lim.lloq * d, lim.uloq * d] : null;
    }).filter(Boolean);
    const lo = limits.length ? Math.min(...limits.map((l) => l[0])) : null;
    const hi = limits.length ? Math.max(...limits.map((l) => l[1])) : null;
    const vs = rows.map((r) => cellValue(r.get(b.id), adjusted).v).filter((v) => v > 0);
    const l0 = Math.log10(lo ?? Math.min(...vs, 1)) - 0.5, l1 = Math.log10(hi ?? Math.max(...vs, 10)) + 0.35;
    doms[b.id] = Number.isFinite(l0) && Number.isFinite(l1) ? [l0, l1] : null;
  }
  const choose = (r, b) => { sel.bead.value = b; sel.well.value = r.wells[0]; };
  const scaleText = `${adjusted ? T.results.adjusted : T.results.inWell}, ${unitName}`;
  const cw = (j) => `width:${colW[j]}px;min-width:${colW[j]}px;max-width:${colW[j]}px`;
  return html`<section class=${"panel table-panel" + (more ? " more-right" : "")} ref=${box}>
    <svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
      <pattern id="hatch" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="4" class="hatch-line" /></pattern>
    </defs></svg>
    <div class="table-scroll" ref=${scroller} onCopy=${(e) => { const t = window.getSelection().toString(); if (!t) return; e.clipboardData.setData("text/plain", `${scaleText}\n${t}`); e.preventDefault(); }}>
      <table class="results">
        <caption class="sr-only">${T.results.caption(scaleText)}</caption>
        <thead>
          <tr>
            <th class="lab corner" scope="col"><span class="corner-scale">${scaleText}</span><span>${per.value === "sample" ? T.results.sample : T.results.well}</span></th>
            <th class="dil" scope="col">${T.results.dilution}</th>
            ${list.map((b, j) => html`<th scope="col" class=${"an" + (b.id === sel.bead.value ? " cur" : "")} style=${cw(j)} onClick=${() => { sel.bead.value = b.id; }} title=${b.analyte}>
              <span class="an-name"><${Glyph} bead=${b} /><span class="code">${b.id}</span></span>
              <span class="an-analyte"><span>${headWords(b.analyte, colW[j])}</span></span>
            </th>`)}
          </tr>
        </thead>
        ${groups.map((g) => html`<tbody>
          <tr class="group-row"><th colspan="2" scope="rowgroup">${g.g}</th><td colspan=${list.length}></td></tr>
          ${g.rows.map(([r, ri], i) => { const cont = i > 0 && sampleIdentity(g.rows[i - 1][0].s) === sampleIdentity(r.s) && per.value === "sample"; const extra = identityExtra(r.s); return html`<tr class=${(sel.well.value && r.wells.includes(sel.well.value) ? "cur " : "") + (cont ? "cont" : "")}>
            <th class="lab" scope="row" title=${[r.s.name, r.s.group, identityExtra(r.s)].filter(Boolean).join(", ")}><span class="nm">${cont ? "" : shortRow.get(r.label)}</span>${r.sub ? html` <span class="muted">${r.sub}</span>` : null}${extra && !cont ? html`<span class="idn">${extra}</span>` : null}</th>
            <td class="dil mono">${dilutionText(r.s.dilution)}</td>
            ${list.map((b, j) => {
              const lim = curveFor(b.id, r.s.set)?.limits ?? {};
              const d = adjusted ? r.s.dilution || 1 : 1;
              const { c, txt, note, mixed, withheldWells } = cells[ri][j];
              const isCur = sel.bead.value === b.id && r.wells.includes(sel.well.value);
              const tip = c.status === "identity uncertain"
                ? `${r.s.name}, ${b.analyte}: ${T.identity.withheld}. ${T.identity.explain}`
                : `${r.s.name}, ${b.analyte}: ${txt} ${unitName}. ${mixed ? T.results.noMeanLong : T.concStatus[c.status] ?? c.status ?? ""}${withheldWells?.length ? ` ${T.identity.wellsWithheld(withheldWells)} ${T.identity.explain}` : ""}`;
              return html`<td class=${"val" + (c.status !== "quantifiable" ? " dim" : "") + (c.status === "identity uncertain" ? " withheld-cell" : "") + (isCur ? " cur" : "")} onClick=${() => choose(r, b.id)}
                  title=${tip}>
                <span class=${mixed ? "num pair" : "num"}>${mixed ? txt.split(/ (?=\/\u00a0)|(?<=\u00a0\/) /).map((part) => html`<span class="pair-line">${part}</span>`) : txt}</span>${note ? html`<span class="nof">${note}</span>` : null}
                <${Track} v=${c.v} status=${c.status} lloq=${lim.lloq ? lim.lloq * d : null} uloq=${lim.uloq ? lim.uloq * d : null} dom=${doms[b.id]} width=${Math.min(Math.round(72 * fonts.k), colW[j] - 10)} height=${Math.round(10 * fonts.k)} />
              </td>`;
            })}
          </tr>`; })}
        </tbody>`)}
      </table>
    </div>
    <p class="table-foot">${more ? html`<b class="scroll-hint">${T.results.scrollMore}</b> ` : null}${T.results.daggerLegend}</p>
  </section>`;
}

/** The sentence above the Results: how the results of the view in use divide among the statuses. */
export function ResultsLead() {
  const a = analysis.value;
  if (!a) return null;
  const means = per.value === "sample" || resultsMode.value === "plots";
  const types = new Map((a.wells ?? []).map((w) => [w.well ?? w.id, w.type]));
  let rows;
  if (means) rows = [...tableIndex(a.summary).values()];
  else rows = [...concIndex.value.values()].filter((c) => types.get(c.well) === "sample" || types.get(c.well) === "control");
  if (!rows.length) return null;
  const counts = new Map();
  for (const r of rows) {
    const st = r.status;
    counts.set(st, (counts.get(st) ?? 0) + 1);
  }
  const parts = Object.keys(T.results.leadParts).filter((k) => counts.get(k)).map((k) => T.results.leadParts[k](counts.get(k)));
  const other = rows.length - [...counts.entries()].filter(([k]) => T.results.leadParts[k]).reduce((n, [, v]) => n + v, 0);
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts[0] ?? "";
  const waiting = [...new Set(Object.values(a.curves ?? {}).flatMap((c) => c?.waits_for ?? []))];
  return html`<div class="guidance" role="status"><p>
    ${(means ? T.results.leadKind.means : T.results.leadKind.wells)(rows.length - other)}, ${list}.
    ${waiting.length ? ` ${T.results.leadPending(waiting)}` : ""}
  </p></div>`;
}

export function ResultsView() {
  const a = analysis.value;
  const adjusted = view.scale.value === "adjusted";
  const baseUnit = unit.value;
  const units = Object.keys(UNIT_FACTORS[baseUnit] || { [baseUnit]: 1 });
  const unitName = unitShown();
  const factor = unitFactor();
  const mode = resultsMode.value;
  const rows = useRows(a, mode);
  return html`<div class="toolbar">
      <div class="seg" role="group" aria-label=${T.results.modeLabel}>
        <button aria-pressed=${mode === "table"} onClick=${() => { resultsMode.value = "table"; }}>${T.results.table}</button>
        <button aria-pressed=${mode === "plots"} onClick=${() => { resultsMode.value = "plots"; }}>${T.results.plots}</button>
      </div>
      <div class="seg" role="group" aria-label=${T.results.scaleLabel}>
        <button aria-pressed=${!adjusted} onClick=${() => { view.scale.value = "in_well"; }}>${T.results.inWell}</button>
        <button aria-pressed=${adjusted} onClick=${() => { view.scale.value = "adjusted"; }}>${T.results.adjusted}</button>
      </div>
      ${mode === "table" ? html`<div class="seg" role="group" aria-label=${T.results.perLabel}>
        <button aria-pressed=${per.value === "sample"} onClick=${() => { per.value = "sample"; }}>${T.results.perSample}</button>
        <button aria-pressed=${per.value === "well"} onClick=${() => { per.value = "well"; }}>${T.results.perWell}</button>
      </div>` : null}
      <label class="slider">${T.results.unit}<select class="field" value=${unitName} onChange=${(e) => { view.unit.value = e.target.value; }}>${units.map((u) => html`<option value=${u}>${u}</option>`)}</select></label>
      <span class="grow"></span>
      ${mode === "table" ? html`<span class="res-track-key" title=${T.results.legendLong}><span class="muted">${T.results.legendLead}</span>
        <span class="res-legend"><${Track} v=${30} status="quantifiable" lloq=${10} uloq=${1000} dom=${[0.5, 3.35]} width=${56} /></span></span>` : null}
    </div>
    <div class="content results-step">
      ${(() => {
        const curW = sel.well.value, curB = sel.bead.value;
        const curConc = curW && curB ? concIndex.value.get(`${curW}|${curB}`) : null;
        const whWell = curConc?.status === "identity uncertain" ? curW : null;
        if (!whWell) return null;
        return html`<div class="withheld-banner" role="status">
          <b>${T.identity.withheld}</b>
          <span>${T.identity.explain}</span>
          <button class="btn small-btn" onClick=${() => openIdentityWell(whWell)}>${T.identity.open(whWell)}</button>
        </div>`;
      })()}
      ${!rows.length ? html`<div class="center-note"><p>${T.results.noSamples}</p></div>`
        : mode === "table" ? html`<${TableView} rows=${rows} adjusted=${adjusted} factor=${factor} unitName=${unitName} />`
          : html`<${PlotsView} rows=${rows} adjusted=${adjusted} factor=${factor} unitName=${unitName} />`}
    </div>`;
}
