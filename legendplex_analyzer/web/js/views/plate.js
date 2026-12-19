// The Plate step: the plate map with selection, the inspector of the chosen wells, presets, suggestions from file
// names, a dilution calculator, the channels with the reason for their choice, and the panel with its top
// concentrations (typed, chosen from the library, or pasted from the certificate of the kit).
import { html, useState, useEffect, useRef, useMemo } from "../lib.js";
import { T } from "../lang.js";
import { state, analysis, sel, view, beads, send, sessionId, reviewOpen, saveFile, UNIT_FACTORS, identityExtra, notice, lastRefusal } from "../store.js";
import { plateTab, draftEpoch, publishDraft, fillQueue, takeFill, markFilled, clearFilled, correctEntry, correctWells, panelNumber, LADDER, codeBead, fieldAsk, bundle, bundleTick, bundleWells } from "../forms.js";
import { getJSON, postJSON, postForm, download } from "../api.js";
import { ROW_LETTERS, COLS, wellName, wellRC, num, int, dilutionText, ALL_WELLS, shortenDistinct, softHyphenate, textWidth, fontsTick } from "../format.js";
import { standardShade, theme, parseColor, sequential, token, inkOn } from "../color.js";
import { remPx } from "../display.js";
import { useSize } from "../plot/size.js";
import { Glyph, BeadLabel, StatusIcon } from "./common.js";

const TYPES = ["standard", "sample", "control", "blank", "empty"];

/** Wells of the standards for a preset layout (the same rule as the engine's presets). */
export function presetWells(preset, levels = 8) {
  const R = "ABCDEFGH";
  const std = (lv) => ({ type: "standard", level: lv, name: "", group: "", matrix: "", dilution: null,
    set: "1", replicate: null, expected: null, tolerance: null, note: "" });
  const out = {};
  if (preset === "cols12-side-blank-top") {
    for (let lv = 0; lv < Math.min(levels, 8); lv++) for (const c of [1, 2]) out[`${R[lv]}${c}`] = std(lv);
  } else if (preset === "cols12-side-top-first") {
    for (let i = 0; i < Math.min(levels, 8); i++) for (const c of [1, 2]) out[`${R[i]}${c}`] = std(levels - 1 - i);
  } else if (preset === "cols12-below") {
    for (let lv = 0; lv < Math.min(levels, 8); lv++) {
      const col = 1 + Math.floor(lv / 4), r0 = 2 * (lv % 4);
      out[`${R[r0]}${col}`] = std(lv);
      out[`${R[r0 + 1]}${col}`] = std(lv);
    }
  } else if (preset === "rowsAB-below") {
    for (let lv = 0; lv < Math.min(levels, 12); lv++) { out[`A${lv + 1}`] = std(lv); out[`B${lv + 1}`] = std(lv); }
  }
  return out;
}

function luminance(hex) {
  const [r, g, b] = parseColor(hex).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function sameContent(a, b) {
  return a && b && (!["sample", "control"].includes(a.type) || !!a.name) &&
    (a.matrix ?? "") === (b.matrix ?? "") && a.type === b.type && (a.name ?? "") === (b.name ?? "") && (a.group ?? "") === (b.group ?? "") &&
    (a.dilution ?? null) === (b.dilution ?? null) && (a.level ?? null) === (b.level ?? null) && (a.set ?? "1") === (b.set ?? "1");
}

// ------------------------------------------------------------------ the map
/**
 * Quiet tints for telling sample groups (or, without groups, samples) apart on the map. They are pale in the light look
 * and deep in the dark one, and kept away from the strong colours of the plots and from the blue of the standards.
 */
function groupShade(i) {
  return token(`--tint-${(i % 6) + 1}`);
}

function ShadeLegend({ wells, shade, levels, files }) {
  if (shade === "group") {
    const gs = [...new Set(Object.values(wells).map((x) => x.group).filter(Boolean))];
    return html`<div class="shade-legend">${gs.map((g, i) => html`<span><i style=${`background:${groupShade(i)}`}></i>${g}</span>`)}</div>`;
  }
  if (shade === "dilution") {
    const ds = [...new Set(Object.values(wells).map((x) => x.dilution).filter((d) => d > 0))].sort((a, b) => a - b);
    const lo = ds[0] || 1, hi = ds[ds.length - 1] || 1;
    return html`<div class="shade-legend">${ds.map((d) => html`<span><i style=${`background:${sequential("slate", hi > lo ? Math.log(d / lo) / Math.log(hi / lo) * 0.85 + 0.15 : 0.5)}`}></i>${dilutionText(d)}</span>`)}</div>`;
  }
  return html`<div class="shade-legend">
    <span><i style=${`background:${standardShade(0, levels - 1)}`}></i><i style=${`background:${standardShade(levels - 1, levels - 1)}`}></i>${T.plate.legStandards}</span>
    ${tintKeys(wells).keys.length > 1 ? tintKeys(wells).keys.slice(0, 6).map((g, i) => html`<span><i style=${`background:${groupShade(i)}`}></i>${g}</span>`) : html`<span><i class="leg-sample"></i>${T.types.sample}</span>`}
    <span><i class="leg-control"></i>${T.types.control}</span><span><i class="leg-empty"></i>${T.types.empty}</span>
    ${files && ALL_WELLS.some((id) => files.has(id) && (wells[id]?.type ?? "empty") === "empty") ? html`<span><i class="leg-undescribed"></i>${T.plate.legUndescribed}</span>` : null}
  </div>`;
}

const CELL_FACE = "'IBM Plex Sans'";
/** How many lines a text takes in a given width: words wrap at spaces, a word wider than the line is hyphenated. */
function linesOf(text, font, width) {
  if (!text) return 0;
  let lines = 1, cur = 0;
  const space = textWidth(" ", font);
  for (const word of String(text).split(/\s+/).filter(Boolean)) {
    const w = textWidth(word, font);
    if (w > width) { const parts = Math.ceil((w + (cur ? cur + space : 0)) / width); lines += parts - 1; cur = (w + (cur ? cur + space : 0)) % width; continue; }
    if (cur && cur + space + w > width) { lines += 1; cur = w; } else cur = cur ? cur + space + w : w;
  }
  return lines;
}
/**
 * The letter size of the plate map and the lines of every cell: the well and its dilution on the first line (one
 * under the other when they do not fit side by side), the name on one line where it fits, then the group in full. The
 * largest size from 21 px down to 12 px at which every cell holds all of it is taken; below that the group is clamped.
 * The cells are set in the condensed width of the typeface.
 */
function fitCells(wells, cw, ch, shortNames) {
  const content = Object.entries(wells).map(([id, wv]) => {
    const t = wv?.type ?? "empty";
    const top = t === "standard" ? `C${wv.level}` : t === "blank" ? T.types.blank : t === "empty" ? "" : shortNames.get(wv.name) || wv.name || T.types[t];
    const grp = t === "sample" || t === "control" ? [wv.group, identityExtra(wv)].filter(Boolean).join(" · ") : "";
    const dl = (t === "sample" || t === "control") && wv.dilution ? dilutionText(wv.dilution) : "";
    return { id, top, grp, dl, neat: wv?.dilution === 1 };
  });
  let best = null, fallbackFit = null;
  const minRestNoBreak = window.innerWidth >= 2200 ? 15 : 12;
  for (let fs = 21; fs >= 12; fs--) {
    const rest = Math.max(12, Math.round(fs * 0.85));
    const lhN = Math.ceil(fs * 1.32), lhR = Math.ceil(rest * 1.32);
    const pad = Math.max(2, Math.round(rest * 0.22));
    const inner = cw - 2 * pad - 2;
    const fN = `condensed 700 ${fs}px ${CELL_FACE}`, fR = `condensed 500 ${rest}px ${CELL_FACE}`, fD = `condensed 600 ${rest}px ${CELL_FACE}`;
    const cells = {};
    let ok = true, brokeWord = false;
    for (const c of content) {
      const compact = c.neat && textWidth(c.dl, fD) + 0.6 * rest + 2 > inner;
      const rowSplit = !!c.dl && textWidth(c.id, fR) + 4 + textWidth(compact ? T.plate.neat : c.dl, fD) + 0.6 * rest + 2 > inner;
      const nameLines = c.top ? (textWidth(c.top, fN) <= inner ? 1 : 2) : 0;
      const grpLines = linesOf(c.grp, fR, inner);
      if (c.grp && c.grp.split(/\s+/).some((w) => textWidth(w, fR) > inner)) brokeWord = true;
      const need = 2 * pad + (rowSplit ? 2 : 1) * lhR + nameLines * lhN + grpLines * lhR + 2;
      cells[c.id] = { rowSplit, compact, nameLines, grpLines, clamp: false };
      if (need > ch) ok = false;
    }
    best = { fsName: fs, fsRest: rest, lhName: lhN, lhRest: lhR, pad, cells };
    if (ok) {
      if (!brokeWord) return best;
      if (!fallbackFit) fallbackFit = best;
      if (rest <= minRestNoBreak) return fallbackFit;
    }
  }
  if (fallbackFit) return fallbackFit;
  // even the smallest size does not hold everything: the well comes first, then one line of the name, then the
  // group, then the dilution; what does not fit is left out whole (the cell's title still says all of it)
  for (const c of content) {
    const k = best.cells[c.id];
    let room = ch - 2 * best.pad - 2 - best.lhRest;
    const nameLines = Math.min(k.nameLines, Math.max(0, Math.floor(room / best.lhName)));
    room -= nameLines * best.lhName;
    if (k.rowSplit) { if (room >= best.lhRest) room -= best.lhRest; else { k.hideDil = true; k.rowSplit = false; } }
    const grpLines = Math.min(k.grpLines, Math.max(0, Math.floor(room / best.lhRest)));
    k.nameClamp = nameLines < k.nameLines;
    k.clamp = grpLines < k.grpLines;
    k.nameLines = nameLines; k.grpLines = grpLines;
  }
  return best;
}

/** What tints the samples on the map: their groups when the plate has groups, else their names. */
function tintKeys(wells) {
  const ws = Object.values(wells).filter((x) => x.type === "sample" || x.type === "control");
  const groups = [...new Set(ws.map((x) => x.group).filter(Boolean))];
  if (groups.length > 1) return { by: "group", keys: groups };
  return { by: "name", keys: [...new Set(ws.map((x) => x.name).filter(Boolean))] };
}

function PlateMap({ wells, chosen, setChosen, ghost, levels, shade, files }) {
  const box = useRef(null);
  const { w, h } = useSize(box);
  const drag = useRef(null);
  theme.value;
  const rem = remPx();
  const lab = Math.round(1.3 * rem), gap = w > 0 && w < 1050 ? 3 : 4;
  const cw = Math.max(20, Math.floor((w - lab - gap * 12) / 12));
  const ch = Math.max(24, Math.min(170, Math.floor((h - lab - gap * 8) / 8)));
  const tint = tintKeys(wells);
  const [hover, setHover] = useState(null);
  const same = hover && wells[hover] && wells[hover].type !== "empty" ? new Set(ALL_WELLS.filter((x) => sameContent(wells[hover], wells[x]))) : null;
  const groupsList = [...new Set(Object.values(wells).map((x) => x.group).filter(Boolean))];
  // names are shortened so that they stay distinct within two lines of a cell
  const shortNames = shortenDistinct(Object.values(wells).map((x) => x.name), Math.max(6, Math.floor((cw - 10) / 6.6) * 2 - 2));
  // one letter size for the whole plate: the largest at which every cell holds its well and dilution, its name and
  // its group in full
  const fit = useMemo(() => fitCells(Object.fromEntries(ALL_WELLS.map((id) => [id, ghost?.[id] ?? wells[id]])), cw, ch, shortNames), [wells, ghost, cw, ch, fontsTick.value]);
  const { fsName, fsRest, lhName, lhRest, pad } = fit;
  const dils = Object.values(wells).map((x) => x.dilution).filter((d) => d > 0);
  const dMin = Math.min(...dils, 1), dMax = Math.max(...dils, 1);
  const pos = (id) => { const [r, c] = wellRC(id); return [lab + gap + c * (cw + gap), lab + gap + r * (ch + gap)]; };
  const pick = (ids, e) => {
    if (e && (e.shiftKey || e.ctrlKey || e.metaKey)) {
      const s = new Set(chosen);
      const all = ids.every((x) => s.has(x));
      for (const x of ids) { if (all) s.delete(x); else s.add(x); }
      setChosen(s);
    } else setChosen(new Set(ids));
  };
  const rect = (a, b) => {
    const [r0, c0] = wellRC(a), [r1, c1] = wellRC(b);
    const out = [];
    for (let r = Math.min(r0, r1); r <= Math.max(r0, r1); r++) for (let c = Math.min(c0, c1); c <= Math.max(c0, c1); c++) out.push(wellName(r, c));
    return out;
  };
  // replicate pairs that touch: a short bar across the gap
  const links = [];
  for (const id of ALL_WELLS) {
    const a = wells[id];
    if (!a || a.type === "empty") continue;
    const [r, c] = wellRC(id);
    for (const [dr, dc] of [[0, 1], [1, 0]]) {
      if (r + dr > 7 || c + dc > 11) continue;
      const o = wellName(r + dr, c + dc);
      if (sameContent(a, wells[o])) {
        const [x, y] = pos(id);
        links.push(dc ? html`<rect class="rep-link" x=${x + cw - 1} y=${y + ch / 2 - 1.5} width=${gap + 2} height="3" />`
          : html`<rect class="rep-link" x=${x + cw / 2 - 1.5} y=${y + ch - 1} width="3" height=${gap + 2} />`);
      }
    }
  }
  return html`<div class="plate-map" ref=${box}
      onPointerUp=${() => { drag.current = null; }} onPointerLeave=${() => { drag.current = null; }}>
    ${w > 0 ? html`<div class="map-inner" style=${`width:${lab + gap + 12 * (cw + gap)}px;height:${lab + gap + 8 * (ch + gap)}px`}>
      ${COLS.map((c, i) => html`<button class="map-col" style=${`left:${lab + gap + i * (cw + gap)}px;width:${cw}px`}
          onClick=${(e) => pick(ROW_LETTERS.map((r) => `${r}${c}`), e)} aria-label=${T.plate.chooseColumn(c)}>${c}</button>`)}
      ${ROW_LETTERS.map((r, j) => html`<button class="map-row" style=${`top:${lab + gap + j * (ch + gap)}px;height:${ch}px`}
          onClick=${(e) => pick(COLS.map((c) => `${r}${c}`), e)} aria-label=${T.plate.chooseRow(r)}>${r}</button>`)}
      <svg class="map-links" width=${lab + gap + 12 * (cw + gap)} height=${lab + gap + 8 * (ch + gap)} aria-hidden="true">${links}</svg>
      ${ALL_WELLS.map((id) => {
        const a = wells[id];
        const g = ghost?.[id];
        const show = g ?? a;
        const [x, y] = pos(id);
        const t = show?.type ?? "empty";
        let fill = null, light = true;
        if ((shade === "group" || shade === "type") && t === "sample" && tint.keys.length > 1) { const k = tint.keys.indexOf(tint.by === "group" ? show.group : show.name); if (k >= 0) fill = groupShade(k); }
        else if (shade === "group" && show?.group && t === "control") fill = groupShade(groupsList.indexOf(show.group));
        else if (shade === "dilution" && show?.dilution > 0 && (t === "sample" || t === "control")) fill = sequential("slate", dMax > dMin ? Math.log(show.dilution / dMin) / Math.log(dMax / dMin) * 0.85 + 0.15 : 0.5);
        else if (t === "standard" || (t === "blank" && show.level === 0)) fill = standardShade(show.level ?? 0, levels - 1);
        if (fill) light = inkOn(fill) !== "#ffffff";
        const top = t === "standard" ? `C${show.level}` : t === "blank" ? T.types.blank : t === "empty" ? "" : shortNames.get(show.name) || show.name || T.types[t];
        // the group, with the matrix and the calibration set when the plate holds more than one of them
        const grp = t === "sample" || t === "control" ? [show.group, identityExtra(show)].filter(Boolean).join(" · ") : "";
        const dl = (t === "sample" || t === "control") && show.dilution ? dilutionText(show.dilution) : "";
        const undescribed = t === "empty" && !g && files?.has(id);
        const cls = ["map-well", `t-${t}`, undescribed ? "t-undescribed" : "", chosen.has(id) ? "chosen" : "", g ? "ghost" : "", light ? "" : "dark-fill", same?.has(id) ? "same" : ""].join(" ");
        const label = `${id}: ${undescribed ? T.plate.undescribed : a?.label || T.types[a?.type ?? "empty"]}${g ? `, ${T.plate.suggested}: ${[top, dl, grp].filter(Boolean).join(", ")}` : ""}`;
        const lay = fit.cells[id] || { nameLines: 1, grpLines: 0, rowSplit: false };
        return html`<button class=${cls} style=${`left:${x}px;top:${y}px;width:${cw}px;height:${ch}px;--fs-name:${fsName}px;--fs-rest:${fsRest}px;--lh-name:${lhName}px;--lh-rest:${lhRest}px;--pad:${pad}px;${fill ? `background:${fill};color:${light ? "var(--on-light)" : "#fff"};` : ""}`}
            aria-pressed=${chosen.has(id)} aria-label=${label} title=${label}
            onPointerDown=${(e) => { if (e.button !== 0) return; drag.current = { from: id, add: e.shiftKey || e.ctrlKey || e.metaKey, base: new Set(chosen) }; pick([id], e); }}
            onPointerLeave=${() => setHover(null)}
            onPointerEnter=${() => { setHover(id); const d = drag.current; if (d && d.from !== id) { const ids = rect(d.from, id); setChosen(d.add ? new Set([...d.base, ...ids]) : new Set(ids)); } }}>
          <span class=${"wrow1" + (lay.rowSplit ? " split" : "")}><span class="wid">${id}</span>${dl && !lay.hideDil ? html`<span class="wbot">${lay.compact ? T.plate.neat : dl}</span>` : null}</span>
          ${top && lay.nameLines > 0 ? html`<span class=${"wtop" + (lay.nameLines > 1 ? " two" : "") + (lay.nameClamp ? " clamped" : "")}>${top}</span>` : null}
          ${grp && lay.grpLines > 0 ? html`<span class=${"wgrp" + (/\s/.test(grp) ? " multi" : "")} style=${lay.clamp && /\s/.test(grp) ? `-webkit-line-clamp:${lay.grpLines};display:-webkit-box;-webkit-box-orient:vertical;max-height:${lay.grpLines * lhRest}px` : ""}>${grp}</span>` : null}
        </button>`;
      })}
    </div>` : null}
  </div>`;
}

// ------------------------------------------------------------------ layout files: how the server read the columns
/**
 * How each column was read, keyed by its heading exactly as written in the file (the server's `plan`), so that a
 * corrected assignment names the very column the operator changed.
 */
function exactColumns(data) {
  if (Array.isArray(data.plan) && data.plan.length) {
    return Object.fromEntries(data.plan.map((x, i) => [x.column || T.plate.unnamed((x.index ?? i) + 1), x.field ?? null]));
  }
  return data.columns || {};
}

/** Fields a column may be given when the server does not list them. */
const LAYOUT_FIELDS = ["well", "type", "level", "name", "group", "matrix", "dilution", "set", "replicate", "expected", "expected_unit", "tolerance", "note"];

/**
 * How the server read each column of a layout file. Giving a column another field (or leaving it out) sends the
 * same file again with the corrected assignment; the wells it describes are shown on the map before anything changes.
 */
function LayoutReading({ read, onRemap, onClose }) {
  const cols = read.columns || {};
  const heads = Object.keys(cols);
  const grid = heads.length === 1 && heads[0] === "grid" && !(read.fields || LAYOUT_FIELDS).includes(cols.grid);
  const fields = read.fields?.length ? read.fields : LAYOUT_FIELDS;
  const unused = heads.filter((h) => cols[h] == null);
  // the columns not used are named once, in the sentence above; the server's other notes follow
  const notes = (read.notes || []).filter((n) => !(unused.length && /not (used|understood)/i.test(n)));
  return html`<section class="mapper">
    <h3>${T.plate.mapperTitle(read.name)}</h3>
    ${grid ? html`<p class="muted">${T.plate.readAsGrid}</p>` : heads.length ? html`
      <p class="muted">${T.plate.mapperLead}</p>
      <table class="data mapper-table">
        <thead><tr><th>${T.plate.mapperColumn}</th><th>${T.plate.mapperMeaning}</th></tr></thead>
        <tbody>${heads.map((h, i) => html`<tr class=${cols[h] == null ? "unused" : ""}>
          <td class="txt">${h || T.plate.unnamed(i + 1)}</td>
          <td><select class="field" value=${cols[h] ?? ""} disabled=${read.busy} aria-label=${T.plate.mapperMeaningOf(h || T.plate.unnamed(i + 1))}
              onChange=${(e) => onRemap({ ...cols, [h]: e.target.value || null })}>
            <option value="">${T.plate.notUsed}</option>
            ${fields.map((f) => html`<option value=${f}>${T.plate.fieldNames[f] ?? f}</option>`)}
          </select></td>
        </tr>`)}</tbody>
      </table>
      ${unused.length ? html`<p class="warn-text"><${StatusIcon} status="look" /> ${T.plate.unusedColumns(unused.map((h) => h || T.plate.unnamedShort))}</p>` : null}` : null}
    ${notes.length ? html`<ul class="mapper-notes">${notes.map((n) => html`<li>${n}</li>`)}</ul>` : null}
    ${read.error ? html`<p class="error-text" role="alert">${read.error}</p>` : null}
    <div class="actions"><button class="btn quiet" onClick=${onClose}>${T.plate.closeReading}</button></div>
  </section>`;
}

// ------------------------------------------------------------------ inspector: wells
/** A volume as the operator would write it: no trailing zeros, thousands grouped ("10", "1,000", "2.5"). */
const vol = (v) => Number(v).toLocaleString("en-US", { maximumFractionDigits: 3 });

const defaultVolumes = [10, 90];

function DilutionCalculator({ onWrite, n }) {
  // the volumes are typed as text and read by the engine (POST /numbers), like every number an operator types;
  // the number of serial steps is chosen from a list
  const [s, setS] = useState(String(defaultVolumes[0])), [d, setD] = useState(String(defaultVolumes[1])), [steps, setSteps] = useState(1);
  // `read` holds the engine's reading together with the texts it read, so that a factor is only offered for exactly
  // the volumes shown; while a reading is on its way the button is inactive
  // The defaults are already numbers. Parsing them remotely on mount could race a return to Start.
  const [read, setRead] = useState({ texts: defaultVolumes.map(String), values: defaultVolumes, errors: [null, null] });
  const current = read.texts[0] === s && read.texts[1] === d;
  useEffect(() => {
    if (current) return;
    let live = true;
    const t = setTimeout(() => {
      postJSON("/numbers", { texts: [s, d], what: T.plate.calcWhat })
        .then((r) => { if (live) setRead({ texts: [s, d], values: r.values || [null, null], errors: r.errors || [null, null] }); })
        .catch((e) => { if (live) setRead({ texts: [s, d], values: [null, null], errors: [e.message, null] }); });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [s, d]);
  const [sv, dv] = current ? read.values : [null, null];
  const f = current && !read.errors[0] && !read.errors[1] && sv > 0 && dv >= 0 ? ((sv + dv) / sv) ** steps : null;
  const factor = f ? Math.round(f * 1000) / 1000 : null;
  return html`<fieldset class="calc">
    <legend>${T.plate.calcTitle}</legend>
    <div class="calc-row">
      <label>${T.plate.calcSample}<input class="field num" inputmode="decimal" value=${s} onInput=${(e) => setS(e.target.value)} aria-invalid=${current && !!read.errors[0]} /></label>
      <span class="op">+</span>
      <label>${T.plate.calcDiluent}<input class="field num" inputmode="decimal" value=${d} onInput=${(e) => setD(e.target.value)} aria-invalid=${current && !!read.errors[1]} /></label>
      <span class="op">,</span>
      <label>${T.plate.calcSteps}<select class="field" value=${steps} onChange=${(e) => setSteps(parseInt(e.target.value, 10))}>
        ${Array.from({ length: 10 }, (_, i) => html`<option value=${i + 1}>${i + 1}</option>`)}</select></label>
    </div>
    ${current && (read.errors[0] || read.errors[1]) ? html`<p class="field-error" role="alert">${read.errors[0] || read.errors[1]}</p>` : null}
    <p class="calc-result">${sv != null && dv != null ? T.plate.calcExplain(vol(sv), vol(sv + dv), steps) : ""} <b class="mono">${factor ? dilutionText(factor) : "–"}</b></p>
    <button class="btn" disabled=${!factor || !n} onClick=${() => onWrite(factor)}>${T.plate.calcWrite(factor ? dilutionText(factor) : "", n)}</button>
  </fieldset>`;
}

function WellsTab({ wells, chosen, setChosen, levels, setGhost, ghost }) {
  const list = [...chosen].sort((a, b) => wellRC(a)[1] - wellRC(b)[1] || wellRC(a)[0] - wellRC(b)[0]);
  const first = wells[list[0]];
  // Each field shows the value the chosen wells share, or "several" when they differ. Only the fields the operator
  // has changed since the choice are sent: editing the group never writes a dilution back.
  const [vals, setVals] = useState({});
  const [dirty, setDirty] = useState(new Set());
  const [dilError, setDilError] = useState(null);
  const common = (k, fmt = (v) => (v == null ? "" : String(v))) => {
    const vs = [...new Set(list.map((w) => fmt(wells[w]?.[k] ?? (k === "type" ? "empty" : null))))];
    return vs.length === 1 ? { value: vs[0], several: false } : { value: "", several: true };
  };
  const field = (k) => (dirty.has(k) ? { value: vals[k] ?? "", several: false } : common(k));
  const edit = (k, v) => {
    setVals({ ...vals, [k]: v });
    setDirty(new Set([...dirty, k]));
    if (k === "dilution") setDilError(null);
    if (correctWells(list, k, v)) setOrigins({ ...origins, [k]: "in the form" });
  };
  const type = dirty.has("type") ? vals.type : common("type").several ? null : common("type").value;
  const level = field("level"), name = field("name"), group = field("group"), dil = field("dilution"), set_ = field("set"), matrix = field("matrix");
  // the kinds of sample matrix offered; any other is typed as free text
  const MATRICES = ["serum", "plasma", "cell-culture supernatant", "lysate"];
  const matrixKind = matrix.several ? "" : !matrix.value ? "" : MATRICES.includes(matrix.value) ? matrix.value : "other";
  const [matrixOther, setMatrixOther] = useState(false);
  const [presets, setPresets] = useState({});
  const [preset, setPreset] = useState("");
  const fileRef = useRef(null);
  useEffect(() => { getJSON("/plate/presets").then((r) => { setPresets(r.presets || {}); setPreset(bundle.value?.entries.find((e) => e.form === "standards")?.values.preset || Object.keys(r.presets || {})[0] || ""); }).catch(() => {}); }, []);
  // fields the Assistant filled, with the origin of each value
  const [origins, setOrigins] = useState({});
  const placeFill = (f) => {
    const v = Object.fromEntries(Object.entries(f.values || {}).filter(([, x]) => x != null).map(([k, x]) => [k, String(x)]));
    setVals(v); setDirty(new Set(Object.keys(v))); setOrigins(f.origins || {}); setDilError(null);
    markFilled(f, Object.keys(v));
  };
  // Entries for the same selection can supply different fields.
  const wellEntries = (bundle.value?.entries || []).filter((e) => e.form === "wells");
  const entryFor = (ids) => {
    if (!ids.length) return null;
    const values = {}, origins = {};
    let owner;
    for (const e of bundle.value?.entries || []) {
      const rows = e.edits?.find((ed) => ed.type === "set_wells")?.wells;
      if (!rows || !ids.every((id) => rows[id])) continue;
      for (const [k, v] of Object.entries(rows[ids[0]])) {
        if (v == null || !ids.every((id) => rows[id][k] === v)) continue;
        values[k] = v;
        origins[k] = e.origins[k] || e.origins.wells || e.origins.preset;
        owner = e;
      }
    }
    return owner ? { ...owner, values, origins } : null;
  };
  // a new choice of wells starts without changes, unless it is the choice of an entry of the bundle
  useEffect(() => {
    const f = entryFor(list);
    if (f) { placeFill(f); return; }
    setVals({}); setDirty(new Set()); setDilError(null); setOrigins({}); setMatrixOther(false);
  }, [list.join(",")]);
  // a new bundle (or the tab opened while one waits): what the previous one had placed goes; the wells of its first
  // wells entry are chosen and filled
  const shownTick = useRef(-1);
  useEffect(() => {
    if (shownTick.current === bundleTick.value) return;
    shownTick.current = bundleTick.value;
    for (const form of ["wells", "standards", "labels"]) for (const e of takeFill(form)) markFilled(e, Object.keys(e.values || {}));
    const pr = (bundle.value?.entries || []).find((e) => e.form === "standards")?.values?.preset;
    if (pr && presets[pr] !== undefined) setPreset(pr);
    const ids = wellEntries[0]?.values.wells || list;
    const f = entryFor(ids);
    if (!f) { if (Object.keys(origins).length) { setVals({}); setDirty(new Set()); setOrigins({}); } return; }
    if (ids.slice().sort().join(",") === list.slice().sort().join(",")) placeFill(f);
    else setChosen(new Set(ids));
  }, [bundleTick.value, Object.keys(presets).length]);
  const fillCls = (k) => (origins[k] && dirty.has(k) ? " filled" : "");
  const fillTitle = (k) => (origins[k] && dirty.has(k) ? T.assist.filledFrom(origins[k]) : undefined);
  const om = (k) => (origins[k] && dirty.has(k) ? html`<span class="origin-mark">${origins[k]}</span>` : null);
  const names = [...new Set(Object.values(wells).map((x) => x.name).filter(Boolean))];
  const groups = [...new Set(Object.values(wells).map((x) => x.group).filter(Boolean))];
  const apply = () => {
    // only what was changed, as it was typed; a change of type to a standard or blank also clears what only samples have
    let entry = {};
    if (dirty.has("type") && vals.type === "empty") entry = null;
    else {
      for (const k of dirty) entry[k] = k === "type" ? vals.type : String(vals[k] ?? "").trim() || null;
      if (dirty.has("type") && (vals.type === "standard" || vals.type === "blank")) {
        for (const k of ["name", "group", "dilution"]) if (!dirty.has(k)) entry[k] = null;
        if (vals.type === "blank") entry.level = "0";
      }
    }
    setDilError(null);
    send([{ type: "set_wells", wells: Object.fromEntries(list.map((x) => [x, entry])) }], { reason: T.plate.reasonAssign(list.length) })
      .then((r) => { if (r) { setVals({}); setDirty(new Set()); setOrigins({}); clearFilled("wells"); } else { setDilError(lastRefusal.value); notice.value = null; } });
  };
  // a question of the Assistant about a field of the wells: focus it and mark it for a moment
  useEffect(() => {
    const a = fieldAsk.value;
    if (!a || a.form !== "wells") return undefined;
    if (a.wells?.length) setChosen(new Set(a.wells));
    const t = setTimeout(() => {
      const el = document.querySelector(`.insp-body [data-field="${a.field}"]`);
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.focus({ preventScroll: true });
      el.classList.remove("asked"); void el.offsetWidth; el.classList.add("asked");
      setTimeout(() => el.classList.remove("asked"), 2600);
    }, 80);
    return () => clearTimeout(t);
  }, [fieldAsk.value]);
  // what stands in the form goes with every question to the Assistant
  useEffect(() => { publishDraft("wells", dirty.size ? { wells: list, values: Object.fromEntries([...dirty].map((k) => [k, vals[k] ?? null])) } : null); }, [vals, dirty, list.join(",")]);
  const sugg = state.value?.session?.suggestions;
  // the server reads the layout file; a corrected assignment of its columns sends the same file again
  const [reading, setReading] = useState(null);
  const importLayout = async (file, mapping = null) => {
    const form = new FormData();
    form.append("file", file, file.name);
    if (mapping) form.append("mapping", JSON.stringify(mapping));
    if (levels) form.append("levels", String(levels));
    setReading((r) => ({ ...(r && r.file === file ? r : { file, name: file.name, columns: mapping || {} }), busy: true, error: null }));
    // the wells on the map belong to one reading: they go while the file is read again, so that they cannot be
    // accepted for an assignment of the columns other than the one shown
    setGhost(null);
    try {
      const data = await postForm("/plate/layout", form);
      setReading({ file, name: file.name, columns: exactColumns(data), fields: data.fields, notes: data.notes || [], busy: false });
      setGhost({ wells: data.wells || {}, notes: [T.plate.fromFile(file.name)] });
    } catch (e) {
      const b = e.body || {};
      setReading((r) => ({ ...(r || {}), file, name: file.name, columns: b.columns || mapping || r?.columns || {}, fields: b.fields || r?.fields,
        notes: b.notes || [], busy: false, error: e.message || T.plate.importFailed }));
      setGhost(null);
    }
  };
  // accepting or discarding the wells on the map ends the reading
  useEffect(() => { if (!ghost && reading && !reading.busy && !reading.error) setReading(null); }, [ghost]);
  if (reading) return html`<div class="insp-body"><${LayoutReading} read=${reading}
    onRemap=${(m) => importLayout(reading.file, m)} onClose=${() => { setReading(null); setGhost(null); }} /></div>`;
  return html`<div class="insp-body">
    <section>
      <h3>${list.length ? T.plate.chosen(list.length, list) : T.plate.noneChosen}</h3>
      ${list.length ? html`
        <div class="seg type-seg" role="group" aria-label=${T.plate.typeLabel}>
          ${TYPES.map((t) => html`<button aria-pressed=${type === t} onClick=${() => edit("type", t)}>${T.types[t]}</button>`)}
        </div>
        ${type == null ? html`<p class="muted small">${T.plate.severalTypes}</p>` : null}
        <div class="form-grid">
          ${type === "standard" ? html`<label>${T.plate.level}<select class="field" value=${level.several ? "" : level.value} onChange=${(e) => edit("level", e.target.value)}>
            ${level.several || level.value === "" ? html`<option value="">${T.plate.several}</option>` : null}
            ${Array.from({ length: levels }, (_, i) => html`<option value=${i}>${T.levelName(i)}${i === 0 ? "" : i === levels - 1 ? ` (${T.plate.topLevel})` : ""}</option>`)}</select></label>` : null}
          ${type === "sample" || type === "control" ? html`
            <label>${T.plate.name}${om("name")}<input data-field="sample" class=${"field" + fillCls("name")} title=${fillTitle("name")} list="names" value=${name.value} placeholder=${name.several ? T.plate.several : ""} onInput=${(e) => edit("name", e.target.value)} /></label>
            <label>${T.plate.group}${om("group")}<input data-field="group" class=${"field" + fillCls("group")} title=${fillTitle("group")} list="groups" value=${group.value} placeholder=${group.several ? T.plate.several : ""} onInput=${(e) => edit("group", e.target.value)} /></label>
            <label>${T.plate.matrix}${om("matrix")}<select data-field="matrix" class=${"field" + fillCls("matrix")} title=${fillTitle("matrix")}
                value=${matrixOther || matrixKind === "other" ? "other" : matrixKind}
                onChange=${(e) => { const v = e.target.value; if (v === "other") { setMatrixOther(true); if (MATRICES.includes(matrix.value)) edit("matrix", ""); } else { setMatrixOther(false); edit("matrix", v); } }}>
                <option value="">${matrix.several ? T.plate.several : T.plate.matrixNone}</option>
                ${MATRICES.map((m) => html`<option value=${m}>${T.plate.matrices[m]}</option>`)}
                <option value="other">${T.plate.matrixOther}</option>
              </select>
              ${matrixOther || matrixKind === "other" ? html`<input class=${"field" + fillCls("matrix")} value=${MATRICES.includes(matrix.value) ? "" : matrix.value} placeholder=${T.plate.matrixOtherHint}
                onInput=${(e) => edit("matrix", e.target.value)} aria-label=${T.plate.matrixOtherLabel} style="margin-top:var(--s1)" />` : null}</label>
            <label>${T.plate.dilution}${om("dilution")}<span class="prefix-field"><span class="mono">1:</span><input data-field="dilution" class=${"field num" + fillCls("dilution")} title=${fillTitle("dilution")} inputmode="decimal" value=${dil.value} placeholder=${dil.several ? T.plate.several : ""} onInput=${(e) => edit("dilution", e.target.value)} aria-invalid=${!!dilError} /></span>
              ${!dirty.has("dilution") && !dil.several && first?.dilution && !dilError ? html`<span class="read-as" title=${T.plate.readAsTitle}>${T.plate.readAs(dilutionText(first.dilution))}</span>` : null}
              ${dilError ? html`<span class="field-error" role="alert">${dilError}</span>` : null}</label>` : null}
          ${type !== "empty" && type != null ? html`<label>${T.plate.set}<input class="field" value=${set_.value} placeholder=${set_.several ? T.plate.several : ""} onInput=${(e) => edit("set", e.target.value)} title=${T.plate.setHelp} /></label>` : null}
        </div>
        <datalist id="names">${names.map((n) => html`<option value=${n} />`)}</datalist>
        <datalist id="groups">${groups.map((n) => html`<option value=${n} />`)}</datalist>
        <div class="actions">
          ${(bundle.value?.entries || []).some((e) => ["wells", "standards", "labels"].includes(e.form))
            ? html`<span class="bundle-wait">${T.plate.bundleWaitsWells}</span>`
            : html`<button class="btn primary" onClick=${apply} disabled=${!dirty.size}>${T.plate.apply(list.length)}</button>`}
          <button class="btn quiet" onClick=${() => setChosen(new Set())}>${T.plate.deselect}</button></div>
        ${type === "sample" || type === "control" ? html`<${DilutionCalculator} n=${list.length} onWrite=${(f) => { if (bundle.value) { edit("dilution", f); return; } send([{ type: "set_wells", wells: Object.fromEntries(list.map((x) => [x, { dilution: f }])) }], { reason: T.plate.reasonAssign(list.length) }); }} />` : null}
      ` : html`<p class="muted">${T.plate.howToChoose}</p>`}
    </section>
    <section>
      <h3>${T.plate.standardsTitle}</h3>
      <div class="preset-controls">
        <select data-field="preset" class="field" value=${preset} title=${presets[preset] || ""} onChange=${(e) => {
          const preset = e.target.value;
          setPreset(preset);
          const entry = bundle.value?.entries.find((x) => x.form === "standards");
          if (entry) correctEntry(entry, { preset }, presetWells(preset, entry.levels));
        }} aria-label=${T.plate.presetLabel}>
          ${Object.entries(presets).map(([k, v]) => html`<option value=${k}>${T.plate.presetNames[k] || v}</option>`)}
        </select>
        <button class="btn" onClick=${() => setGhost({ wells: presetWells(preset, levels), notes: [presets[preset]] })}>${T.plate.showPreset}</button>
      </div>
    </section>
    <section>
      <h3>${T.plate.fromNamesTitle}</h3>
      <p class="muted">${T.plate.fromNamesLead}</p>
      <div class="actions">
        <button class="btn" disabled=${!sugg?.wells} onClick=${() => setGhost({ wells: sugg.wells, notes: sugg.notes || [] })}>${T.plate.showSuggestion}</button>
        <button class="btn" onClick=${() => fileRef.current && fileRef.current.click()}>${T.plate.importLayout}</button>
        <button class="btn quiet" onClick=${() => saveFile(`/sessions/${sessionId.value}/export/layout.csv?download=1`, "layout.csv")}>${T.plate.exportLayout}</button>
        <input type="file" ref=${fileRef} accept=".csv,.xlsx,.txt" style="display:none" onChange=${(e) => e.target.files[0] && importLayout(e.target.files[0])} />
      </div>
    </section>
  </div>`;
}

// ------------------------------------------------------------------ inspector: channels
function ChannelsTab() {
  const s = state.value?.session ?? {};
  const det = s.channel_detection ?? {};
  const names = s.source?.channel_names ?? [];
  const roles = ["fsc", "ssc", "classification", "reporter", "time"];
  // channels the Assistant proposes: shown beside the channel in use until the bundle is accepted or dismissed
  const prop = Object.assign({}, ...(bundle.value?.entries || []).filter((e) => e.form === "channels").map((e) => Object.fromEntries(Object.entries(e.values || {}).map(([k, v]) => [k, { v, origin: e.origins?.[k] }]))));
  return html`<div class="insp-body">
    <p class="muted">${det.confident === false ? T.plate.channelsUnsure : T.plate.channelsLead}</p>
    <dl class="channels">
      ${roles.map((r) => {
        const cand = det.candidates?.[r] ?? [];
        const cur = s.channels?.[r] ?? "";
        const waiting = bundle.value?.entries.find((e) => e.form === "channels" && r in e.values);
        const why = cand.find((c) => c.name === cur)?.why;
        return html`<dt>${T.channels[r] ?? T.plate.timeChannel}</dt>
          <dd>
            <select class="field" value=${prop[r]?.v ?? cur} onChange=${(e) => waiting ? correctEntry(waiting, { [r]: e.target.value || null }) : send([{ type: "set_channels", [r]: e.target.value || null }])} aria-label=${T.channels[r] ?? r}>
              ${r === "time" ? html`<option value="">${T.plate.noTime}</option>` : null}
              ${names.map((n) => html`<option value=${n}>${n}</option>`)}
            </select>
            ${prop[r] && prop[r].v !== cur ? html`<span class="why proposed" title=${prop[r].origin ? T.assist.filledFrom(prop[r].origin) : undefined}>${T.assist.proposedChannel(cur || "–", prop[r].v || T.plate.noTime)}</span>` : null}
            ${why ? html`<span class="why">${T.plate.chosenBecause(why)}</span>` : null}
            ${cand[1] ? html`<span class="why">${T.plate.runnerUp(cand[1].name, cand[1].why)}</span>` : null}
          </dd>`;
      })}
    </dl>
  </div>`;
}

// ------------------------------------------------------------------ inspector: panel
const UNITS = ["pg/mL", "ng/mL", "µg/mL", "U/mL"];

function PanelTab() {
  const panel = state.value?.session?.panel;
  const files = analysis.value?.files;
  const [lib, setLib] = useState([]);
  const [choice, setChoice] = useState("");
  const [draft, setDraftState] = useState(null);
  const appliedDraft = useRef(null);
  const [paste, setPaste] = useState("");
  const [explicit, setExplicit] = useState(false);
  const [msg, setMsg] = useState(null);
  // how the panel is described: from the library, one analyte, or a mix built bead by bead
  const [mode, setMode] = useState("mix");
  // fields filled by the Assistant, with where each value came from ("you said", "from the files", ...)
  const [origins, setOrigins] = useState({});
  const fileRef = useRef(null);
  useEffect(() => { getJSON("/panels").then((r) => setLib(r.panels || [])).catch(() => {}); }, []);
  // the bundle shown in the form (its count; -1 when the form has not yet placed the waiting entries)
  const shownTick = useRef(-1);
  // the form's draft of a panel as applied (or an empty one)
  const draftOf = (p) => {
    const d = JSON.parse(JSON.stringify(p || { name: "", unit: "pg/mL", standards: { levels: 8, step: 4 }, beads: [] }));
    d.beads = (d.beads || []).map((x) => ({ ...x, concentrations: x.concentrations ? x.concentrations.join("; ") : "" }));
    d.pending = (d.pending || []).map((x) => ({ analyte: x.analyte || "", top: x.top ?? "" }));
    return d;
  };
  const fresh = (p) => {
    const d = draftOf(p);
    appliedDraft.current = d;
    setExplicit(d.beads.some((x) => x.concentrations));
    setDraftState(d);
    setOrigins({});
    setMsg(null);
    const n = d.beads.length + d.pending.length;
    setMode(n === 1 && !d.beads[0]?.concentrations ? "one" : n === 0 && files?.clusters?.length === 1 && (files.clusters[0].peaks || []).length === 1 ? "one" : "mix");
  };
  // a new panel from the server (an edit, an undo) is shown as applied, with the waiting entries placed on it again
  useEffect(() => { fresh(panel); shownTick.current = -1; }, [panel]);
  // entries the Assistant prepared for this form are placed into its fields, marked with their origin
  // The form shows the panel entries of the bundle, also when the tab is opened later. A new bundle replaces what
  // the previous one had placed: the form starts again from the applied panel (keeping the operator's own unapplied
  // typing only when the Assistant had filled nothing) and takes the new entries.
  useEffect(() => {
    if (!draft) return;
    if (shownTick.current === bundleTick.value) return;
    const replaced = shownTick.current !== -1;
    shownTick.current = bundleTick.value;
    takeFill("panel");
    const entries = (bundle.value?.entries || []).filter((e) => e.form === "panel");
    const hadFill = Object.keys(origins).length > 0;
    if (!entries.length) { if (replaced && hadFill) fresh(panel); return; }
    let d = draftOf(null);
    let org = {};
    for (const e of entries) {
      const v = e.values || {};
      if (v.name != null) d.name = v.name;
      if (v.unit != null) d.unit = v.unit;
      if ("levels" in v || "step" in v) d.standards = { ...d.standards, ...("levels" in v ? { levels: v.levels } : {}), ...("step" in v ? { step: v.step } : {}) };
      for (const b of v.beads || []) {
        if (b.id) {
          const row = { id: b.id, size: b.id[0], analyte: b.analyte ?? "", top: b.top ?? "", concentrations: b.concentrations?.join("; ") || "" };
          const k = d.beads.findIndex((x) => x.id === b.id);
          if (k >= 0) d.beads[k] = { ...d.beads[k], ...Object.fromEntries(Object.entries(row).filter(([, x]) => x !== "")) }; else d.beads.push(row);
          d.pending = d.pending.filter((x) => normalName(x.analyte) !== normalName(b.analyte));
        } else if (b.analyte) {
          const k = d.pending.findIndex((x) => normalName(x.analyte) === normalName(b.analyte));
          const row = { analyte: b.analyte, top: b.top ?? "" };
          if (k >= 0) d.pending[k] = { ...d.pending[k], ...row }; else d.pending.push(row);
        }
      }
      d.top_confirmed = v.top_confirmed != null ? !!v.top_confirmed : false;
      org = { ...org, ...(e.origins || {}) };
      markFilled(e, Object.keys(e.origins || {}));
    }
    const order = [...LADDER.A, ...LADDER.B];
    d.beads.sort((p, q) => order.indexOf(p.id) - order.indexOf(q.id));
    setDraftState(d);
    setExplicit(d.beads.some((x) => x.concentrations));
    setOrigins(org);
    setMode(d.beads.length + d.pending.length === 1 && !d.beads[0]?.concentrations ? "one" : "mix");
  }, [fillQueue.value, !!draft, bundleTick.value, panel]);
  const buildRef = useRef(null);
  // the engine reads a pasted certificate (POST /panels/certificate): lines matched to beads, values converted to
  // the panel's unit with a note, and the lines it cannot read; the table is filled only when the operator accepts
  const [cert, setCert] = useState(null);
  // what a reading of the certificate depends on besides the text: the panel's unit and its beads
  const certSig = () => `${draft?.unit}|${(draft?.beads || []).map((x) => `${x.id}:${x.analyte}`).join("|")}`;
  useEffect(() => {
    if (!paste.trim()) { setCert(null); return undefined; }
    let live = true;
    const t = setTimeout(() => {
      const sig = certSig();
      postJSON("/panels/certificate", { text: paste, panel: buildRef.current ? buildRef.current() : null })
        .then((r) => { if (live) setCert({ ...r, forText: paste, forPanel: sig }); })
        .catch((e) => { if (live) setCert({ failed: e.message, forText: paste, forPanel: sig }); });
    }, 300);
    return () => { live = false; clearTimeout(t); };
  }, [paste, draft?.unit, draft?.beads?.map((x) => `${x.id}:${x.analyte}`).join("|")]);
  // what stands in the form goes with every question to the Assistant; the bar above the page can accept or discard
  useEffect(() => {
    if (!draft) return;
    publishDraft("panel", draft === appliedDraft.current ? null : { name: draft.name || "", unit: draft.unit, levels: draft.standards?.levels ?? null, step: draft.standards?.step ?? null,
      beads: [...draft.beads.map((x) => ({ id: x.id, analyte: x.analyte || "", top: x.top ?? "" })), ...(draft.pending || []).map((x) => ({ id: null, analyte: x.analyte, top: x.top ?? "" }))] });
  }, [draft]);
  const bodyRef = useRef(null);
  useEffect(() => {
    const a = fieldAsk.value;
    if (!a || a.form !== "panel" || !draft) return undefined;
    const total = draft.beads.length + (draft.pending || []).length;
    if (["analyte", "id", "top"].includes(a.field) && total <= 1) setMode("one");
    if (a.field === "id" && a.value) {
      const code = a.value;
      const pend = draft.pending || [];
      const named = a.analyte ? pend.findIndex((x) => normalName(x.analyte) === normalName(a.analyte)) : -1;
      const namedBead = a.analyte ? draft.beads.findIndex((x) => normalName(x.analyte) === normalName(a.analyte)) : -1;
      if (named >= 0) {
        // the analyte the question names takes the code the operator chose
        const p0 = pend[named];
        const order = [...LADDER.A, ...LADDER.B];
        const beads = [...draft.beads.filter((x) => x.id !== code), { id: code, size: code[0], analyte: p0.analyte, top: p0.top ?? "" }].sort((p, q) => order.indexOf(p.id) - order.indexOf(q.id));
        setDraft({ ...draft, beads, pending: pend.filter((_, i) => i !== named) });
      } else if (namedBead >= 0) {
        setDraft({ ...draft, beads: draft.beads.map((x, i) => (i === namedBead ? { ...x, id: code, size: code[0] } : x)) });
      } else if (!draft.beads.length && pend.length) {
        // the first analyte without a code takes the code the operator chose
        const [p0, ...rest] = pend;
        setDraft({ ...draft, beads: [{ id: code, size: code[0], analyte: p0.analyte, top: p0.top ?? "" }], pending: rest });
      } else if (draft.beads.length === 1) setDraft({ ...draft, beads: [{ ...draft.beads[0], id: code, size: code[0] }] });
      else if (!draft.beads.some((x) => x.id === code)) setDraft({ ...draft, beads: [...draft.beads, { id: code, size: code[0], analyte: "", top: "" }] });
    }
    // after the form has rendered: focus the field (the first empty one of its kind) and mark it for a moment
    const t = setTimeout(() => {
      const els = [...(bodyRef.current?.querySelectorAll(`[data-field="${a.field}"]`) || [])];
      const el = els.find((x) => !x.value) || els[0];
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.focus({ preventScroll: true });
      el.classList.remove("asked"); void el.offsetWidth; el.classList.add("asked");
      setTimeout(() => el.classList.remove("asked"), 2600);
    }, 80);
    return () => clearTimeout(t);
  }, [fieldAsk.value]);
  if (!draft) return null;
  const ids = draft.beads.map((x) => x.id);
  const order = [...LADDER.A, ...LADDER.B];
  const toggle = (id) => {
    const beadsNew = ids.includes(id) ? draft.beads.filter((x) => x.id !== id)
      : [...draft.beads, { id, size: id[0], analyte: "", top: "" }].sort((p, q) => order.indexOf(p.id) - order.indexOf(q.id));
    setDraft({ ...draft, beads: beadsNew });
  };
  const setBead = (id, k, v) => setDraft({ ...draft, ...(k === "top" || k === "concentrations" ? { top_confirmed: false } : {}), beads: draft.beads.map((x) => (x.id === id ? { ...x, [k]: v } : x)) });
  const pbeads = draft.beads.map((x) => ({ ...x, ...codeBead(x.id, ids) }));
  // the value the engine read for a bead in the panel now applied
  const readAs = (id) => { const pb = panel?.beads?.find((x) => x.id === id); const f = UNIT_FACTORS[panel?.unit]?.[draft.unit] ?? (panel?.unit === draft.unit ? 1 : null); return pb?.top > 0 && f ? `= ${num(pb.top * f)}` : ""; };
  // a field the Assistant filled: its colour, and where the value came from on pointing
  const org = (k) => origins[k];
  const fillCls = (k) => (org(k) ? " filled" : "");
  const fillTitle = (k) => (org(k) ? T.assist.filledFrom(org(k)) : undefined);
  // the source of a value the Assistant filled, written beside the field
  const om = (k) => (org(k) ? html`<span class="origin-mark">${org(k)}</span>` : null);

  const build = (extraTops = {}, source = draft, useSeries = explicit) => {
    const quantity = (raw) => {
      if (raw === "" || raw == null) return null;
      const n = panelNumber(raw);
      return Number.isFinite(n) ? String(n) : String(raw).trim();
    };
    const out = {
      ...source, name: source.name || T.plate.customName, top_confirmed: source.top_confirmed ?? false,
      // The same numeric values feed the unit switch, preview and engine.
      standards: { levels: String(source.standards?.levels ?? "").trim() || null, step: useSeries ? null : String(source.standards?.step ?? "").trim() || null },
      beads: [
        ...source.beads.map((x) => {
          const top = extraTops[x.id] ?? x.top;
          const b = { ...(x.note != null ? { note: x.note } : {}), id: x.id, size: x.size || x.id[0], analyte: (x.analyte || "").trim() || x.id, top: quantity(top) };
          // the concentrations of a series are separated by semicolons or line breaks, so that a comma may group thousands
          if (useSeries && x.concentrations) b.concentrations = String(x.concentrations).split(/\s*[;\n]\s*/).map((t) => t.trim()).filter(Boolean).map(quantity);
          return b;
        }),
        // an analyte whose bead code is not known yet goes as a bead without code; the engine keeps it as pending
        ...(source.pending || []).filter((x) => (x.analyte || "").trim()).map((x) => ({ analyte: x.analyte.trim(), top: quantity(x.top) })),
      ],
    };
    delete out.pending;
    return out;
  };
  buildRef.current = build;
  function setDraft(next, useSeries = explicit) {
    if (next.top_confirmed && (next.unit !== draft.unit || JSON.stringify(next.beads) !== JSON.stringify(draft.beads)
        || JSON.stringify(next.pending) !== JSON.stringify(draft.pending) || useSeries !== explicit)) {
      next = { ...next, top_confirmed: false };
    }
    setDraftState(next);
    const entry = bundle.value?.entries.find((x) => x.form === "panel");
    if (!entry) return;
    const { name, unit, standards, top_confirmed, beads } = build({}, next, useSeries);
    const fields = { name, unit, ...standards, top_confirmed, beads: beads.map(({ size, note, ...row }) => row) };
    const patch = Object.fromEntries(Object.entries(fields).filter(([key, value]) =>
      key === "beads" || key === "top_confirmed" || String(entry.values[key] ?? "") !== String(value ?? "")));
    setOrigins(correctEntry(entry, patch));
  }
  function changeUnit(unit) {
    const factor = UNIT_FACTORS[draft.unit]?.[unit];
    let invalid = false;
    const convert = (v) => {
      if (v == null || v === "") return v;
      const n = panelNumber(v) * factor;
      if (!Number.isFinite(n)) { invalid = true; return v; }
      return String(Number(n.toPrecision(15)));
    };
    const row = (b) => ({ ...b, top: convert(b.top),
      concentrations: b.concentrations?.split(/\s*[;\n]\s*/).map(convert).join("; ") });
    const next = { ...draft, unit, top_confirmed: false, beads: draft.beads.map(row), pending: draft.pending.map(row) };
    if (invalid) {
      setMsg("Check the concentrations and write them without grouping separators before changing units.");
      return false;
    }
    setDraft(next);
    return true;
  }
  const certCurrent = !!cert && cert.forText === paste && cert.forPanel === certSig();
  const apply = (extraTops, confirmed) => {
    const p = build(extraTops);
    if (confirmed !== undefined) p.top_confirmed = confirmed;
    // a refusal of the engine (a number it cannot read, for example) is shown here, at the panel
    return send([{ type: "set_panel", panel: p }], { reason: T.plate.reasonPanel, source: Object.keys(origins).length ? "assistant" : "operator" })
      .then((r) => { setMsg(r ? T.plate.panelApplied : lastRefusal.value); if (!r) notice.value = null; else { setOrigins({}); clearFilled("panel"); } return r; });
  };
  const importPanel = async (file) => {
    const form = new FormData();
    form.append("file", file, file.name);
    try {
      const data = await postForm("/panels/import", form);
      if (data?.panel) { fresh(data.panel); setMsg(T.plate.panelImported(file.name)); } else setMsg(T.plate.importFailed);
    } catch (e) { setMsg(e.message || T.plate.importFailed); }
  };
  const normPanel = (p) => {
    if (!p) return null;
    const nstr = (x) => (x == null || x === "" ? null : Number.isFinite(panelNumber(x)) ? panelNumber(x) : String(x).trim());
    return {
      name: p.name || "", unit: p.unit || "pg/mL", top_confirmed: !!p.top_confirmed,
      levels: nstr(p.standards?.levels), step: explicit ? null : nstr(p.standards?.step),
      beads: (p.beads || []).map((b) => ({
        id: b.id || null, analyte: (b.analyte || "").trim(), top: nstr(b.top),
        ...(b.concentrations?.length ? { concentrations: b.concentrations.map(nstr) } : {}),
      })),
    };
  };
  const changed = JSON.stringify(normPanel(build())) !== JSON.stringify(normPanel(panel ? { ...panel, beads: [...(panel.beads || []), ...(panel.pending || [])] } : null));
  // one analyte: its name, its bead (or not known yet), its top concentration
  const one = draft.beads[0] ?? null;
  const onePend = (draft.pending || [])[0] ?? null;
  const oneAnalyte = one ? one.analyte : onePend?.analyte ?? "";
  const oneTop = one ? one.top ?? "" : onePend?.top ?? "";
  const oneKey = one ? one.id : oneAnalyte;
  const setOne = (patch) => {
    const cur = { ...one, id: one?.id ?? "", analyte: oneAnalyte, top: oneTop, ...patch };
    if (cur.id) setDraft({ ...draft, top_confirmed: patch.top !== undefined ? false : draft.top_confirmed, beads: [{ ...cur, size: cur.id[0] }], pending: [] });
    else setDraft({ ...draft, top_confirmed: patch.top !== undefined ? false : draft.top_confirmed, beads: [], pending: [{ analyte: cur.analyte, top: cur.top }] });
  };
  const candidates = (files?.clusters || []).flatMap((c) => (c.peaks || []).flatMap((pk) => (pk.candidates || []).map((x) => x.bead)));
  const certificate = html`<section>
      <h3>${T.plate.pasteTitle}</h3>
      <p class="muted">${T.plate.pasteLead}</p>
      <textarea class="field paste" rows="4" value=${paste} onInput=${(e) => setPaste(e.target.value)} placeholder=${T.plate.pastePlaceholder} aria-label=${T.plate.pasteTitle}></textarea>
      ${paste.trim() && !certCurrent ? html`<p class="muted" role="status">${T.plate.certReading}</p>` : null}
      ${certCurrent && cert.failed ? html`<p class="field-error" role="alert">${cert.failed}</p>` : null}
      ${certCurrent && !cert.failed ? html`<div class="paste-result">
        <p>${T.plate.pasteMatched((cert.matches || []).length, pbeads.length)}</p>
        ${(cert.matches || []).length ? html`<ul class="cert-list">${cert.matches.map((m) => { const b = pbeads.find((x) => x.id === m.bead); return html`<li>
            <div class="cert-head">${b ? html`<${BeadLabel} bead=${b} />` : m.bead}<b class="mono">${num(m.value)} ${cert.unit || draft.unit}</b></div>
            <div class="cert-line mono" title=${T.plate.certLine}>${m.text}</div>
            ${m.note ? html`<div class="cert-note">${m.note}</div>` : null}</li>`; })}</ul>` : null}
        ${(cert.errors || []).length ? html`<ul class="cert-errors">${cert.errors.map((er) => html`<li><${StatusIcon} status="decide" /><div><div class="cert-line mono">${er.text}</div><div>${er.message}</div></div></li>`)}</ul>` : null}
        ${(cert.unmatched || []).length ? html`<p class="warn-text"><${StatusIcon} status="look" /> ${T.plate.notRead(cert.unmatched.length)} <span class="mono">${cert.unmatched.slice(0, 3).join("; ")}</span></p>` : null}
        ${(cert.missing || []).length ? html`<p class="warn-text"><${StatusIcon} status="look" /> ${T.plate.noLine(cert.missing.map((id) => pbeads.find((x) => x.id === id)?.analyte || id).join(", "))}</p>` : null}
        <div class="actions"><button class="btn primary" disabled=${!certCurrent || !(cert.matches || []).length}
          onClick=${() => { const tops = Object.fromEntries(cert.matches.map((m) => [m.bead, String(m.value)])); setDraft({ ...draft, top_confirmed: false, beads: draft.beads.map((x) => (tops[x.id] != null ? { ...x, top: tops[x.id] } : x)) }); setPaste(""); }}>${T.plate.fillTops((cert.matches || []).length)}</button></div>
      </div>` : null}
    </section>`;
  const series = html`<div class="form-grid" style="margin-top:var(--s3)">
        <label>${T.plate.unitLabel}${om("unit")}<select data-field="unit" class=${"field" + fillCls("unit")} title=${fillTitle("unit")} value=${draft.unit} onChange=${(e) => { if (!changeUnit(e.target.value)) e.target.value = draft.unit; }}>${!draft.unit ? html`<option value=""></option>` : null}${UNITS.map((u) => html`<option value=${u}>${u}</option>`)}</select></label>
        <label>${T.plate.levels}${om("levels")}<input data-field="levels" class=${"field num" + fillCls("levels")} title=${fillTitle("levels")} inputmode="numeric" value=${draft.standards?.levels ?? ""} onInput=${(e) => setDraft({ ...draft, standards: { ...draft.standards, levels: e.target.value } })} /></label>
        <label>${T.plate.step}${om("step")}<input data-field="step" class=${"field num" + fillCls("step")} title=${fillTitle("step")} inputmode="decimal" disabled=${explicit} value=${draft.standards?.step ?? ""} onInput=${(e) => setDraft({ ...draft, standards: { ...draft.standards, step: e.target.value } })} /></label>
      </div>`;
  return html`<div class="insp-body" ref=${bodyRef}>
    ${files?.text ? html`<section class="files-say">
      <h3>${T.plate.filesTitle}</h3>
      <p>${files.text}</p>
      ${(files.panels || []).length ? html`<details class="fits-list"><summary>${T.plate.filesFitCount((files.panels || []).length)}</summary>
        <ul>${files.panels.map((n) => html`<li>${n}</li>`)}</ul></details>` : null}
    </section>` : null}
    <section>
      <h3>${T.plate.panelTitle}</h3>
      <div class="seg panel-mode" role="group" aria-label=${T.plate.panelModeLabel}>
        ${["library", "one", "mix"].map((k) => html`<button aria-pressed=${mode === k} onClick=${() => setMode(k)}>${T.plate.panelModes[k]}</button>`)}
      </div>
      ${mode === "library" ? html`<div class="row-controls" style="margin-top:var(--s3)">
          <select class="field" value=${choice} onChange=${(e) => setChoice(e.target.value)} aria-label=${T.plate.libraryTitle}>
            <option value="">${T.plate.choosePanel}</option>
            ${lib.map((pp, i) => html`<option value=${i}>${pp.name}</option>`)}
          </select>
          <button class="btn" disabled=${choice === ""} onClick=${() => fresh({ ...lib[choice], top_confirmed: false })}>${T.plate.startFrom}</button>
        </div>
        <p class="muted small">${T.plate.libraryNote}</p>` : null}
      ${mode === "one" ? html`<div class="form-grid one-analyte" style="margin-top:var(--s3)">
          <label>${T.plate.analyte}${om(`${oneKey}.analyte`)}<input data-field="analyte" class=${"field" + fillCls(`${oneKey}.analyte`)} title=${fillTitle(`${oneKey}.analyte`)} value=${oneAnalyte} onInput=${(e) => setOne({ analyte: e.target.value })} /></label>
          <label>${T.plate.bead}${om(`${oneKey}.id`)}<select data-field="id" class=${"field" + fillCls(`${oneKey}.id`)} title=${fillTitle(`${oneKey}.id`)} value=${one?.id ?? ""} onChange=${(e) => setOne({ id: e.target.value })}>
            <option value="">${T.plate.codeUnknown}</option>
            ${[...LADDER.A, ...LADDER.B].map((id) => html`<option value=${id}>${id}${candidates.includes(id) ? ` (${T.plate.fitsFiles})` : ""}</option>`)}
          </select></label>
          <label>${T.plate.top(draft.unit)}${om(`${oneKey}.top`)}<input data-field="top" class=${"field num" + fillCls(`${oneKey}.top`)} title=${fillTitle(`${oneKey}.top`)} inputmode="decimal" value=${oneTop ?? ""} placeholder=${T.plate.missingTop} onInput=${(e) => setOne({ top: e.target.value })} /></label>
          <label>${T.plate.panelName}${om("name")}<input data-field="name" class=${"field" + fillCls("name")} title=${fillTitle("name")} value=${draft.name || ""} onInput=${(e) => setDraft({ ...draft, name: e.target.value })} /></label>
        </div>
        ${!one?.id && oneAnalyte ? html`<p class="muted small">${T.plate.codeLater}</p>` : null}` : null}
      ${mode === "library" || mode === "mix" ? html`
        ${mode === "mix" ? html`<div class="form-grid" style="margin-top:var(--s3)"><label>${T.plate.panelName}${om("name")}<input data-field="name" class=${"field" + fillCls("name")} title=${fillTitle("name")} value=${draft.name || ""} onInput=${(e) => setDraft({ ...draft, name: e.target.value })} /></label></div>
        <p class="muted small" style="margin:var(--s2) 0 var(--s1)">${T.plate.ladderLead}</p>
        <div class="bead-ladder" role="group" aria-label=${T.plate.ladderLabel}>
          ${["A", "B"].map((sz) => html`<div class="ladder-row"><span class="lab">${T.sizeName[sz]}</span>
            ${LADDER[sz].map((id) => { const on = ids.includes(id); const gb = codeBead(id, on ? ids : [...ids, id].sort((pp, q) => order.indexOf(pp) - order.indexOf(q)));
              return html`<button class=${"bead-btn" + (on ? " on" : "")} aria-pressed=${on} onClick=${() => toggle(id)} title=${on ? T.plate.removeBead(id) : T.plate.addBead(id)}>
                <${Glyph} bead=${gb} /><span class="mono">${id}</span></button>`; })}
          </div>`)}
        </div>` : null}
        ${draft.beads.length ? html`<table class="data panel-table">
          <thead><tr><th>${T.plate.bead}</th><th>${T.plate.analyte}</th><th>${explicit ? T.plate.concList(draft.unit) : T.plate.top(draft.unit)}</th></tr></thead>
          <tbody>${pbeads.map((b) => html`<tr>
            <td><span class="bead"><${Glyph} bead=${b} /><span class="code">${b.id}</span></span></td>
            <td><input class=${"field cell-input txt-input" + fillCls(`${b.id}.analyte`)} title=${fillTitle(`${b.id}.analyte`)} value=${b.analyte} onInput=${(e) => setBead(b.id, "analyte", e.target.value)} aria-label=${T.plate.analyteFor(b.id)} />${om(`${b.id}.analyte`)}</td>
            <td>${explicit ? html`<input class="field cell-input mono" value=${b.concentrations || ""} onInput=${(e) => setBead(b.id, "concentrations", e.target.value)} placeholder=${T.plate.concPlaceholder} aria-label=${T.plate.concFor(b.id)} />`
              : html`<input data-field="top" class=${"field num cell-input" + fillCls(`${b.id}.top`)} title=${fillTitle(`${b.id}.top`)} inputmode="decimal" value=${b.top ?? ""} onInput=${(e) => setBead(b.id, "top", e.target.value)} placeholder=${T.plate.missingTop} aria-label=${T.plate.topFor(b.analyte || b.id)} />`}
              ${om(`${b.id}.top`)}${readAs(b.id) ? html`<span class="read-as" title=${T.plate.readAsTitle}>${readAs(b.id)}</span>` : null}</td>
          </tr>`)}</tbody>
        </table>` : html`<p class="muted">${T.plate.noBeadsYet}</p>`}
        ${(draft.pending || []).length ? html`<p class="muted small">${T.plate.pendingAnalytes((draft.pending || []).map((x) => x.analyte).join(", "))}</p>` : null}` : null}
      ${series}
      <label class="check"><input type="checkbox" checked=${explicit} onChange=${(e) => { setExplicit(e.target.checked); setDraft(draft, e.target.checked); }} />${T.plate.explicitLabel}</label>
      <label class="check"><input type="checkbox" checked=${!!draft.top_confirmed} onChange=${(e) => setDraft({ ...draft, top_confirmed: e.target.checked })} />${T.plate.confirmed}</label>
      <div class="actions sticky-apply">
        ${(bundle.value?.entries || []).some((e) => e.form === "panel") ? html`<span class="bundle-wait">${T.plate.bundleWaits}</span>`
          : html`<button class="btn primary" disabled=${!(draft.beads.length || (draft.pending || []).some((x) => x.analyte)) || !changed} onClick=${() => apply()}>${T.plate.applyPanel}</button>`}
        <button class="btn" onClick=${() => fileRef.current && fileRef.current.click()}>${T.plate.importPanel}</button>
        ${panel ? html`<button class="btn quiet" onClick=${() => saveFile(`/sessions/${sessionId.value}/export/panel.yaml?download=1`, "panel.yaml")} title=${T.plate.templateHelp}>${T.plate.savePanelFile}</button>` : null}
        <input type="file" ref=${fileRef} accept=".yaml,.yml,.csv,.txt,.xlsx" style="display:none" onChange=${(e) => e.target.files[0] && importPanel(e.target.files[0])} />
      </div>
      ${msg ? html`<p class="muted">${msg}</p>` : null}
    </section>
    ${mode !== "one" || one?.id ? certificate : null}
  </div>`;
}

/** Analyte names compare without case, spaces and signs ("IL 6" and "il-6" are the same). */
function normalName(s) { return String(s || "").toLowerCase().replace(/[^a-z0-9α-ω]/g, ""); }

// ------------------------------------------------------------------ the step
/** Files of the folder that could not be used, named on the Plate step where the plate is first seen. */
function FileProblems({ anyRead }) {
  const items = reviewOpen.value.filter((r) => r.stage === "plate" && String(r.id).startsWith("plate:error"));
  if (!items.length) return null;
  const shown = items.slice(0, 4);
  const keep = () => send(items.map((it) => ({ type: "resolve_item", item: it.id, resolution: "kept", note: "" })), { reason: T.plate.fileProblems.keep });
  return html`<div class="file-problems" role="status" aria-label=${T.plate.fileProblems.label}>
    <span class="status"><${StatusIcon} status=${anyRead ? "look" : "decide"} /></span>
    <div class="fp-body">
      <p class="fp-lead">${anyRead ? T.plate.fileProblems.some(items.length) : T.plate.fileProblems.none(items.length)}</p>
      <ul>${shown.map((it) => html`<li>${it.detail}</li>`)}${items.length > shown.length ? html`<li class="muted">${T.plate.fileProblems.more(items.length - shown.length)}</li>` : null}</ul>
      <p class="muted">${T.plate.fileProblems.hint}</p>
    </div>
    ${anyRead ? html`<button class="btn" onClick=${keep}>${T.plate.fileProblems.keep}</button>` : null}
  </div>`;
}

export function PlateView() {
  return html`<${PlateForms} key=${draftEpoch.value} />`;
}

function PlateForms() {
  const s = state.value?.session ?? {};
  const wells = s.wells ?? {};
  const levels = s.panel?.standards?.levels ?? 8;
  const [chosen, setChosen] = useState(() => new Set(sel.well.value ? [sel.well.value] : []));
  const tab = plateTab.value;
  const setTab = (t) => { plateTab.value = t; };
  const [ghost, setGhost] = useState(null);
  const [shade, setShade] = useState("type");
  useEffect(() => { if (bundle.value) setGhost(null); }, [bundle.value]);
  useEffect(() => { if (chosen.size === 1) sel.well.value = [...chosen][0]; }, [chosen]);
  const acceptGhost = () => {
    const ws = ghost.wells || {};
    // the wells as the server read them, with their notes, expected values and tolerances
    return send([{ type: "set_wells", wells: Object.fromEntries(Object.entries(ws).map(([k, v]) => [k, { ...v, type: v.type, level: v.level ?? null, name: v.name ?? "", group: v.group ?? "", dilution: v.dilution ?? null, set: v.set ?? "1" }])) }],
      { reason: T.plate.reasonAccept, ...(ghost.fromAssistant ? { source: "assistant" } : {}) }).then((r) => { if (r) { setGhost(null); clearFilled("standards"); clearFilled("labels"); } return r; });
  };
  const counts = TYPES.map((t) => [t, Object.values(wells).filter((w) => w.type === t).length]).filter(([, n]) => n);
  // standards proposed by the Assistant stand on the map; the bar above the page accepts or discards them
  // positions that hold a file, so that a file not yet described is told apart from a position without a file
  const files = useMemo(() => new Set((analysis.value?.wells ?? []).filter((x) => x.file).map((x) => x.well)), [analysis.value]);
  return html`<div class="toolbar">
      <span class="count-note">${counts.map(([t, n]) => `${n} ${T.plate.typePlural(t, n)}`).join(", ")}</span>
      <span class="grow"></span>
      <span class="muted">${T.plate.selectHelp}</span>
    </div>
    <div class="content plate-step">
      <section class="panel map-panel">
        <div><${FileProblems} anyRead=${files.size > 0} />${ghost && !bundle.value ? html`<div class="ghost-bar" role="status">
          <span>${T.plate.ghostLead(Object.keys(ghost.wells || {}).length)}${ghost.notes?.length ? ` ${ghost.notes.join(" ")}` : ""}</span>
          <span class="grow"></span>
          <button class="btn primary" onClick=${acceptGhost} disabled=${!Object.keys(ghost.wells || {}).length}>${T.plate.accept}</button>
          <button class="btn quiet" onClick=${() => setGhost(null)}>${T.plate.discard}</button>
        </div>` : null}</div>
        <${PlateMap} wells=${wells} chosen=${chosen} setChosen=${setChosen} ghost=${ghost?.wells ?? bundleWells(bundle.value, wells)} levels=${levels} shade=${shade} files=${files} />
        <div class="map-foot">
          <div class="seg" role="group" aria-label=${T.plate.shadeBy}>
            <span class="seg-lab">${T.plate.shadeBy}</span>
            ${["type", "group", "dilution"].map((k) => html`<button aria-pressed=${shade === k} onClick=${() => setShade(k)}>${T.plate.shades[k]}</button>`)}
          </div>
          <${ShadeLegend} wells=${wells} shade=${shade} levels=${levels} files=${files} />
        </div>
      </section>
      <section class="panel inspector">
        <div class="tabs" role="tablist">
          ${["wells", "channels", "panel"].map((t) => html`<button class="tab" role="tab" aria-selected=${tab === t} onClick=${() => setTab(t)}>${T.plate.tabs[t]}</button>`)}
        </div>
        <div class="insp-scroll">
          ${tab === "wells" ? html`<${WellsTab} wells=${wells} chosen=${chosen} setChosen=${setChosen} levels=${levels} setGhost=${setGhost} ghost=${ghost} />`
            : tab === "channels" ? html`<${ChannelsTab} />` : html`<${PanelTab} />`}
        </div>
      </section>
    </div>`;
}
