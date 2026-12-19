// The chain of evidence: for the selected well and analyte, from the gated events to the concentration.
// gated scatter (slate) -> identity band (red ramp) -> reporter signal (amber) -> read-off (teal) -> concentration
import { remPx } from "../display.js";
import { html, useRef, useState, useEffect, useMemo } from "../lib.js";
import { T } from "../lang.js";
import {
  analysis, sel, view, beadById, wellById, signalIndex, concIndex, plateGates, wellEvents, cachedWellEvents,
  eventsTick, eventGeneration, unitShown, unitFactor, replicatesOf, sampleOfWell, summaryIndex, resultText, mixedText, identityParts,
} from "../store.js";
import { num, int, dilutionText } from "../format.js";
import { log } from "../plot/scale.js";
import { containsFn } from "../plot/geometry.js";
import { histLog, smooth, maxOf, histPath, usedRange } from "../plot/hist.js";
import { useSize } from "../plot/size.js";
import { theme, beadColor } from "../color.js";
import { ScatterPlot, scatterDomain } from "./scatter.js";
import { CurvePlot } from "./curveplot.js";
import { samplesOf, displayedCurve } from "./curves.js";
import { BeadLabel, ChainArrow, Icon, Glyph } from "./common.js";

function MiniHist({ values, n, keep, keepMain = null, l0, l1, bins = 70, render, values2 = null, n2 = 0, keep2 = null }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const hst = useMemo(() => (values ? smooth(histLog(values, n, l0, l1, bins, keep), 1) : null), [values, n, keep, l0, l1]);
  const hstMain = values && keepMain ? smooth(histLog(values, n, l0, l1, bins, keepMain), 1) : null;
  const hst2 = useMemo(() => (values2 ? smooth(histLog(values2, n2, l0, l1, bins, keep2), 1) : null), [values2, n2, keep2, l0, l1]);
  const sx = log(l0, l1, 2, Math.max(4, w - 2));
  const m = hst ? maxOf(hst) || 1 : 1;
  // 19 px below the baseline hold the label under the plot (a line of 12 px text set from its top)
  const lab = Math.ceil(remPx() * 0.8125 * 1.32) + 6;
  const vy = (c) => h - lab - (c / m) * (h - lab - 8);
  const pos = (i) => sx.lg(l0 + (i / bins) * (l1 - l0));
  return html`<div class="plot" ref=${box} style="height:100%">
    <svg width=${w} height=${h} aria-hidden="true">
      ${w > 0 && hst ? render({ hst, hstMain, sx, vy, pos, w, h, base: h - lab }) : null}
      ${w > 0 && hst2 ? (() => { const m2 = maxOf(hst2) || 1; const vy2 = (c) => h - lab - (c / m2) * (h - lab - 8); return html`<path class="pinned-outline" d=${histPath(hst2, pos, vy2, false, false)} />`; })() : null}
      ${w > 0 ? html`<line x1="2" x2=${w - 2} y1=${h - lab} y2=${h - lab} stroke="var(--rule)" />` : null}
    </svg>
  </div>`;
}

function Cell({ caption, onClick, children, label }) {
  return html`<button class="link-cell" onClick=${onClick} aria-label=${label ?? caption}>
    <span class="cap">${caption}</span>
    <span style="min-height:0;display:block;position:relative">${children}</span>
  </button>`;
}

/** The replicate mean beside the single wells, in the basis and unit of the Results; wells that disagree are both shown. */
function meanOf(well, bead) {
  const smp = sampleOfWell.value.get(well);
  if (!smp || !bead || (smp.wells ?? []).length < 2) return null;
  const adj = view.scale.value === "adjusted", f = unitFactor();
  const row = summaryIndex.value.get(`${smp.key}|${bead.id}`);
  if (row?.status === "identity uncertain") {
    return html`<span class="rep-mean" title=${T.identity.explain}><span class="lab">${T.chain.mean(adj)}</span> <span class="mono">${T.identity.withheld}</span></span>`;
  }
  const mixed = mixedText(smp, bead.id, adj, f);
  const txt = mixed ?? resultText(row, adj, f);
  return html`<span class="rep-mean" title=${mixed ? T.results.noMeanLong : ""}>
    <span class="lab">${mixed ? T.chain.noMean : T.chain.mean(adj)}</span> <span class="mono">${txt}</span> <span class="lab">${unitShown()}</span>
  </span>`;
}

export function Chain() {
  const open = view.chainOpen.value;
  const a = analysis.value;
  const id = sel.well.value;
  const w = wellById.value[id];
  const bead = beadById.value[sel.bead.value];
  const mode = theme.value;
  eventsTick.value;
  const ev = cachedWellEvents(id);
  useEffect(() => { if (id && open) wellEvents(id); }, [id, open, eventGeneration.value]);

  const pinned = sel.pinned.value && sel.pinned.value !== id ? sel.pinned.value : null;
  const pev = cachedWellEvents(pinned);
  useEffect(() => { if (pinned && open) wellEvents(pinned); }, [pinned, open, eventGeneration.value]);
  // the well's own description, with the calibration set when the plate holds more than one
  const setNote = w && identityParts.value.set && (w.type === "sample" || w.type === "control") ? ` · ${T.ui.setN(w.set ?? "1")}` : "";
  const what = w && bead ? html`<span class="mono">${id}</span><span>${w.label || ""}${setNote}</span><span style="width:8px"></span><${Glyph} bead=${bead} /><span class="mono">${bead.id}</span><span>${bead.analyte}</span>` : "";
  const reps = w && w.type !== "empty" ? [id, ...replicatesOf(id)].sort() : [];
  const head = html`<div class="chain-head">
    <span class="title">${T.chain.title}</span>
    <span class="what">${what}</span>
    ${reps.length > 1 ? html`<span class="seg rep-seg" role="group" aria-label=${T.chain.replicates}>
      ${reps.map((r) => html`<button aria-pressed=${r === id} onClick=${() => { sel.well.value = r; }}>${r}</button>`)}</span>
      ${meanOf(id, bead)}` : null}
    <span style="flex:1"></span>
    <button class="icon-btn" onClick=${() => { view.chainOpen.value = !open; }} aria-expanded=${open} aria-label=${open ? T.chain.collapse : T.chain.expand} title=${open ? T.chain.collapse : T.chain.expand}>
      <${Icon} name=${open ? "down" : "up"} />
    </button>
  </div>`;
  if (!open) return html`<section class="chain closed" aria-label=${T.chain.title}>${head}</section>`;
  if (!w || !bead || w.type === "empty") {
    return html`<section class="chain" aria-label=${T.chain.title}>${head}<div class="center-note" style="padding:0"><p>${T.chain.pick}</p></div></section>`;
  }

  const size = bead.size;
  const gate = w.gates?.[size];
  const band = w.bands?.[bead.id];
  const sig = signalIndex.value.get(`${id}|${bead.id}`);
  const conc = concIndex.value.get(`${id}|${bead.id}`);
  const curve = displayedCurve(bead.id, w.set ?? "1");
  const std = curve?.points?.find((p) => p.well === id);
  const isStd = w.type === "standard" || (w.type === "blank" && std);
  const col = beadColor(bead, mode);
  const inGate = gate && ev ? containsFn(gate) : null;
  const keepGate = inGate ? (i) => inGate(ev.fsc[i], ev.ssc[i]) : null;
  const keepBand = inGate && band ? (i) => ev.cls[i] >= band[0] && ev.cls[i] <= band[1] && inGate(ev.fsc[i], ev.ssc[i]) : null;
  // the beads behind the reported signal: the line stands at the centre of the stronger shade
  const used = keepBand && sig ? usedRange(Float32Array.from(Array.from({ length: ev.n }, (_, i) => i).filter(keepBand), (i) => ev.rep[i]), sig, a.axes.rep_cofactor ?? 1) : null;
  const keepUsed = used ? (i) => keepBand(i) && ev.rep[i] >= used[0] && ev.rep[i] <= used[1] : null;
  const pw = pinned ? wellById.value[pinned] : null;
  const pGate = pw?.gates?.[size] ? containsFn(pw.gates[size]) : null;
  const pBand = pw?.bands?.[bead.id];
  const pKeepGate = pev && pGate ? (i) => pGate(pev.fsc[i], pev.ssc[i]) : null;
  const pKeepBand = pev && pGate && pBand ? (i) => pev.cls[i] >= pBand[0] && pev.cls[i] <= pBand[1] && pGate(pev.fsc[i], pev.ssc[i]) : null;
  const pConc = pinned ? concIndex.value.get(`${pinned}|${bead.id}`) : null;
  const dom = scatterDomain(plateGates.value, a.axes.scatter_max, 1.9);
  const goGates = () => { view.step.value = "gates"; view.gatesMode.value = "well"; };
  const goCurve = () => { view.step.value = "curves"; view.curvesMode.value = "detail"; };
  const inWell = isStd ? std?.back : conc?.in_well;
  const dil = w.dilution || 1;
  const adjusted = isStd ? null : conc?.adjusted;
  const status = conc?.status;
  // a result withheld because the bead identity is uncertain: the explanation, and the way to the well on Gates,
  // where its ovals and classification bands are seen together
  const withheld = status === "identity uncertain";
  const openIdentity = () => { sel.well.value = id; view.thumbKind.value = "bands"; view.gatesMode.value = "well"; view.step.value = "gates"; };

  return html`<section class="chain" aria-label=${T.chain.title}>
    ${head}
    <div class="chain-body">
      <${Cell} caption=${`${T.chain.gated}, ${T.sizeShort[size]}`} onClick=${goGates}>
        <div style="height:100%;aspect-ratio:1;max-width:100%;margin:0 auto">
          <${ScatterPlot} ev=${ev} gates=${{ [size]: gate }} domain=${dom} small=${true} onlySize=${size} xTitle=${T.channels.fsc} yTitle=${T.channels.ssc} />
        </div>
      </${Cell}>
      <span class="chain-arrow"><${ChainArrow} /></span>
      <${Cell} caption=${`${T.chain.band} of ${bead.id}`} onClick=${goGates}>
        <${MiniHist} values=${ev?.cls} n=${ev?.n ?? 0} keep=${keepGate} l0=${a.axes.cls_log[0]} l1=${a.axes.cls_log[1]} bins=${90}
          values2=${pKeepGate ? pev.cls : null} n2=${pev?.n ?? 0} keep2=${pKeepGate}
          render=${({ hst, sx, vy, pos, h, base }) => html`
            ${band ? html`<rect x=${sx(band[0])} y="2" width=${Math.max(1, sx(band[1]) - sx(band[0]))} height=${base - 2} fill=${col} opacity="0.28" />` : null}
            <path d=${histPath(hst, pos, vy, false, false)} fill="none" stroke="var(--ink-2)" stroke-width="1.25" />
            ${band ? html`<line x1=${sx(band[0])} x2=${sx(band[0])} y1="2" y2=${base} stroke=${col} stroke-width="1.5" />
              <line x1=${sx(band[1])} x2=${sx(band[1])} y1="2" y2=${base} stroke=${col} stroke-width="1.5" />
              <text x=${(sx(band[0]) + sx(band[1])) / 2} y=${base + 3} text-anchor="middle" dominant-baseline="hanging" class="mono" style="fill:var(--ink)">${bead.id}</text>` : null}`} />
      </${Cell}>
      <span class="chain-arrow"><${ChainArrow} /></span>
      <${Cell} caption=${sig?.n != null ? `${T.chain.reporter}, ${T.ui.beads(sig.n)}` : T.chain.reporter} onClick=${goGates}>
        <${MiniHist} values=${ev?.rep} n=${ev?.n ?? 0} keep=${keepBand} l0=${a.axes.rep_log[0]} l1=${a.axes.rep_log[1]} bins=${90}
          values2=${pKeepBand ? pev.rep : null} n2=${pev?.n ?? 0} keep2=${pKeepBand}
          keepMain=${keepUsed}
          render=${({ hst, hstMain, sx, vy, pos, base }) => html`
            <path class="amber-area minor" d=${histPath(hst, pos, vy)} />
            ${hstMain ? html`<path class="amber-area" d=${histPath(hstMain, pos, vy)} />` : null}
            <path class="amber-line" d=${histPath(hst, pos, vy, false, false)} />
            ${sig?.signal != null ? html`<line class="signal-tick" x1=${sx(sig.signal)} x2=${sx(sig.signal)} y1="2" y2=${base} />
              <text class="signal-label" x=${sx(sig.signal)} y=${base + 3} text-anchor="middle" dominant-baseline="hanging">${num(sig.signal)}</text>` : null}`} />
      </${Cell}>
      <span class="chain-arrow"><${ChainArrow} /></span>
      <${Cell} caption=${T.chain.curve} onClick=${goCurve}>
        <${CurvePlot} curve=${curve} axes=${a.axes} unit=${unitShown()} samples=${samplesOf(bead.id)} active=${id} mini=${true} />
      </${Cell}>
      <span class="chain-arrow"><${ChainArrow} /></span>
      ${withheld ? html`<div class="link-cell link-static">
        <span class="cap">${T.chain.conc}</span>
        <div class="equation"><div class="withheld">
          <span class="val big">${T.identity.withheld}</span>
          <p>${T.identity.explain}</p>
          <button class="btn small-btn" onClick=${openIdentity}>${T.identity.open(id)}</button>
        </div></div>
      </div>` : html`<${Cell} caption=${T.chain.conc} onClick=${() => { view.step.value = "results"; }}>
        <div class="equation">
          ${isStd ? html`
            <div class="row"><span class="lab">${T.curves.back}</span><span class="val big">${num(inWell)}</span></div>
            <div class="row"><span class="lab">${T.curves.nominal}</span><span class="val">${num(std?.nominal)} ${unitShown()}</span></div>
            <div class="row"><span class="lab">${T.curves.recovery}</span><span class="val">${std?.recovery != null ? `${Math.round(std.recovery)}%` : "–"}</span></div>
          ` : html`
            ${(() => {
              const f = unitFactor(), u = unitShown(), adj = view.scale.value === "adjusted";
              const show = (v, bound) => (v != null ? num(v * f) : bound != null ? `${status === "above ULOQ" ? ">" : "<"} ${num(bound * f)}` : T.chain.noValue);
              const wellTxt = show(inWell, conc?.bound), adjTxt = show(adjusted, conc?.adjusted_bound);
              return html`
                <div class="row"><span class="lab">${T.chain.inWell}</span><span class=${"val" + (adj ? "" : " big")}>${wellTxt}${status === "detected, below LLOQ" && inWell != null ? "†" : ""}</span></div>
                <div class="row"><span class="lab">${T.chain.dilution}</span><span class="val"><span class="op">× </span>${Number.isInteger(dil) ? int(dil) : num(dil)}</span></div>
                <div class="rule-line"></div>
                <div class="row"><span class="lab">${T.chain.adjusted}</span><span class=${"val" + (adj ? " big" : "")}>${adjTxt}${status === "detected, below LLOQ" && adjusted != null ? "†" : ""}</span></div>
                <div class="row"><span class="st">${status ? T.concStatus[status] ?? status : ""}</span><span class="val st">${u}</span></div>`;
            })()}
            ${pinned ? html`<div class="row pinned-row"><span class="st">${T.chain.pinned(pinned, view.scale.value === "adjusted")}</span><span class="val st">${resultText(pConc, view.scale.value === "adjusted", unitFactor())}</span></div>` : null}
          `}
        </div>
      </${Cell}>`}
    </div>
  </section>`;
}
