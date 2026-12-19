// Small shared pieces: the bead glyph, status marks, icons.
import { html } from "../lib.js";
import { beadColor, theme, standardShade, inkOn } from "../color.js";
import { T } from "../lang.js";

/** The bead glyph: a small circle for size class A, a larger circle for class B, filled with its identity step. */
export function Glyph({ bead, size = 14 }) {
  if (!bead) return null;
  theme.value; // redraw on theme change
  const r = bead.size === "A" ? 3 : 6.25;
  return html`<svg class="glyph" width=${size} height=${size} viewBox="0 0 14 14" aria-hidden="true">
    <circle cx="7" cy="7" r=${r} fill=${beadColor(bead)} />
  </svg>`;
}

/** Glyph, printed bead code and analyte: the way an analyte is named everywhere. */
export function BeadLabel({ bead, showAnalyte = true }) {
  if (!bead) return null;
  return html`<span class="bead"><${Glyph} bead=${bead} /><span class="code">${bead.id}</span>${showAnalyte ? html`<span>${bead.analyte}</span>` : null}</span>`;
}

/** Status mark: decide = filled diamond, look = open circle, fine = nothing at all. */
export function StatusIcon({ status, size = 12, title }) {
  if (status === "decide") {
    return html`<svg class="glyph" width=${size} height=${size} viewBox="0 0 12 12" role="img" aria-label=${title ?? T.status.decide}>
      <path d="M6 1 L11 6 L6 11 L1 6 Z" fill="var(--ink)" /></svg>`;
  }
  if (status === "look") {
    return html`<svg class="glyph" width=${size} height=${size} viewBox="0 0 12 12" role="img" aria-label=${title ?? T.status.look}>
      <circle cx="6" cy="6" r="4.25" fill="none" stroke="var(--ink)" stroke-width="1.5" /></svg>`;
  }
  return null;
}

const PATHS = {
  undo: "M7 5 L3 9 L7 13 M3 9 H12.5 A4.5 4.5 0 0 1 12.5 18 H9",
  redo: "M13 5 L17 9 L13 13 M17 9 H7.5 A4.5 4.5 0 0 0 7.5 18 H11",
  sun: "M10 6.5 A3.5 3.5 0 1 1 9.99 6.5 Z M10 1.5 V3.5 M10 16.5 V18.5 M1.5 10 H3.5 M16.5 10 H18.5 M4 4 L5.4 5.4 M14.6 14.6 L16 16 M4 16 L5.4 14.6 M14.6 5.4 L16 4",
  moon: "M15.5 12.5 A6.5 6.5 0 1 1 7.5 4.5 A5 5 0 0 0 15.5 12.5 Z",
  left: "M12 4 L6 10 L12 16",
  right: "M8 4 L14 10 L8 16",
  close: "M5 5 L15 15 M15 5 L5 15",
  down: "M5 8 L10 13 L15 8",
  up: "M5 12 L10 7 L15 12",
  pin: "M7 3 H13 M10 3 V9 M6 9 H14 L12.5 12 H7.5 Z M10 12 V17",
  export: "M10 3 V12 M6 8 L10 12 L14 8 M4 14 V17 H16 V14",
  keys: "M3 6 H17 V15 H3 Z M6 9 H7 M9 9 H11 M13 9 H14 M6 12 H14",
};

export function Icon({ name, size = 20 }) {
  return html`<svg width=${size} height=${size} viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d=${PATHS[name]} /></svg>`;
}

/** A standard level in its slate chip, so that "C3" is never read as a well of row C. */
export function LevelChip({ level, top = 7 }) {
  theme.value;
  const bg = standardShade(level ?? 0, top);
  return html`<span class="lvl-chip" style=${`background:${bg};color:${inkOn(bg)}`} title=${T.levelName(level)}>C${level}</span>`;
}

/** Thin arrow used between the elements of the chain of evidence. */
export function ChainArrow() {
  return html`<svg width="20" height="12" viewBox="0 0 20 12" aria-hidden="true"><path d="M2 6 H17 M13 2 L17 6 L13 10" fill="none" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round" /></svg>`;
}
