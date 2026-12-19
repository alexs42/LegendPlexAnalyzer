// The standard curve of one analyte: log-log, blank to the left of an axis break, range between LLOQ and ULOQ
// shaded teal, limits named at the axis, samples as rugs, and the read-off path of one well.
import { html, useRef, useState, useMemo } from "../lib.js";
import { log } from "../plot/scale.js";
import { Axis } from "../plot/axis.js";
import { useSize, reducedMotion } from "../plot/size.js";
import { num } from "../format.js";
import { T } from "../lang.js";
import { remPx, axisRoom } from "../display.js";

/** Domain of a curve plot in log10 units: concentration from the grid, signal from points and grid. */
export function curveDomain(curve, axes) {
  const gx = curve?.grid?.x ?? [];
  const xs = gx.filter((v) => v > 0);
  const lx0 = xs.length ? Math.log10(xs[0]) : 0, lx1 = xs.length ? Math.log10(xs[xs.length - 1]) : 4;
  const ys = [...(curve?.grid?.y ?? []), ...(curve?.points ?? []).map((p) => p.signal)].filter((v) => v > 0);
  let ly0 = ys.length ? Math.log10(Math.min(...ys)) - 0.25 : axes.rep_log[0];
  let ly1 = ys.length ? Math.log10(Math.max(...ys)) + 0.35 : axes.rep_log[1];
  return { x: [lx0, lx1], y: [Math.max(ly0, axes.rep_log[0] - 0.5), Math.min(ly1, axes.rep_log[1] + 0.5)] };
}

function linePath(xs, ys, sx, sy) {
  let d = "";
  for (let i = 0; i < xs.length; i++) {
    if (!(xs[i] > 0) || !(ys[i] > 0)) continue;
    d += (d ? "L" : "M") + sx(xs[i]).toFixed(1) + "," + sy(ys[i]).toFixed(1);
  }
  return d;
}
function bandPath(xs, lo, hi, sx, sy) {
  let a = "", b = "";
  for (let i = 0; i < xs.length; i++) {
    if (!(xs[i] > 0) || !(lo[i] > 0) || !(hi[i] > 0)) continue;
    a += (a ? "L" : "M") + sx(xs[i]).toFixed(1) + "," + sy(hi[i]).toFixed(1);
  }
  for (let i = xs.length - 1; i >= 0; i--) {
    if (!(xs[i] > 0) || !(lo[i] > 0) || !(hi[i] > 0)) continue;
    b += "L" + sx(xs[i]).toFixed(1) + "," + sy(lo[i]).toFixed(1);
  }
  return a ? a + b + "Z" : "";
}

/** Points of the standards with replicates of one level placed side by side. */
function placedPoints(curve) {
  const byLevel = new Map();
  for (const p of curve.points ?? []) {
    if (!byLevel.has(p.level)) byLevel.set(p.level, []);
    byLevel.get(p.level).push(p);
  }
  const out = [];
  for (const list of byLevel.values()) {
    list.sort((a, b) => (a.well < b.well ? -1 : 1));
    list.forEach((p, k) => out.push({ ...p, dx: (k - (list.length - 1) / 2) * 7 }));
  }
  return out;
}

/** Concentration at which the drawn curve reaches a signal (log-linear interpolation on its grid), or null. */
export function invertGrid(grid, sig) {
  if (!grid || !(sig > 0)) return null;
  const xs = grid.x, ys = grid.y;
  for (let i = 1; i < xs.length; i++) {
    const a = ys[i - 1], b = ys[i];
    if (!(a > 0 && b > 0 && xs[i - 1] > 0)) continue;
    if ((a - sig) * (b - sig) <= 0 && a !== b) {
      const t = (Math.log10(sig) - Math.log10(a)) / (Math.log10(b) - Math.log10(a));
      return 10 ** (Math.log10(xs[i - 1]) + t * (Math.log10(xs[i]) - Math.log10(xs[i - 1])));
    }
  }
  return null;
}

/** Read-off path from a signal across to the curve and down to the concentration. */
function ReadOff({ sig, conc, sx, sy, x0, x1, y0, y1, unit, status, compact = false, animate = true, grid, bound }) {
  if (!(sig > 0) || status === "identity uncertain") return null;
  const y = Math.min(Math.max(sy(sig), y0), y1);
  // a censored value is not reported as a number, but the path still shows where the curve is met
  const censored = !(conc > 0 && Number.isFinite(conc));
  const reach = censored ? invertGrid(grid, sig) : conc;
  const finite = reach > 0 && Number.isFinite(reach);
  const xc = finite ? Math.min(Math.max(sx(reach), x0), x1) : x0;
  const lenA = Math.max(1, x1 - xc), lenB = Math.max(1, y1 - y);
  const anim = animate && !reducedMotion();
  const key = `${sig}|${conc}`;
  return html`<g key=${key} pointer-events="none">
    <path class=${"readoff-sig" + (anim ? " draw" : "")} style=${`--len:${lenA}`} d=${`M${x1},${y}H${xc}`} />
    ${finite ? html`<path class=${"readoff-conc" + (anim ? " draw second" : "") + (censored ? " censored" : "")} style=${`--len:${lenB}`} d=${`M${xc},${y}V${y1}`} />
      <circle class="readoff-dot" cx=${xc} cy=${y} r=${compact ? 3 : 4} />` : null}
    ${compact ? null : (() => {
      const sigTxt = num(sig);
      const above = status === "above ULOQ";
      const concTxt = !censored ? `${num(conc)} ${unit}` : bound != null ? `${above ? ">" : "<"} ${num(bound)} ${unit}` : (status ? T.concStatus[status] ?? status : "");
      const cw = concTxt.length * 7.4 + 8;
      const cRight = xc + 6 + cw > x1 - 2;
      const sy0 = y - 7 < y0 + 12 ? y + 17 : y - 7;
      return html`
      <text class="readoff-val-sig" x=${x1 - 14} y=${sy0} text-anchor="end">${sigTxt}</text>
      ${finite ? html`<text class="readoff-val-conc" x=${cRight ? xc - 6 : xc + 6} y=${y1 - 10} text-anchor=${cRight ? "end" : "start"}>${concTxt}</text>`
        : html`<text class="readoff-val-conc" x=${x0 + 6} y=${sy0}>${concTxt}</text>`}`;
    })()}
  </g>`;
}

/**
 * Curve plot. `samples`: [{well, signal, conc, status}] for rugs; `active`: well whose read-off is drawn;
 * `onPoint(well)`: click on a standard; `onHover(well|null)`.
 */
export function CurvePlot({
  curve, axes, unit, chanRep, samples = [], active, onPoint, onHover, selectedStd, decideWells = [], small = false,
  domain, showX = true, showY = true, mini = false, without = null, proposed = null,
}) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const dom = domain ?? curveDomain(curve, axes);
  // margins, points and lines grow with the type (1rem is 16 px at the smallest size)
  const k = Math.max(1, remPx() / 16);
  const ptScale = mini ? 1 : k;
  const blankW = small || mini ? 0 : Math.round(40 * k), gapW = small || mini ? 0 : Math.round(14 * k);
  const m = mini ? { l: 4, r: 4, t: 4, b: 4 } : small ? { l: Math.round(8 * k + 3.4 * 0.8125 * remPx() + 2), r: 10, t: 6, b: showX ? Math.round(8 * k + 1.35 * 0.8125 * remPx() + 5) : 8 } : { l: Math.round(66 * k), r: 16, t: Math.round(34 * k), b: Math.max(Math.round(54 * k), axisRoom(34)) };
  const x0 = m.l + blankW + gapW, x1 = Math.max(x0 + 10, w - m.r);
  const y0 = m.t, y1 = Math.max(y0 + 10, h - m.b);
  const sx = log(dom.x[0], dom.x[1], x0, x1);
  const sy = log(dom.y[0], dom.y[1], y1, y0);
  const lim = curve?.limits ?? {};
  const pts = useMemo(() => (curve ? placedPoints(curve) : []), [curve]);
  const decide = new Set(decideWells);
  if (!curve) return html`<div class="plot" ref=${box} style="height:100%"><div class="center-note"><p>${T.curves.noCurve}</p></div></div>`;
  const g = curve.grid ?? { x: [], y: [], lo: [], hi: [] };
  const bx = m.l + blankW / 2;
  const act = active ? samples.find((s) => s.well === active) ?? pts.find((p) => p.well === active) : null;
  const clampX = (x, txt) => Math.min(Math.max(x, x0 + txt.length * 3.6), x1 - txt.length * 3.6);

  // limit labels, staggered when they would touch
  const limits = [["lod", lim.lod], ["lloq", lim.lloq], ["uloq", lim.uloq]].filter(([, v]) => v > 0 && Number.isFinite(v));
  const labelRows = [];
  let lastX = -1e9, row = 0;
  for (const [k, v] of limits.sort((a, b) => a[1] - b[1])) {
    const x = sx(v);
    row = x - lastX < 92 ? (row + 1) % 2 : 0;
    labelRows.push([k, v, x, row]);
    lastX = x;
  }

  return html`<div class="plot" ref=${box} style="height:100%" onPointerLeave=${() => onHover && onHover(null)}>
    <svg width=${w} height=${h} role="img" aria-label=${T.ui.curveLabel(curve.bead)}>
      ${w > 0 ? html`
      ${lim.lloq > 0 && lim.uloq > 0 ? html`<rect class="range-shade" x=${sx(lim.lloq)} y=${y0} width=${Math.max(0, sx(lim.uloq) - sx(lim.lloq))} height=${y1 - y0}><title>${T.curves.rangeShade}</title></rect>` : null}
      ${!mini ? html`<${Axis} scale=${sx} orient="bottom" at=${y1} title=${small ? "" : T.concentrationAxis(unit)} labels="numbers" gridTo=${y0} tickLabels=${showX} />` : null}
      ${!mini ? html`<${Axis} scale=${sy} orient="left" at=${m.l} title=${small ? "" : T.signalAxis(chanRep)} gridTo=${x1} tickLabels=${showY} />` : null}
      ${!small && !mini ? html`
        <line class="axis-break" x1=${m.l + blankW + 3} x2=${m.l + blankW + 9} y1=${y1 + 4} y2=${y1 - 4} />
        <line class="axis-break" x1=${m.l + blankW + 7} x2=${m.l + blankW + 13} y1=${y1 + 4} y2=${y1 - 4} />
        <text x=${bx} y=${y1 + 8} text-anchor="middle" dominant-baseline="hanging">${T.curves.blank}</text>
        ${labelRows.map(([k, v, x, r]) => html`<g>
          <line class="ref-line" x1=${x} x2=${x} y1=${y0 - 2 - r * 14} y2=${y1} />
          <text class="ref-label" x=${clampX(x, `${T.curves.limitsNames[k]} ${num(v)}`)} y=${y0 - 8 - r * 14} text-anchor="middle"><tspan font-weight="650">${T.curves.limitsNames[k]}</tspan> ${num(v)}</text>
          <title>${T.curves.limitsLong[k]}: ${num(v)} ${unit}</title>
        </g>`)}` : null}
      ${g.lo?.length ? html`<path class="curve-band" d=${bandPath(g.x, g.lo, g.hi, sx, sy)} />` : null}
      ${without?.grid?.x?.length ? (() => {
        const gx = without.grid.x, gy = without.grid.y;
        let k = gx.length - 1;
        while (k > 0 && !(gx[k] > 0 && gy[k] > 0 && sx(gx[k]) <= x1 - 4)) k--;
        return html`<path class="curve-without" d=${linePath(gx, gy, sx, sy)}><title>${T.curves.without(without.well)}</title></path>
          ${!small && !mini ? html`<text class="without-label" x=${sx(gx[Math.floor(k * 0.72)]) + 8} y=${sy(gy[Math.floor(k * 0.72)]) + 16}>${T.curves.without(without.well)}</text>` : null}`;
      })() : null}
      ${curve.with_all_points?.grid ? (() => {
        const ga = curve.with_all_points.grid; const k = Math.floor(ga.x.length * 0.3);
        const outW = (curve.points ?? []).filter((p) => !p.used && p.nominal > 0).map((p) => p.well).join(", ");
        return html`<path class="curve-all" d=${linePath(ga.x, ga.y, sx, sy)}><title>${T.curves.withAll}</title></path>
          ${!small && !mini && ga.x[k] > 0 && ga.y[k] > 0 ? html`<text class="without-label" x=${sx(ga.x[k]) - 8} y=${sy(ga.y[k]) - 10} text-anchor="end">${T.curves.withW(outW)}</text>` : null}`;
      })() : null}
      ${proposed?.x?.length ? html`<path class="proposal-curve" d=${linePath(proposed.x, proposed.y, sx, sy)}><title>${T.curves.proposed}</title></path>` : null}
      <path class="curve-line draw" pathLength="1" d=${linePath(g.x, g.y, sx, sy)} style=${mini ? "stroke-width:1.5" : ""} />
      ${samples.filter((s) => s.signal > 0).map((s) => html`<line class="tick-sig" x1=${x1 - (mini ? 4 : 7)} x2=${x1} y1=${sy(s.signal)} y2=${sy(s.signal)} opacity=${act && act.well === s.well ? 1 : 0.55} />`)}
      ${samples.filter((s) => s.conc > 0 && Number.isFinite(s.conc)).map((s) => html`<line class="tick-conc" x1=${sx(s.conc)} x2=${sx(s.conc)} y1=${y1 - (mini ? 4 : 7)} y2=${y1} opacity=${act && act.well === s.well ? 1 : 0.55} />`)}
      ${act && !small ? html`<${ReadOff} sig=${act.signal} conc=${act.conc ?? act.back} sx=${sx} sy=${sy} x0=${x0} x1=${x1} y0=${y0} y1=${y1} unit=${unit} status=${act.status} compact=${mini} animate=${!mini} grid=${g} bound=${act.bound} />` : null}
      ${pts.map((p) => {
        const isBlank = !(p.nominal > 0);
        if (isBlank && (small || mini)) return null;
        const cx = (isBlank ? bx : sx(p.nominal)) + (mini ? 0 : p.dx);
        const cy = sy(p.signal);
        const r = (mini ? 2 : small ? 2.75 : 4.5) * ptScale;
        const selp = selectedStd === p.well;
        return html`<g>
          <circle class=${"std-pt" + (p.used ? "" : " out")} cx=${cx} cy=${cy} r=${r} />
          ${selp ? html`<circle class="std-sel" cx=${cx} cy=${cy} r=${r + 4} />` : null}
          ${decide.has(p.well) && !small && !mini ? html`<g pointer-events="none">
            <circle class="pending-ring" cx=${cx} cy=${cy} r=${r + 5} />
            <text class="pending-label" x=${cx + r + 9} y=${cy + 4}>${p.well}</text>
          </g>` : null}
          ${!small && !mini ? html`<circle class="std-hit" cx=${cx} cy=${cy} r="11" tabindex="0" role="button"
            aria-label=${T.ui.stdPoint(p.well, p.level, num(p.signal), p.used)}
            onClick=${() => onPoint && onPoint(p.well)} onKeyDown=${(e) => { if (e.key === "Enter") onPoint && onPoint(p.well); }}
            onPointerEnter=${() => onHover && onHover(p.well)} />` : null}
        </g>`;
      })}
      ${!small && !mini ? samples.filter((s) => s.signal > 0).map((s) => html`<rect x=${x1 - 14} y=${sy(s.signal) - 3} width="16" height="6" fill="transparent"
          onPointerEnter=${() => onHover && onHover(s.well)} style="cursor:pointer"><title>${s.well}: ${num(s.signal)}</title></rect>`) : null}
      ` : null}
    </svg>
  </div>`;
}
