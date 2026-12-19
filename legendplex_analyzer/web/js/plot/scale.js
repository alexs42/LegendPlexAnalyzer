// Scales map data values to pixels. Logarithmic scales take their domain in log10 units.

function niceStep(span, count) {
  const raw = span / Math.max(1, count);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const f = raw / mag;
  return (f >= 7.5 ? 10 : f >= 3.5 ? 5 : f >= 1.5 ? 2 : 1) * mag;
}

export function linear(d0, d1, r0, r1, { clamp = false } = {}) {
  const k = (r1 - r0) / (d1 - d0 || 1);
  const f = (v) => {
    let p = r0 + (v - d0) * k;
    if (clamp) p = Math.min(Math.max(p, Math.min(r0, r1)), Math.max(r0, r1));
    return p;
  };
  f.invert = (p) => d0 + (p - r0) / k;
  f.domain = [d0, d1];
  f.range = [r0, r1];
  f.kind = "linear";
  f.ticks = (count = 5) => {
    const step = niceStep(d1 - d0, count);
    const out = [];
    for (let v = Math.ceil(d0 / step) * step; v <= d1 + step * 1e-9; v += step) out.push({ v: Math.abs(v) < step * 1e-9 ? 0 : v, major: true });
    return out;
  };
  return f;
}

/** Logarithmic scale; l0 and l1 are log10 of the domain ends. Values at or below zero sit on the lower edge. */
export function log(l0, l1, r0, r1, { clamp = true } = {}) {
  const k = (r1 - r0) / (l1 - l0 || 1);
  const lo = Math.min(r0, r1), hi = Math.max(r0, r1);
  const f = (v) => {
    let p = v > 0 ? r0 + (Math.log10(v) - l0) * k : r0;
    if (clamp) p = Math.min(Math.max(p, lo), hi);
    return p;
  };
  f.lg = (lv) => r0 + (lv - l0) * k; // from a log10 value
  f.invert = (p) => 10 ** (l0 + (p - r0) / k);
  f.domain = [10 ** l0, 10 ** l1];
  f.ldomain = [l0, l1];
  f.range = [r0, r1];
  f.kind = "log";
  f.ticks = () => {
    const out = [];
    for (let e = Math.floor(l0); e <= Math.ceil(l1); e++) {
      for (let m = 1; m <= 9; m++) {
        const lv = e + Math.log10(m);
        if (lv < l0 - 1e-9 || lv > l1 + 1e-9) continue;
        out.push({ v: 10 ** lv, e, major: m === 1 });
      }
    }
    return out;
  };
  return f;
}
