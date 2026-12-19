// Histograms on logarithmic axes and the paths that draw them.

/** Counts of log10(values) in `bins` equal bins between l0 and l1; `keep(i)` selects events. */
export function histLog(values, n, l0, l1, bins, keep, skipOutside = false) {
  const out = new Float32Array(bins);
  const k = bins / (l1 - l0);
  for (let i = 0; i < n; i++) {
    if (keep && !keep(i)) continue;
    const v = values[i];
    if (!(v > 0)) { if (!skipOutside) out[0] += 1; continue; }
    const lv = Math.log10(v);
    if (skipOutside && (lv < l0 || lv > l1)) continue;
    let b = Math.floor((lv - l0) * k);
    if (b < 0) b = 0;
    if (b >= bins) b = bins - 1;
    out[b] += 1;
  }
  return out;
}

/** Light smoothing so that a histogram of a few hundred beads reads as a distribution, not as noise. */
export function smooth(h, passes = 1) {
  let a = h;
  for (let p = 0; p < passes; p++) {
    const b = new Float32Array(a.length);
    for (let i = 0; i < a.length; i++) {
      const l = a[Math.max(0, i - 1)], r = a[Math.min(a.length - 1, i + 1)];
      b[i] = 0.25 * l + 0.5 * a[i] + 0.25 * r;
    }
    a = b;
  }
  return a;
}

export function maxOf(h) {
  let m = 0;
  for (const v of h) if (v > m) m = v;
  return m;
}

/**
 * Area path of a histogram. `pos(i)` gives the pixel position of bin edge i along the value axis, `val(c)` the
 * pixel position of a count along the count axis. `vertical` draws the value axis vertically (a marginal).
 */
export function histPath(h, pos, val, vertical = false, closed = true) {
  const pts = [];
  for (let i = 0; i < h.length; i++) {
    const p = (pos(i) + pos(i + 1)) / 2;
    pts.push(vertical ? [val(h[i]), p] : [p, val(h[i])]);
  }
  const base = val(0);
  let d = "";
  if (closed) d += vertical ? `M${base},${pos(0)}` : `M${pos(0)},${base}`;
  pts.forEach(([x, y], i) => { d += (i || closed ? "L" : "M") + x.toFixed(1) + "," + y.toFixed(1); });
  if (closed) d += vertical ? `L${base},${pos(h.length)}Z` : `L${pos(h.length)},${base}Z`;
  return d;
}

/** The engine's reporter scale: about log10 of the value well above the cofactor `w`, linear near zero. */
export const toReporterScale = (v, w = 1) => Math.log10(w) + Math.asinh(v / (2 * w)) / Math.LN10;
export const fromReporterScale = (t, w = 1) => 2 * w * Math.sinh((t - Math.log10(w)) * Math.LN10);

/**
 * Range of reporter values of the beads behind a reported signal, given the reporter values of the same beads
 * (`vals`) and the engine's row of the signals table (`choice`, `basis`, `n_used`, `median_all`). The default
 * signal is the median of the main population: the beads within 3.2-fold of the median of all beads, on the
 * engine's reporter scale. An operator's choice of the lower or upper group of a split well takes the lowest or
 * highest `n_used` values. Returns [lo, hi] or null.
 */
export function usedRange(vals, row, w = 1) {
  const n = vals?.length ?? 0;
  if (!row || !n) return null;
  const sv = Float64Array.from(vals).sort();
  const nu = Math.max(1, Math.min(n, row.n_used ?? n));
  const basis = row.basis || "";
  if (row.choice === "lower") return [sv[0], sv[nu - 1]];
  if (row.choice === "upper") return [sv[n - nu], sv[n - 1]];
  if (row.choice === "all" || basis.startsWith("median of all") || basis.startsWith("geometric mean")) return [sv[0], sv[n - 1]];
  if (basis.startsWith("trimmed mean")) { const g = Math.floor(0.1 * n); return [sv[g], sv[Math.max(g, n - g - 1)]]; }
  const med = row.median_all ?? sv[n >> 1];
  const t = toReporterScale(med, w), d = Math.log10(3.2);
  return [fromReporterScale(t - d, w), fromReporterScale(t + d, w)];
}
