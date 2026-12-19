// The Curves step: all analytes as small multiples on identical axes, then one analyte in detail.
import { remPx } from "../display.js";
import { html, useRef, useState, useEffect, useMemo } from "../lib.js";
import { T } from "../lang.js";
import {
  analysis, sel, view, beads, beadById, wellById, signalIndex, concIndex, reviewOpen, curveFor, curveKey, activeSet, send, unitShown, unitFactor, channelNames,
  stepBead, effectsOf, pending,
} from "../store.js";
import { num, pct } from "../format.js";
import { useSize } from "../plot/size.js";
import { CurvePlot, curveDomain } from "./curveplot.js";
import { BeadLabel, StatusIcon, Icon, LevelChip } from "./common.js";
import { log, linear } from "../plot/scale.js";
import { confirmPlateEdit, state as stateSig } from "../store.js";
import { postJSON } from "../api.js";
import { proposalPreview } from "./assistant.js";
import { sessionId, state } from "../store.js";

const previews = new Map();
/** Curve of one analyte without one standard well, from the server's preview; cached per revision. */
function useWithout(bead, well) {
  const [v, setV] = useState(null);
  const rev = state.value?.rev;
  useEffect(() => {
    if (!bead || !well) { setV(null); return undefined; }
    const key = `${sessionId.value}|${rev}|${curveKey(bead)}|${well}`;
    if (previews.has(key)) { setV(previews.get(key)); return undefined; }
    let live = true;
    postJSON(`/sessions/${sessionId.value}/preview`, { edits: [{ type: "exclude_standard", well, bead }], base_rev: rev })
      .then((r) => {
        const c = r?.analysis?.curves?.[curveKey(bead, wellById.value[well]?.set)];
        const out = c?.grid ? { well, grid: c.grid, changes: effectsOf(r).list.filter((x) => x.bead === bead && ['sample', 'control'].includes(wellById.value[x.well]?.type)) } : null;
        previews.set(key, out);
        if (live) setV(out);
      })
      .catch(() => { if (live) setV(null); });
    return () => { live = false; };
  }, [bead, well, rev]);
  return v && { ...v, grid: shownGrid(v.grid) };
}
import { Axis } from "../plot/axis.js";

const qualityStatus = (q, c) => ((c?.waits_for?.length ?? 0) > 0 ? null : q === "check" ? "look" : q === "none" ? "decide" : null);
/** The state of a curve in words: a curve that only waits for a decision on a standard well says so. */
const qualityText = (c) => ((c?.waits_for?.length ?? 0) > 0 ? T.curves.waitsFor(c.waits_for) : T.curves.quality[c.quality]);

const scaled = (v) => v == null ? v : v * unitFactor();
function shownGrid(grid) {
  return grid?.x ? { ...grid, x: grid.x.map(scaled) } : grid;
}
/** Convert the x axis, standards, limits and alternative curves together, leaving the stored fit untouched. */
export function displayedCurve(bead, set) {
  const c = curveFor(bead, set);
  if (!c || unitFactor() === 1) return c;
  const alt = (fit) => fit && { ...fit, grid: shownGrid(fit.grid) };
  const lim = c.limits;
  return { ...c, grid: shownGrid(c.grid), with_all_points: alt(c.with_all_points), without_pending: alt(c.without_pending),
    limits: lim && { ...lim, lod: scaled(lim.lod), lloq: scaled(lim.lloq), uloq: scaled(lim.uloq) },
    points: c.points?.map((p) => ({ ...p, nominal: scaled(p.nominal), back: scaled(p.back) })) };
}

/** Sample and control wells of one analyte with their signal and in-well concentration. */
export function samplesOf(beadId) {
  const out = [];
  const wells = wellById.value;
  for (const [key, c] of concIndex.value) {
    if (c.bead !== beadId) continue;
    const w = wells[c.well];
    if (!w || (w.set ?? "1") !== activeSet() || (w.type !== "sample" && w.type !== "control")) continue;
    const s = signalIndex.value.get(key);
    out.push({ well: c.well, signal: s?.signal ?? null, conc: scaled(c.in_well), status: c.status, bound: scaled(c.bound) });
  }
  return out;
}

/** Shared axes for the small multiples. */
function sharedDomain() {
  let lx0 = Infinity, lx1 = -Infinity, ly0 = Infinity, ly1 = -Infinity;
  for (const b of beads.value) {
    const c = displayedCurve(b.id);
    if (!c?.grid?.x?.length) continue;
    const d = curveDomain(c, analysis.value.axes);
    lx0 = Math.min(lx0, d.x[0]); lx1 = Math.max(lx1, d.x[1]);
    ly0 = Math.min(ly0, d.y[0]); ly1 = Math.max(ly1, d.y[1]);
  }
  if (!Number.isFinite(lx0)) return null;
  return { x: [lx0, lx1], y: [Math.floor(ly0 * 2) / 2, Math.ceil(ly1 * 2) / 2] };
}

function Overview() {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const list = beads.value;
  const dom = useMemo(sharedDomain, [analysis.value, activeSet(), unitFactor()]);
  const gap = h > 0 && h < 520 ? 10 : 14;
  // choose the number of columns that gives the largest legible tiles while keeping every analyte in view
  const minTw = Math.round(remPx() * 10.5);
  const maxCols = w > 0 ? Math.max(1, Math.min(list.length, Math.floor((w + gap) / (minTw + gap)))) : list.length;
  let cols = 1, best = -1;
  for (let c = 1; c <= maxCols; c++) {
    const r = Math.ceil(list.length / c);
    const tw = (w - gap * (c - 1)) / c, th = (h - 8 - gap * (r - 1)) / r;
    const score = Math.min(tw / 1.3, th);
    if (score > best) { best = score; cols = c; }
  }
  const rows = Math.ceil(list.length / cols);
  const tileH = Math.max(96, Math.floor((h - 8 - gap * (rows - 1)) / rows));
  const a = analysis.value;
  const chRep = channelNames.value.reporter ?? "";
  // a curve without its grid while the analysis is still being computed is being fitted, not missing
  const busy = pending.value > 0 || !!a?.intervals_pending;
  return html`<div style="height:100%;min-height:0;display:grid;grid-template-rows:minmax(0,1fr) auto;gap:var(--s2)">
    <div class="curves-grid" ref=${box} style=${`grid-template-columns:repeat(${cols}, minmax(0,1fr));grid-auto-rows:${tileH}px;gap:${gap}px`}>
      ${list.map((b, i) => {
        const c = displayedCurve(b.id);
        const col = i % cols, row = Math.floor(i / cols);
        const lastRow = row === rows - 1 || i + cols >= list.length;
        return html`<button class="mini" aria-current=${sel.bead.value === b.id ? "true" : "false"}
            onClick=${() => { sel.bead.value = b.id; view.curvesMode.value = "detail"; }}
            aria-label=${`${b.id} ${b.analyte}: ${c ? qualityText(c) : T.curves.noCurve}. Open this curve.`}>
          <div class="mini-head"><${BeadLabel} bead=${b} />
            <span class="status">${c?.model ? html`<span class="muted mono">${c.model}</span>` : null}<${StatusIcon} status=${qualityStatus(c?.quality, c)} size=${11} /></span></div>
          ${c && c.grid?.x?.length ? html`<${CurvePlot} curve=${c} axes=${a.axes} unit=${unitShown()} chanRep=${chRep} samples=${samplesOf(b.id)} small=${true}
            domain=${dom} showX=${lastRow} showY=${col === 0} />` : html`<p class="muted" style="margin:0;padding:8px 12px">${busy ? T.curves.fitting : c?.message || (b.top ? T.curves.noCurve : T.curves.noTop)}</p>`}
        </button>`;
      })}
    </div>
    <div class="muted small-foot" style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:var(--s1) var(--s4)">
      <span>${T.ui.curvesFootnote(chRep, unitShown())}</span>
      <span style="display:inline-flex;gap:16px;align-items:center">
        <span style="display:inline-flex;gap:6px;align-items:center"><svg width="18" height="10" aria-hidden="true"><rect width="18" height="10" fill="var(--teal)" opacity=".18" /></svg>${T.curves.rangeShade}</span>
        <span style="display:inline-flex;gap:6px;align-items:center"><svg width="10" height="10" aria-hidden="true"><line x1="5" x2="5" y1="1" y2="9" stroke="var(--teal)" stroke-width="1.5" /></svg>${T.curves.samplesTicks}</span>
      </span>
    </div>
  </div>`;
}

// ------------------------------------------------------------------ detail
function Residuals({ curve, dom }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const pts = (curve.points ?? []).filter((p) => p.nominal > 0 && p.residual != null);
  const r = Math.max(0.05, ...pts.map((p) => Math.abs(p.residual))) * 1.15;
  const k = Math.max(1, remPx() / 16);
  const m = { l: Math.round(62 * k), r: Math.max(24, Math.round(1.9 * 0.8125 * remPx())), t: Math.max(6, Math.round(0.7 * 0.8125 * remPx())), b: Math.round(8 * k + 1.4 * 0.8125 * remPx() + 3) };
  const sx = log(dom.x[0], dom.x[1], m.l, Math.max(m.l + 10, w - m.r));
  const sy = linear(-r, r, h - m.b, m.t);
  return html`<div class="plot" ref=${box} style="height:120px">
    <svg width=${w} height=${h} role="img" aria-label=${T.curves.residuals}>
      ${w > 0 ? html`
        <${Axis} scale=${sy} orient="left" at=${m.l} count=${3} labels=${(v) => (v === 0 ? "0" : num(v, 2))} title=${T.curves.residualAxis} titleOffset=${48} />
        <${Axis} scale=${sx} orient="bottom" at=${h - m.b} labels="numbers" />
        <line x1=${m.l} x2=${w - m.r} y1=${sy(0)} y2=${sy(0)} stroke="var(--ink-2)" stroke-width="1" />
        ${pts.map((p) => html`<circle class=${"std-pt" + (p.used ? "" : " out")} cx=${sx(p.nominal)} cy=${sy(p.residual)} r="3.5" />`)}
      ` : null}
    </svg>
  </div>`;
}

function StandardCard({ curve, well, bead }) {
  const p = (curve.points ?? []).find((q) => q.well === well);
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState(T.curves.reasons[0]);
  const [other, setOther] = useState("");
  useEffect(() => { setAsking(false); }, [well, bead]);
  if (!p) return null;
  const an = beadById.value[bead]?.analyte ?? bead;
  const nCurves = beads.value.length;
  const leave = (all) => {
    const r = reason === "other" ? other.trim() : reason;
    if (all) confirmPlateEdit([{ type: "exclude_standard", well, bead: "all", reason: r }], T.curves.leaveAll(well, nCurves), r).then(() => setAsking(false));
    else send([{ type: "exclude_standard", well, bead, reason: r }], { reason: r }).then(() => setAsking(false));
  };
  return html`<section class="card" aria-label=${T.curves.standardCard(well, p.level)}>
    <h3>${T.curves.standardCard(well, p.level)}</h3>
    <dl class="kv">
      <dt>${T.curves.nominal}</dt><dd>${p.nominal > 0 ? `${num(p.nominal)} ${unitShown()}` : T.curves.blank}</dd>
      <dt>${T.curves.signal}</dt><dd>${num(p.signal)}</dd>
      <dt>${T.curves.back}</dt><dd>${p.back != null ? num(p.back) : "–"}</dd>
      <dt>${T.curves.recovery}</dt><dd>${p.recovery != null ? pct(p.recovery) : "–"}</dd>
      <dt>${T.curves.influence}</dt><dd title="Largest change of any concentration inside the range when this well is left out">${p.influence_pct != null ? pct(p.influence_pct, 1) : "–"}</dd>
      <dt>${T.curves.used}</dt><dd class="txt">${p.used ? T.ui.yes : `${T.ui.no}${p.reason ? ": " + p.reason : ""}`}</dd>
    </dl>
    ${p.used ? (asking ? html`<fieldset class="reasons" style="border:0;padding:0">
        <legend class="muted" style="margin-bottom:4px">${T.curves.reasonPrompt}</legend>
        ${T.curves.reasons.map((r) => html`<label><input type="radio" name="reason" checked=${reason === r} onChange=${() => setReason(r)} />${r}</label>`)}
        <label><input type="radio" name="reason" checked=${reason === "other"} onChange=${() => setReason("other")} />${T.curves.otherReason}</label>
        ${reason === "other" ? html`<input type="text" class="btn" style="width:100%" value=${other} onInput=${(e) => setOther(e.target.value)} aria-label=${T.curves.otherReason} />` : null}
        <div class="actions"><button class="btn primary" onClick=${() => leave(false)} disabled=${reason === "other" && !other.trim()}>${T.curves.leaveOne(well, an)}</button>
          <button class="btn" onClick=${() => leave(true)} disabled=${reason === "other" && !other.trim()}>${T.curves.leaveAll(well, nCurves)}</button>
          <button class="btn quiet" onClick=${() => setAsking(false)}>${T.curves.cancel}</button></div>
      </fieldset>` : html`<div class="actions"><button class="btn" onClick=${() => setAsking(true)}>${T.curves.leaveOutOf(well)}</button></div>`)
      : html`<div class="actions"><button class="btn" onClick=${() => send([{ type: "include_standard", well, bead }])}>${T.curves.putBackOne(well, an)}</button>
          <button class="btn quiet" onClick=${() => confirmPlateEdit([{ type: "include_standard", well, bead: "all" }], T.curves.putBackAll(well))}>${T.curves.putBackAll(well)}</button></div>`}
  </section>`;
}

/** One sentence on how much leaving a well out would change the concentrations of the samples. */
function effectSentence(changes) {
  if (!changes || !changes.length) return T.ui.noChange;
  const pcts = changes.map((c) => Math.abs(c.pct ?? 0)).filter(Number.isFinite).sort((a, b) => a - b);
  if (!pcts.length) return T.ui.statusChange;
  const med = pcts[Math.floor(pcts.length / 2)], max = pcts[pcts.length - 1];
  return T.ui.effectChange(changes.length, pct(med), pct(max));
}

/** The model of the curve: automatic (with its reason) or chosen by the operator, for one analyte or all. */
function ModelChoice({ c, bead }) {
  const set = stateSig.value?.session?.curves ?? {};
  const cur = (set[bead.id]?.model ?? set.all?.model ?? "auto").toLowerCase();
  const wcur = set[bead.id]?.weighting ?? set.all?.weighting ?? c.weighting ?? "relative";
  const [pick, setPick] = useState(cur);
  useEffect(() => setPick(cur), [cur, bead.id]);
  const val = (m) => (m === "auto" ? "auto" : m.toUpperCase());
  return html`<section>
    <h3>${T.curves.model}: <span class="mono">${c.model ?? "–"}</span></h3>
    <p>${c.model === "5PL" ? T.ui.model5 : c.model ? T.ui.model4 : ""} ${c.reason}</p>
    <div class="seg model-seg" role="group" aria-label=${T.curves.modelLabel}>
      ${["auto", "4pl", "5pl"].map((m) => html`<button aria-pressed=${pick === m} onClick=${() => setPick(m)}>${T.curves.models[m]}</button>`)}
    </div>
    ${pick !== cur ? html`<div class="actions">
      <button class="btn primary" onClick=${() => send([{ type: "set_curve", bead: bead.id, model: val(pick), weighting: wcur }], { reason: T.curves.modelReason(val(pick), bead.analyte) })}>${T.curves.modelOne(T.curves.models[pick], bead.analyte)}</button>
      <button class="btn" onClick=${() => confirmPlateEdit([{ type: "set_curve", bead: "all", model: val(pick), weighting: wcur }], T.curves.modelAll(T.curves.models[pick]))}>${T.curves.modelAll(T.curves.models[pick])}</button>
    </div>` : null}
    <details class="advanced"><summary>${T.curves.advanced}</summary>
      <label class="adv-row">${T.curves.weighting}
        <select class="field" value=${wcur} onChange=${(e) => send([{ type: "set_curve", bead: bead.id, model: val(cur), weighting: e.target.value }])}>
          ${["relative", "1/y", "1/y2", "none"].map((w) => html`<option value=${w}>${T.curves.weightings[w]}</option>`)}</select></label>
      <p class="muted small">${c.objective ?? ""}</p>
    </details>
  </section>`;
}

function StandardsTable({ curve, onPick, selected }) {
  const pts = [...(curve.points ?? [])].sort((a, b) => b.level - a.level || (a.well < b.well ? -1 : 1));
  return html`<section>
    <h3>${T.curves.standardsTable}</h3>
    <table class="data">
      <thead><tr><th>${T.ui.well}</th><th>${T.curves.level}</th><th>${T.curves.nominal}</th><th>${T.curves.signal}</th><th>${T.curves.recovery}</th></tr></thead>
      <tbody>${pts.map((p) => html`<tr class=${(selected === p.well ? "sel " : "") + (p.used ? "" : "out")} onClick=${() => onPick(p.well)}>
        <td>${p.well}</td><td><${LevelChip} level=${p.level} top=${(curve.levels?.length ?? 7)} /></td><td>${p.nominal > 0 ? num(p.nominal) : "0"}</td><td>${num(p.signal)}</td>
        <td>${p.recovery != null ? pct(p.recovery) : "–"}</td></tr>`)}</tbody>
    </table>
  </section>`;
}

/** Key to the marks of the curve plot: one entry per mark, each with its own symbol. */
function CurveKey() {
  const k = T.curves.keyItems;
  const sym = (body) => html`<svg class="key-sym" width="18" height="12" viewBox="0 0 18 12" aria-hidden="true">${body}</svg>`;
  const items = [
    [sym(html`<circle cx="9" cy="6" r="4" class="std-pt" style="stroke-width:1" />`), k.used],
    [sym(html`<circle cx="9" cy="6" r="3.5" class="std-pt out" />`), k.out],
    [sym(html`<line x1="1" x2="17" y1="6" y2="6" class="curve-all" style="stroke-width:1.5" />`), k.dashed],
    [sym(html`<line x1="9" x2="17" y1="6" y2="6" class="tick-sig" style="stroke-width:2" />`), k.sig],
    [sym(html`<line x1="9" x2="9" y1="3" y2="11" class="tick-conc" style="stroke-width:2" />`), k.conc],
  ];
  return html`<ul class="curve-key" aria-label=${k.label}>${items.map(([s, t]) => html`<li>${s}<span>${t}</span></li>`)}</ul>`;
}

function Detail() {
  const bead = beadById.value[sel.bead.value];
  const c = bead ? displayedCurve(bead.id) : null;
  const [hover, setHover] = useState(null);
  const a = analysis.value;
  const samples = useMemo(() => (bead ? samplesOf(bead.id) : []), [bead, a, activeSet(), unitFactor()]);
  const decideWells = bead ? [...new Set([
    ...(c?.waits_for ?? []),
    ...reviewOpen.value.filter((r) => r.severity === "decide" && r.stage === "curves" && (r.beads ?? []).includes(bead.id)).flatMap((r) => r.wells ?? []),
    ...(c?.points ?? []).filter((p) => p.pending).map((p) => p.well),
  ])].filter((wl) => c?.points?.some((p) => p.well === wl && p.used)) : [];
  // the engine fits the alternative without the pending well; older servers need a preview
  const engineWithout = c?.without_pending?.grid ? { well: (c.without_pending.wells || decideWells).join(", "), grid: c.without_pending.grid, largest: c.without_pending.largest_change, quality: c.without_pending.quality } : null;
  const fetched = useWithout(engineWithout ? null : bead?.id, engineWithout ? null : decideWells[0]);
  const without = engineWithout ?? fetched;
  if (!bead) return null;
  // one selection everywhere: the read-off belongs to the selected well; a standard well opens its card
  const stdSel = sel.well.value && c?.points?.some((p) => p.well === sel.well.value) ? sel.well.value : null;
  const active = hover ?? sel.well.value;
  const pick = (well) => { sel.standard.value = well; sel.well.value = well; };
  const dom = c ? curveDomain(c, a.axes) : null;
  return html`<div class="curve-detail">
    <section class="panel">
      <div class="panel-head">
        <span class="panel-title"><${BeadLabel} bead=${bead} /></span>
        ${c ? html`<span class="status panel-sub"><${StatusIcon} status=${qualityStatus(c.quality, c)} />${qualityText(c)}</span>` : null}
        <span class="panel-sub">${c ? c.message : ""}</span>
        ${analysis.value?.intervals_pending ? html`<span class="pending-note">${T.curves.intervalsPending}</span>` : null}
      </div>
      <div class="panel-body">
        ${!c || !c.grid?.x?.length ? html`<div class="center-note"><p>${pending.value > 0 || a?.intervals_pending ? T.curves.fitting : c?.message || (bead.top ? T.curves.noCurve : T.curves.noTop)}</p></div>` : html`<${CurvePlot} curve=${c} axes=${a.axes} unit=${unitShown()} chanRep=${channelNames.value.reporter ?? ""} samples=${samples}
          active=${active} onPoint=${pick} onHover=${setHover} selectedStd=${stdSel} decideWells=${decideWells} without=${without}
          proposed=${shownGrid(proposalPreview.value?.analysis?.curves?.[curveKey(bead.id)]?.grid)} />`}
      </div>
      <${CurveKey} />
    </section>
    <aside class="side" aria-label=${T.ui.curveDetails}>
      ${c ? html`
        <${ModelChoice} c=${c} bead=${bead} />
        ${decideWells.length && without ? html`<section class="card pending-card">
          <h3>${T.curves.pendingNote(decideWells[0])}</h3>
          <p>${without.changes ? effectSentence(without.changes) : T.curves.largestChange(without.largest, without.quality)}</p>
          <div class="actions"><button class="btn" onClick=${() => pick(decideWells[0])}>${T.ui.open(decideWells[0])}</button></div>
        </section>` : null}
        ${stdSel ? html`<${StandardCard} curve=${c} well=${stdSel} bead=${bead.id} />` : null}
        <${StandardsTable} curve=${c} onPick=${pick} selected=${stdSel} />
        <section><h3>${T.curves.residuals}</h3><${Residuals} curve=${c} dom=${dom} /></section>
      ` : null}
    </aside>
  </div>`;
}

function CurvesToolbar() {
  const m = view.curvesMode.value;
  return html`<div class="toolbar">
    <div class="seg" role="group" aria-label=${T.ui.curvesModeLabel}>
      <button aria-pressed=${m === "overview"} onClick=${() => { view.curvesMode.value = "overview"; }}>${T.curves.overview}</button>
      <button aria-pressed=${m === "detail"} onClick=${() => { view.curvesMode.value = "detail"; }}>${T.curves.detail}</button>
    </div>
    ${m === "detail" ? html`
      <span style="display:inline-flex;gap:2px">
        <button class="icon-btn" onClick=${() => stepBead(-1)} aria-label=${T.ui.prevAnalyte} title=${`${T.ui.prevAnalyte} ([)`}><${Icon} name="left" /></button>
        <button class="icon-btn" onClick=${() => stepBead(1)} aria-label=${T.ui.nextAnalyte} title=${`${T.ui.nextAnalyte} (])`}><${Icon} name="right" /></button>
      </span>` : null}
    <span class="grow"></span>
  </div>`;
}

export function CurvesView() {
  return html`<${CurvesToolbar} /><div class="content">${view.curvesMode.value === "overview" ? html`<${Overview} />` : html`<${Detail} />`}</div>`;
}
