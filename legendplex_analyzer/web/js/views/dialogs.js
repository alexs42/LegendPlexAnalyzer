// Dialogues: export, keyboard keys. And the review list with its actions.
import { html, useEffect, useRef, useState, signal } from "../lib.js";
import { T } from "../lang.js";
import { sessionId, reviewItems, reviewOpen, send, sel, view, lastEffects, pendingConfirm, undo, beadById, state, saveFile, analysis, notice, identityParts, sampleIdentity, sampleOfWell } from "../store.js";
import { postJSON } from "../api.js";
import { proposalPreview } from "./assistant.js";
import { num, dilutionText } from "../format.js";
import { StatusIcon, Icon } from "./common.js";
import { openReviewItem } from "./frame.js";

export const dialog = signal(null); // "export" | "keys" | null

export function Dialog({ title, onClose, children, wide = false, foot = null }) {
  const ref = useRef(null);
  useEffect(() => {
    const prev = document.activeElement;
    const first = ref.current?.querySelector("button, a, input, select, textarea");
    if (first) first.focus();
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } };
    window.addEventListener("keydown", key, true);
    return () => { window.removeEventListener("keydown", key, true); if (prev && prev.focus) prev.focus(); };
  }, []);
  return html`<div class="backdrop" onClick=${(e) => { if (e.target === e.currentTarget) onClose(); }}>
    <div class=${"dialog" + (wide ? " wide" : "")} role="dialog" aria-modal="true" aria-label=${title} ref=${ref}>
      <div class="dialog-head"><h2>${title}</h2><button class="icon-btn" onClick=${onClose} aria-label=${T.close}><${Icon} name="close" /></button></div>
      <div class="dialog-body">${children}</div>
      ${foot ? html`<div class="dialog-foot">${foot}</div>` : null}
    </div>
  </div>`;
}

function OperatorField() {
  const cur = state.value?.session?.meta?.operator ?? "";
  const [v, setV] = useState(cur);
  return html`<div class="operator-row">
    <label>${T.exportDialog.operator}<input class="field" value=${v} onInput=${(e) => setV(e.target.value)} placeholder=${T.exportDialog.operatorHint} /></label>
    <button class="btn" disabled=${v.trim() === cur} onClick=${() => send([{ type: "set_meta", operator: v.trim() }])}>${T.exportDialog.saveName}</button>
  </div>`;
}

export function ExportDialog() {
  const id = sessionId.value;
  const open = reviewOpen.value.length;
  const file = (name) => saveFile(`/sessions/${encodeURIComponent(id)}/export/${name}?download=1`, name);
  const fig = (name) => saveFile(`/sessions/${encodeURIComponent(id)}/figure/${name}`, name);
  return html`<${Dialog} title=${T.exportDialog.title} onClose=${() => { dialog.value = null; }} wide=${true}>
    ${open ? html`<p class="export-open"><${StatusIcon} status="decide" /> ${T.exportDialog.openItems(open)} <button class="link" onClick=${() => { dialog.value = null; view.leftTab.value = "review"; }}>${T.exportDialog.showOpen}</button></p>` : null}
    ${!(state.value?.session?.meta?.operator) ? html`<${OperatorField} />` : null}
    <p class="muted">${T.exportDialog.lead}</p>
    <ul class="export-list">
      ${T.exportDialog.files.map(([name, title, text]) => html`<li>
        <div><b>${title}</b><p>${text}</p></div>
        <button class="btn" onClick=${() => file(name)}>${T.exportDialog.download}</button>
      </li>`)}
    </ul>
    <h3>${T.exportDialog.figuresTitle}</h3>
    <ul class="export-list">
      ${T.exportDialog.figures.map(([name, title, text]) => html`<li>
        <div><b>${title}</b><p>${text}</p></div>
        <span class="fig-links">${["svg", "pdf", "png"].map((ext) => html`<button class="btn" onClick=${() => fig(`${name}.${ext}`)} aria-label=${T.exportDialog.figAs(title, ext.toUpperCase())}>${ext.toUpperCase()}</button>`)}</span>
      </li>`)}
    </ul>
  </${Dialog}>`;
}

export function KeysDialog() {
  return html`<${Dialog} title=${T.keys.title} onClose=${() => { dialog.value = null; }}>
    <dl class="keys">${T.keys.list.map(([k, v]) => html`<dt>${k.split(" ").map((x) => html`<kbd>${x}</kbd> `)}</dt><dd>${v}</dd>`)}</dl>
  </${Dialog}>`;
}

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

const GATE_EDITS = new Set(["refit_gate", "set_gate", "set_band", "auto_gate", "clear_well_gate", "set_gating"]);

/** The samples whose result depends on the curve model: both values, in the well and adjusted for dilution. */
function ModelDependent({ it }) {
  const samples = it.samples || [];
  if (!samples.length) return null;
  const name = (k) => { const smp = (analysis.value?.samples ?? []).find((x) => x.key === k); return smp ? [sampleIdentity(smp), smp.group, dilutionText(smp.dilution)].filter(Boolean).join(", ") : String(k).split("|").join(", "); };
  const dil = (k) => (analysis.value?.samples ?? []).find((x) => x.key === k)?.dilution || 1;
  const u = beadById.value[samples[0].bead]?.unit ?? "";
  return html`<table class="data rv-models">
    <thead><tr><th class="txt">${T.review.sample}</th><th class="txt">${T.plate.analyte}</th><th>${T.review.inWellBoth}</th><th>${T.review.adjustedBoth}</th></tr></thead>
    <tbody>${samples.map((x) => html`<tr>
      <td class="txt">${name(x.key)}${x.wells?.length ? html` <span class="muted mono">${x.wells.join(" ")}</span>` : null}</td>
      <td class="txt">${beadById.value[x.bead]?.analyte ?? x.bead}</td>
      <td>${x.model} ${x.value != null ? num(x.value) : "–"}<br />${x.other_model} ${x.other_value != null ? num(x.other_value) : "–"}</td>
      <td>${x.model} ${x.value != null ? num(x.value * dil(x.key)) : "–"}<br />${x.other_model} ${x.other_value != null ? num(x.other_value * dil(x.key)) : "–"}</td>
    </tr>`)}</tbody>
  </table>
  <p class="muted">${T.review.unitNote(u)}</p>`;
}

/** Show an action on the gates in the plots first: the result is computed and drawn dashed, nothing changes. */
async function previewAction(it, a) {
  try {
    const r = await postJSON(`/sessions/${sessionId.value}/preview`, { edits: [a.edit], base_rev: state.value?.rev });
    const well = a.edit.scope && a.edit.scope !== "plate" && !Array.isArray(a.edit.scope) ? a.edit.scope : a.edit.well ?? it.wells?.[0] ?? null;
    if (well) sel.well.value = well;
    proposalPreview.value = { edits: [a.edit], analysis: r.analysis, action: a.edit.type, well, label: a.label, source: "review" };
    view.step.value = "gates";
    view.gatesMode.value = well ? "well" : "plate";
  } catch (e) {
    notice.value = { text: T.errors.refused(e.message), kind: "error" };
  }
}

/**
 * What was decided on a resolved item, by whom and when. The item carries the decision (`resolution`, `note`); the
 * session keeps who made it and when (`session.resolved[id]`), also for an item resolved by carrying out its action.
 */
function resolutionText(it) {
  const rec = state.value?.session?.resolved?.[it.id] ?? {};
  const decision = it.resolution || rec.resolution || T.review.decided;
  const note = it.note || rec.note || "";
  return `${T.review.resolvedBy(decision, rec.by || T.review.operator, when(rec.at))}${note ? `. ${T.review.noteLead}: ${note}` : ""}.`;
}

/** The samples an item names, with their matrix or calibration set, when the plate holds more than one of them. */
function idsOf(it) {
  const ip = identityParts.value;
  if (!(ip.matrix || ip.set) || !it.wells?.length) return "";
  const ids = [...new Set(it.wells.map((w) => sampleOfWell.value.get(w)).filter(Boolean).map((s) => [sampleIdentity(s), dilutionText(s.dilution)].join(", ")))];
  return ids.slice(0, 3).join("; ") + (ids.length > 3 ? " …" : "");
}

function ReviewItem({ it, open, onToggle }) {
  const [note, setNote] = useState("");
  const [keeping, setKeeping] = useState(false);
  const acts = (it.actions || []).filter((a) => a.edit);
  const keep = acts.find((a) => a.edit?.type === "resolve_item");
  const others = acts.filter((a) => a !== keep);
  const resolve = (resolution) => send([{ type: "resolve_item", item: it.id, resolution, note }], { reason: note || resolution });
  return html`<li class=${"rv" + (open ? " open" : "") + (it.resolved ? " done" : "") + (it.severity === "note" ? " note" : "")}>
    <button class="rv-head" aria-expanded=${open} onClick=${() => { onToggle(); openReviewItem(it); }}>
      <span class="rv-icon">${it.resolved ? html`<svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true"><rect x="2.5" y="2.5" width="7" height="7" fill="var(--ink-2)" /></svg>`
        : it.severity === "note" ? html`<svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="1.75" fill="var(--ink-2)" /></svg>` : html`<${StatusIcon} status=${it.severity} size=${11} />`}</span>
      <span class="rv-title">${it.title}${it.wells?.length ? html`<span class="rv-wells mono">${it.wells.slice(0, 6).join(" ")}${it.wells.length > 6 ? " …" : ""}</span>` : null}${idsOf(it) ? html`<span class="rv-ids">${idsOf(it)}</span>` : null}</span>
    </button>
    ${open ? html`<div class="rv-body">
      <p>${it.detail}</p>
      ${it.kind === "model_dependent" ? html`<${ModelDependent} it=${it} />` : null}
      ${it.kind === "column_not_used" && it.columns?.length ? html`<p>${T.review.columnsNotUsed(it.columns)}</p>` : null}
      ${it.resolved ? html`<p class="muted">${resolutionText(it)}</p>
        <button class="btn quiet" onClick=${() => send([{ type: "reopen_item", item: it.id }])}>${T.review.reopen}</button>`
        : it.severity === "note" && !acts.length ? null : html`<div class="actions">
          ${others.map((a) => html`${GATE_EDITS.has(a.edit.type) ? html`<button class="btn quiet" onClick=${() => previewAction(it, a)}>${T.review.previewOf(a.label)}</button>` : null}
            <button class="btn" onClick=${() => { proposalPreview.value = null; send([a.edit], { reason: a.label }); }}>${a.label}</button>`)}
          ${keeping ? null : html`<button class="btn quiet" onClick=${() => setKeeping(true)}>${keep?.label || T.review.keep}</button>`}
        </div>
        ${keeping ? html`<div class="keep-row">
          <input class="field" placeholder=${T.review.notePlaceholder} value=${note} onInput=${(e) => setNote(e.target.value)} aria-label=${T.review.noteLabel} />
          <button class="btn primary" onClick=${() => resolve(keep?.edit?.resolution || "kept")}>${T.review.keep}</button>
        </div>` : null}`}
    </div>` : null}
  </li>`;
}

export function ReviewList() {
  const items = reviewItems.value;
  const [open, setOpen] = useState(null);
  const [notesOpen, setNotesOpen] = useState(false);
  // quiet notes are kept apart, below the list, in a closed section; they do not count as open items
  const notes = items.filter((r) => r.severity === "note" && !r.resolved);
  const pending = items.filter((r) => !r.resolved && r.severity !== "note");
  const done = items.filter((r) => r.resolved);
  if (!items.length) return html`<p class="list-caption">${T.noReview}</p>`;
  // keyed by the item, so that an opened note field stays with its item when the list changes
  const row = (it) => html`<${ReviewItem} key=${it.id} it=${it} open=${open === it.id} onToggle=${() => setOpen(open === it.id ? null : it.id)} />`;
  return html`<div class="review">
    ${pending.length ? html`<ul class="rv-list">${pending.map(row)}</ul>` : html`<p class="list-caption">${T.noReview}</p>`}
    ${done.length ? html`<p class="list-caption">${T.review.resolved(done.length)}</p><ul class="rv-list">${done.map(row)}</ul>` : null}
    ${notes.length ? html`<button class="rv-notes-head" aria-expanded=${notesOpen} onClick=${() => setNotesOpen(!notesOpen)}>
        <${Icon} name=${notesOpen ? "down" : "right"} size=${14} />${T.review.notes(notes.length)}</button>
      ${notesOpen ? html`<ul class="rv-list notes">${notes.map(row)}</ul>` : null}` : null}
  </div>`;
}

/** One sentence on the effects of an edit: how many results changed, and the largest group of them. */
/** A result counts as changed when its status or its shown number changed; a censored bound that moved with its
 * limit is told by the sentence about the limit instead. */
export function listedEffects(list) {
  return (list || []).filter((e) => e.status_before !== e.status_after || (e.before == null) !== (e.after == null)
    || (e.before != null && e.after != null && num(e.before) !== num(e.after)));
}

export function effectsSentence(list, limits = [], maxLimits = 2) {
  const shown = listedEffects(list);
  const parts = [];
  if (shown.length) {
    const groups = new Map();
    for (const e of shown) {
      const k = `${e.bead}|${e.status_after ?? ""}`;
      groups.set(k, (groups.get(k) || 0) + 1);
    }
    const [top, n] = [...groups.entries()].sort((a, b) => b[1] - a[1])[0];
    const [bead, st] = top.split("|");
    const an = beadById.value[bead]?.analyte ?? bead;
    parts.push(T.effects.sentence(shown.length, n > 1 ? T.effects.mostly(n, an, st ? T.concStatus[st] ?? st : "") : ""));
  }
  for (const l of (limits || []).slice(0, maxLimits)) {
    const b = beadById.value[l.bead];
    parts.push(T.effects.limit(T.effects.limitNames[l.limit] ?? l.limit, l.analyte ?? b?.analyte ?? l.bead, num(l.before), num(l.after), b?.unit ?? "", l.n ?? 0));
  }
  if ((limits || []).length > maxLimits) parts.push(T.effects.moreLimits(limits.length - maxLimits));
  return parts.length ? parts.join(" ") : T.effects.none;
}

/** A value as the table shows it: the number, or the bound of a censored value. */
function shownValue(v, status, bound) {
  if (v != null) return num(v);
  if (bound != null && status === "below LOD") return `< ${num(bound)}`;
  if (bound != null && status === "above ULOQ") return `> ${num(bound)}`;
  return "–";
}

function EffectsTable({ list }) {
  const rows = listedEffects(list);
  if (!rows.length) return null;
  return html`<table class="data effects-table">
    <colgroup><col style="width:56px" /><col style="width:24%" /><col /><col /></colgroup>
    <thead><tr><th>${T.ui.well}</th><th class="txt">${T.plate.analyte}</th><th>${T.effects.before}</th><th>${T.effects.after}</th></tr></thead>
    <tbody>${rows.slice(0, 400).map((e) => html`<tr>
      <td>${e.well ?? e.sample ?? ""}</td><td class="txt">${e.analyte ?? beadById.value[e.bead]?.analyte ?? e.bead}</td>
      <td><span class="ev">${shownValue(e.before, e.status_before, e.bound_before)}</span><span class="es">${e.status_before ? T.concShort[e.status_before] ?? e.status_before : ""}</span></td>
      <td><span class="ev">${shownValue(e.after, e.status_after, e.bound_after)}</span><span class="es">${e.status_after ? T.concShort[e.status_after] ?? e.status_after : ""}</span></td>
    </tr>`)}</tbody>
  </table>
  ${rows.length > 400 ? html`<p class="muted">${T.effects.firstOf(400, rows.length)}</p>` : null}`;
}

/** The line shown after an edit that changed results elsewhere, with the list and undo at hand. */
export function EffectsBar() {
  const e = lastEffects.value;
  if (!e) return null;
  const listed = listedEffects(e.list).length;
  return html`<div class="effects-bar" role="status">
    <span>${effectsSentence(e.list, e.limits, 1)}</span>
    ${listed ? html`<button class="btn quiet" onClick=${() => { dialog.value = "effects"; }}>${T.effects.show}</button>` : null}
    <button class="btn quiet" onClick=${() => { undo(); }}>${T.undo}</button>
    <button class="icon-btn" onClick=${() => { lastEffects.value = null; }} aria-label=${T.close}><${Icon} name="close" size=${16} /></button>
  </div>`;
}

export function EffectsDialog() {
  const e = lastEffects.value;
  return html`<${Dialog} title=${T.effects.title} onClose=${() => { dialog.value = null; }} wide=${true}>
    <p>${e ? effectsSentence(e.list, e.limits) : T.effects.none}</p>
    ${e?.list?.length ? html`<${EffectsTable} list=${e.list} />` : null}
  </${Dialog}>`;
}

/** Before an action on the whole plate: what it would change, and the choice to apply it or not. */
export function ConfirmDialog() {
  const p = pendingConfirm.value;
  if (!p) return null;
  const close = () => { pendingConfirm.value = null; };
  // the buttons stay in view below the list, however long it is
  const foot = html`<div class="actions"><button class="btn primary" onClick=${() => { send(p.edits, { reason: p.reason }); close(); }}>${p.label}</button>
      <button class="btn quiet" onClick=${close}>${T.curves.cancel}</button></div>`;
  return html`<${Dialog} title=${p.label} onClose=${close} wide=${true} foot=${foot}>
    <p>${p.list == null ? T.effects.unknown : effectsSentence(p.list, p.limits)}</p>
    ${p.list?.length ? html`<${EffectsTable} list=${p.list} />` : null}
  </${Dialog}>`;
}
