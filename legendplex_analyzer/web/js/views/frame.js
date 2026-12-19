// The frame: top bar, left column (plate navigator, analytes, review list) and the guidance line.
import { html, useMemo, signal, useRef, useEffect } from "../lib.js";
import { textScale, applyTextScale, remPx } from "../display.js";
import { plateTab } from "../forms.js";
import { T } from "../lang.js";
import {
  state, analysis, sel, view, beads, beadById, wellById, signalIndex, concIndex, reviewItems, reviewOpen,
  replicatesOf, curveFor, activeSet, undo, redo, send, inspected, sessionId, toggleMulti, moveWell,
} from "../store.js";
import { ROW_LETTERS, COLS, wellName, num, dilutionText, isWell } from "../format.js";
import { theme, setTheme, standardShade, sequential } from "../color.js";
import { Glyph, StatusIcon, Icon, BeadLabel } from "./common.js";
import { ReviewList, dialog } from "./dialogs.js";
import { Wordmark } from "./brand.js";

const STEPS = ["plate", "gates", "signals", "curves", "results"];

function StepNode({ s }) {
  if (s === "attention") return html`<svg class="sn sn-attn" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 0.5 L11.5 6 L6 11.5 L0.5 6 Z" /></svg>`;
  if (s === "ready") return html`<svg class="sn sn-ready" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4" /></svg>`;
  return html`<svg class="sn sn-todo" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="3.75" stroke-width="1.5" /></svg>`;
}

/**
 * The bead of the current step travels along the strip to the step just opened (about 320 ms). It is drawn above the
 * strip and takes no input; with reduced motion the step simply changes.
 */
function useTravellingBead(olRef) {
  const prev = useRef(view.step.value);
  const step = view.step.value;
  useEffect(() => {
    const from = prev.current;
    prev.current = step;
    const ol = olRef.current;
    if (!ol || from === step || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const nodes = ol.querySelectorAll(".step-node");
    const a = nodes[STEPS.indexOf(from)]?.getBoundingClientRect(), b = nodes[STEPS.indexOf(step)]?.getBoundingClientRect();
    const bead = ol.querySelector(".travel-bead");
    if (!a || !b || !bead) return;
    const o = ol.getBoundingClientRect();
    bead.style.left = `${a.left + a.width / 2 - o.left}px`;
    bead.style.top = `${a.top + a.height / 2 - o.top}px`;
    ol.classList.add("travelling");
    const run = bead.animate([{ transform: "translate(-50%, -50%) translateX(0)" }, { transform: `translate(-50%, -50%) translateX(${b.left - a.left}px)` }],
      { duration: 320, easing: "cubic-bezier(0.3, 0.7, 0.2, 1)" });
    run.onfinish = run.oncancel = () => ol.classList.remove("travelling");
  }, [step]);
}

export function TopBar({ assistant }) {
  const olRef = useRef(null);
  useTravellingBead(olRef);
  const st = state.value;
  const stages = st?.stages ?? {};
  const name = st?.name || st?.session?.name || st?.session?.meta?.name || T.app;
  const rename = async () => {
    const v = window.prompt(T.renameSession, name);
    if (v && v.trim() && v !== name) send([{ type: "set_meta", name: v.trim() }]);
  };
  const isDark = theme.value === "dark";
  return html`<header class="topbar">
    <div class="brand">
      <a class="brand-name" href="/" title=${T.toStart}><${Wordmark} /></a>
      <button class="session-name" onClick=${rename} title=${T.renameSession}>${name}</button>
    </div>
    <nav class="steps" aria-label=${T.ui.stepsLabel}>
      <ol ref=${olRef}>
        <span class="travel-bead" aria-hidden="true"></span>
        ${STEPS.map((s, i) => html`<li>
          <button class="step" aria-current=${view.step.value === s ? "step" : undefined}
            onClick=${() => { view.step.value = s; }} title=${`${T.steps[s]}: ${T.stepState[stages[s] ?? "todo"]} (key ${i + 1})`}>
            <span class="step-node"><${StepNode} s=${stages[s] ?? "todo"} /></span>
            <span>${T.steps[s]}</span>
            <span class="sr-only">, ${T.stepState[stages[s] ?? "todo"]}</span>
          </button>
        </li>`)}
      </ol>
    </nav>
    <div class="top-actions">
      <button class="icon-btn" onClick=${undo} disabled=${!st?.can_undo} title=${`${T.undo} (z)`} aria-label=${T.undo}><${Icon} name="undo" /></button>
      <button class="icon-btn" onClick=${redo} disabled=${!st?.can_redo} title=${`${T.redo} (Shift+z)`} aria-label=${T.redo}><${Icon} name="redo" /></button>
      <span class="sep"></span>
      <button class="btn" onClick=${() => { dialog.value = "export"; }}><${Icon} name="export" size=${18} />${T.export}</button>
      <button class="icon-btn" onClick=${() => { dialog.value = "keys"; }} aria-label=${T.keys.title} title=${T.keysHint}><${Icon} name="keys" /></button>
      <${TextSize} />
      <button class="icon-btn" onClick=${() => setTheme(isDark ? "light" : "dark")} aria-label=${isDark ? T.themeLight : T.themeDark} title=${isDark ? T.themeLight : T.themeDark}>
        <${Icon} name=${isDark ? "sun" : "moon"} />
      </button>
      <button class="switch" role="switch" aria-checked=${assistant.value ? "true" : "false"} onClick=${() => { assistant.value = !assistant.value; }}>
        <span class="switch-track"></span><span class="switch-words">${T.assistant}</span>
      </button>
    </div>
  </header>`;
}

// ------------------------------------------------------------------ plate navigator

function wellFill(w, mode) {
  const a = analysis.value;
  if (!w || w.type === "empty") return { fill: "none", stroke: "var(--ink-3)", dash: "2 2" };
  if (mode === "plate") {
    if (w.type === "standard" || (w.type === "blank" && w.level === 0 && false)) return { fill: standardShade(w.level ?? 0) };
    if (w.type === "blank") return { fill: standardShade(0), stroke: "var(--rule)" };
    if (w.type === "control") return { fill: "var(--surface)", stroke: "var(--ink)", inner: true };
    return { fill: "var(--surface)", stroke: "var(--ink-2)" };
  }
  if (mode === "gates") {
    if (w.status === "decide") return { fill: "var(--ink)", diamond: true };
    if (w.status === "look") return { fill: "var(--slate-well)", stroke: "var(--ink)", sw: 1.5 };
    return { fill: "var(--slate-well)" };
  }
  const bead = sel.bead.value;
  if (mode === "signals" || mode === "curves") {
    const r = signalIndex.value.get(`${w.well}|${bead}`);
    if (!r || r.signal == null) return { fill: "var(--slate-well)" };
    const [l0, l1] = a.axes.rep_log;
    return { fill: sequential("amber", (Math.log10(r.signal) - l0) / (l1 - l0)) };
  }
  const c = concIndex.value.get(`${w.well}|${bead}`);
  const b = beadById.value[bead];
  const adj = view.scale.value === "adjusted";
  const v = c ? (adj ? c.adjusted : c.in_well) : null;
  if (!(v > 0)) return { fill: "var(--slate-well)" };
  const top = (b?.top ?? 10000) * (adj ? 20 : 1);
  const lo = Math.log10((b?.top ?? 10000) / 4 ** 8), hi = Math.log10(top * 2);
  return { fill: sequential("teal", (Math.log10(v) - lo) / (hi - lo)) };
}

function NavLegend({ mode }) {
  const b = beadById.value[sel.bead.value];
  if (mode === "plate") {
    return html`<div class="legend">
      <span><svg width="38" height="10" aria-hidden="true">${[0, 2, 4, 7].map((l, i) => html`<circle cx=${5 + i * 9.5} cy="5" r="4" fill=${standardShade(l)} />`)}</svg>Standards C0 to C7</span>
      <span><svg width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="4" fill="var(--surface)" stroke="var(--ink-2)" /></svg>Sample</span>
      <span><svg width="10" height="10" aria-hidden="true"><circle cx="5" cy="5" r="4" fill="var(--surface)" stroke="var(--ink)" /><circle cx="5" cy="5" r="1.5" fill="var(--ink)" /></svg>${T.types.control}</span>
    </div>`;
  }
  if (mode === "gates") {
    return html`<div class="legend">
      <span><${StatusIcon} status="decide" size=${10} />${T.status.decide}</span>
      <span><${StatusIcon} status="look" size=${10} />${T.status.look}</span>
    </div>`;
  }
  const kind = mode === "results" ? "teal" : "amber";
  const stops = [0, 0.2, 0.4, 0.6, 0.8, 1].map((t) => sequential(kind, t));
  return html`<div class="legend">
    <span class="lt">${mode === "results" ? (view.scale.value === "adjusted" ? T.navAdjusted : T.navInWell) : T.navSignal}${b ? html` of <span class="mono">${b.id}</span>` : ""}</span>
    <span>${T.ui.low} <svg width="72" height="8" aria-hidden="true">${stops.map((c, i) => html`<rect x=${i * 12} y="0" width="12" height="8" fill=${c} />`)}</svg> ${T.ui.high}</span>
  </div>`;
}

export function PlateNav() {
  const mode = view.step.value;
  const wells = wellById.value;
  const cur = sel.well.value;
  const reps = new Set(cur ? replicatesOf(cur) : []);
  const insp = inspected.value;
  const multi = sel.wells.value;
  theme.value;
  // the column numbers take the height of their glyphs, so that they never reach above the drawing
  // the navigator grows with the type: the wells keep their spacing to the letters beside them
  const PITCH = 17.6 * Math.max(1, remPx() / 16) * 1.0, R = PITCH * 0.3835;
  const HEAD_H = Math.ceil(remPx() * 0.8125 * 1.3) + 1;
  // the row letters take the width of their glyphs
  const LABEL_W = Math.ceil(remPx() * 0.8125 * 0.8) + 3;
  const W = LABEL_W + PITCH * 12, H = HEAD_H + PITCH * 8;
  const info = cur ? wells[cur] : null;
  const desc = info ? (info.label || (info.type === "empty" ? T.types.empty : [info.name, info.group, info.type === "sample" ? dilutionText(info.dilution) : ""].filter(Boolean).join(", "))) : "";
  return html`<section class="plate-nav" aria-label=${T.plateNavLabel}>
    <div class="plate-nav-caption"><span>${T.plateNav}</span><span title=${desc}>${cur ? html`<b>${cur}</b> ${desc}` : ""}</span></div>
    <svg width=${W} height=${H} role="group" aria-label=${T.plateNavLabel}>
      ${COLS.map((c, i) => ((c % 2 && c !== 11) || c === 12 ? html`<text class="lbl" x=${LABEL_W + PITCH * i + PITCH / 2} y=${HEAD_H - 4} text-anchor="middle">${c}</text>` : null))}
      ${ROW_LETTERS.map((r, j) => html`<text class="lbl" x=${LABEL_W / 2 - 1} y=${HEAD_H + PITCH * j + PITCH / 2} dominant-baseline="central" text-anchor="middle">${r}</text>`)}
      ${ROW_LETTERS.map((r, j) => COLS.map((c, i) => {
        const id = wellName(j, i);
        const w = wells[id];
        const f = wellFill(w, mode);
        const cx = LABEL_W + PITCH * i + PITCH / 2, cy = HEAD_H + PITCH * j + PITCH / 2;
        const label = w ? `${id}, ${w.label || T.types[w.type]}${w.status === "decide" ? ", " + T.status.decide : w.status === "look" ? ", " + T.status.look : ""}` : id;
        return html`<g class="well" role="button" aria-label=${label} aria-pressed=${cur === id ? "true" : "false"}
            onClick=${(e) => { if (e.shiftKey || e.ctrlKey || e.metaKey) toggleMulti(id); else sel.well.value = id; }}>
          <title>${label}</title>
          <circle cx=${cx} cy=${cy} r=${PITCH / 2} fill="transparent" />
          ${f.diamond ? html`<path d=${`M${cx},${cy - R - 0.5} L${cx + R + 0.5},${cy} L${cx},${cy + R + 0.5} L${cx - R - 0.5},${cy} Z`} fill="var(--ink)" />`
            : html`<circle cx=${cx} cy=${cy} r=${R} fill=${f.fill} stroke=${f.stroke ?? "none"} stroke-width=${f.sw ?? 1} stroke-dasharray=${f.dash ?? "none"} />`}
          ${multi.has(id) ? html`<circle cx=${cx} cy=${cy} r=${R + 2.25} fill="none" stroke="var(--ink)" stroke-width="1.25" stroke-dasharray="2 2" />` : null}
          ${f.inner ? html`<circle cx=${cx} cy=${cy} r="2" fill="var(--ink)" />` : null}
          ${mode === "gates" && insp.has(id) && w?.status !== "decide" ? html`<rect x=${cx - 1.5} y=${cy - 1.5} width="3" height="3" fill="var(--ink-2)" />` : null}
          ${cur === id ? html`<circle cx=${cx} cy=${cy} r=${R + 2.25} fill="none" stroke="var(--ink)" stroke-width="2" />` : null}
          ${reps.has(id) ? html`<circle cx=${cx} cy=${cy} r=${R + 2} fill="none" stroke="var(--ink-2)" stroke-width="1" />` : null}
        </g>`;
      }))}
    </svg>
    <${NavLegend} mode=${mode} />
  </section>`;
}

// ------------------------------------------------------------------ analytes and review
/** Common logarithmic concentration track for the range strips of all analytes. */
function trackDomain() {
  let lo = Infinity, hi = -Infinity;
  for (const b of beads.value) {
    const x = curveFor(b.id)?.grid?.x;
    if (x?.length) {
      lo = Math.min(lo, Math.log10(x[0]));
      hi = Math.max(hi, Math.log10(x[x.length - 1]));
    }
  }
  return Number.isFinite(lo) ? [lo, hi] : null;
}

/** Range strip: the quantifiable range shaded on a common track, the samples as ticks. */
function RangeStrip({ bead, dom }) {
  const W = 48, H = 16;
  if (!dom) return html`<svg width=${W} height=${H} aria-hidden="true"></svg>`;
  const c = curveFor(bead.id);
  const x = (v) => 1 + ((Math.log10(v) - dom[0]) / (dom[1] - dom[0])) * (W - 2);
  const lim = c?.limits ?? {};
  const ticks = [];
  for (const [key, r] of concIndex.value) {
    if (r.bead !== bead.id || (wellById.value[r.well]?.set ?? "1") !== activeSet()) continue;
    if (r.status === "identity uncertain") continue;
    const t = wellById.value[r.well]?.type;
    if (t !== "sample" && t !== "control") continue;
    let px = null;
    if (r.in_well > 0) px = x(r.in_well);
    else if (r.status === "above ULOQ") px = W - 1.5;
    if (px != null) ticks.push(Math.min(W - 1, Math.max(1, px)));
  }
  const inRange = lim.lloq > 0 && lim.uloq > 0;
  return html`<svg width=${W} height=${H} aria-hidden="true">
    <line x1="1" x2=${W - 1} y1=${H / 2} y2=${H / 2} stroke="var(--rule)" />
    ${inRange ? html`<rect x=${x(lim.lloq)} y=${H / 2 - 5} width=${Math.max(1, x(lim.uloq) - x(lim.lloq))} height="10" fill="var(--teal)" opacity="0.38" rx="1" />` : null}
    ${ticks.map((t) => html`<line x1=${t} x2=${t} y1=${H / 2 - 3} y2=${H / 2 + 3} stroke="var(--ink)" stroke-width="1" opacity="0.4" />`)}
  </svg>`;
}

function AnalyteList() {
  const cur = sel.bead.value;
  const curW = sel.well.value;
  const dom = trackDomain();
  const whByBead = new Map();
  for (const [, r] of concIndex.value) {
    if (r.status !== "identity uncertain") continue;
    const t = wellById.value[r.well]?.type;
    if (t !== "sample" && t !== "control") continue;
    if (!whByBead.has(r.bead)) whByBead.set(r.bead, []);
    whByBead.get(r.bead).push(r.well);
  }
  const curWhBeads = curW ? beads.value.filter((b) => concIndex.value.get(`${curW}|${b.id}`)?.status === "identity uncertain") : [];
  const openIdentity = () => {
    if (!curW) return;
    sel.well.value = curW;
    view.thumbKind.value = "bands";
    view.gatesMode.value = "well";
    view.step.value = "gates";
  };
  return html`<div>
    ${curWhBeads.length ? html`<div class="an-withheld-note" role="status">
      <p><b>${T.identity.wellWithheld(curW, curWhBeads.length)}</b> ${T.identity.explain}</p>
      <button class="btn small-btn" onClick=${openIdentity}>${T.identity.open(curW)}</button>
    </div>` : null}
    <p class="list-caption">${T.analyteStrip}</p><ul class="list" aria-label=${T.tabs.analytes}>
    ${beads.value.map((b) => {
      const c = curveFor(b.id);
      // a curve that only waits for the decision named in the guidance carries no mark of its own
      const waiting = (c?.waits_for?.length ?? 0) > 0;
      const curWh = curW && concIndex.value.get(`${curW}|${b.id}`)?.status === "identity uncertain";
      const anyWh = whByBead.get(b.id) || [];
      const q = curWh || anyWh.length ? "decide" : waiting ? null : c?.quality === "check" ? "look" : c?.quality === "none" ? "decide" : null;
      const qTitle = curWh ? T.identity.explain : anyWh.length ? `${T.identity.wellsWithheld(anyWh)} ${T.identity.explain}` : undefined;
      return html`<li><button class="analyte-row" aria-current=${cur === b.id ? "true" : "false"} onClick=${() => { sel.bead.value = b.id; }} title=${curWh ? `${b.analyte}: ${T.identity.withheld}. ${T.identity.explain}` : undefined}>
        <${Glyph} bead=${b} /><span class="code">${b.id}</span><span class="name" title=${b.analyte}>${b.analyte}</span>${curWh ? html`<span class="an-withheld">${T.identity.withheld}</span>` : html`<${RangeStrip} bead=${b} dom=${dom} />`}<${StatusIcon} status=${q} size=${11} title=${qTitle} />
      </button></li>`;
    })}
  </ul></div>`;
}

export function openReviewItem(it) {
  document.activeElement?.blur?.();
  if (it.wells?.length) sel.well.value = it.wells[0];
  if (it.beads?.length) sel.bead.value = it.beads[0];
  const stage = it.stage === "plate" ? "plate" : it.stage;
  if (["plate", "gates", "signals", "curves", "results"].includes(stage)) view.step.value = stage;
  if (stage === "gates" && it.wells?.length) view.gatesMode.value = "well";
  if (stage === "curves") {
    view.curvesMode.value = "detail";
    if (it.wells?.length) sel.standard.value = it.wells[0];
  }
}

export function LeftColumn() {
  const tab = view.leftTab.value;
  return html`<aside class="left">
    <${PlateNav} />
    <div class="tabs" role="tablist">
      <button class="tab" role="tab" aria-selected=${tab === "analytes"} onClick=${() => { view.leftTab.value = "analytes"; }}>${T.tabs.analytes}<span class="count">${beads.value.length}</span></button>
      <button class="tab" role="tab" aria-selected=${tab === "review"} onClick=${() => { view.leftTab.value = "review"; }}>${T.tabs.review}<span class="count">${reviewOpen.value.length}</span></button>
    </div>
    <div class="tabpanel" role="tabpanel">${tab === "analytes" ? html`<${AnalyteList} />` : html`<${ReviewList} />`}</div>
  </aside>`;
}

// ------------------------------------------------------------------ guidance line
/** The most important open decision of a step, with the one button that leads to its evidence. */
function nextAction(step) {
  const stage = step === "plate" ? "plate" : step;
  const items = reviewOpen.value.filter((r) => r.stage === stage && r.severity === "decide");
  const it = items[0];
  if (!it) return null;
  const w = it.wells?.[0];
  let label = null, run = null;
  if (stage === "curves" && w) {
    label = T.guidanceActions.effect(w);
    run = () => {
      const c = it.beads?.includes(sel.bead.value) ? sel.bead.value : it.beads?.[0];
      if (c) sel.bead.value = c;
      sel.standard.value = w; sel.well.value = w; view.curvesMode.value = "detail";
    };
  } else if (w) {
    label = T.guidanceActions.open(w);
    run = () => {
      sel.well.value = w;
      if (it.beads?.length && !it.beads.includes(sel.bead.value)) sel.bead.value = it.beads[0];
      if (stage === "gates") view.gatesMode.value = "well";
    };
  }
  return { it, label, run, more: items.length - 1 };
}

/** Carry out the action that the guidance line offers: move to its step, well and analyte. */
function runGuidance(v) {
  if (!v) return;
  document.activeElement?.blur?.();
  if (v.bead && beadById.value[v.bead]) sel.bead.value = v.bead;
  if (v.well) sel.well.value = v.well;
  if (v.stage) view.step.value = v.stage;
  // the guidance of the Plate step may open its Panel tab ("Choose the panel", "Enter the bead code")
  if (v.stage === "plate" && v.panel) plateTab.value = "panel";
  if (v.stage === "gates" && v.well) view.gatesMode.value = "well";
  if (v.stage === "curves" && (v.well || v.bead || v.compare)) {
    if (v.well) {
      sel.standard.value = v.well;
      const it = reviewOpen.value.find((r) => r.stage === "curves" && r.wells?.includes(v.well));
      if (!v.bead && it?.beads?.length && !it.beads.includes(sel.bead.value)) sel.bead.value = it.beads[0];
    }
    view.curvesMode.value = "detail";
  }
}

/** True when the view an action leads to is the one on screen; the button then disappears. */
function alreadyThere(v, step) {
  if (!v || !v.stage) return false;
  if (v.stage !== step) return false;
  if (v.well && sel.well.value !== v.well) return false;
  if (v.stage === "gates" && v.well && view.gatesMode.value !== "well") return false;
  if (v.stage === "curves" && v.well && view.curvesMode.value !== "detail") return false;
  return true;
}

function StructuredGuidance({ g, step }) {
  const decide = reviewOpen.value.some((r) => r.stage === step && r.severity === "decide");
  return html`<div class="guidance" role="status">
    ${decide ? html`<span class="status"><${StatusIcon} status="decide" /></span>` : null}
    <p>${(g.pieces || [g.plain]).map((p) => (typeof p === "string" ? p
      : p.well ? html`<button class="well-link" onClick=${() => runGuidance({ stage: step, well: p.well })}>${p.well}</button>`
        : p.bead ? html`<button class="well-link" onClick=${() => { sel.bead.value = p.bead; }}>${p.bead}</button>`
          : p.stage ? html`<button class="link" style="font-family:inherit" onClick=${() => { view.step.value = p.stage; }}>${p.label || T.steps[p.stage]}</button>`
            : p.label || ""))}</p>
    ${g.action?.label && !alreadyThere(g.action.view, step) ? html`<button class="btn guide-btn" onClick=${() => (g.action.edit ? send([g.action.edit], { reason: g.action.label }) : runGuidance(g.action.view))}>${g.action.label}</button>` : null}
  </div>`;
}

export function Guidance() {
  const step = view.step.value;
  const raw = analysis.value?.guidance?.[step];
  if (raw && typeof raw === "object") return html`<${StructuredGuidance} g=${raw} step=${step} />`;
  const text = raw ?? "";
  const act = nextAction(step);
  const parts = useMemo(() => {
    const out = [];
    const re = /\b([A-H](?:1[0-2]|[1-9]))\b/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      const id = m[1];
      const after = text.slice(m.index + id.length, m.index + id.length + 2);
      const bead = beadById.value[id];
      const isBead = bead && after === " (";
      out.push(text.slice(last, m.index));
      out.push(isBead ? { bead: id } : isWell(id) ? { well: id } : id);
      last = m.index + id.length;
    }
    out.push(text.slice(last));
    return out;
  }, [text, beadById.value]);
  const go = (w) => {
    sel.well.value = w;
    if (step === "gates") view.gatesMode.value = "well";
  };
  if (act) {
    const t = act.it.title.replace(/\.?$/, ".");
    return html`<div class="guidance" role="status">
      <span class="status"><${StatusIcon} status="decide" /></span>
      <p>${t}${act.more > 0 ? html` <span class="muted">${T.guidanceActions.more(act.more)}</span>` : null}</p>
      ${act.label ? html`<button class="btn guide-btn" onClick=${act.run}>${act.label}</button>` : null}
    </div>`;
  }
  return html`<div class="guidance" role="status"><p>${parts.map((p) => typeof p === "string" ? p
    : p.well ? html`<button class="well-link" onClick=${() => go(p.well)}>${p.well}</button>`
      : html`<button class="well-link" onClick=${() => { sel.bead.value = p.bead; }}>${p.bead}</button>`)}</p></div>`;
}

/** With the Assistant open on a narrow screen, the left column becomes a slim rail instead of disappearing. */
export const railPlate = signal(false);
export function Rail() {
  const w = sel.well.value;
  return html`<aside class="left rail" aria-label=${T.plateNavLabel}>
    <span class="rail-well mono">${w ?? "–"}</span>
    <button class="icon-btn" onClick=${() => moveWell(0, -1)} aria-label=${T.ui.prevWell}><${Icon} name="left" /></button>
    <button class="icon-btn" onClick=${() => moveWell(0, 1)} aria-label=${T.ui.nextWell}><${Icon} name="right" /></button>
    <button class="icon-btn" onClick=${() => moveWell(-1, 0)} aria-label=${T.ui.prevRow}><${Icon} name="up" /></button>
    <button class="icon-btn" onClick=${() => moveWell(1, 0)} aria-label=${T.ui.nextRow}><${Icon} name="down" /></button>
    <button class=${"btn rail-plate" + (railPlate.value ? " on" : "")} onClick=${() => { railPlate.value = !railPlate.value; }} aria-expanded=${railPlate.value}>${T.plateNav}</button>
    ${railPlate.value ? html`<div class="rail-pop" onClick=${(e) => { if (e.target.closest(".well")) railPlate.value = false; }}><${PlateNav} /></div>` : null}
  </aside>`;
}

/** Text size of the whole application: smaller, usual, larger; remembered on this computer. */
export function TextSize() {
  return html`<span class="text-size" role="group" aria-label=${T.textSize.label}>
        ${["s", "m", "l"].map((k) => html`<button class=${"ts-" + k} aria-pressed=${textScale.value === k} onClick=${() => applyTextScale(k)} title=${T.textSize[k]}>A</button>`)}
      </span>`;
}
