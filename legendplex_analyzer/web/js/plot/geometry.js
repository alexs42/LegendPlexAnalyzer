// Geometry of the size gates. An oval is {cx, cy, rx, ry, angle} in data units of the two scatter channels.
// The same formula selects events here and in the engine, so the outline drawn is the outline that counts.

/** Unit of `angle` in the session: the engine stores degrees, measured from the forward-scatter axis. */
const RAD = Math.PI / 180;

export function contains(g, x, y) {
  const a = g.angle * RAD, c = Math.cos(a), s = Math.sin(a);
  const dx = x - g.cx, dy = y - g.cy;
  const u = (dx * c + dy * s) / g.rx, v = (-dx * s + dy * c) / g.ry;
  return u * u + v * v <= 1;
}

/** A predicate specialised for speed when testing many events. */
export function containsFn(g) {
  const a = g.angle * RAD, c = Math.cos(a), s = Math.sin(a);
  const irx = 1 / g.rx, iry = 1 / g.ry, cx = g.cx, cy = g.cy;
  return (x, y) => {
    const dx = x - cx, dy = y - cy;
    const u = (dx * c + dy * s) * irx, v = (-dx * s + dy * c) * iry;
    return u * u + v * v <= 1;
  };
}

/** SVG path of the oval, sampled in data space and mapped to pixels. */
export function ellipsePath(g, sx, sy, steps = 120) {
  const a = g.angle * RAD, c = Math.cos(a), s = Math.sin(a);
  let d = "";
  for (let i = 0; i <= steps; i++) {
    const t = (i / steps) * 2 * Math.PI;
    const ex = g.rx * Math.cos(t), ey = g.ry * Math.sin(t);
    const x = g.cx + ex * c - ey * s, y = g.cy + ex * s + ey * c;
    d += (i ? "L" : "M") + sx(x).toFixed(1) + "," + sy(y).toFixed(1);
  }
  return d + "Z";
}

/** Handle positions in data units: centre, the two ends of the first axis, the two ends of the second axis. */
export function handles(g) {
  const a = g.angle * RAD, c = Math.cos(a), s = Math.sin(a);
  return {
    centre: [g.cx, g.cy],
    u1: [g.cx + g.rx * c, g.cy + g.rx * s],
    u2: [g.cx - g.rx * c, g.cy - g.rx * s],
    v1: [g.cx - g.ry * s, g.cy + g.ry * c],
    v2: [g.cx + g.ry * s, g.cy - g.ry * c],
  };
}

/** New oval after dragging handle `h` to data point (x, y), starting from oval `g0` and pointer start (x0, y0). */
export function dragTo(g0, h, x, y, x0, y0) {
  if (h === "centre") return { ...g0, cx: g0.cx + (x - x0), cy: g0.cy + (y - y0) };
  if (h === "u1" || h === "u2") {
    const sgn = h === "u1" ? 1 : -1;
    const dx = (x - g0.cx) * sgn, dy = (y - g0.cy) * sgn;
    const rx = Math.max(Math.hypot(dx, dy), g0.ry * 0.15);
    return { ...g0, rx, angle: Math.atan2(dy, dx) / RAD };
  }
  const a = g0.angle * RAD;
  const ry = Math.abs(-(x - g0.cx) * Math.sin(a) + (y - g0.cy) * Math.cos(a));
  return { ...g0, ry: Math.max(ry, g0.rx * 0.15) };
}

export function round(g) {
  const r = (v) => Math.round(v * 10) / 10;
  return { cx: r(g.cx), cy: r(g.cy), rx: r(g.rx), ry: r(g.ry), angle: Math.round(g.angle * 100) / 100 };
}
