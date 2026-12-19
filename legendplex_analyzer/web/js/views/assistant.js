// The Assistant (optional): a language model looks at the same plots and numbers and proposes actions from a
// closed list; only the operator applies them. Its colour is blue, used nowhere else.
import { html, useState, useEffect, useLayoutEffect, useRef, signal } from "../lib.js";
import { T } from "../lang.js";
import { getJSON, postJSON, putJSON, apiFetch } from "../api.js";
import { sessionId, sel, view, send, state, curveKey, wellById, beadById, reviewOpen, undo, analysis, reload, notice } from "../store.js";
import { plateTab, formDraft, clearDrafts, draftEpoch, fillResult, corrections, panelNumber, questionTarget, askField, LADDER, codeBead, bundle, setBundle } from "../forms.js";
import { Icon, Glyph } from "./common.js";
import { useDocuments, sourceText } from "./documents.js";
import { num } from "../format.js";

export const assistantOn = signal(false);
/** A proposal shown in the plots: {edits, analysis, kind, well, bead}. */
export const proposalPreview = signal(null);

const exchanges = signal([]);
const questionUpdates = typeof BroadcastChannel === "function" ? new BroadcastChannel("lpa-questions") : null;
if (questionUpdates) questionUpdates.onmessage = ({ data }) => {
  if (data === sessionId.value) exchanges.value = exchanges.value.map((x) => ({ ...x, expired: true }));
};
draftEpoch.subscribe(() => { proposalPreview.value = null; });
// a preview belongs to the panel and to the proposal on screen: it goes when either goes
assistantOn.subscribe((on) => { if (!on) proposalPreview.value = null; });
sel.well.subscribe((w) => { const p = proposalPreview.value; if (p && p.well && p.well !== w) proposalPreview.value = null; });
view.step.subscribe(() => { const p = proposalPreview.value; if (p && !["set_curve", "exclude_standard", "include_standard"].includes(p.action) && view.step.value !== "gates") proposalPreview.value = null; });
const config = signal(null);

async function* sse(path, body) {
  let res;
  try {
    res = await apiFetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch (e) {
    yield ["error", { message: T.errors.network }];
    return;
  }
  if (!res.ok) {
    let msg = T.ui.serverStatus(res.status), data = null;
    try { data = await res.json(); msg = data.detail || msg; } catch (e) { /* not JSON */ }
    // an approval that is missing or no longer fits: the server sends the preview again
    if (res.status === 409 && data?.preview) { yield ["refused", data]; return; }
    yield ["error", { message: msg }];
    return;
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      let ev = "message", data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) ev = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (!data) continue;
      try { yield [ev, JSON.parse(data)]; } catch (e) { /* ignore malformed */ }
    }
  }
}

export async function loadConfig() {
  try { config.value = await getJSON("/assistant/config"); } catch (e) { config.value = { error: e.message }; }
}

function current() {
  const c = config.value;
  if (!c?.settings) return {};
  const name = c.settings.provider;
  const st = (c.providers || []).find((p) => p.provider === name) || {};
  const model = c.settings[name]?.model;
  return { name, st, model: model && model !== "auto" ? model : (st.models?.[0] || st.model || model || "") };
}

const isOutside = (loc) => !!loc && loc !== "network";

async function ask(task, args, label) {
  const ex = { id: Math.random().toString(36).slice(2), task, args, label, status: T.assist.sending, answer: null, error: null, sent: null, progress: null, runId: null, t0: Date.now() };
  exchanges.value = [...exchanges.value, ex];
  // a new object on every change: components skip props that are unchanged by identity
  const update = (patch) => { exchanges.value = exchanges.value.map((x) => (x.id === ex.id ? { ...x, ...patch } : x)); };
  if (isOutside(current().st?.location)) {
    try {
      const pv = await postJSON(`/sessions/${sessionId.value}/assistant/ask`, { task, ...args, preview: true });
      if (isOutside(pv.location)) { update({ status: null, confirm: pv }); return; }
    } catch (e) {
      update({ status: null, error: e.message });
      return;
    }
  }
  await run(ex.id, task, args);
}

/** Send a question or task with any approval, and follow the answer as it streams in. A refusal because the approval
 * is missing or no longer fits (409) shows the preview again, with a new approval to give. */
async function run(id, task, args, approval = null) {
  const epoch = draftEpoch.value;
  const update = (patch) => { exchanges.value = exchanges.value.map((x) => (x.id === id ? { ...x, ...patch } : x)); };
  update({ status: T.assist.sending, confirm: null, cancelled: false, t0: Date.now() });
  const requests = [];
  let expireQuestions = !!(args.message || args.question);
  for await (const [ev, data] of sse(`/sessions/${sessionId.value}/assistant/ask`, { task, ...args, ...(approval ? { approval } : {}) })) {
    if (ev === "refused") { update({ status: null, confirm: { ...data.preview, changed: data.reason === "approval_changed" } }); return; }
    if (ev === "started") update({ runId: data.run_id });
    else if (ev === "confirm") update({ status: null, confirm: { ...data, continuation: true } });
    else if (ev === "status") {
      // An expired answer returns before the first status and leaves other tabs alone.
      if (expireQuestions) questionUpdates?.postMessage(sessionId.value);
      expireQuestions = false;
      update({ status: data.text });
    }
    else if (ev === "sent") { requests.push(data); update({ sent: [...requests] }); }
    else if (ev === "delta") { const cur = exchanges.value.find((x) => x.id === id); update({ streamed: (cur?.streamed || "") + (data.text || "") }); }
    else if (ev === "progress") update({ progress: data });
    else if (ev === "answer") { update({ answer: data, status: null, streamed: null }); if (draftEpoch.value === epoch) takeAnswer(data); }
    else if (ev === "error") update({ error: data.message, status: null, confirm: null });
    else if (ev === "done") update({ status: null });
  }
}

/** What the page shows and has in its forms, sent with every message so that the Assistant knows where the operator is. */
function viewNow() {
  const step = view.step.value;
  const d = formDraft.value;
  const draft = Object.fromEntries(Object.entries(d).filter(([, v]) => v != null));
  return { step, tab: step === "plate" ? plateTab.value : null, well: sel.well.value, wells: [...(sel.wells?.value ?? [])], bead: step === "curves" && sel.bead.value ? curveKey(sel.bead.value) : sel.bead.value, draft };
}

/** Open the place the answer talks about: a step, a tab of the Plate step, a well or an analyte. */
function goTo(g) {
  if (!g) return;
  if (g.step) view.step.value = g.step;
  if (g.tab && (g.step ?? view.step.value) === "plate") plateTab.value = g.tab;
  if (g.well && wellById.value[g.well]) sel.well.value = g.well;
  if (g.bead && beadById.value[g.bead]) sel.bead.value = g.bead;
}

const FORM_TAB = { panel: "panel", wells: "wells", standards: "wells", labels: "wells", channels: "channels", session: null };
/** The parts of an answer that act on the page: the place to open, the bundle of waiting entries, what was applied. */
async function takeAnswer(data) {
  const a = data?.answer;
  if (!a) return;
  goTo(a.go_to);
  // the answer brings the whole bundle of waiting entries (or none): it replaces whatever was shown before
  if ("bundle" in a) {
    const had = bundle.value?.id;
    setBundle(a.bundle);
    if (a.bundle && a.bundle.id !== had) {
      fillResult.value = null;
      const first = (a.bundle.entries || []).find((e) => FORM_TAB[e.form]);
      if (first && !a.go_to) { view.step.value = "plate"; plateTab.value = FORM_TAB[first.form]; }
    }
  }
  // Agreement applies the same selection as the corresponding button.
  if (a.applied?.error) notice.value = { text: a.applied.error, kind: "error" };
  else if (a.applied) await afterApplied(a.applied);
}

/** After the server applied a bundle: the state at its revision, the bar with Undo and what was kept. */
async function afterApplied(applied) {
  const n = (applied?.ids || []).length;
  const rev = applied?.rev ?? null;
  if (rev != null) {
    await reload();
    if (state.value?.rev !== rev) await reload();
  }
  fillResult.value = { kind: "applied", n, rev, skipped: applied?.skipped || [] };
}

/** Send a message of the conversation. */
let startNew = false;
const previewBusy = signal(false);
let previewReady = Promise.resolve();
export function chat(text, answering = null) {
  const t = String(text || "").trim();
  if (!t) return;
  if (previewBusy.value) {
    const waiting = bundle.value?.id;
    previewReady.then(() => {
      if (bundle.value?.id !== waiting) return;
      if (!previewBusy.value) chat(t, answering);
      else notice.value = { text: "Check the corrected fields before sending another message.", kind: "error" };
    });
    return;
  }
  const last = exchanges.value.at(-1);
  const shown = last?.answer?.answer?.questions?.[0]?.id;
  ask("chat", { message: t, view: viewNow(), shown_bundle: bundle.value?.id, shown_rev: state.value?.rev,
    ...(shown && !startNew ? { shown_question: shown } : {}),
    corrections: corrections.value, ...(answering ? { answering } : {}), ...(startNew ? { new_conversation: true } : {}) }, t);
  startNew = false;
}
/** Forget the earlier exchanges: the next message starts a new conversation, and nothing prepared is left behind. */
async function newConversation() {
  exchanges.value = [];
  startNew = true;
  const b = bundle.value;
  clearDrafts();
  if (sessionId.value) {
    try {
      await postJSON(`/sessions/${sessionId.value}/assistant/conversation/reset`, {});
      startNew = false;
      return;
    } catch (e) { /* fall back when talking to an earlier server */ }
    if (b?.id) {
      try { await postJSON(`/sessions/${sessionId.value}/assistant/bundle/dismiss`, { bundle: b.id }); } catch (e) { /* the server forgets it with the new conversation */ }
    }
  }
}
/** The conversation of this session as the server keeps it, shown when the panel opens on an empty list. */
async function loadConversation() {
  if (!sessionId.value || exchanges.value.length) return;
  try {
    const epoch = draftEpoch.value;
    const r = await getJSON(`/sessions/${sessionId.value}/assistant/conversation`);
    if (exchanges.value.length || epoch !== draftEpoch.value) return;
    exchanges.value = (r.exchanges || []).map((x, i) => ({ id: `old${i}`, task: "chat", label: x.message, status: null,
      answer: { valid: true, answer: { text: x.text, questions: x.questions || [] } }, earlier: true }));
    if ("bundle" in r) setBundle(r.bundle);
  } catch (e) { /* no conversation yet */ }
}

const FORM_ORDER = ["panel", "wells", "standards", "labels", "channels", "session"];
/** The wells of an entry, written short: "C3", "C3, C4" or "C3 to C12 (10 wells)". */
function wellsText(ws) {
  if (!ws?.length) return "";
  if (ws.length <= 3) return ws.join(", ");
  return T.assist.wellsRange(ws[0], ws[ws.length - 1], ws.length);
}
/** Distinct wells touched by a wells/standards/labels entry, reading edits when present. */
function entryWells(e) {
  const sw = (e.edits || []).find((x) => x.type === "set_wells");
  if (sw?.wells && typeof sw.wells === "object") return Object.keys(sw.wells);
  return e.values?.wells || [];
}
/** Prepared values of one entry, each paired with its origin ("you said", "from the files", "from the library", "usual value"). */
function entryItems(e) {
  const v = e.values || {};
  const org = e.origins || {};
  const out = [];
  const push = (text, key) => {
    let origin = key ? org[key] || null : null;
    if (origin === "from the document") {
      const ref = Object.entries(e.documents || {}).find(([k]) =>
        (k.startsWith("bead:") ? k.slice(5).replace(/:([^:]+)$/, ".$1") : k.split(":").at(-1)) === key);
      if (ref) origin = sourceText(ref[1]);
    }
    if (text) out.push({ text: String(text).trim(), origin });
  };
  if (e.form === "panel") {
    if (v.name) push(v.name, "name");
    if (v.unit) push(v.unit, "unit");
    if (v.levels != null) push(T.assist.levelsOf(v.levels), "levels");
    if (v.step != null) push(T.assist.stepOf(v.step), "step");
    if (v.top_confirmed) push(T.plate.confirmed, "top_confirmed");
    for (const b of v.beads || []) {
      const k = b.id || b.analyte || "";
      if (b.analyte) push(b.analyte, `${k}.analyte`);
      push(b.id ? `(${b.id})` : T.assist.noCode, b.id ? `${k}.id` : null);
      if (b.concentrations?.length) push(`${b.concentrations.join(", ")} ${v.unit}`, `${k}.concentrations`);
      if (b.top != null && b.top !== "") {
        const nTop = panelNumber(b.top);
        push(T.assist.topOf(Number.isFinite(nTop) && nTop > 0 ? num(nTop) : b.top, v.unit), `${k}.top`);
      }
    }
    return out;
  }
  if (e.form === "labels") {
    const lblOrg = org.labels || org.wells || Object.values(org)[0] || "from the files";
    if (v.read) out.push({ text: v.read, origin: Object.keys(e.documents || {}).length ? sourceText(Object.values(e.documents)[0]) : lblOrg });
    if (v.example) out.push({ text: T.assist.labelsExample(v.example), origin: null });
    return out;
  }
  if (e.form === "standards") {
    if (v.preset) push(T.assist.layout(v.preset), "preset");
    return out;
  }
  for (const [k, x] of Object.entries(v)) {
    if (k === "wells" || x == null || x === "") continue;
    push(`${T.assist.fieldName[k] || k} ${showValue(k, x)}`, k);
  }
  return out;
}
function showValue(field, x) {
  if (x == null || x === "") return "–";
  if (Array.isArray(x)) return x.map((v) => showValue(field, v)).join(", ") || "–";
  if (typeof x === "object") return Object.keys(x).length ? "custom settings" : "–";
  if (typeof x === "boolean") return x ? "yes" : "no";
  return field === "dilution" && panelNumber(x) > 0 ? `1:${panelNumber(x)}` : String(x);
}

/** Group recalculations by scope. Keep individual old and new values for editable fields. */
function changesForBar(changes = []) {
  const rows = [], scopes = new Map();
  const derived = { gates: "ovals and bands", bands: "ovals and bands", exclusions: "exclusions",
    populations: "population choices", resolved: "review decisions" };
  for (const change of changes) {
    const group = derived[change.form] || derived[change.field];
    if (!group) { rows.push(change); continue; }
    const scope = change.well ? "well" : "plate";
    const key = group + scope;
    if (!scopes.has(key)) scopes.set(key, { group, wells: new Set() });
    if (change.well) scopes.get(key).wells.add(change.well);
  }
  for (const { group, wells } of scopes.values()) {
    const where = wells.size ? `for ${[...wells].join(", ")}` : "of the plate";
    const effect = group === "ovals and bands" ? "will be derived again" : "will be reset";
    rows.push({ description: `The ${group} ${where} ${effect}.` });
  }
  return rows;
}

function Replacements({ entry }) {
  const rows = entry.replaces;
  if (!rows.length) return null;
  return html`<details open><summary>${T.assist.replacements(rows.length)}</summary>
    <span class="fb-repl">${rows.map((r) => {
      if (r.description) return html`<span class="repl derived">${r.description}</span>`;
      const place = r.well || r.bead || (r.form !== entry.form && T.assist.formNames[r.form]);
      const label = [place, T.assist.fieldName[r.field] || r.field].filter(Boolean).join(" ");
      return html`<span class="repl"><span class="mono">${label}</span> <s>${showValue(r.field, r.old)}</s> → <b>${showValue(r.field, r.new)}</b></span>`;
    })}</span></details>`;
}

/**
 * The bar above the page while a bundle of the Assistant waits: every entry with what it sets and, where it
 * replaces a value, the old and the new one; the fields the operator has changed since, with both values (they are
 * kept). Each accepted batch can be undone separately.
 */
export function FillBar() {
  const b = bundle.value;
  const res = fillResult.value;
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(true);
  useEffect(() => { setExpanded(true); }, [b?.id]);
  // The same server-side dry run handles initial proposals and every
  // corrected draft. Discard late replies for drafts that have been superseded.
  const patch = corrections.value;
  useLayoutEffect(() => {
    previewBusy.value = false;
    if (!b?.preview || !Object.keys(patch).length) return;
    previewBusy.value = true;
    const current = () => corrections.value === patch && bundle.value?.id === b.id;
    previewReady = postJSON(`/sessions/${sessionId.value}/assistant/bundle/preview`,
      { bundle: b.id, corrections: patch }).then((r) => {
      if (!current()) return;
      bundle.value = r.bundle;
      previewBusy.value = false;
    }).catch((e) => {
      if (!current()) return;
      if (e.status === 409) setBundle(e.body?.bundle ?? null);
      notice.value = { text: e.message, kind: "error" };
    });
  }, [patch, b?.id]);
  if (!b && !res) return null;
  const sid = sessionId.value;
  if (!b && res?.kind === "applied") {
    const didApply = res.rev != null && res.n > 0;
    return html`<div class="fill-bar" role="status">
      <div class="fb-head"><span class="fill-mark" aria-hidden="true"></span><span><b>${didApply ? T.assist.appliedBar(res.n) : T.assist.appliedNoneKept}</b></span>
        <span class="grow"></span>
        ${didApply ? html`<button class="btn" onClick=${() => { undo(); fillResult.value = null; }}>${T.undo}</button>` : null}
        <button class="icon-btn" onClick=${() => { fillResult.value = null; }} aria-label=${T.close}><${Icon} name="close" size=${16} /></button></div>
      ${(res.skipped || []).length ? html`<${Conflicts} list=${res.skipped} kept=${true} />` : null}
    </div>`;
  }
  const entries = (b.entries || []).map((e) => {
    // On a fresh plate the list already shows each new value. Reserve the
    // comparison for values that would change and the effects on results.
    const replaces = changesForBar(e.replaces).filter((r) => !e.documents || r.description ||
      (r.old != null && r.old !== "" && (!Array.isArray(r.old) || r.old.length)));
    return { ...e, replaces };
  }).sort((p, q) => FORM_ORDER.indexOf(p.form) - FORM_ORDER.indexOf(q.form));
  const hasDesign = entries.some((e) => e.documents);
  const foldEntries = entries.length > 2 && !entries.some((e) => Object.values(e.documents || {}).some((d) => d.picture));
  const showList = !foldEntries || expanded;
  const totalReplaces = entries.reduce((n, e) => n + (e.replaces || []).length, 0);
  const summaryParts = entries.map((e) => {
    const ws = e.form === "wells" || e.form === "labels" || e.form === "standards" ? entryWells(e) : [];
    return `${T.assist.formNames[e.form] || e.form}${ws.length ? ` ${wellsText(ws)}` : ""}`;
  });
  const accept = async (decision = {}) => {
    setBusy(true);
    try {
      const r = await postJSON(`/sessions/${sid}/assistant/bundle/accept`, { bundle: b.id, corrections: corrections.value, ...decision });
      setBundle(r.bundle ?? null);
      if (decision.remove && r.applied?.rev == null) fillResult.value = null;
      else await afterApplied(r.applied || { ids: [], rev: null, skipped: [] });
    } catch (e) {
      // the bundle changed meanwhile: the current one is shown, to be looked at again
      if (e.status === 409) { const cur = e.body?.bundle ?? e.body?.detail?.bundle ?? null; setBundle(cur); notice.value = { text: e.message || T.assist.bundleChanged, kind: "info" }; }
      else notice.value = { text: e.message, kind: "error" };
    } finally { setBusy(false); }
  };
  const dismiss = async () => {
    setBusy(true);
    try { const r = await postJSON(`/sessions/${sid}/assistant/bundle/dismiss`, { bundle: b.id }); setBundle(r.bundle ?? null); }
    catch (e) { if (e.status === 409) setBundle(e.body?.bundle ?? null); else notice.value = { text: e.message, kind: "error" }; }
    finally { setBusy(false); }
  };
  const change = () => {
    const first = entries.find((x) => FORM_TAB[x.form]);
    if (first) { view.step.value = "plate"; plateTab.value = FORM_TAB[first.form]; }
    setTimeout(() => document.querySelector(".field.filled")?.focus(), 80);
  };
  if (b.earlier?.length) return html`<${EarlierValues} b=${b} entries=${entries} busy=${busy || previewBusy.value}
    accept=${accept} dismiss=${dismiss} change=${change} />`;
  return html`<div class="fill-bar" data-design=${hasDesign ? "true" : null} role="status">
    <div class="fb-head">
      <span class="fill-mark" aria-hidden="true"></span>
      ${entries.some((x) => x.check) ? html`<span class="check-mark">${T.assist.pleaseCheck}</span>` : null}
      <span><b>${(hasDesign ? T.documents.pending : T.assist.bundleBar)(entries.length)}</b></span>
      ${foldEntries ? html`<button class="btn quiet small-btn" aria-expanded=${expanded} onClick=${() => setExpanded(!expanded)}>${expanded ? T.assist.hideEntries : T.assist.showEntries(entries.length)}</button>` : null}
      <span class="grow"></span>
      <button class="btn primary assist-btn" disabled=${busy || previewBusy.value} onClick=${() => accept()}>${T.assist.acceptAll}</button>
      <button class="btn" onClick=${change}>${T.assist.change}</button>
      <button class="btn quiet" disabled=${busy} onClick=${dismiss}>${T.assist.dismissAll}</button>
    </div>
    ${!showList ? html`<p class="fb-summary">${summaryParts.join("; ")}${totalReplaces ? ` (${T.assist.replacements(totalReplaces)})` : ""}</p>` : null}
    ${showList ? html`<ul class="fb-list">${entries.map((e) => {
      const ws = e.form === "wells" || e.form === "labels" || e.form === "standards" ? entryWells(e) : [];
      const items = entryItems(e);
      return html`<li key=${e.id}>
      <span class="fb-form">${T.assist.formNames[e.form] || e.form}${ws.length ? ` ${wellsText(ws)}` : ""}</span>
      <div class="fb-what"><span class="fb-items">${items.map((it, idx) => html`<span class="fb-item">${it.text}${it.origin && (!e.documents || items[idx + 1]?.origin !== it.origin) ? html`<span class="origin-mark">${it.origin}</span>` : null}${idx + 1 < items.length ? "; " : ""}</span>`)}</span>${e.why ? html` <span class="muted">${e.why}</span>` : null}
        ${(e.notes || []).length ? html`<span class="fb-notes muted">${e.notes.join("; ")}</span>` : null}
        ${(e.missing || []).length ? html`<span class="fb-missing">${T.assist.stillMissing(e.missing.map((m) => T.assist.fieldName[m] || m).join(", "))}</span>` : null}
        ${e.check && (e.check_items || []).length ? html`<span class="fb-check"><b>${T.assist.pleaseCheck}:</b> ${e.check_items.join("; ")}</span>` : null}
        <${Replacements} entry=${e} /></div>
    </li>`;
    })}</ul>` : null}
    ${(b.conflicts || []).length ? html`<${Conflicts} list=${b.conflicts} kept=${false} />` : null}
  </div>`;
}

function PreparedValue({ row }) {
  const origin = row.document ? html`<span class="origin-mark">${sourceText(row.document)}</span>` : null;
  const label = row.well || row.bead || T.assist.formNames[row.form] || row.form;
  const field = T.assist.fieldName[row.field] || row.field;
  if (row.field === "preset") {
    return html`<details><summary><b>${T.assist.layout(row.value)}</b> ${origin}</summary>
      ${Object.entries(row.wells).map(([w, v]) => html`<span class="repl">${w} ${Object.entries(v)
        .filter(([, x]) => x !== null && x !== "").map(([k, x]) => `${k} ${showValue(k, x)}`).join(", ")}</span>`)}
    </details>`;
  }
  return html`<span class="fb-reading"><span class="mono">${label}</span> ${field}${" "}
    ${row.before != null && row.before !== row.value ? html`<s>${showValue(row.field, row.before)}</s> → ` : null}
    <b>${row.value === null ? "Clear" : showValue(row.field, row.value)}${row.unit ? " " + row.unit : ""}</b> ${origin}</span>`;
}

function EarlierValues({ b, accept, dismiss, change, busy, entries }) {
  const rows = b.earlier, asking = b.keep_question, all = rows.map((x) => x.id);
  const count = rows.length;
  const listed = [...rows, ...b.latest];
  const additional = (e) => e.replaces.filter((r) => !listed.some((x) =>
    x.entry === e.id && x.well === r.well && x.bead === r.bead && x.field === r.field &&
    x.value === r.new && x.before === r.old));
  const decisions = (ids, whole = false) => html`
    <button class=${"btn assist-btn" + (whole ? " primary" : " small-btn")} disabled=${busy}
      onClick=${() => accept({ keep: ids })}>${whole ? "Keep all" : "Keep"}</button>
    <button class="btn quiet small-btn" disabled=${busy}
      onClick=${() => accept({ remove: ids })}>${whole ? "Remove all" : "Remove"}</button>`;
  return html`<div class="fill-bar fb-review" role="region" aria-label="Prepared values">
    <div class="fb-head">
      <span class="fill-mark" aria-hidden="true"></span>
      <b>${asking ? (count === 1 ? "Keep this value?" : `Keep these ${count} values?`) :
        "From your last message"}</b>
      <span class="grow"></span>
      ${asking ? decisions(all, true) : html`
        <button class="btn primary assist-btn" disabled=${busy} onClick=${() => accept()}>${T.assist.acceptAll}</button>
        <button class="btn" onClick=${change}>${T.assist.change}</button>
        <button class="btn quiet" disabled=${busy} onClick=${dismiss}>${T.assist.dismissAll}</button>`}
    </div>
    ${!asking ? html`<div class="fb-current" tabindex="0">
      <b>${b.latest.length ? "Accept all applies only these values" : "No new values to apply."}</b>
      ${b.latest.length ? b.latest.map((row) => html`<${PreparedValue} row=${row} />`)
        : "Choose Accept all to review the earlier values separately."}
    </div><b class="fb-subhead">Prepared before your last message: still right?</b>` : null}
    ${entries.some((e) => e.decided?.length) ? html`<p class="fb-deferred">The panel needs these decisions before it can be saved.</p>` : null}
    <div class="fb-earlier" key=${b.id} tabindex="0">
      ${rows.map((row) => html`<div class="fb-value" key=${row.id}>
        <${PreparedValue} row=${row} />
        <span class="fb-source"><b>Message ${row.source_message}</b> ${b.messages[row.source_message]}
          ${row.remove_panel ? html`<strong> Removing this required field discards the waiting panel.</strong>` : null}</span>
        ${asking ? html`<span class="fb-decisions">${decisions([row.id])}</span>` : null}
      </div>`)}
      ${entries.map((e) => html`${e.check_items?.length ? html`<div class="fb-check">${T.assist.pleaseCheck} · ${e.check_items.join("; ")}</div>` : null}
        <${Replacements} entry=${{ ...e, replaces: additional(e) }} />`)}
    </div>
    ${b.conflicts?.length ? html`<${Conflicts} list=${b.conflicts} kept=${false} />` : null}
  </div>`;
}

/** Fields the operator changed after the entry was prepared: both values; the operator's value stays. */
function Conflicts({ list, kept }) {
  return html`<div class="fb-conflicts"><p><b>${kept ? T.assist.conflictsKept(list.length) : T.assist.conflictsLead(list.length)}</b></p>
    <ul>${list.map((c) => html`<li><span class="mono">${[c.well || c.bead || (c.form ? T.assist.formNames[c.form] : null), T.assist.fieldName[c.field] || c.field].filter(Boolean).join(" ")}</span>${": "}${T.assist.conflictLine(showValue(c.field, c.now), showValue(c.field, c.prepared_against), showValue(c.field, c.proposed))}</li>`)}</ul></div>`;
}

/** The bead codes to offer for a question about a code: those of the bead sizes the files show (both sizes when the
 * files do not tell), in ladder order, with how well each fits the classification peaks. */
function codeChoices() {
  const files = analysis.value?.files;
  const sizes = [...new Set((files?.clusters || []).map((c) => c.size).filter(Boolean))];
  const fits = new Map();
  for (const c of files?.clusters || []) for (const pk of c.peaks || []) for (const x of pk.candidates || []) fits.set(x.bead, Math.max(fits.get(x.bead) ?? 0, x.fit ?? 0));
  return (sizes.length ? sizes : ["A", "B"]).flatMap((sz) => LADDER[sz].map((id) => ({ ...codeBead(id, LADDER[sz]), fit: fits.get(id) ?? null })));
}

/**
 * A question of the Assistant. A click on it opens the field it is about and marks it; a question about a bead code
 * offers the codes as small glyph buttons, and the code chosen goes into the panel at once. Choices the Assistant
 * gave are answered in the conversation.
 */
function Question({ q }) {
  const target = questionTarget(q);
  // for a bead code, the server's options are the codes the files make possible (or the library gives); without
  // options every code of the sizes the files show is offered
  const codeOpts = (q.options || []).filter((o) => /^[AB]\d{1,2}$/.test(String(o).trim()));
  const codes = target?.field === "id" && (!q.cause || q.analyte) ? (codeOpts.length ? codeOpts.map((id) => ({ ...codeBead(id, LADDER[id[0]] || [id]), fit: 1 })) : codeChoices()) : [];
  const otherOpts = target?.field === "id" ? (q.options || []).filter((o) => !codeOpts.includes(o)) : (q.options || []);
  const go = (value) => {
    if (!target) return;
    view.step.value = "plate";
    plateTab.value = FORM_TAB[target.form] || "panel";
    if (target.wells?.length && wellById.value[target.wells[0]]) sel.well.value = target.wells[0];
    askField(target.form, target.field, value, target.analyte || null, target.wells);
  };
  return html`<div class=${"question" + (target ? " has-target" : "")}>
    ${target ? html`<button class="q-text" onClick=${() => go()} title=${T.assist.questionGo}>${q.text}<span class="q-go" aria-hidden="true">→</span></button>` : html`<p>${q.text}</p>`}
    ${codes.length ? html`<div class="q-codes" role="group" aria-label=${T.assist.codesLead}>${codes.map((b) => html`<button class=${"code-btn" + (b.fit != null && b.fit >= 0.5 ? " fits" : "")} onClick=${() => go(b.id)} title=${T.assist.codeChoice(b.id)}>
        <${Glyph} bead=${b} size=${16} /><span>${b.id}</span></button>`)}</div>` : null}
    ${otherOpts.length ? html`<div class="q-options">${otherOpts.map((o) => html`<button class="btn" onClick=${() => chat(T.assist.layout(o), q.id)}>${T.assist.layout(o)}</button>`)}</div>` : null}
  </div>`;
}

/** Text with marked numbers: digits not found in the facts sent are underlined, with the reason. */
function Marked({ text, marks }) {
  if (!marks?.length) return html`${text}`;
  const parts = [];
  let last = 0;
  const ms = [...marks].filter((m) => m.start != null && (m.kind || "unmatched_number") === "unmatched_number").sort((a, b) => a.start - b.start);
  for (const m of ms) {
    if (m.start < last) continue;
    parts.push(text.slice(last, m.start));
    parts.push(html`<span class="unverified" title=${m.explanation || T.assist.unverified}>${text.slice(m.start, m.end)}</span>`);
    last = m.end;
  }
  parts.push(text.slice(last));
  return html`${parts}`;
}

function WellLinks({ text }) {
  const out = [];
  const re = /\b([A-H](?:1[0-2]|[1-9]))\b/g;
  let last = 0, m;
  while ((m = re.exec(text || ""))) {
    out.push(text.slice(last, m.index));
    const w = m[1];
    out.push(wellById.value[w] ? html`<button class="well-link" onClick=${() => { sel.well.value = w; }}>${w}</button>` : w);
    last = m.index + w.length;
  }
  out.push((text || "").slice(last));
  return html`${out}`;
}

function Proposal({ p }) {
  const [state_, setState] = useState(null);
  if (state_ === "dismissed") return null;
  const preview = async () => {
    try {
      const r = await postJSON(`/sessions/${sessionId.value}/preview`, { edits: p.edits || p.preview_edits });
      proposalPreview.value = { edits: p.edits, analysis: r.analysis, action: p.action, well: p.well, bead: p.bead, size: p.size };
      if (p.well) sel.well.value = p.well;
      if (p.bead && beadById.value[p.bead]) sel.bead.value = p.bead;
      if (p.action === "refit_gate" || p.action === "clear_well_gate" || p.action === "refit_band" || p.action === "set_gating") { view.step.value = "gates"; view.gatesMode.value = p.well ? "well" : "plate"; }
      if (p.action === "set_curve" || p.action === "exclude_standard" || p.action === "include_standard") { view.step.value = "curves"; view.curvesMode.value = "detail"; }
      setState("preview");
    } catch (e) { setState("failed"); }
  };
  const apply = async () => {
    const r = await send(p.edits, { source: "assistant", reason: p.why || T.assist.applied });
    if (r) { proposalPreview.value = null; setState("applied"); }
  };
  return html`<div class=${"proposal" + (state_ === "preview" ? " previewing" : "")}>
    <p class="p-what">${T.assist.actions[p.action] ? T.assist.actions[p.action](p) : p.action}</p>
    ${p.why ? html`<p class="p-why"><${Marked} text=${p.why} marks=${p.why_marks} /></p>` : null}
    ${p.n_changes != null ? html`<p class="p-effect">${T.assist.effect(p.n_changes)}</p>` : null}
    ${!p.valid ? html`<p class="p-effect">${p.problem || T.assist.notValid}</p>`
      : state_ === "applied" ? html`<p class="p-effect">${T.assist.proposalApplied}</p>`
      : html`<div class="actions">
        <button class="btn" onClick=${preview}>${T.assist.preview}</button>
        ${p.edits ? html`<button class="btn primary assist-btn" onClick=${apply}>${T.assist.apply}</button>` : null}
        <button class="btn quiet" onClick=${() => { if (state_ === "preview") proposalPreview.value = null; setState("dismissed"); }}>${T.assist.dismiss}</button>
      </div>`}
  </div>`;
}

function Elapsed({ t0 }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((x) => x + 1), 1000); return () => clearInterval(t); }, []);
  return html`<span class="elapsed mono">${T.assist.elapsed(Math.round((Date.now() - t0) / 1000))}</span>`;
}

async function stop(ex) {
  if (ex.runId) { try { await postJSON("/assistant/cancel", { run_id: ex.runId }); } catch (e) { /* the run may have ended */ } }
}

/** Images in the provider request. */
function SentImages({ images }) {
  return html`${(images || []).map((im) => html`<figure><img src=${im.data_url} alt=${im.title || T.assist.sentImage} /><figcaption>${im.title}</figcaption></figure>`)}`;
}

/** What would go to a provider outside the user's network, shown once per session and provider before it goes. */
/** One message of the history as it would be sent: its role and its text. */
function historyText(h) {
  if (typeof h === "string") return h;
  const c = h.text ?? h.content;
  return typeof c === "string" ? c : JSON.stringify(c ?? h, null, 1);
}
/** Everything a request carries, as it would be sent: the instructions, the earlier messages, the waiting entries,
 * the message with its facts, and the pictures. */
function SentWhole({ sent }) {
  const hist = sent.history;
  const pictures = (i) => sent.images.filter((image) => image.message === i);
  return html`<div class="sent sent-whole">
    ${sent.system ? html`<details><summary>${T.assist.sentSystem}</summary><pre>${sent.system}</pre></details>` : null}
    <details open=${hist.length > 0 && hist.length <= 6}><summary>${T.assist.sentHistory(hist.length)}</summary>
      ${hist.length ? html`<ol class="sent-history">${hist.map((h, i) => html`<li><span class="lab">${T.assist.roleName[h.role] || h.role || ""}</span><pre>${historyText(h)}</pre><${SentImages} images=${pictures(i + 1)} /></li>`)}</ol>` : html`<p class="muted">${T.assist.sentNoHistory}</p>`}</details>
    <details open=${sent.bundle.length > 0}><summary>${T.assist.sentBundle(sent.bundle.length)}</summary>
      ${sent.bundle.length ? html`<pre>${JSON.stringify(sent.bundle, null, 1)}</pre>` : html`<p class="muted">${T.assist.sentNoBundle}</p>`}</details>
    <details open><summary>${T.assist.sentMessage}</summary><${SentImages} images=${pictures(hist.length + 1)} /><pre>${sent.text || ""}</pre></details>
  </div>`;
}

/** The marked spans and unmarked strings concatenate to the exact request body. */
function RequestPreview({ c, decide }) {
  const modal = useRef(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const doc = c.request, text = doc.body;
  const images = doc.images || text.match(/data:image\/png;base64,[A-Za-z0-9+/=]+/g)
    || (text.match(/iVBORw0KGgo[A-Za-z0-9+/=]+/g) || []).map((data) => "data:image/png;base64," + data);
  const history = text.indexOf('"role": "user"');
  const waiting = text.lastIndexOf("Still waiting");
  const question = Math.max(text.lastIndexOf("The scientist writes:"), text.lastIndexOf("The scientist asks:"));
  const targets = new Map([[0, "Start"]]);
  if (history > 0 && history < text.lastIndexOf('"role": "user"')) targets.set(history, "History");
  if (waiting > 0) targets.set(waiting, "Prepared entries");
  if (question > 0) targets.set(question, "Your message");
  const design = text.search(/D\d+P\d+ \((page|slide|picture) /);
  if (design >= 0) targets.set(design, T.documents.jump);
  const marks = new Map(c.marks);
  const pieces = [];
  let offset = 0;
  for (const i of [...new Set([...targets.keys(), ...marks.keys()])].sort((a, b) => a - b)) {
    if (i < offset) continue;
    if (i > offset) pieces.push(text.slice(offset, i));
    if (targets.has(i)) pieces.push(html`<span data-jump=${targets.get(i)}></span>`);
    offset = marks.get(i) || i;
    if (marks.has(i)) pieces.push(html`<mark>${text.slice(i, offset)}</mark>`);
  }
  pieces.push(text.slice(offset));
  const jump = (key) => modal.current?.querySelector(`[data-jump="${key}"]`)?.scrollIntoView({ block: key === "Start" ? "start" : "center" });
  useLayoutEffect(() => {
    const el = modal.current;
    el.showModal();
    if (question > 0) jump("Your message");
    return () => el.close();
  }, [c.approval.token]);
  const choose = async (send) => {
    if (busy) return;
    setBusy(true);
    try {
      await decide(send);
    } catch (e) { setFailure(e.message); setBusy(false); }
  };
  return html`<dialog ref=${modal} class="dialog send-preview" aria-label="Review this request"
    onCancel=${(e) => { e.preventDefault(); choose(false); }}>
    <div class="dialog-head">
      <h2>Review this request</h2>
      <span class="loc-badge ext">Outside your network</span>
      <span class="mono">${c.destination}</span>
    </div>
    <div class="request-tools">
      ${doc.method === "GET" ? html`<p>This asks for the list of models. The request has no body.</p>` :
        html`<p><mark>Highlighted text</mark> matches words or numbers in your messages, entries or file names.
          Check for identifying details before sending.</p>`}
      ${design >= 0 ? html`<p class="doc-risk">${T.documents.risk}</p>` : null}
      ${c.changed ? html`<p class="error-text">${T.assist.approvalChanged}</p>` : null}
      <div class="request-nav">
        ${[...targets.values(), ...(images.length ? ["Images"] : [])].map((key) => html`
          <button class="btn small-btn" onClick=${() => jump(key)}>${key}</button>`)}
        <span class="grow"></span><span class="muted">${new TextEncoder().encode(text).length.toLocaleString()} bytes · UTF-8</span>
      </div>
    </div>
    <div class="request-scroll" tabindex="0">
      ${doc.method === "GET" ? html`<pre>GET ${doc.endpoint}</pre>` : null}
      ${doc.system ? html`<b>System instructions</b><pre>${doc.system}</pre>` : null}
      <pre class="request-body">${pieces}</pre>
      ${doc.schema ? html`<b>Answer schema</b><pre>${doc.schema}</pre>` : null}
      ${images.length ? html`<div data-jump="Images" class="request-images">${images.map((url, i) =>
        html`<img src=${url} alt=${"Attached image " + (i + 1)} />`)}</div>` : null}
    </div>
    <div class="dialog-foot">
      <span>${failure || "This sends only the request shown here."}</span>
      <button class="btn" disabled=${busy} onClick=${() => choose(false)}>Edit</button>
      <button class="btn primary assist-btn" disabled=${busy} onClick=${() => choose(true)}>Send this</button>
    </div>
  </dialog>`;
}

async function decideRequest(ex, send, edit) {
  const c = ex.confirm;
  const update = (patch) => { exchanges.value = exchanges.value.map((x) => x.id === ex.id ? { ...x, ...patch } : x); };
  if (send && !c.continuation) {
    if (c.request.method === "GET") {
      await requestModels(c);
      const pv = await postJSON(`/sessions/${sessionId.value}/assistant/ask`, { task: ex.task, ...ex.args, preview: true });
      if (isOutside(pv.location)) update({ confirm: pv });
      else run(ex.id, ex.task, ex.args);
    } else run(ex.id, ex.task, ex.args, c.approval.token);
    return;
  }
  await postJSON("/assistant/confirm", { token: c.approval.token, send });
  if (!send) {
    exchanges.value = exchanges.value.filter((x) => x.id !== ex.id);
    edit(ex.args.message || ex.args.question || "");
  } else if (exchanges.value.find((x) => x.id === ex.id)?.confirm === c) {
    update({ confirm: null, status: T.assist.sending });
  }
}

function Exchange({ ex, edit, current }) {
  const [showSent, setShowSent] = useState(false);
  const a = ex.answer?.answer;
  const conv = a?.conversation;
  return html`<article class="exchange">
    ${conv?.new ? html`<p class="conv-new" role="status"><b>${T.assist.newConvTitle}</b> ${T.assist.newConvWhy[conv.reason] || ""}</p>` : null}
    <p class="ask">${ex.label}</p>
    ${ex.confirm ? html`<${RequestPreview} key=${ex.confirm.approval.token} c=${ex.confirm}
      decide=${(send) => decideRequest(ex, send, edit)} />` : null}
    ${ex.cancelled ? html`<p class="muted">${T.assist.notSent}</p>` : null}
    ${ex.status ? html`<p class="status-line"><span class="pulse"></span><span>${ex.status}${ex.progress?.total ? ` ${ex.progress.done} / ${ex.progress.total}` : ""}</span>
      <span style="flex:1"></span><${Elapsed} t0=${ex.t0} /><button class="btn quiet small-btn" onClick=${() => stop(ex)}>${T.assist.stop}</button></p>` : null}
    ${ex.streamed && !a ? html`<p class="answer streaming">${ex.streamed}</p>` : null}
    ${ex.error ? html`<p class="error-text">${ex.error}</p>` : null}
    ${ex.answer && ex.answer.valid === false ? html`<p class="error-text">${T.assist.invalid}</p>` : null}
    ${a ? html`
      <p class="answer"><${Marked} text=${a.bundle_line && a.text?.trimEnd().endsWith(a.bundle_line) ? a.text.trimEnd().slice(0, -a.bundle_line.length).trimEnd() : a.text} marks=${a.marks} /></p>
      ${a.bundle_line ? html`<p class="bundle-line">${a.bundle_line}</p>` : null}
      ${a.bundle?.keep_question ? null : a.applied && !a.applied.error ? html`<p class="fill-note applied">${a.applied.rev != null && (a.applied.ids || []).length ? T.assist.appliedNote(a.applied.ids.length) : T.assist.appliedNoneKept}</p>` : a.bundle?.entries?.length ? html`<p class="fill-note">${T.assist.bundleNote(a.bundle.entries.length)}</p>` : null}
      ${(a.bundle?.entries || a.fill || []).filter((e) => e.check && (!e.documents || e.check_items?.length)).map((e) => html`<div class="check-card" key=${`${ex.id}|c${e.id}`}>
        <p><span class="check-mark">${T.assist.pleaseCheck}</span> ${T.assist.checkLead}</p>
        ${(e.check_items || []).length ? html`<ul>${e.check_items.map((x) => html`<li>${x}</li>`)}</ul>` : null}</div>`)}
      ${current && !ex.expired && a.questions?.some((q) => q.cause) ? html`<div class="doc-open-fields">
        <h3>${T.documents.withheld}</h3><p>${T.documents.reviewOpen}</p>
      </div>` : null}
      ${current && !ex.expired && (a.questions || []).map((q, i) => html`<${Question} key=${`${ex.id}|q${i}`} q=${q} />`)}
      ${a.findings?.length ? html`<ul class="findings">${a.findings.map((f) => html`<li>
        <span class=${"verdict v-" + f.verdict}>${T.assist.verdicts[f.verdict] || f.verdict}</span>
        <span>${f.target ? html`<span class="f-target">${f.target.replace(/^./, (c) => c.toUpperCase())}.</span> ` : null}<${WellLinks} text=${f.what} /></span>
      </li>`)}</ul>` : null}
      ${a.proposals?.map((p, i) => html`<${Proposal} key=${`${ex.id}|${i}`} p=${p} />`)}` : null}
    ${ex.answer ? html`<p class="meta-line">${ex.answer.provider === "spreadsheet" ? T.documents.readHere : T.assist.meta(ex.answer)}</p>` : null}
    ${ex.sent ? html`<button class="btn quiet small-btn" onClick=${() => setShowSent(!showSent)}>${showSent ? T.assist.hideSent : T.assist.whatSent}</button>` : null}
    ${showSent && ex.sent ? ex.sent.map((request, i) => html`
      ${ex.sent.length > 1 ? html`<b>Request ${i + 1} of ${ex.sent.length}</b>` : null}
      <${SentWhole} sent=${request} />`) : null}
  </article>`;
}

function suggestions() {
  const step = view.step.value;
  const w = sel.well.value, b = sel.bead.value;
  const out = [];
  // on a plate without a complete panel or plate map, the first offer is to set it up together
  const pnl = state.value?.session?.panel;
  if (step === "plate" && (!pnl || !(pnl.beads || []).length || (pnl.pending || []).length)) out.push([T.assist.sugg.setup, "chat", { message: T.assist.sugg.setupMessage }]);
  if (step === "gates") {
    if (view.gatesMode.value === "well" && w) out.push([T.assist.sugg.gatesWell(w), "gates_well", { well: w }]);
    out.push([T.assist.sugg.gatesSheet, "gates_sheet", {}]);
    out.push([T.assist.sugg.gatesPlate, "gates_plate", {}]);
  } else if (step === "curves") {
    if (b) out.push([T.assist.sugg.curve(b), "curve", { bead: curveKey(b) }]);
  } else if (step === "results") {
    out.push([T.assist.sugg.summary, "summary", {}]);
    out.push([T.assist.sugg.dilutions, "dilutions", {}]);
  }
  const it = reviewOpen.value.find((r) => r.wells?.includes(w)) || reviewOpen.value[0];
  if (it && out.length < 3) out.push([T.assist.sugg.explain(it.title), "explain_item", { item: it.id }]);
  return out.slice(0, 3);
}

const requestModels = (c) => postJSON("/assistant/models", { provider: c.approval.provider, approval: c.approval.token });

function Settings({ onClose }) {
  const c = config.value;
  const s = c?.settings || {};
  const [prov, setProv] = useState(s.provider || "openai_compatible");
  const [url, setUrl] = useState(s.openai_compatible?.url || "");
  const [httpAdded, setHttpAdded] = useState(false);
  const [addressError, setAddressError] = useState("");
  const [model, setModel] = useState(s[prov]?.model || "auto");
  const [key, setKey] = useState("");
  // the level that will really be used: the provider's own, else the common one, else the program's default (low)
  const [thinking, setThinking] = useState(s[prov]?.thinking || s.thinking || "low");
  // thinking in the conversation (default off) and when checking gates and curves (default low), set apart
  const [chatThinking, setChatThinking] = useState(s[prov]?.chat_thinking || "off");
  const [models, setModels] = useState([]);
  const [listRequest, setListRequest] = useState(null);
  const [msg, setMsg] = useState(null);
  const editAddress = (value) => { setUrl(value); setHttpAdded(false); setAddressError(""); setMsg(null); };
  const [check, setCheck] = useState(null);
  // the list of models is asked for only when the provider can answer: a model server needs a saved address first
  const reachable = prov !== "openai_compatible" || !!url.trim();
  const savedAddress = prov !== "openai_compatible" || !!(s.openai_compatible?.url || "").trim();
  useEffect(() => {
    setModel(s[prov]?.model || "auto"); setThinking(s[prov]?.thinking || s.thinking || "low"); setChatThinking(s[prov]?.chat_thinking || "off"); setModels([]); setMsg(null);
    setListRequest(null);
    if (!savedAddress) return;
    let active = true;
    getJSON(`/assistant/models?provider=${prov}`).then((r) => {
      if (active) { setModels(r.models || []); setListRequest(r.preview || null); }
    }).catch((e) => { if (active) setMsg(e.message); });
    return () => { active = false; };
  }, [prov, savedAddress, s.openai_compatible?.url]);
  const save = async (extra = {}) => {
    const upd = { enabled: true, provider: prov, [prov]: { model, thinking, chat_thinking: chatThinking, ...(prov === "openai_compatible" ? { url } : {}), ...(key ? { api_key: key } : {}) }, ...extra };
    try {
      const data = await putJSON("/assistant/config", upd);
      config.value = data;
      if (prov === "openai_compatible") {
        setUrl(data.settings.openai_compatible.url);
        setHttpAdded(!url.includes("://"));
        setAddressError("");
      }
      setKey("");
      setMsg(T.assist.saved);
      return true;
    } catch (e) {
      if (prov === "openai_compatible" && e.status === 400) setAddressError(e.message);
      else setMsg(e.message);
      return false;
    }
  };
  const [confirm, setConfirm] = useState(null);
  const runCheck = async () => {
    if (!await save()) return;
    setCheck({ done: 0, total: 0, result: null, error: null });
    for await (const [ev, data] of sse("/assistant/check", { provider: prov, model, thinking, set: "fixed" })) {
      if (ev === "confirm") setConfirm(data);
      else if (ev === "progress") setCheck((x) => ({ ...x, done: data.done, total: data.total }));
      else if (ev === "result") setCheck((x) => ({ ...x, result: data }));
      else if (ev === "error") setCheck((x) => ({ ...x, error: data.message }));
    }
    loadConfig();
  };
  const st = prov === "openai_compatible" && addressError
    ? { location: "outside", location_words: c.location_words.outside, message: addressError }
    : (c?.providers || []).find((p) => p.provider === prov) || {};
  const sum = check?.result?.summary;
  const [past, setPast] = useState([]);
  useEffect(() => {
    getJSON("/assistant/check/results").then((r) => setPast(r.results)).catch(() => setPast([]));
  }, [sum]);
  return html`<div class="assist-settings">
    ${confirm ? html`<${RequestPreview} key=${confirm.approval.token} c=${confirm} decide=${async (send) => {
      if (confirm === listRequest && send) setModels((await requestModels(confirm)).models);
      else await postJSON("/assistant/confirm", { token: confirm.approval.token, send });
      if (confirm === listRequest) {
        const next = await getJSON(`/assistant/models?provider=${prov}`);
        setListRequest(next.preview || null);
      }
      setConfirm((active) => active === confirm ? null : active);
    }} />` : null}
    <div class="as-head"><h3>${T.assist.settings}</h3><button class="btn quiet" onClick=${onClose}>${T.assist.backToAnswers}</button></div>
    <label>${T.assist.provider}<select class="field" value=${prov} onChange=${(e) => setProv(e.target.value)}>
      ${(c?.providers || []).map((p) => html`<option value=${p.provider}>${p.label}</option>`)}</select></label>
    <p class=${"as-status" + (st.ready ? "" : " warn")}>${reachable ? st.message || "" : T.assist.needAddress}</p>
    <p class="loc"><span class=${"loc-badge " + (isOutside(st.location) ? "ext" : "")}>${st.location_words || ""}</span>
      ${isOutside(st.location) ? T.assist.redactNote : T.assist.localNote}</p>
    ${prov === "openai_compatible" ? html`<label>${T.assist.address}<input class="field mono" value=${url} onInput=${(e) => editAddress(e.target.value)} placeholder="http://localhost:8000/v1" /></label>
      ${httpAdded ? html`<p class="muted" role="status">http:// was added</p>` : null}
      ${(s.openai_compatible?.saved || []).length ? html`<div class="saved">${s.openai_compatible.saved.map((x) => html`<button class="btn quiet small-btn" onClick=${() => { editAddress(x.url); setModel(x.model || "auto"); }}>${x.name}</button>`)}</div>` : null}` : null}
    ${prov === "openai_compatible" || prov === "openrouter" || prov === "claude_cli" ? html`<label>${T.assist.model}<select class="field" value=${model} onChange=${(e) => setModel(e.target.value)}>
      ${prov !== "openrouter" ? html`<option value="auto">${T.assist.autoModel}</option>` : null}
      ${models.map((m) => html`<option value=${m.id}>${m.recommended ? "★ " : ""}${m.name}${m.price_input_per_million != null ? `, ${T.assist.price(m.price_input_per_million, m.price_output_per_million)}` : ""}${m.vision === false ? `, ${T.assist.noVision}` : ""}</option>`)}
      ${model && !models.some((m) => m.id === model) && model !== "auto" ? html`<option value=${model}>${model}</option>` : null}
    </select></label>` : null}
    ${prov === "openrouter" || prov === "openai_compatible" ? html`<label>${T.assist.key}<input class="field" type="password" value=${key} onInput=${(e) => setKey(e.target.value)} placeholder=${s[prov]?.api_key_set ? T.assist.keySet : s[prov]?.api_key_from_environment ? T.assist.keyEnv : T.assist.keyNone} autocomplete="off" /></label>` : null}
    ${listRequest ? html`<button class="btn" onClick=${() => setConfirm(listRequest)}>Load models</button>` : null}
    <div><span class="lab">${T.assist.chatThinking}</span><div class="seg" role="group" aria-label=${T.assist.chatThinking}>${(c?.thinking_levels || ["off", "low", "high", "max"]).map((t) => html`<button aria-pressed=${chatThinking === t} onClick=${() => setChatThinking(t)}>${T.assist.thinkingLevels[t] || t}</button>`)}</div></div>
    <div><span class="lab">${T.assist.checkThinking}</span><div class="seg" role="group" aria-label=${T.assist.checkThinking}>${(c?.thinking_levels || ["off", "low", "high", "max"]).map((t) => html`<button aria-pressed=${thinking === t} onClick=${() => setThinking(t)}>${T.assist.thinkingLevels[t] || t}</button>`)}</div></div>
    <div class="actions"><button class="btn primary assist-btn" onClick=${() => save()} disabled=${!reachable}>${T.assist.save}</button><button class="btn" onClick=${runCheck} disabled=${!reachable}>${T.assist.checkModel}</button></div>
    ${msg ? html`<p class="muted">${msg}</p>` : null}
    ${check ? html`<div class="check-box">
      <p><b>${T.assist.checkTitle}</b> ${check.total ? `${check.done} / ${check.total}` : T.assist.checkStarting}</p>
      ${check.error ? html`<p class="error-text">${check.error}</p>` : null}
      ${sum ? html`${["rules", "facts", "images"].filter((k) => sum[k]).map((k) => html`<p><b>${T.assist.arms[k]}</b> ${sum[k].text}</p>`)}
        ${sum.swapped?.text ? html`<p><b>${T.assist.arms.swapped}</b> ${sum.swapped.text}</p>` : null}` : null}
    </div>` : null}
    <p class="muted small">${T.assist.checkExplain}</p>
    ${past.length ? html`<details><summary>Previous model checks</summary>${past.map((r) => html`<p>${r.time} · ${r.model}<br />${T.assist.lastCheck(r)}</p>`)}</details>` : null}
  </div>`;
}

export function AssistantPanel() {
  const [text, setText] = useState("");
  useLayoutEffect(() => setText(""), [draftEpoch.value]);
  const [showSettings, setShowSettings] = useState(false);
  const body = useRef(null);
  useEffect(() => { loadConfig(); loadConversation(); }, []);
  // the newest exchange comes into view when it is added and whenever its state changes (a preview to approve,
  // an answer, an error), with its beginning at the top so that the buttons of a preview are visible
  const lastEx = exchanges.value[exchanges.value.length - 1];
  const lastState = lastEx ? `${exchanges.value.length}|${lastEx.confirm ? "c" : ""}${lastEx.answer ? "a" : ""}${lastEx.error ? "e" : ""}${lastEx.cancelled ? "x" : ""}` : "";
  useEffect(() => {
    const el = body.current;
    if (!el) return;
    const art = el.querySelector("article.exchange:last-of-type");
    el.scrollTop = art ? Math.max(0, art.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 8) : el.scrollHeight;
  }, [lastState]);
  const c = config.value;
  const cur = current();
  const last = c?.last_check;
  const enabled = c?.settings?.enabled;
  // a provider that is not ready (no model server address, not signed in) gets one sentence on how to set it up
  const ready = enabled && cur.st?.ready !== false;
  // The switch in the top bar is the operator's decision to use the Assistant: a model that is already set up and
  // answers is enabled with it, so that nobody has to save unchanged settings once more.
  const enableNow = c?.settings && !enabled && cur.st?.ready === true;
  useEffect(() => {
    if (enableNow) putJSON("/assistant/config", { enabled: true }).then((data) => { config.value = data; }).catch(() => {});
  }, [enableNow]);
  const submit = (e) => {
    if (e) e.preventDefault();
    const q = text.trim();
    if (!q || !ready) return;
    setText("");
    chat(q);
  };
  const documents = useDocuments({
    ready, outside: isOutside(cur.st?.location), busy: !!lastEx?.status || previewBusy.value,
    propose: (files) => {
      const message = text.trim();
      setText("");
      ask("documents", { documents: files, message, view: viewNow(), shown_bundle: bundle.value?.id,
        shown_rev: state.value?.rev, corrections: corrections.value, new_conversation: startNew },
        message || T.documents.propose);
      startNew = false;
    },
  });
  const shortcuts = ready ? suggestions() : [];
  const actions = shortcuts.length ? html`<div class="sugg">${shortcuts.map(([label, task, args]) =>
    html`<button class="btn sugg-btn" onClick=${() => (task === "chat" ? chat(args.message) : ask(task, args, label))}>${label}</button>`)}</div>` : null;
  return html`<aside class=${"assistant" + (documents.drag ? " doc-drop" : "")} aria-label=${T.assistant} ...${documents.drop}>
    <div class="assist-head">
      <div class="ah-row"><b>${T.assistant}</b>
        ${ready ? html`<span class=${"loc-badge " + (isOutside(cur.st?.location) ? "ext" : "")}>${cur.st?.location_words || ""}</span>`
          : c ? html`<span class="loc-badge">${T.documents.noModel}</span>` : null}
        <span style="flex:1"></span>
        <button class="icon-btn" onClick=${() => setShowSettings(!showSettings)} aria-label=${T.assist.settings} title=${T.assist.settings}>
          <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M3 5h9M15 5h2M3 10h3M9 10h8M3 15h7M13 15h4" /><circle cx="13.5" cy="5" r="1.6" /><circle cx="7.5" cy="10" r="1.6" /><circle cx="11.5" cy="15" r="1.6" /></svg>
        </button>
        <button class="icon-btn" onClick=${() => { assistantOn.value = false; }} aria-label=${T.assist.close}><${Icon} name="close" /></button>
      </div>
      <div class="ah-row ah-sub"><p class="ah-model">${ready && cur.st?.label ? cur.st.label.split(" (")[0] : ""}${ready && cur.model ? html`, <span class="mono">${cur.model}</span>` : ""}</p>
        ${exchanges.value.length ? html`<button class="btn quiet small-btn" onClick=${newConversation} title=${T.assist.newConversationHelp}>${T.assist.newConversation}</button>` : null}</div>
      ${ready || showSettings ? html`<p class="ah-check">${last ? T.assist.lastCheck(last) : T.assist.noCheck}</p>` : null}
    </div>
    ${showSettings ? html`<div class="assist-body"><${Settings} onClose=${() => setShowSettings(false)} /></div>`
      : c && !ready && !documents.count ? html`<div class="assist-body"><div class="assist-setup">
          <p>${T.assist.setupSentence}</p>
          <button class="btn primary assist-btn" onClick=${() => setShowSettings(true)}>${T.assist.setupButton}</button>
        </div>
        ${documents.tray}
      </div>` : html`
      <div class="assist-body" ref=${body}>
        ${exchanges.value.length ? exchanges.value.map((ex) => html`<${Exchange} key=${ex.id} ex=${ex} current=${ex === lastEx} edit=${(value) => {
          setText(value);
          requestAnimationFrame(() => document.querySelector("textarea.ask-field")?.focus());
        }} />`) : html`<p class="muted assist-empty">${T.assist.empty}</p>`}
      </div>
      <div class="assist-foot">
        ${documents.tray}
        ${documents.count && shortcuts.length ? html`<details class="doc-more"><summary>${T.documents.otherTasks}</summary>${actions}</details>` : actions}
        <form onSubmit=${submit} class="ask-row">
          <textarea class="field ask-field" rows="3" value=${text} onInput=${(e) => setText(e.target.value)} placeholder=${T.assist.placeholder} aria-label=${T.assist.placeholder}
            onKeyDown=${(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}></textarea>
          <button class="btn primary assist-btn" type="submit" disabled=${!text.trim() || !ready}>${T.assist.ask}</button>
        </form>
        ${!documents.count ? html`<p class="q-note">${c?.question_note || T.assist.questionNote}</p>` : null}
      </div>`}
  </aside>`;
}
