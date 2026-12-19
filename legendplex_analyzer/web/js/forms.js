// What stands in the forms of the Plate step, shared with the Assistant: the forms publish their unapplied values
// (`formDraft`, sent with every question as view.draft), and the Assistant's prepared entries are placed into the
// real fields (`fillQueue`), where the operator can correct them before accepting.
import { batch, signal } from "./lib.js";

/** The tab open in the inspector of the Plate step: "wells", "channels" or "panel". */
export const plateTab = signal("wells");

/** Unapplied values of the forms: {panel, wells, channels, session}. */
export const formDraft = signal({});
export function publishDraft(form, value) {
  const cur = formDraft.value;
  if (JSON.stringify(cur[form]) === JSON.stringify(value)) return;
  const next = { ...cur };
  if (value == null) delete next[form];
  else next[form] = value;
  formDraft.value = next;
}

/**
 * Entries of the Assistant waiting to be placed into a form: [{id, form, values, origins, why, edits}]. A form takes
 * the entries meant for it, fills its fields and marks them; `filled` then lists what stands in the forms.
 */
export const fillQueue = signal([]);
/** Entries placed in the forms and not yet accepted or discarded: [{id, form, fields, why}]. */
export const filled = signal([]);
/** What happened to the last entries: {kind: "applied", n, rev} for the Undo of entries applied after agreement. */
export const fillResult = signal(null);

/** Take the queued entries for one form, leaving the others in the queue. */
export function takeFill(form) {
  const mine = fillQueue.value.filter((e) => e.form === form);
  if (mine.length) fillQueue.value = fillQueue.value.filter((e) => e.form !== form);
  return mine;
}

/** Record which fields an entry filled, for the bar and for marking the fields. */
export function markFilled(entry, fields) {
  filled.value = [...filled.value.filter((x) => x.id !== entry.id), { id: entry.id, form: entry.form, fields, why: entry.why, edits: entry.edits, values: entry.values, check: entry.check || null, checkItems: entry.check_items || [] }];
}
export function clearFilled(form) {
  filled.value = form ? filled.value.filter((x) => x.form !== form) : [];
}

/** The bead codes of the two sizes, in the order of their classification signal. */
export const LADDER = { A: ["A4", "A5", "A6", "A7", "A8", "A9", "A10"], B: ["B2", "B3", "B4", "B5", "B6", "B7", "B8", "B9"] };

/** Bead glyph for a code, sized by its class and coloured by its place in a list of codes of the same size. */
export function codeBead(id, list) {
  const size = id[0];
  const same = list.filter((x) => x[0] === size);
  const rank = Math.max(0, same.indexOf(id));
  return { id, size, rank, of: Math.max(1, same.length) };
}

/**
 * A field to open and mark, asked for by a question of the Assistant: {form, field, value, n}. With a value (a bead
 * code the operator chose in the question), the form also takes it. `n` makes every request new.
 */
export const fieldAsk = signal(null);
let askCount = 0;
export function askField(form, field, value = null, analyte = null, wells = null) { fieldAsk.value = { form, field, value, analyte, wells, n: ++askCount }; }

/**
 * The field a question of the Assistant is about: the question's own form and field when it names them, otherwise
 * read from its words. Null when no field is concerned.
 */
export function questionTarget(q) {
  if (q?.form && q?.field) return { form: q.form, field: q.field, analyte: q.analyte || null, wells: q.wells || null };
  const t = String(q?.text || "").toLowerCase();
  if (/bead code|which bead|code of the|bead does|code does/.test(t)) return { form: "panel", field: "id" };
  if (/top (standard )?concentration|top standard|highest standard|\bc7\b/.test(t)) return { form: "panel", field: "top" };
  if (/\bunit\b/.test(t)) return { form: "panel", field: "unit" };
  if (/how many (standard )?levels|number of (standard )?levels/.test(t)) return { form: "panel", field: "levels" };
  if (/dilution step|step between|fold (dilution|step)/.test(t)) return { form: "panel", field: "step" };
  if (/dilution/.test(t)) return { form: "wells", field: "dilution" };
  if (/name of the panel|panel name/.test(t)) return { form: "panel", field: "name" };
  if (/which analyte|analyte/.test(t)) return { form: "panel", field: "analyte" };
  return null;
}

/**
 * The bundle of entries the Assistant has prepared and that wait for the operator: {id, entries, conflicts}, or null.
 * The forms and map display the complete draft. Accept applies the latest readings and the server returns
 * the earlier values for a separate Keep decision. Each new bundle replaces the preceding draft.
 */
export const bundle = signal(null);
/** Counts the bundles shown, so that a form can tell that the entries it shows have been replaced. */
export const bundleTick = signal(0);
export const corrections = signal({});

/** Keep local changes with the entry the operator saw. Only the changed fields travel back to the server. */
export function correctEntry(entry, patch, layout = null) {
  const b = bundle.value;
  if (!entry || !b) return;
  const original = b.entries.find((e) => e.id === entry.id);
  if (!original) return;
  const { by_well, ...common } = patch;
  const values = { ...original.values, ...common };
  const origins = { ...original.origins };
  for (const k of Object.keys(common)) origins[k] = "in the form";
  for (const fields of Object.values(by_well || {}))
    for (const k of Object.keys(fields)) origins[k] = "in the form";
  const replaces = [];
  const changed = (key, field, value, place = {}) => {
    const old = original.against?.[key];
    if (String(old ?? "") !== String(value ?? ""))
      replaces.push({ ...place, field, old, new: value });
  };
  let edits = original.edits;
  if (entry.form === "panel") {
    for (const k of ["name", "unit", "levels", "step", "top_confirmed"]) changed("panel:" + k, k, values[k] ?? (k === "top_confirmed" ? false : null));
    changed("panel:beads", "beads", values.beads.map((x) => x.id || x.analyte).sort());
    for (const bead of values.beads) {
      const key = bead.id || bead.analyte;
      const old = original.values.beads.find((x) => (x.id || x.analyte) === key);
      for (const k of ["top", "analyte", "id", "concentrations"]) {
        if (String(old?.[k] ?? "") !== String(bead[k] ?? "")) origins[`${key}.${k}`] = "in the form";
        changed(`bead:${key}:${k}`, k, bead[k], { bead: key });
      }
    }
  } else if (entry.form === "channels" || entry.form === "session") {
    edits = original.edits.map((edit) => ({ ...edit, ...common }));
    for (const [k, v] of Object.entries(values)) changed((entry.form === "channels" ? "channel:" : "meta:") + k, k, v);
  } else {
    const wells = layout || Object.fromEntries(Object.entries(original.edits[0].wells).map(([id, fields]) =>
      [id, Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, k in patch ? patch[k] : v]))]));
    for (const [w, fields] of Object.entries(by_well || {})) Object.assign(wells[w], fields);
    if (by_well && entry.form === "wells") {
      for (const k of Object.keys(values).filter((k) => k !== "wells")) {
        const all = new Set(Object.values(wells).map((row) => row[k]));
        values[k] = all.size === 1 ? [...all][0] : null;
      }
    }
    edits = [{ type: "set_wells", wells }];
    for (const [well, fields] of Object.entries(wells))
      for (const [k, v] of Object.entries(fields)) changed(`well:${well}:${k}`, k, v, { well });
  }
  const updated = { ...original, values, origins, replaces, edits, check_items: [] };
  corrections.value = { ...corrections.value, [entry.id]: { ...(layout ? {} : corrections.value[entry.id]), ...patch } };
  bundle.value = { ...b, entries: b.entries.map((e) => e === original ? updated : e) };
  return origins;
}

/** Follow each selected (well, field) to the entry that supplies it, including presets and labels. */
export function correctWells(ids, key, value) {
  let changed = false;
  for (const e of bundle.value?.entries || []) {
    const rows = e.edits?.find((ed) => ed.type === "set_wells")?.wells;
    if (!rows) continue;
    const selected = ids.filter((id) => rows[id] && key in rows[id]);
    if (!selected.length) continue;
    const by_well = { ...corrections.value[e.id]?.by_well };
    for (const id of selected) by_well[id] = { ...by_well[id], [key]: value };
    correctEntry(e, { by_well });
    changed = true;
  }
  return changed;
}

/** Manual form convention, shared by unit conversion, change detection and display. */
export function panelNumber(value) {
  let s = String(value ?? "").trim().replace(/−/g, "-");
  if (/^\d{1,3}(?:['’ \u00a0\u202f\u2009]\d{3})+(?:[.,]\d+)?$/.test(s))
    s = s.replace(/['’ \u00a0\u202f\u2009]/g, "").replace(",", ".");
  else if (/^[1-9]\d*(?:,\d{3})+(?:\.\d+)?$/.test(s)) s = s.replace(/,/g, "");
  else if (/^[1-9]\d{0,2}(?:\.\d{3})+(?:,\d+)$|^[1-9]\d{0,2}(?:\.\d{3}){2,}$/.test(s))
    s = s.replace(/\./g, "").replace(",", ".");
  else if (/^\d*,\d+$/.test(s)) s = s.replace(",", ".");
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(s)) return NaN;
  return Number(s);
}

/** A reset also invalidates component-local inputs and asynchronous previews, even with no bundle. */
export const draftEpoch = signal(0);
export function clearDrafts() {
  batch(() => {
    formDraft.value = {};
    corrections.value = {};
    fillQueue.value = [];
    filled.value = [];
    fieldAsk.value = null;
    fillResult.value = null;
    bundle.value = null;
    bundleTick.value++;
    draftEpoch.value++;
  });
}

export function setBundle(b) {
  const nb = b && (b.entries || []).length ? b : null;
  if (JSON.stringify(nb) === JSON.stringify(bundle.value)) return;
  if (nb && nb.id === bundle.value?.id) {
    bundle.value = { ...bundle.value, conflicts: nb.conflicts, keep_question: nb.keep_question };
    return;
  }
  corrections.value = {};
  bundle.value = nb;
  bundleTick.value++;
  filled.value = [];
  fillQueue.value = nb ? nb.entries.map((e) => ({ ...e })) : [];
}

/** The wells as the bundle would set them, for the plate map: every wells, standards and labels entry, in order. */
export function bundleWells(b, wells) {
  if (!b) return null;
  const out = {};
  for (const e of b.entries || []) {
    if (!["wells", "standards", "labels"].includes(e.form)) continue;
    const sw = (e.edits || []).find((x) => x.type === "set_wells");
    const { wells: ids = [], read, example, preset, ...values } = e.values || {};
    const rows = sw?.wells || Object.fromEntries(ids.map((id) => [id, values]));
    for (const [id, row] of Object.entries(rows)) {
      const v = { ...row };
      for (const k of ["dilution", "level"]) {
        if (typeof v[k] === "string" && Number.isFinite(panelNumber(v[k]))) v[k] = panelNumber(v[k]);
      }
      out[id] = { ...(wells?.[id] || {}), ...(out[id] || {}), ...v };
    }
  }
  return Object.keys(out).length ? out : null;
}
