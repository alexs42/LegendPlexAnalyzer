// The one store of the interface: session, analysis, selection and view, and the one function that sends edits.
import { signal, computed, batch } from "./lib.js";
import { getJSON, postJSON, getBinary, decodeFrame, ApiError, download } from "./api.js";
import { T } from "./lang.js";
import { bundle, clearDrafts } from "./forms.js";
import { ALL_WELLS, wellRC, wellName, num as fmtNum } from "./format.js";

export const sessionId = signal(null);
export const state = signal(null);
export const analysis = signal(null);
export const loadError = signal(null);
export const pending = signal(0);
export const notice = signal(null); // {text, kind}

export const sel = {
  well: signal(null),
  bead: signal(null),
  standard: signal(null), // well of a selected standard point in Curves
  pinned: signal(null),
  wells: signal(new Set()), // several wells chosen with Shift or Ctrl, for actions on many wells at once
};
export const view = {
  step: signal("gates"),
  gatesMode: signal("plate"),       // "plate" (contact sheet) or "well"
  thumbKind: signal("scatter"),     // contact sheet shows scatter or classification
  scatterScope: signal("well"),     // "well" or "plate" (all wells overlaid)
  curvesMode: signal("overview"),   // "overview" or "detail"
  leftTab: signal("analytes"),
  chainOpen: signal(window.innerHeight >= 880), // on short screens the chain starts collapsed, so the plots keep their height
  scale: signal("adjusted"),        // "adjusted" (the default) or "in_well": one basis rules every view
  unit: signal(null),               // unit shown; null means the unit of the panel
  hoverWell: signal(null),
  keysOpen: signal(false),
};
/** Classification range highlighted by brushing: {size, lo, hi} in linear units. */
export const brush = signal(null);
export const inspected = signal(new Set());

function tableIndex(t, keyCols = ["well", "bead"]) {
  const out = new Map();
  if (!t || !t.columns) return out;
  const idx = t.columns.map((c, i) => [c, i]);
  for (const row of t.rows) {
    const o = {};
    for (const [c, i] of idx) o[c] = row[i];
    out.set(keyCols.map((k) => o[k]).join("|"), o);
  }
  return out;
}

export const beads = computed(() => analysis.value?.beads ?? []);
export const beadById = computed(() => Object.fromEntries(beads.value.map((b) => [b.id, b])));
export const sizes = computed(() => [...new Set(beads.value.map((b) => b.size))].sort());
export const wellById = computed(() => Object.fromEntries((analysis.value?.wells ?? []).map((w) => [w.well, w])));
export const signalIndex = computed(() => tableIndex(analysis.value?.signals));
export const concIndex = computed(() => tableIndex(analysis.value?.concentrations));
export const reviewItems = computed(() => {
  const order = { decide: 0, look: 1, note: 2 };
  return [...(analysis.value?.review ?? [])].sort((a, b) => (order[a.severity] ?? 3) - (order[b.severity] ?? 3));
});
// quiet notes are listed apart and never count as open items
export const reviewOpen = computed(() => reviewItems.value.filter((r) => !r.resolved && r.severity !== "note"));


/** The sample (replicate group) of each sample or control well, and the replicate means by sample and bead. */
export const sampleOfWell = computed(() => {
  const m = new Map();
  for (const s of analysis.value?.samples ?? []) for (const w of s.wells ?? []) m.set(w, s);
  return m;
});
export const summaryIndex = computed(() => {
  const t = analysis.value?.summary, out = new Map();
  if (!t?.columns) return out;
  for (const row of t.rows) {
    const o = Object.fromEntries(t.columns.map((c, i) => [c, row[i]]));
    out.set(`${o.key}|${o.bead}`, o);
  }
  return out;
});

/**
 * Parts of a sample's identity beyond its name and group that this plate needs to tell samples apart: the sample
 * matrix when the plate holds more than one, and the calibration set when it holds more than one.
 */
export const identityParts = computed(() => {
  const ss = (analysis.value?.samples ?? []).filter((s) => s.type === "sample" || s.type === "control");
  return { matrix: new Set(ss.map((s) => s.matrix || "")).size > 1, set: new Set(ss.map((s) => String(s.set ?? "1"))).size > 1 };
});
/** The extra identity of a sample or well on this plate, for example "serum" or "serum · set 2", or "". */
export function identityExtra(x) {
  if (!x) return "";
  const ip = identityParts.value;
  // a matrix is named where one is given; the set is named on every sample once the plate has more than one
  return [ip.matrix ? x.matrix || "" : "", ip.set ? T.ui.setN(x.set ?? "1") : ""].filter(Boolean).join(" · ");
}
/** Name of a sample with the parts that tell it apart on this plate: "Donor 1 · serum". */
export function sampleIdentity(x) {
  const extra = identityExtra(x);
  return extra ? `${x.name || ""} · ${extra}` : x.name || "";
}

const NUMERIC = new Set(["quantifiable", "detected, below LLOQ", "limits unavailable"]);
/** One result as text in the chosen basis: the number (with † below the quantifiable range) or its bound. */
export function resultText(r, adjusted, factor = 1) {
  if (!r) return "–";
  // a result whose bead identity is uncertain is withheld: never a number
  if (r.status === "identity uncertain") return T.identity.withheld;
  const v = adjusted ? r.adjusted : r.in_well;
  const bound = adjusted ? r.adjusted_bound : r.bound;
  if (v != null && NUMERIC.has(r.status)) return `${fmtNum(v * factor)}${r.status === "detected, below LLOQ" ? "†" : ""}`;
  if (bound != null && (r.status === "below LOD" || r.status === "above ULOQ")) return `${r.status === "above ULOQ" ? ">" : "<"} ${fmtNum(bound * factor)}`;
  return "–";
}
/**
 * Replicate wells that disagree in kind (a number and a bound, or bounds on both sides) have no combined value;
 * their own results are written side by side, "> 5,000 / 4,880", as in the workbook. Returns that text or null.
 */
export function mixedText(sample, bead, adjusted, factor = 1) {
  const ws = sample?.wells ?? [];
  if (ws.length < 2) return null;
  const rows = ws.map((w) => concIndex.value.get(`${w}|${bead}`));
  // wells without a result (not reportable, or withheld because the bead identity is uncertain) take no part
  const kinds = new Set(rows.filter((r) => r && r.status !== "not reportable" && r.status !== "identity uncertain")
    .map((r) => (NUMERIC.has(r.status) && r.in_well != null ? "number" : r.status)));
  if (kinds.size < 2) return null;
  // a sign stays with its number; the slash goes with the shorter neighbour, and the line breaks on its other side
  const t = rows.map((r) => resultText(r, adjusted, factor).replace(/^([<>]) /, "$1\u00a0"));
  return t.slice(1).reduce((acc, x) => (acc.length >= x.length ? `${acc} /\u00a0${x}` : `${acc}\u00a0/ ${x}`), t[0]);
}
export const channelNames = computed(() => state.value?.session?.channels ?? {});
export const unit = computed(() => beads.value[0]?.unit ?? "pg/mL");

export const UNIT_FACTORS = { "pg/mL": { "pg/mL": 1, "ng/mL": 1e-3, "µg/mL": 1e-6 }, "ng/mL": { "ng/mL": 1, "pg/mL": 1e3, "µg/mL": 1e-3 }, "µg/mL": { "µg/mL": 1, "ng/mL": 1e3, "pg/mL": 1e6 } };
/** The unit in which concentrations are shown, and the factor from the panel's unit to it. */
export function unitShown() {
  const u = view.unit.value;
  return u && (UNIT_FACTORS[unit.value] || {})[u] ? u : unit.value;
}
export function unitFactor() {
  return (UNIT_FACTORS[unit.value] || {})[unitShown()] ?? 1;
}

export function activeSet() {
  const sets = analysis.value?.sets || [];
  const chosen = wellById.value[sel.well.value]?.set;
  return sets.includes(chosen) ? chosen : (sets[0] ?? "1");
}
export function curveKey(beadId, set = activeSet()) {
  return set === "1" ? beadId : `${beadId}@${set}`;
}
export function curveFor(beadId, set) {
  return analysis.value?.curves?.[curveKey(beadId, set)] ?? null;
}

/** Wells of the same replicate group as `w` (same type, name, group, matrix, dilution, level and set). */
export function replicatesOf(w) {
  const all = wellById.value;
  const a = all[w];
  if (!a || a.type === "empty" || (["sample", "control"].includes(a.type) && !a.name)) return [];
  return Object.values(all)
    .filter((b) => b.well !== w && b.type === a.type && b.name === a.name && b.group === a.group &&
      (b.matrix ?? "") === (a.matrix ?? "") && b.dilution === a.dilution && b.level === a.level && (b.set ?? "1") === (a.set ?? "1"))
    .map((b) => b.well);
}

function median(v) {
  const s = [...v].sort((a, b) => a - b);
  const n = s.length;
  return n ? (n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2) : NaN;
}

/** The plate gate of a size class: from the analysis when it provides one, otherwise reconstructed from the wells. */
export const plateGates = computed(() => {
  const a = analysis.value;
  if (!a) return {};
  if (a.plate?.gates) return a.plate.gates;
  if (a.plate_gates) return a.plate_gates;
  const out = {};
  for (const size of sizes.value) {
    const gs = a.wells.map((w) => w.gates?.[size]).filter((g) => g && g.placement !== "operator" && g.placement !== "none");
    if (!gs.length) continue;
    const base = gs.map((g) => {
      const [sx, sy] = g.shift ?? [0, 0];
      return { cx: g.cx / (1 + sx), cy: g.cy / (1 + sy), rx: g.rx, ry: g.ry, angle: g.angle };
    });
    out[size] = Object.fromEntries(["cx", "cy", "rx", "ry", "angle"].map((k) => [k, median(base.map((g) => g[k]))]));
  }
  return out;
});

/** Identity band of a bead on the plate: from the analysis when given, otherwise the median of the wells. */
export const plateBands = computed(() => {
  const a = analysis.value;
  if (!a) return {};
  if (a.plate?.bands) return a.plate.bands;
  if (a.plate_bands) return a.plate_bands;
  const out = {};
  for (const b of beads.value) {
    const bs = a.wells.map((w) => w.bands?.[b.id]).filter(Boolean);
    if (bs.length) out[b.id] = [median(bs.map((x) => x[0])), median(bs.map((x) => x[1]))];
  }
  return out;
});

// ---------------------------------------------------------------- loading
export async function openSession(id) {
  sessionId.value = id;
  await reload();
}

export async function reload() {
  const id = sessionId.value;
  try {
    const [s, a] = await Promise.all([getJSON(`/sessions/${id}/state`), getJSON(`/sessions/${id}/analysis`)]);
    batch(() => {
      setState(s);
      analysis.value = withAxes(a);
      loadError.value = null;
      if (!sel.bead.value && a.beads?.length) sel.bead.value = a.beads.find((b) => b.size === "A")?.id ?? a.beads[0].id;
      if (!sel.well.value) sel.well.value = firstWell(a);
    });
    // a session that was just opened has its point estimates first; the intervals follow at the same revision
    followIntervals();
  } catch (e) {
    // a session that is still being prepared answers 409: wait and ask again
    if (e instanceof ApiError && e.status === 409) { setTimeout(reload, 800); return; }
    // a session saved by an earlier run of the server is opened again from its file
    if (e instanceof ApiError && e.status === 404 && !reload.tried) {
      reload.tried = true;
      try { await postJSON("/sessions", { source: "saved", id }); setTimeout(reload, 800); return; } catch (e2) { /* reported below */ }
    }
    loadError.value = e instanceof ApiError && e.status === 0 ? T.errors.network
      : e instanceof ApiError && e.status === 404 ? T.errors.noSession : e.message;
  }
}

function firstWell(a) {
  const decide = (a.review ?? []).find((r) => !r.resolved && r.wells?.length);
  if (decide) return decide.wells[0];
  return a.wells.find((w) => w.type !== "empty")?.well ?? "A1";
}

/** Axis ranges are missing when nothing could be measured yet; plots then use the usual ranges of the instrument. */
function withAxes(a) {
  if (!a) return a;
  const ax = a.axes || {};
  a.axes = { ...ax, cls_log: ax.cls_log || [2.5, 5.5], rep_log: ax.rep_log || [1, 6], scatter_max: ax.scatter_max || 262144 };
  return a;
}

function applyAnswer(r) {
  batch(() => {
    if (r.state) setState(r.state);
    if (r.analysis) analysis.value = withAxes(r.analysis);
  });
  followIntervals();
}

// After an edit that touches many curves the point estimates come first; the intervals follow at the same revision.
let intervalsTimer = null;
function followIntervals() {
  clearTimeout(intervalsTimer);
  if (!analysis.value?.intervals_pending) return;
  const rev = analysis.value.rev;
  intervalsTimer = setTimeout(async () => {
    try {
      // the server answers when this revision is complete
      const a = await getJSON(`/sessions/${sessionId.value}/analysis?complete=true`);
      if (a.rev === rev && analysis.value?.rev === rev) analysis.value = withAxes(a);
    } catch (e) { /* asked again below */ }
    if (analysis.value?.rev === rev && analysis.value?.intervals_pending) followIntervals();
  }, 50);
}

/** Results in other wells whose value or status an edit changed (the engine's `effects`, or the preview's `changes`). */
export const lastEffects = signal(null);
/**
 * What an edit changed beyond the wells it names: `list`, the results whose status or shown value changed, and
 * `limits`, the limits of quantification or detection that moved, each with the number of results that crossed it.
 * Older servers send the list alone.
 */
export function effectsOf(r) {
  const e = r?.effects ?? r?.changes ?? null;
  if (Array.isArray(e)) return { list: e, limits: [] };
  if (e && typeof e === "object") return { list: Array.isArray(e.rows) ? e.rows : [], limits: Array.isArray(e.limits) ? e.limits : [] };
  return { list: [], limits: [] };
}

/** Preview of edits that act on the whole plate: what they would change, before anything is applied. */
export const pendingConfirm = signal(null); // {edits, label, reason, list}
export async function confirmPlateEdit(edits, label, reason = "") {
  pending.value++;
  try {
    const r = await postJSON(`/sessions/${sessionId.value}/preview`, { edits, base_rev: state.value?.rev });
    const eff = effectsOf(r);
    pendingConfirm.value = { edits, label, reason: reason || label, list: eff.list, limits: eff.limits };
  } catch (e) {
    pendingConfirm.value = { edits, label, reason: reason || label, list: null };
  } finally {
    pending.value--;
  }
}

/** Send edits to the server. A refusal because the session moved on reloads the view and says so. */
/** The engine's own message for the last edit it refused, for showing at the field that caused it. */
export const lastRefusal = signal(null);

export async function send(edits, { reason = "", source = "operator" } = {}) {
  const id = sessionId.value;
  pending.value++;
  try {
    const r = await postJSON(`/sessions/${id}/edits`, {
      edits, reason, by: "", source, base_rev: state.value?.rev,
      request_id: (crypto.randomUUID && crypto.randomUUID()) || String(Date.now() + Math.random()),
    });
    applyAnswer(r);
    const eff = effectsOf(r);
    lastEffects.value = eff.list.length || eff.limits.length ? { ...eff, at: Date.now() } : null;
    return r;
  } catch (e) {
    if (e.status === 409) {
      await reload();
      notice.value = { text: T.errors.stale, kind: "info" };
    } else if (e.status === 0) {
      notice.value = { text: T.errors.network, kind: "error" };
    } else {
      lastRefusal.value = e.message;
      notice.value = { text: T.errors.refused(e.message), kind: "error" };
    }
    return null;
  } finally {
    pending.value--;
  }
}

export async function undo() {
  if (!state.value?.can_undo) return;
  lastEffects.value = null; // the line described the edit that is now undone
  const sid = sessionId.value;
  const result = await postJSON(`/sessions/${sid}/undo`, { base_rev: state.value.rev });
  const waiting = bundle.value?.id;
  clearDrafts();
  applyAnswer(result);
  if (waiting) {
    try {
      await postJSON(`/sessions/${sid}/assistant/bundle/dismiss`, { bundle: waiting });
    } catch (e) {
      notice.value = { text: e.message, kind: "error" };
    }
  }
}
export async function redo() {
  if (!state.value?.can_redo) return;
  lastEffects.value = null;
  applyAnswer(await postJSON(`/sessions/${sessionId.value}/redo`, { base_rev: state.value.rev }));
}

// ---------------------------------------------------------------- events for the current session and channel assignment
const wellCache = new Map();
export const eventsTick = signal(0);
export const plateEvents = signal(null);

export const eventGeneration = signal(0);
let eventKey;
function setState(s) {
  const key = JSON.stringify([sessionId.value, s.session?.channels]);
  if (eventKey !== key) {
    eventKey = key;
    wellCache.clear();
    plateEvents.value = null;
    eventGeneration.value++;
  }
  state.value = s;
}

export async function wellEvents(w) {
  if (wellCache.has(w)) return wellCache.get(w);
  const p = getBinary(`/sessions/${sessionId.value}/events?wells=${encodeURIComponent(w)}&max=50000`)
    .then((buf) => decodeFrame(buf).wells[w] ?? null)
    .catch(() => null);
  wellCache.set(w, p);
  const ev = await p;
  if (wellCache.get(w) !== p) return null;
  wellCache.set(w, ev);
  eventsTick.value++;
  return ev;
}
export function cachedWellEvents(w) {
  const v = wellCache.get(w);
  return v && !(v instanceof Promise) ? v : null;
}

export async function loadPlateEvents(max = 1500) {
  if (plateEvents.value) return plateEvents.value;
  const generation = eventGeneration.value;
  const buf = await getBinary(`/sessions/${sessionId.value}/events?wells=*&max=${max}`);
  const f = decodeFrame(buf);
  if (generation !== eventGeneration.value) return null;
  plateEvents.value = f.wells;
  return f.wells;
}

// ---------------------------------------------------------------- selection helpers
export function moveWell(dr, dc) {
  const w = sel.well.value ?? "A1";
  let [r, c] = wellRC(w);
  r = Math.min(7, Math.max(0, r + dr));
  c = Math.min(11, Math.max(0, c + dc));
  sel.well.value = wellName(r, c);
}
export function stepBead(d) {
  const list = beads.value;
  if (!list.length) return;
  const i = list.findIndex((b) => b.id === sel.bead.value);
  sel.bead.value = list[(i + d + list.length) % list.length].id;
}
export function nextWellInOrder(w) {
  const order = ALL_WELLS.slice().sort((a, b) => wellRC(a)[1] - wellRC(b)[1] || wellRC(a)[0] - wellRC(b)[0]);
  const used = order.filter((x) => wellById.value[x] && wellById.value[x].type !== "empty");
  const i = used.indexOf(w);
  return used[(i + 1) % used.length];
}
export function markInspectedAndNext() {
  const w = sel.well.value;
  if (!w) return;
  const s = new Set(inspected.value);
  s.add(w);
  inspected.value = s;
  sel.well.value = nextWellInOrder(w);
}

/** Add a well to the set of chosen wells or take it out. */
export function toggleMulti(w) {
  const s = new Set(sel.wells.value);
  if (s.has(w)) s.delete(w); else s.add(w);
  sel.wells.value = s;
}
export function clearMulti() {
  sel.wells.value = new Set();
}

/** Save a file from the server (fetched with the access token); a failure is shown as a notice. */
export function saveFile(path, fallbackName) {
  return download(path, fallbackName).catch((e) => { notice.value = { text: e.message || T.ui.downloadFailed, kind: "error" }; });
}
