// One axis component for every plot: hairline rule, ticks, labels in 12 px, a title in plain words.
import { html } from "../lib.js";
import { compact, num, int } from "../format.js";
import { remPx } from "../display.js";

/** Label of a decade tick: 10 with a raised exponent, drawn with a tspan so no special glyphs are needed. */
function Decade({ e, x, y, anchor, baseline }) {
  const k = Math.max(1, remPx() / 16);
  return html`<text x=${x} y=${y} text-anchor=${anchor} dominant-baseline=${baseline}>10<tspan dy=${Math.round(-5 * k)} class="exp">${e < 0 ? "−" + -e : e}</tspan></text>`;
}

/**
 * Axis. orient: bottom | left | right | top. `at` is the pixel position of the axis line across its direction.
 * `labels`: "decades" (10^n), "numbers" (1, 10, 100, 1,000), "compact" (200K), or a function.
 */
export function Axis({ scale, orient = "bottom", at = 0, title = "", labels, count = 5, gridTo = null, tickLabels = true, titleOffset }) {
  // distances from the axis grow with the type; offsets are given for 1rem = 16 px
  const k = Math.max(1, remPx() / 16);
  const horiz = orient === "bottom" || orient === "top";
  const sign = orient === "bottom" || orient === "right" ? 1 : -1;
  const [r0, r1] = scale.range;
  const ticks = scale.ticks(count);
  // a logarithmic axis that spans less than two decades is labelled with plain numbers at 1, 2 and 5
  let fewDecades = labels === "compact125";
  if (labels === "compact125") for (const t of ticks) { const m = Math.round(t.v / 10 ** t.e); if (m === 2 || m === 5) t.major = true; }
  if (scale.kind === "log" && typeof labels !== "function" && labels !== "compact125") {
    const inRange = ticks.filter((t) => t.major && scale(t.v) >= Math.min(...scale.range) - 0.5 && scale(t.v) <= Math.max(...scale.range) + 0.5);
    if (inRange.length < 2) {
      fewDecades = true;
      for (const t of ticks) {
        const m = Math.round(t.v / 10 ** t.e);
        if (m === 2 || m === 5) t.major = true;
      }
    }
  }
  // one number format per axis: plain numbers without trailing zeros (0.1, 1, 10, 1,000), or, when the axis
  // reaches 100,000, compact numbers throughout (1, 10, 1K, 100K)
  const bigAxis = ticks.some((t) => t.major && Math.abs(t.v) >= 1e5);
  const plain = (v) => (Math.abs(v) >= 1 ? int(v) : String(Number(v.toPrecision(3))).replace("-", "−"));
  const fmt = typeof labels === "function" ? labels : labels === "compact" || (fewDecades && labels !== "numbers") ? compact
    : (v) => (bigAxis ? compact(v) : Number.isInteger(Math.round(v * 1e6) / 1e6) || Math.abs(v) < 1 ? plain(v) : num(v));
  const out = [];
  const grid = [];
  // thin the labels when neighbouring labels would touch (horizontal and vertical axes)
  let every = 1;
  if (tickLabels) {
    const majors = ticks.filter((t) => t.major && scale(t.v) >= Math.min(r0, r1) - 0.5 && scale(t.v) <= Math.max(r0, r1) + 0.5);
    if (majors.length > 1) {
      let minGap = Infinity;
      for (let i = 1; i < majors.length; i++) minGap = Math.min(minGap, Math.abs(scale(majors[i].v) - scale(majors[i - 1].v)));
      if (horiz) {
        const widest = Math.max(...majors.map((t) => (scale.kind === "log" && labels !== "numbers" && typeof labels !== "function" && !fewDecades ? 4 : fmt(t.v).length) * 7.2 * k + 8));
        every = Math.max(1, Math.ceil(widest / Math.max(1, minGap)));
      } else {
        const hasExp = scale.kind === "log" && labels !== "numbers" && typeof labels !== "function" && !fewDecades;
        const minH = remPx() * 0.8125 * (hasExp ? 1.65 : 1.38);
        every = Math.max(1, Math.ceil(minH / Math.max(1, minGap)));
      }
    }
  }
  let majorIndex = -1;
  for (const t of ticks) {
    const p = scale(t.v);
    if (p < Math.min(r0, r1) - 0.5 || p > Math.max(r0, r1) + 0.5) continue;
    const len = t.major ? 5 : 3;
    if (horiz) out.push(html`<line class="tick" x1=${p} x2=${p} y1=${at} y2=${at + sign * len} />`);
    else out.push(html`<line class="tick" y1=${p} y2=${p} x1=${at} x2=${at + sign * len} />`);
    if (gridTo !== null && t.major) {
      grid.push(horiz ? html`<line class="grid" x1=${p} x2=${p} y1=${at} y2=${gridTo} />` : html`<line class="grid" y1=${p} y2=${p} x1=${at} x2=${gridTo} />`);
    }
    if (!t.major || !tickLabels) continue;
    majorIndex++;
    if (majorIndex % every) continue;
    if (horiz) {
      const y = at + sign * Math.round(8 * k);
      const base = sign > 0 ? "hanging" : "auto";
      out.push(scale.kind === "log" && labels !== "numbers" && typeof labels !== "function" && !fewDecades
        ? html`<${Decade} e=${t.e} x=${p} y=${y} anchor="middle" baseline=${base} />`
        : html`<text x=${p} y=${y} text-anchor="middle" dominant-baseline=${base}>${fmt(t.v)}</text>`);
    } else {
      const x = at + sign * Math.round(8 * k);
      const anchor = sign > 0 ? "start" : "end";
      // a label at the very top of a low plot is kept below the edge of the drawing
      const fsT = remPx() * 0.8125;
      const py = Math.max(p, 0.7 * fsT + 1);
      out.push(scale.kind === "log" && labels !== "numbers" && typeof labels !== "function" && !fewDecades
        ? html`<${Decade} e=${t.e} x=${x} y=${py} anchor=${anchor} baseline="middle" />`
        : html`<text x=${x} y=${py} text-anchor=${anchor} dominant-baseline="middle">${fmt(t.v)}</text>`);
    }
  }
  const mid = (r0 + r1) / 2;
  let titleEl = null;
  if (title) {
    if (horiz) {
      const off = Math.round((titleOffset ?? (tickLabels ? 34 : 14)) * k);
      const fs = remPx() * 0.8125, lo = Math.min(r0, r1), hi = Math.max(r0, r1);
      const est = (t) => t.length * fs * 0.52;
      if (est(title) > hi - lo) title = title.replace(/\s*\([^)]*\)\s*$/, "");
      // on an axis far shorter than even the short title, the title is left out; the panel's heading names the axis
      if (est(title) > hi - lo + 24) title = "";
      const half = est(title) / 2;
      const cx = Math.max(lo + half - 8, Math.min(mid, hi - half + 6));
      titleEl = !title ? null : html`<text class="axis-title" x=${cx} y=${at + sign * off} text-anchor="middle" dominant-baseline=${sign > 0 ? "hanging" : "auto"}>${title}</text>`;
    } else {
      const off = Math.round((titleOffset ?? (tickLabels ? 46 : 14)) * k);
      // a title turned upright reaches its full ascent to the left of its baseline: it starts at least that far in
      const fs = remPx() * 0.8125;
      const x = sign < 0 ? Math.max(at + sign * off, Math.ceil(1.08 * fs) + 2) : at + sign * off;
      // a title longer than its axis drops its part in brackets (the channel), and is cut short only if still too long
      const room = Math.abs(r1 - r0) - 4;
      const est = (t) => t.length * fs * 0.52;
      if (est(title) > room) {
        const short = title.replace(/\s*\([^)]*\)\s*$/, "");
        title = est(short) <= room ? short : short.slice(0, Math.max(3, Math.floor(room / (fs * 0.52)) - 1)) + "…";
      }
      titleEl = html`<text class="axis-title" transform=${`translate(${x},${mid}) rotate(${sign > 0 ? 90 : -90})`} text-anchor="middle" dominant-baseline="auto">${title}</text>`;
    }
  }
  return html`<g class=${"axis axis-" + orient}>
    <g class="grid-lines">${grid}</g>
    ${horiz ? html`<line class="rule" x1=${Math.min(r0, r1)} x2=${Math.max(r0, r1)} y1=${at} y2=${at} />`
      : html`<line class="rule" y1=${Math.min(r0, r1)} y2=${Math.max(r0, r1)} x1=${at} x2=${at} />`}
    ${out}${titleEl}
  </g>`;
}
