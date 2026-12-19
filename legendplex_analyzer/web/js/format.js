import { signal } from "./lib.js";
// Numbers and wells. Numbers carry three significant digits and thousands separators.

const ROWS = "ABCDEFGH";
export const ROW_LETTERS = ROWS.split("");
export const COLS = Array.from({ length: 12 }, (_, i) => i + 1);
export const ALL_WELLS = ROW_LETTERS.flatMap((r) => COLS.map((c) => `${r}${c}`));

export function wellRC(w) {
  return [ROWS.indexOf(w[0]), parseInt(w.slice(1), 10) - 1];
}
export function wellName(r, c) {
  return `${ROWS[r]}${c + 1}`;
}
export function isWell(s) {
  return /^[A-H](1[0-2]|[1-9])$/.test(s);
}

const group = (s) => s.replace(/\B(?=(\d{3})+(?!\d))/g, ",");

/** Three significant digits, thousands separated: 12345 -> "12,300", 0.012345 -> "0.0123". */
export function num(v, sig = 3) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  if (!Number.isFinite(v)) return v > 0 ? "∞" : "−∞";
  if (v === 0) return "0";
  const neg = v < 0;
  const a = Math.abs(v);
  const mag = Math.floor(Math.log10(a));
  const decimals = Math.max(0, sig - 1 - mag);
  const p = 10 ** (mag - sig + 1);
  let r = Math.round(a / p) * p;
  let s = decimals > 0 ? r.toFixed(Math.min(decimals, 8)) : String(Math.round(r));
  const [i, f] = s.split(".");
  s = group(i) + (f ? "." + f : "");
  return (neg ? "−" : "") + s;
}

/** Whole numbers, thousands separated. */
export function int(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  return (v < 0 ? "−" : "") + group(String(Math.round(Math.abs(v))));
}

export function pct(v, digits = 0) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const [i, f] = Math.abs(v).toFixed(digits).split(".");
  return `${v < 0 ? "−" : ""}${group(i)}${f ? "." + f : ""}%`;
}

/** Compact tick labels for linear scatter axes: 0, 200K, 1M. */
export function compact(v) {
  const a = Math.abs(v);
  if (a >= 1e6) return `${trim(v / 1e6)}M`;
  if (a >= 1e3) return `${trim(v / 1e3)}K`;
  return trim(v);
}
function trim(x) {
  const s = (Math.round(x * 100) / 100).toString();
  return s.replace("-", "−");
}

export function dilutionText(d) {
  if (!d || d === 1) return "undiluted";
  return `1:${Number.isInteger(d) ? int(d) : num(d).replace(/\.?0+$/, "")}`;
}

/**
 * Short forms of names that stay distinct: a beginning that all long names share is dropped first ("…" in its
 * place), then the middle of a name that is still too long. The full name belongs in a tooltip.
 */
export function shortenDistinct(names, max) {
  const uniq = [...new Set(names.filter(Boolean))];
  const distinct = (m) => new Set(m.values()).size === m.size;
  const cut = (t, m) => (t.length <= m ? t : t.slice(0, m - 1).trimEnd() + "…");
  // 1. the plain beginning of every name
  const head = new Map(uniq.map((n) => [n, cut(n, max)]));
  if (distinct(head)) return head;
  // 2. the beginning that all long names share is dropped, and the rest is kept from its start
  const long = uniq.filter((n) => n.length > max);
  let pre = long.length > 1 ? long.reduce((p, n) => { let i = 0; while (i < p.length && i < n.length && p[i] === n[i]) i++; return p.slice(0, i); }) : "";
  pre = pre.slice(0, pre.lastIndexOf(" ") + 1);
  if (pre.length >= 4) {
    const rest = new Map(uniq.map((n) => [n, n.length <= max ? n : n.startsWith(pre) ? cut("…" + n.slice(pre.length), max) : cut(n, max)]));
    if (distinct(rest)) return rest;
  }
  // 3. the middle of the name
  const middle = (t, m) => { if (t.length <= m) return t; const keep = m - 1, h = Math.ceil(keep * 0.5); return t.slice(0, h).trimEnd() + "…" + t.slice(t.length - (keep - h)).trimStart(); };
  const mid = new Map(uniq.map((n) => [n, middle(n, max)]));
  if (distinct(mid)) return mid;
  return new Map(uniq.map((n) => [n, n.length <= max ? n : "…" + n.slice(-(max - 1))]));
}

/**
 * Soft hyphens at likely syllable boundaries of long words, so that a word that must break inside a narrow cell
 * breaks with a hyphen at a sensible place ("Unstimu-lated") rather than at an arbitrary letter. The rule is
 * simple and meant for English and Latin-derived names: one break in each run of consonants between two vowels,
 * before a single consonant and after the first of several (digraphs such as "ch" stay together), with at least
 * three letters on either side. Words with digits or other signs are left as they are.
 */
export function softHyphenate(text) {
  const isV = (c) => /[aeiouyäöüéèáàíóú]/i.test(c);
  const DIGRAPH = /^(ch|sh|th|ph|ck|gh|qu)$/i;
  return String(text ?? "").replace(/[A-Za-zÀ-ÿ]{7,}/g, (w) => {
    const cuts = [];
    let i = 0;
    while (i < w.length && !isV(w[i])) i++;
    while (i < w.length) {
      while (i < w.length && isV(w[i])) i++;
      const j = i;
      while (i < w.length && !isV(w[i])) i++;
      if (i >= w.length) break; // consonants at the end of the word
      const n = i - j;
      let cut = n === 1 ? j : j + 1;
      if (n >= 2 && DIGRAPH.test(w.slice(j, j + 2))) cut = n === 2 ? j : j + 2;
      if (cut >= 3 && w.length - cut >= 3) cuts.push(cut);
    }
    let out = "", last = 0;
    for (const c of cuts) { out += w.slice(last, c) + "\u00ad"; last = c; }
    return out + w.slice(last);
  });
}

/** Width in pixels of a text in a CSS font, measured once per text and font. Measurements taken before the
 * application's fonts had loaded are dropped when they arrive, and `fontsTick` changes so that plots measure again. */
const widths = new Map();
let measureCtx = null;
export const fontsTick = signal(0);
if (typeof document !== "undefined" && document.fonts) {
  document.fonts.ready.then(() => { widths.clear(); fontsTick.value++; });
  document.fonts.addEventListener?.("loadingdone", () => { widths.clear(); fontsTick.value++; });
}
export function textWidth(text, font) {
  fontsTick.value; // a component that measures text renders again when the fonts arrive
  const key = `${font}|${text}`;
  if (widths.has(key)) return widths.get(key);
  measureCtx ??= document.createElement("canvas").getContext("2d");
  measureCtx.font = font;
  const v = measureCtx.measureText(String(text)).width;
  if (widths.size > 20000) widths.clear();
  widths.set(key, v);
  return v;
}
export const FONT_MONO = "12px 'IBM Plex Sans'";
export const FONT_TEXT = "12px 'IBM Plex Sans'";
export const FONT_TEXT_BOLD = "650 12px 'IBM Plex Sans'";
