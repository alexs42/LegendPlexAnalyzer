// Colour: the identity ramp of the beads, density colour tables and access to the theme's tokens.
import { signal } from "./lib.js";

export const theme = signal(document.documentElement.dataset.theme || "light");

function oklchToRgb(L, C, h) {
  const hr = (h * Math.PI) / 180, a = C * Math.cos(hr), b = C * Math.sin(hr);
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
  const s_ = L - 0.0894841775 * a - 1.291485548 * b;
  const l = l_ ** 3, m = m_ ** 3, s = s_ ** 3;
  const lin = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
  return lin.map((x) => {
    x = Math.min(1, Math.max(0, x));
    return Math.round((x <= 0.0031308 ? 12.92 * x : 1.055 * x ** (1 / 2.4) - 0.055) * 255);
  });
}
const hex = (rgb) => "#" + rgb.map((v) => v.toString(16).padStart(2, "0")).join("");

// Identity ramp: light rose through red to dark plum, ordered by classification intensity. Light theme: validated as
// an ordinal ramp for up to eight beads per size class. Dark theme: every step at least 3.8:1 against the surface.
// The printed bead code always carries the identity; the ramp only supports it.
const ANCHORS = {
  light: [[0.785, 0.08, 4], [0.56, 0.185, 24], [0.30, 0.105, 350]],
  dark: [[0.93, 0.045, 4], [0.755, 0.15, 22], [0.585, 0.15, 352]],
};

function rampAt(mode, t) {
  const [p0, p1, p2] = ANCHORS[mode];
  const [A, B, u] = t <= 0.5 ? [p0, p1, t / 0.5] : [p1, p2, (t - 0.5) / 0.5];
  let h0 = A[2], h1 = B[2];
  if (h1 - h0 > 180) h1 -= 360;
  if (h0 - h1 > 180) h1 += 360;
  return oklchToRgb(A[0] + (B[0] - A[0]) * u, A[1] + (B[1] - A[1]) * u, (h0 + (h1 - h0) * u + 360) % 360);
}

const beadCache = new Map();
/** Colour of a bead: its step of the red ramp, by rank within its size class. */
export function beadColor(bead, mode = theme.value) {
  if (!bead) return "#888";
  const key = `${mode}|${bead.rank}|${bead.of}`;
  let c = beadCache.get(key);
  if (!c) {
    const t = bead.of <= 1 ? 0.5 : bead.rank / (bead.of - 1);
    c = hex(rampAt(mode, t));
    beadCache.set(key, c);
  }
  return c;
}
export function beadRGB(bead, mode = theme.value) {
  const t = bead.of <= 1 ? 0.5 : bead.rank / (bead.of - 1);
  return rampAt(mode, t);
}
export function identityMid(mode = theme.value) {
  return hex(rampAt(mode, 0.5));
}

/** Current value of a CSS custom property of the theme. */
export function token(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function parseColor(c) {
  c = c.trim();
  if (c.startsWith("#")) {
    const v = c.length === 4 ? c.slice(1).split("").map((x) => x + x).join("") : c.slice(1, 7);
    return [0, 2, 4].map((i) => parseInt(v.slice(i, i + 2), 16));
  }
  const m = c.match(/[\d.]+/g);
  return m ? m.slice(0, 3).map(Number) : [128, 128, 128];
}

function lerpRGB(a, b, t) {
  return [0, 1, 2].map((i) => Math.round(a[i] + (b[i] - a[i]) * t));
}

const lutCache = new Map();
/** 256-step colour table for event density: sparse (slate-0) to dense (slate-1), as packed RGBA (little-endian). */
export function densityLUT(mode = theme.value) {
  if (lutCache.has(mode)) return lutCache.get(mode);
  const a = parseColor(token("--slate-0")), b = parseColor(token("--slate-1"));
  const lut = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    const t = Math.pow(i / 255, 0.85);
    const [r, g, bl] = lerpRGB(a, b, t);
    lut[i] = (255 << 24) | (bl << 16) | (g << 8) | r;
  }
  lutCache.set(mode, lut);
  return lut;
}

/** Sequential colour on one hue for plate heat colours (amber for signal, teal for concentration). */
export function sequential(kind, t, mode = theme.value) {
  t = Math.max(0, Math.min(1, t));
  const end = parseColor(token(kind === "amber" ? "--amber" : kind === "slate" ? "--slate-1" : "--teal"));
  const start = parseColor(token("--slate-well"));
  const strong = kind === "slate" ? end : mode === "dark" ? lerpRGB(end, [255, 255, 255], 0.25) : lerpRGB(end, [0, 0, 0], 0.35);
  const rgb = kind === "slate" ? lerpRGB(start, end, t) : t < 0.6 ? lerpRGB(start, end, t / 0.6) : lerpRGB(end, strong, (t - 0.6) / 0.4);
  return hex(rgb);
}

/**
 * Colour of standard level C0 to the top level. A look may give the scale in two halves (`--std-a0` to `--std-a1` for
 * the lower levels, `--std-b0` to `--std-b1` for the upper ones), each light or deep enough that the level's name
 * reads on it at 7:1; the step between the halves keeps the order plain. Otherwise one ramp from `--slate-std-0`.
 */
export function standardShade(level, top = 7) {
  const n = Math.max(2, Math.round(top) + 1);
  const lv = Math.max(0, Math.min(n - 1, level));
  if (token("--std-a0")) {
    const first = Math.ceil(n / 2);
    if (lv < first) return hex(lerpRGB(parseColor(token("--std-a0")), parseColor(token("--std-a1")), first > 1 ? lv / (first - 1) : 0));
    const rest = n - first;
    return hex(lerpRGB(parseColor(token("--std-b0")), parseColor(token("--std-b1")), rest > 1 ? (lv - first) / (rest - 1) : 1));
  }
  const a = parseColor(token("--slate-std-0")), b = parseColor(token("--slate-std-7"));
  return hex(lerpRGB(a, b, Math.max(0, Math.min(1, lv / Math.max(1, top)))));
}

function relLum(c) {
  const [r, g, b] = parseColor(c).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
/**
 * A heat scale in two parts, like the standards: the lower half of the values on light cells, the upper half on deep
 * cells (the other way round in the dark look), each part light or deep enough that its figures read at 7:1 in
 * near-black or white. Falls back to the one-part ramp when the look gives no two-part tokens.
 */
export function heatTwoPart(kind, t) {
  const k = kind === "amber" ? "amber" : "slate";
  if (!token(`--heat-${k}-a0`)) return sequential(kind, t);
  const u = Math.max(0, Math.min(1, t));
  if (u <= 0.5) return hex(lerpRGB(parseColor(token(`--heat-${k}-a0`)), parseColor(token(`--heat-${k}-a1`)), u / 0.5));
  return hex(lerpRGB(parseColor(token(`--heat-${k}-b0`)), parseColor(token(`--heat-${k}-b1`)), (u - 0.5) / 0.5));
}

/** Contrast ratio of two colours (WCAG). */
export function contrast(a, b) {
  const x = relLum(a), y = relLum(b);
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}
const DARK_TEXT = "#0b121b";
/** Text colour for a filled cell: near-black or white, whichever stands out more from the fill. */
export function inkOn(fill) {
  return contrast(fill, DARK_TEXT) >= contrast(fill, "#ffffff") ? DARK_TEXT : "#ffffff";
}
/** Whether text on this fill reaches 7:1 in the better of the two text colours. */
export function readsOn(fill) {
  return Math.max(contrast(fill, DARK_TEXT), contrast(fill, "#ffffff")) >= 7;
}

export function rgba(c, alpha) {
  const [r, g, b] = parseColor(c);
  return `rgba(${r},${g},${b},${alpha})`;
}
export { parseColor };

export function setTheme(mode) {
  document.documentElement.dataset.theme = mode;
  // the light look is Ink, the dark look is Night: one switch for both
  document.documentElement.dataset.look = mode === "dark" ? "night" : "ink";
  try { localStorage.setItem("lpa-theme", mode); } catch (e) { /* storage may be unavailable */ }
  lutCache.clear();
  theme.value = mode;
}
