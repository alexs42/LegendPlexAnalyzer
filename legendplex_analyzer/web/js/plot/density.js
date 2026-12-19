// Scatter of events as dots shaded by local density, drawn on a canvas at device resolution.
import { densityLUT, parseColor, token } from "../color.js";

/**
 * Draw events. `x`, `y` are typed arrays of data values; `sx`, `sy` map data to CSS pixels.
 * `inside(i)` (optional) tells whether event i lies in a gate: gated events are shaded by density on the blue-grey
 * scatter ramp. Events outside the gates are drawn in a clear mid slate (`--dot-out`), so that beads lying away from
 * their oval stand out; only debris (`debris(i)`, small events near the origin) stays in the faint neutral.
 * `highlight` (optional): {test(i) -> bool, color} draws matching events on top in that colour.
 */
export function drawDensity(canvas, { x, y, n, sx, sy, width, height, mode, inside, highlight, dot = 1.5, binPx = 3, dim = false, debris = null }) {
  const dpr = window.devicePixelRatio || 1;
  const W = Math.max(1, Math.round(width * dpr)), H = Math.max(1, Math.round(height * dpr));
  if (canvas.width !== W || canvas.height !== H) {
    canvas.width = W;
    canvas.height = H;
  }
  const ctx = canvas.getContext("2d");
  const img = ctx.createImageData(W, H);
  const buf = new Uint32Array(img.data.buffer);
  if (!n) {
    ctx.putImageData(img, 0, 0);
    return;
  }
  const bin = Math.max(1, Math.round(binPx * dpr));
  const gw = Math.ceil(W / bin) + 2, gh = Math.ceil(H / bin) + 2;
  const grid = new Float32Array(gw * gh);
  const px = new Int32Array(n), py = new Int32Array(n);
  const isIn = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const a = Math.round(sx(x[i]) * dpr), b = Math.round(sy(y[i]) * dpr);
    px[i] = a;
    py[i] = b;
    isIn[i] = !inside || inside(i) ? 1 : 0;
    if (!isIn[i] || a < 0 || b < 0 || a >= W || b >= H) continue;
    grid[(((b / bin) | 0) + 1) * gw + ((a / bin) | 0) + 1] += 1;
  }
  const tmp = new Float32Array(gw * gh);
  for (let pass = 0; pass < 2; pass++) {
    for (let j = 1; j < gh - 1; j++) for (let i = 1; i < gw - 1; i++) {
      const k = j * gw + i;
      tmp[k] = (grid[k - 1] + grid[k] + grid[k + 1]) / 3;
    }
    for (let j = 1; j < gh - 1; j++) for (let i = 1; i < gw - 1; i++) {
      const k = j * gw + i;
      grid[k] = (tmp[k - gw] + tmp[k] + tmp[k + gw]) / 3;
    }
  }
  let max = 0;
  for (let k = 0; k < grid.length; k++) if (grid[k] > max) max = grid[k];
  const lmax = Math.log1p(max) || 1;
  const lut = densityLUT(mode);
  const out = parseColor(token("--slate-out"));
  const outPacked = ((255 << 24) | (out[2] << 16) | (out[1] << 8) | out[0]) >>> 0;
  const bead = parseColor(token("--dot-out") || token("--slate-out"));
  const beadPacked = ((255 << 24) | (bead[2] << 16) | (bead[1] << 8) | bead[0]) >>> 0;
  const size = Math.max(1, Math.round(dot * dpr));
  const hl = highlight ? parseColor(highlight.color) : null;
  const hlPacked = hl ? ((255 << 24) | (hl[2] << 16) | (hl[1] << 8) | hl[0]) >>> 0 : 0;
  const put = (i, c) => {
    const a = px[i], b = py[i];
    for (let dy = 0; dy < size; dy++) {
      const yy = b + dy;
      if (yy < 0 || yy >= H) continue;
      const row = yy * W;
      for (let dx = 0; dx < size; dx++) {
        const xx = a + dx;
        if (xx < 0 || xx >= W) continue;
        buf[row + xx] = c;
      }
    }
  };
  const lit = [];
  // excluded events first: debris in the faint neutral, then bead-like events in the clear slate above it
  const beadLike = [];
  for (let i = 0; i < n; i++) {
    if (isIn[i]) continue;
    if (hl && highlight.test(i)) { lit.push(i); continue; }
    if (debris && !debris(i)) { beadLike.push(i); continue; }
    put(i, debris ? outPacked : beadPacked);
  }
  for (const i of beadLike) put(i, beadPacked);
  // gated events by density, sparse first so that dense cores stay on top
  const order = [];
  for (let i = 0; i < n; i++) {
    if (!isIn[i]) continue;
    if (hl && highlight.test(i)) { lit.push(i); continue; }
    const a = px[i], b = py[i];
    if (a < -size || b < -size || a >= W || b >= H) continue;
    const g = grid[(((Math.max(0, b) / bin) | 0) + 1) * gw + ((Math.max(0, a) / bin) | 0) + 1];
    order.push(Math.min(255, Math.round((Math.log1p(g) / lmax) * 255)) * 1048576 + i);
  }
  order.sort((p, q) => p - q);
  for (const v of order) {
    const i = v % 1048576;
    let c = lut[Math.floor(v / 1048576)];
    if (dim) c = ((150 << 24) | (c & 0x00ffffff)) >>> 0;
    put(i, c);
  }
  for (const i of lit) put(i, hlPacked);
  ctx.putImageData(img, 0, 0);
}

/** Draw events as dots of given packed colours (used by the classification-against-reporter ladder). */
export function drawDots(canvas, { n, sx, sy, x, y, width, height, color, dot = 1.5 }) {
  const dpr = window.devicePixelRatio || 1;
  const W = Math.max(1, Math.round(width * dpr)), H = Math.max(1, Math.round(height * dpr));
  if (canvas.width !== W || canvas.height !== H) {
    canvas.width = W;
    canvas.height = H;
  }
  const ctx = canvas.getContext("2d");
  const img = ctx.createImageData(W, H);
  const buf = new Uint32Array(img.data.buffer);
  const size = Math.max(1, Math.round(dot * dpr));
  const order = [];
  for (let i = 0; i < n; i++) {
    const c = color(i);
    if (c) order.push([i, c]);
  }
  // faint (background) colours first
  order.sort((p, q) => (p[1] >>> 24) - (q[1] >>> 24));
  for (const [i, c] of order) {
    const a = Math.round(sx(x[i]) * dpr), b = Math.round(sy(y[i]) * dpr);
    for (let dy = 0; dy < size; dy++) {
      const yy = b + dy;
      if (yy < 0 || yy >= H) continue;
      for (let dx = 0; dx < size; dx++) {
        const xx = a + dx;
        if (xx < 0 || xx >= W) continue;
        buf[yy * W + xx] = c;
      }
    }
  }
  ctx.putImageData(img, 0, 0);
}

export function pack(rgb, a = 255) {
  return ((a << 24) | (rgb[2] << 16) | (rgb[1] << 8) | rgb[0]) >>> 0;
}

/**
 * Debris: events smaller in forward scatter than half the left edge of the smallest bead oval. What lies beyond is
 * bead-like, inside an oval or not.
 */
export function debrisTest(ev, gates) {
  const gs = Object.values(gates || {}).filter(Boolean);
  if (!ev || !gs.length) return null;
  const edge = Math.min(...gs.map((g) => g.cx - Math.max(Math.abs(g.rx || 0), Math.abs(g.ry || 0))));
  if (!Number.isFinite(edge) || edge <= 0) return null;
  const thr = edge * 0.5;
  return (i) => ev.fsc[i] < thr;
}
