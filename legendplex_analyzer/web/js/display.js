// Text size of the whole application: the root size grows with the window, and the operator can make it smaller or
// larger (A-, A, A+). Everything is set in rem, plots included, so that one number scales the page.
import { signal } from "./lib.js";

export const SCALES = { s: 0.875, m: 1, l: 1.15 };
export const textScale = signal("m");

export function applyTextScale(k) {
  let key = k;
  if (!key) { try { key = localStorage.getItem("lpa-text") || "m"; } catch (e) { key = "m"; } }
  if (!SCALES[key]) key = "m";
  document.documentElement.style.setProperty("--text-scale", String(SCALES[key]));
  try { localStorage.setItem("lpa-text", key); } catch (e) { /* storage may be unavailable */ }
  textScale.value = key;
}

/** The size of 1rem in pixels now, for plots drawn on canvas or in SVG coordinates. */
export function remPx() {
  textScale.value; // plots that measure in rem render again when the text size changes
  return parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
}

/**
 * Room below (or beside) an axis for its title at the given offset (given for 1rem = 16 px): the offset grown with
 * the type, the height of the title's glyphs and a small margin.
 */
export function axisRoom(offset) {
  const r = remPx();
  return Math.round(offset * Math.max(1, r / 16) + 1.35 * 0.8125 * r + 4);
}
