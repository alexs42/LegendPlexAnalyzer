// Identity of the beads in one size class: the classification histogram as a marginal of the ladder
// (classification against reporter), sharing its vertical axis, with draggable band edges and brushing.
// Below them the reporter distribution of the selected analyte, aligned with the ladders' reporter axis.
import { remPx, axisRoom } from "../display.js";
import { html, useRef, useState, useLayoutEffect, useMemo, useEffect } from "../lib.js";
import { log } from "../plot/scale.js";
import { Axis } from "../plot/axis.js";
import { drawDots, pack } from "../plot/density.js";
import { containsFn } from "../plot/geometry.js";
import { histLog, smooth, maxOf, histPath, usedRange } from "../plot/hist.js";
import { useSize } from "../plot/size.js";
import { theme, beadColor, beadRGB, parseColor, token, identityMid } from "../color.js";
import { T } from "../lang.js";
import { plateBands } from "../store.js";
import { brushTest } from "../brush.js";
import { num, int, pct } from "../format.js";

// Shared horizontal geometry, so that ladders and the reporter strip line up exactly. It grows with the type: the
// values below hold at 1rem = 16 px, and `scaleGeo` sets them for the size of the moment before each drawing.
const GEO0 = { title: 14, ticksR: 60, axis: 64, labels: 68, labelsW: 42, hist: 112, histW: 96, right: 16 };
export const GEO = { ...GEO0, ladder: GEO0.hist + GEO0.histW };
export function scaleGeo() {
  const k = Math.max(1, remPx() / 16);
  for (const [key, v] of Object.entries(GEO0)) GEO[key] = Math.round(v * (key === "histW" || key === "right" ? 1 : k));
  GEO.ladder = GEO.hist + GEO.histW; // left edge of the ladder's plot area
  return k;
}

const BINS = 150;

export function ClassPanel({ size, ev, gate, bands, beadsOfSize, selectedBead, axes, chanCls, chanRep, editable, onBandCommit, brush, setBrush, onSelectBead, proposedBands = null, proposedKind = "assistant" }) {
  const box = useRef(null);
  const svg = useRef(null);
  const canvas = useRef(null);
  const { w, h } = useSize(box);
  const [draft, setDraft] = useState(null); // {bead, lo, hi}
  const drag = useRef(null);
  const labelY = useRef([]);
  const labelsFit = useRef(true);
  const mode = theme.value;
  const kk = scaleGeo();

  const top = 8, bottom = Math.max(Math.round(44 * kk), axisRoom(28));
  const ph = Math.max(0, h - top - bottom);
  const x1 = Math.max(GEO.ladder + 10, w - GEO.right);
  // the vertical axis of each size class is cropped to its own bands and a small margin, so that its rungs stand
  // apart; the axis is labelled in the units of the classification channel
  const ldomRaw = useMemo(() => {
    const pb = plateBands.value;
    let lo = Infinity, hi = -Infinity;
    for (const b of beadsOfSize) for (const bd of [pb[b.id], bands?.[b.id], proposedBands?.[b.id]]) {
      if (!bd) continue;
      lo = Math.min(lo, Math.log10(bd[0]));
      hi = Math.max(hi, Math.log10(bd[1]));
    }
    if (!Number.isFinite(lo)) return axes.cls_log;
    const m = Math.max(0.1, (hi - lo) * 0.08);
    return [lo - m, hi + m];
  }, [beadsOfSize.map((b) => b.id).join(","), bands, proposedBands, plateBands.value, axes]);
  // the same array while its ends do not move, so that the histograms are not recomputed on every render
  const ldom = useMemo(() => ldomRaw, [ldomRaw[0], ldomRaw[1]]);
  const sy = log(ldom[0], ldom[1], top + ph, top);
  const sx = log(axes.rep_log[0], axes.rep_log[1], GEO.ladder, x1);

  const effBands = useMemo(() => (draft ? { ...bands, [draft.bead]: [draft.lo, draft.hi] } : bands), [bands, draft]);

  // gated events of this size class
  const gated = useMemo(() => {
    if (!ev || !gate) return null;
    const f = containsFn(gate);
    const idx = [];
    for (let i = 0; i < ev.n; i++) if (f(ev.fsc[i], ev.ssc[i])) idx.push(i);
    return idx;
  }, [ev, gate]);

  const hist = useMemo(() => {
    if (!gated) return null;
    const vals = new Float32Array(gated.length);
    gated.forEach((i, k) => { vals[k] = ev.cls[i]; });
    return smooth(histLog(vals, vals.length, ldom[0], ldom[1], BINS, null, true), 1);
  }, [gated, ldom]);

  const test = useMemo(() => {
    if (!brush || !ev) return null;
    if (brush.kind !== "lasso" && brush.size !== size) return null;
    return brushTest(brush, ev, { [size]: gate });
  }, [brush, ev, gate, size]);

  const litHist = useMemo(() => {
    if (!test || !gated || brush?.kind !== "lasso") return null;
    const vals = [];
    for (const i of gated) if (test(i)) vals.push(ev.cls[i]);
    if (!vals.length) return null;
    const arr = Float32Array.from(vals);
    return smooth(histLog(arr, arr.length, ldom[0], ldom[1], BINS, null, true), 1);
  }, [test, gated, ldom]);

  // ladder dots, coloured by identity band
  useLayoutEffect(() => {
    const c = canvas.current;
    if (!c || ph <= 0) return;
    const pw = x1 - GEO.ladder;
    c.style.left = `${GEO.ladder}px`; c.style.top = `${top}px`; c.style.width = `${pw}px`; c.style.height = `${ph}px`;
    if (!gated) { c.getContext("2d").clearRect(0, 0, c.width, c.height); return; }
    const faint = pack(parseColor(token("--slate-0")), 150);
    const lit = pack(parseColor(identityMid(mode)), 255);
    const cols = beadsOfSize.map((b) => [effBands[b.id], pack(beadRGB(b, mode), 255)]);
    const set = new Uint8Array(ev.n);
    for (const i of gated) set[i] = 1;
    drawDots(c, {
      n: ev.n, x: ev.rep, y: ev.cls, width: pw, height: ph, dot: ev.n > 30000 ? 1 : 1.5,
      sx: (v) => sx(v) - GEO.ladder, sy: (v) => sy(v) - top,
      color: (i) => {
        if (!set[i]) return 0;
        const v = ev.cls[i];
        if (test) return test(i) ? lit : faint;
        for (const [b, col] of cols) if (b && v >= b[0] && v <= b[1]) return col;
        return faint;
      },
    });
  }, [gated, effBands, w, h, mode, test, ldom]);

  // band edge dragging and brushing on the marginal
  const toVal = (e) => {
    const r = svg.current.getBoundingClientRect();
    return sy.invert(e.clientY - r.top);
  };
  const neighbours = (beadId) => {
    const ids = beadsOfSize.map((b) => b.id);
    const k = ids.indexOf(beadId);
    const lower = k > 0 ? effBands[ids[k - 1]] : null;
    const upper = k < ids.length - 1 ? effBands[ids[k + 1]] : null;
    return [lower ? lower[1] : 10 ** ldom[0], upper ? upper[0] : 10 ** ldom[1]];
  };
  const downEdge = (e, beadId, which) => {
    if (!editable) return;
    e.preventDefault(); e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { kind: "edge", beadId, which, band: [...effBands[beadId]] };
  };
  const downBrush = (e) => {
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    const v = toVal(e);
    drag.current = { kind: "brush", v0: v, moved: false };
  };
  const move = (e) => {
    const d = drag.current;
    if (!d) return;
    const v = toVal(e);
    if (d.kind === "edge") {
      const [minV, maxV] = neighbours(d.beadId);
      let [lo, hi] = d.band;
      if (d.which === "lo") lo = Math.min(Math.max(v, minV * 1.0001), hi / 1.01);
      else hi = Math.max(Math.min(v, maxV / 1.0001), lo * 1.01);
      d.band = [lo, hi];
      setDraft({ bead: d.beadId, lo, hi });
    } else {
      const lo = Math.min(d.v0, v), hi = Math.max(d.v0, v);
      if (Math.abs(Math.log10(hi / lo)) > 0.01) d.moved = true;
      if (d.moved) setBrush({ kind: "band", size, lo, hi });
    }
  };
  const up = () => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    if (d.kind === "edge") {
      onBandCommit && onBandCommit(d.beadId, d.band[0], d.band[1]).finally(() => setDraft(null));
    } else if (!d.moved) {
      setBrush(null);
    }
  };
  useEffect(() => { setDraft(null); }, [bands]);

  const keyEdge = (e, beadId, which) => {
    const dir = e.key === "ArrowUp" ? 1 : e.key === "ArrowDown" ? -1 : 0;
    if (!dir || !editable) return;
    e.preventDefault();
    const [minV, maxV] = neighbours(beadId);
    let [lo, hi] = effBands[beadId];
    const f = 10 ** (dir * (e.shiftKey ? 0.02 : 0.004));
    if (which === "lo") lo = Math.min(Math.max(lo * f, minV), hi / 1.01); else hi = Math.max(Math.min(hi * f, maxV), lo * 1.01);
    setDraft({ bead: beadId, lo, hi });
    clearTimeout(drag.kt);
    drag.kt = setTimeout(() => onBandCommit && onBandCommit(beadId, lo, hi).finally(() => setDraft(null)), 450);
  };

  // marginal: counts grow leftward from the ladder's edge
  const hm = hist ? maxOf(hist) || 1 : 1;
  const cx = (c) => GEO.hist + GEO.histW - 2 - (c / hm) * (GEO.histW - 6);
  const binPos = (i) => sy.lg(ldom[0] + (i / BINS) * (ldom[1] - ldom[0]));
  const path = hist ? histPath(hist, binPos, cx, true) : "";
  const outline = hist ? histPath(hist, binPos, cx, true, false) : "";

  return html`<div class="plot" ref=${box} style="height:100%">
    <canvas ref=${canvas} aria-hidden="true"></canvas>
    <svg ref=${svg} width=${w} height=${h} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${up}
      role="group" aria-label=${`${T.sizeName[size]}: ${T.gates.classAxis(chanCls)} with identity bands, and against reporter`}>
      ${ph > 0 ? html`
        ${beadsOfSize.map((b) => {
          const bd = effBands[b.id];
          if (!bd) return null;
          const y0 = sy(bd[1]), y1 = sy(bd[0]);
          const col = beadColor(b, mode);
          const isSel = selectedBead === b.id;
          return html`<g>
            <rect class="band-fill" x=${GEO.labels - 2} y=${y0} width=${GEO.ladder - GEO.labels + 2} height=${Math.max(1, y1 - y0)} fill=${col} style=${isSel ? "opacity:.30" : ""} />
            <rect class="band-fill" x=${GEO.ladder} y=${y0} width=${x1 - GEO.ladder} height=${Math.max(1, y1 - y0)} fill=${col} style=${isSel ? "opacity:.12" : "opacity:.05"} />
          </g>`;
        })}
        <${Axis} scale=${sy} orient="left" at=${GEO.axis} title=${T.gates.classAxis(chanCls)} titleOffset=${50} labels="compact125" />
        <${Axis} scale=${sx} orient="bottom" at=${top + ph} title=${T.signalAxis(chanRep)} titleOffset=${28} />
        <line x1=${GEO.ladder} x2=${GEO.ladder} y1=${top} y2=${top + ph} stroke="var(--rule)" />
        <rect x=${GEO.hist} y=${top} width=${GEO.histW} height=${ph} fill="transparent" style="cursor: row-resize"
          onPointerDown=${downBrush}><title>${T.gates.brushHint}</title></rect>
        ${path ? html`<path class="hist-area" d=${path} pointer-events="none" /><path class="hist-line" d=${outline} pointer-events="none" />` : null}
        ${litHist ? html`<path d=${histPath(litHist, binPos, (c) => cx(c * Math.max(1, hm / (maxOf(litHist) || 1)) * 0.6), true, false)} fill="none" stroke=${identityMid(mode)} stroke-width="1.75" pointer-events="none" />` : null}
        ${proposedBands ? beadsOfSize.map((b) => {
          // a previewed change of the bands: the new edges dashed, where they differ from the present ones
          const nb = proposedBands[b.id], ob = effBands[b.id];
          if (!nb || (ob && Math.abs(Math.log10(nb[0] / ob[0])) < 0.002 && Math.abs(Math.log10(nb[1] / ob[1])) < 0.002)) return null;
          return html`<g pointer-events="none" class=${"proposal-band" + (proposedKind === "review" ? " review" : "")}>
            <line x1=${GEO.hist} x2=${x1} y1=${sy(nb[0])} y2=${sy(nb[0])} /><line x1=${GEO.hist} x2=${x1} y1=${sy(nb[1])} y2=${sy(nb[1])} />
            <title>${T.gates.proposedBand(b.id)}</title></g>`;
        }) : null}
        ${brush && brush.kind !== "lasso" && brush.size === size ? (() => {
          const ya = sy(brush.hi), yb = sy(brush.lo);
          let n = 0;
          if (gated) for (const i of gated) if (ev.cls[i] >= brush.lo && ev.cls[i] <= brush.hi) n++;
          return html`<g pointer-events="none">
            <rect class="brush-rect" x=${GEO.hist} y=${ya} width=${x1 - GEO.hist} height=${Math.max(1, yb - ya)} />
            <line class="brush-handle" x1=${GEO.hist} x2=${GEO.ladder} y1=${ya} y2=${ya} /><line class="brush-handle" x1=${GEO.hist} x2=${GEO.ladder} y1=${yb} y2=${yb} />
            <text class="brush-count" x=${GEO.ladder + 6} y=${ya + 14}>${T.gates.brushCount(n)}</text>
          </g>`;
        })() : null}
        ${(() => {
          // bead labels: at the centre of their band, pushed apart where bands are closer than a line of text
          const ys = beadsOfSize.map((b) => (effBands[b.id] ? sy(Math.sqrt(effBands[b.id][0] * effBands[b.id][1])) : null));
          const order = ys.map((y, i) => [y, i]).filter(([y]) => y != null).sort((p, q) => p[0] - q[0]);
          const pos = order.map(([y]) => y);
          // labels keep a line of the type between them and stay inside the plot, from its top to its bottom
          const fsL = remPx() * 0.8125;
          // a label set on its middle reaches about 0.8 of the type above it and 0.55 below
          const yMin = Math.max(top, 0.72 * fsL + 1), yMax = top + ph - 0.55 * fsL - 1;
          const minGap = Math.ceil(fsL * 1.38);
          const gapY = Math.min(minGap, pos.length > 1 ? (yMax - yMin) / (pos.length - 1) : Infinity);
          for (let it = 0; it < 40; it++) {
            let moved = false;
            for (let k = 1; k < pos.length; k++) {
              const need = gapY - (pos[k] - pos[k - 1]);
              if (need > 0.1) { pos[k - 1] -= need / 2; pos[k] += need / 2; moved = true; }
            }
            if (pos.length && pos[0] < yMin) { const d = yMin - pos[0]; for (let k = 0; k < pos.length; k++) pos[k] += d; moved = true; }
            if (pos.length && pos[pos.length - 1] > yMax) { const d = pos[pos.length - 1] - yMax; for (let k = 0; k < pos.length; k++) pos[k] -= d; moved = true; }
            if (!moved) break;
          }
          order.forEach(([, i], k) => { ys[i] = [ys[i], pos[k]]; });
          labelY.current = ys;
          // a plot too low for its codes shows the coloured dots only; each dot still names its bead on pointing
          labelsFit.current = pos.length <= 1 || (yMax - yMin) >= (pos.length - 1) * (fsL * 1.28);
          return null;
        })()}
        ${beadsOfSize.map((b, bi) => {
          const bd = effBands[b.id];
          if (!bd) return null;
          const col = beadColor(b, mode);
          const [yc, ym] = labelY.current[bi] || [0, 0];
          const r = b.size === "A" ? 3.5 : 5.5;
          return html`<g>
            <g style="cursor:pointer" onClick=${() => onSelectBead && onSelectBead(b.id)}>
              ${Math.abs(ym - yc) > 2 ? html`<line x1=${GEO.labels + 40} x2=${GEO.hist - 2} y1=${ym} y2=${yc} stroke="var(--ink-3)" stroke-width="1" />` : null}
              <circle cx=${GEO.labels + 6} cy=${ym} r=${r} fill=${col} />
              ${labelsFit.current ? html`<text class="peak-label" x=${GEO.labels + 15} y=${ym} dominant-baseline="middle" style=${selectedBead === b.id ? "font-weight:700" : ""}>${b.id}</text>` : html`<title>${b.id}</title>`}
            </g>
            ${["lo", "hi"].map((which) => {
              const y = sy(which === "lo" ? bd[0] : bd[1]);
              return html`<g>
                <path class="band-grip" d=${`M${GEO.ladder - 2},${y} l-9,-5 v10 Z`} fill=${col} pointer-events="none" />
                <rect class="band-hit" x=${GEO.ladder - 16} y=${y - 7} width="18" height="14" tabindex=${editable ? 0 : -1}
                  role="slider" aria-label=${`${which === "lo" ? "Lower" : "Upper"} edge of the band of ${b.id} ${b.analyte}`}
                  aria-valuenow=${Math.round(which === "lo" ? bd[0] : bd[1])}
                  onPointerDown=${(e) => downEdge(e, b.id, which)} onKeyDown=${(e) => keyEdge(e, b.id, which)} />
                <line class="band-edge" x1=${GEO.labels - 2} x2=${GEO.ladder} y1=${y} y2=${y} stroke=${col} pointer-events="none" />
              </g>`;
            })}
          </g>`;
        })}
      ` : null}
    </svg>
  </div>`;
}

/** Reporter distribution of one analyte in one well, aligned with the ladders above it. */
export function ReporterStrip({ bead, ev, gate, band, row, axes, chanRep, well }) {
  scaleGeo();
  const box = useRef(null);
  const { w, h } = useSize(box);
  const mode = theme.value;
  const top = 10, bottom = Math.round(8 * Math.max(1, remPx() / 16) + 1.45 * 0.8125 * remPx() + 4);
  const ph = Math.max(0, h - top - bottom);
  const x1 = Math.max(GEO.ladder + 10, w - GEO.right);
  const sx = log(axes.rep_log[0], axes.rep_log[1], GEO.ladder, x1);

  const data = useMemo(() => {
    if (!ev || !gate || !band) return null;
    const f = containsFn(gate);
    const vals = [];
    for (let i = 0; i < ev.n; i++) {
      const c = ev.cls[i];
      if (c >= band[0] && c <= band[1] && f(ev.fsc[i], ev.ssc[i])) vals.push(ev.rep[i]);
    }
    if (!vals.length) return { n: 0 };
    // the stronger shade marks the beads behind the reported signal, so that the line stands at their centre
    const arr = Float32Array.from(vals);
    const used = usedRange(arr, row, axes.rep_cofactor ?? 1);
    const main = used ? histLog(arr, arr.length, axes.rep_log[0], axes.rep_log[1], 140, (i) => arr[i] >= used[0] && arr[i] <= used[1]) : null;
    const all = histLog(arr, arr.length, axes.rep_log[0], axes.rep_log[1], 140);
    return { n: vals.length, main: main ? smooth(main, 1) : null, all: smooth(all, 1) };
  }, [ev, gate, band, axes, row?.median_all, row?.choice, row?.n_used, row?.basis]);

  let content = null;
  if (data && data.n && ph > 0) {
    const hm = maxOf(data.all) || 1;
    const vy = (c) => top + ph - (c / hm) * (ph - 4);
    const pos = (i) => sx.lg(axes.rep_log[0] + (i / 140) * (axes.rep_log[1] - axes.rep_log[0]));
    content = html`
      <path class="amber-area minor" d=${histPath(data.all, pos, vy)} />
      ${data.main ? html`<path class="amber-area" d=${histPath(data.main, pos, vy)} />` : null}
      <path class="amber-line" d=${histPath(data.all, pos, vy, false, false)} />
      ${row && row.signal != null ? html`
        ${row.lo != null ? html`<line class="signal-ci" x1=${sx(row.lo)} x2=${Math.max(sx(row.hi), sx(row.lo) + 2)} y1=${top + ph - 3} y2=${top + ph - 3} />` : null}
        <line class="signal-tick" x1=${sx(row.signal)} x2=${sx(row.signal)} y1=${top} y2=${top + ph} />` : null}`;
  }
  return html`<div class="plot" ref=${box} style="height:100%">
    <svg width=${w} height=${h} role="img" aria-label=${bead ? T.gates.reporterOf(bead.id, bead.analyte, well) : T.gates.noReporter}>
      ${ph > 0 ? html`<${Axis} scale=${sx} orient="bottom" at=${top + ph} labels="decades" tickLabels=${true} />` : null}
      ${content}
      ${row && row.signal != null && ph > 0 ? html`
        <text x=${GEO.labels - 4} y=${top + 4} dominant-baseline="hanging" class="signal-label" style="font-size:20px">${num(row.signal)}</text>
        <text x=${GEO.labels - 4} y=${top + 32} dominant-baseline="hanging">${row.lo != null ? `95% interval ${num(row.lo)} to ${num(row.hi)}` : ""}</text>
        <text x=${GEO.labels - 4} y=${top + 50} dominant-baseline="hanging">${T.ui.beads(row.n)}${row.cv != null ? `, CV ${pct(row.cv)}` : ""}</text>
      ` : html`<text x=${GEO.labels - 4} y=${top + 4} dominant-baseline="hanging">${bead ? (data && data.n === 0 ? T.ui.noBeadsInBand : "") : T.gates.noReporter}</text>`}
    </svg>
  </div>`;
}
