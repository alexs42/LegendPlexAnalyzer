// Linked brushing: a range on the classification axis (drawn on a histogram) or a lasso on the scatter plot.
// Both select events; every plot of the well highlights the same events.
import { containsFn } from "./plot/geometry.js";

/** Is the point inside the polygon (data coordinates)? */
export function inPolygon(poly, x, y) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi || 1e-12) + xi) c = !c;
  }
  return c;
}

/** Predicate over event indices for the current brush, or null when nothing is brushed. */
export function brushTest(brush, ev, gates) {
  if (!brush || !ev) return null;
  if (brush.kind === "lasso") {
    const p = brush.poly;
    return (i) => inPolygon(p, ev.fsc[i], ev.ssc[i]);
  }
  const g = gates?.[brush.size];
  if (!g) return null;
  const f = containsFn(g);
  return (i) => ev.cls[i] >= brush.lo && ev.cls[i] <= brush.hi && f(ev.fsc[i], ev.ssc[i]);
}
