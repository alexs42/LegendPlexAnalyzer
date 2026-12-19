// Start: open a folder of FCS files (with a folder browser and drag and drop), try the demonstration plate, or
// continue a recent session. Opening shows the real progress reported by the server.
import { html, useState, useEffect, useRef, useMemo } from "../lib.js";
import { ScatterPlot } from "./scatter.js";
import { CurvePlot } from "./curveplot.js";
import { ChainArrow } from "./common.js";
import { histLog, smooth, maxOf, histPath } from "../plot/hist.js";
import { log } from "../plot/scale.js";
import { beadColor } from "../color.js";
import { T } from "../lang.js";
import { apiFetch, getJSON, postJSON, postForm, ApiError } from "../api.js";
import { openSession, view } from "../store.js";
import { theme, setTheme } from "../color.js";
import { Icon, StatusIcon } from "./common.js";
import { BrandBar } from "./brand.js";
import { TextSize } from "./frame.js";
import { int, num } from "../format.js";

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}


// ------------------------------------------------------------------ the idea of the application, in one look
/** A small simulated well, generated here with a fixed seed: two bead clusters, six identities, one analyte. */
function simulatedWell() {
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
  const gauss = () => { let u = 0; while (!u) u = rnd(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * rnd()); };
  const n = 2400, fsc = new Float32Array(n), ssc = new Float32Array(n), cls = new Float32Array(n), rep = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const debris = i < 300, B = i % 2 === 0;
    if (debris) { fsc[i] = 30000 + Math.abs(gauss()) * 40000; ssc[i] = 20000 + Math.abs(gauss()) * 30000; cls[i] = 200 * Math.exp(gauss() * 0.4); rep[i] = 40; continue; }
    const cx = B ? 400000 : 270000, cy = B ? 190000 : 90000;
    const a = gauss(), b = gauss();
    fsc[i] = cx + a * (B ? 26000 : 20000); ssc[i] = cy + (0.6 * a + 0.8 * b) * (B ? 16000 : 8000);
    const k = Math.floor(rnd() * 6);
    cls[i] = 10 ** (3.3 + 0.25 * k + gauss() * 0.035);
    rep[i] = 10 ** ((k === 3 ? 3.9 : 2.2 + 0.3 * k) + gauss() * 0.07);
  }
  return { n, fsc, ssc, cls, rep, nTotal: n };
}

function StartStrip() {
  const ev = useMemo(simulatedWell, []);
  const gates = { A: { cx: 270000, cy: 90000, rx: 52000, ry: 13000, angle: 28 }, B: { cx: 400000, cy: 190000, rx: 66000, ry: 26000, angle: 33 } };
  const bead = { id: "A7", size: "A", rank: 3, of: 6, analyte: "IL-6" };
  // the band of A7 is centred on its cluster (log10 4.05); the neighbours lie 0.25 decade away
  const band = [10 ** 3.95, 10 ** 4.15];
  const keepA = (i) => i >= 300 && i % 2 === 1;
  const keepA7 = (i) => keepA(i) && ev.cls[i] >= band[0] && ev.cls[i] <= band[1];
  const curve = useMemo(() => {
    const p = { a: 40, d: 150000, c: 2500, b: 1.1 };
    const f = (x) => p.d + (p.a - p.d) / (1 + (x / p.c) ** p.b);
    const x = Array.from({ length: 60 }, (_, i) => 10 ** (-0.5 + i * 0.085));
    const levels = [2.44, 9.77, 39.1, 156, 625, 2500, 10000];
    return { bead: "A7", grid: { x, y: x.map(f), lo: x.map((v) => f(v) * 0.9), hi: x.map((v) => f(v) * 1.1) }, limits: { lloq: 2.44, uloq: 10000 },
      points: levels.map((v, i) => ({ well: `S${i}`, level: i + 1, nominal: v, signal: f(v), used: true })) };
  }, []);
  // the reported signal is the median of the beads drawn in stage 3, and the concentration is read off the curve
  const sig = useMemo(() => {
    const v = [];
    for (let i = 0; i < ev.n; i++) if (keepA7(i)) v.push(ev.rep[i]);
    v.sort((x, y) => x - y);
    return v.length % 2 ? v[v.length >> 1] : (v[v.length / 2 - 1] + v[v.length / 2]) / 2;
  }, [ev]);
  const conc = 2500 * ((40 - 150000) / (sig - 150000) - 1) ** (1 / 1.1);
  const stages = [
    [T.start.stripScatter, html`<${ScatterPlot} ev=${ev} gates=${gates} domain=${{ x: [160000, 500000], y: [30000, 270000] }} small=${true} xTitle=${T.channels.fsc} yTitle=${T.channels.ssc} />`],
    [T.start.stripIdentity, html`<${StripHist} values=${ev.cls} n=${ev.n} keep=${keepA} l0=${3.1} l1=${4.8} band=${band} color=${beadColor(bead)} />`],
    [T.start.stripReporter, html`<${StripHist} values=${ev.rep} n=${ev.n} keep=${keepA7} l0=${2.9} l1=${4.9} amber=${true} tick=${sig} />`],
    [T.start.stripCurve, html`<${CurvePlot} curve=${curve} axes=${{ rep_log: [1.5, 5.3], cls_log: [3, 5] }} unit="pg/mL" samples=${[{ well: "X", signal: sig, conc }]} active="X" mini=${true} />`],
    [T.start.stripConc, html`<div class="strip-conc"><span class="big mono">${num(conc)}</span><span class="muted">pg/mL ${T.start.stripInWell}</span></div>`],
  ];
  return html`<section class="start-strip" aria-label=${T.start.stripLabel}>
    ${stages.map(([label, plot], i) => html`${i ? html`<span class="chain-arrow"><${ChainArrow} /></span>` : null}
      <figure><div class="strip-plot">${plot}</div><figcaption><b>${i + 1}</b> ${label}</figcaption></figure>`)}
  </section>`;
}

function StripHist({ values, n, keep, l0, l1, band, color, amber, tick }) {
  const W = 200, H = 96;
  const h = smooth(histLog(values, n, l0, l1, 70, keep, true), 1);
  const m = maxOf(h) || 1;
  const sx = log(l0, l1, 2, W - 2);
  const vy = (c) => H - 4 - (c / m) * (H - 12);
  const pos = (i) => sx.lg(l0 + (i / 70) * (l1 - l0));
  return html`<svg viewBox=${`0 0 ${W} ${H}`} preserveAspectRatio="none" width="100%" height="100%" aria-hidden="true">
    ${band ? html`<rect x=${sx(band[0])} y="2" width=${sx(band[1]) - sx(band[0])} height=${H - 6} fill=${color} opacity="0.3" />` : null}
    ${amber ? html`<path class="amber-area" d=${histPath(h, pos, vy)} />` : null}
    <path d=${histPath(h, pos, vy, false, false)} fill="none" stroke=${amber ? "var(--amber)" : "var(--ink-2)"} stroke-width="1.5" vector-effect="non-scaling-stroke" />
    ${tick ? html`<line x1=${sx(tick)} x2=${sx(tick)} y1="4" y2=${H - 4} class="signal-tick" vector-effect="non-scaling-stroke" />` : null}
    <line x1="2" x2=${W - 2} y1=${H - 4} y2=${H - 4} stroke="var(--rule)" vector-effect="non-scaling-stroke" />
  </svg>`;
}

/** The end of a long path, so that the folder's own name stays visible. */
function shortPath(p) {
  const parts = p.split(/[\\/]/).filter(Boolean);
  return parts.length > 3 ? `…/${parts.slice(-3).join("/")}` : p;
}

function Progress({ job, onCancel }) {
  const p = job.progress || {};
  const frac = p.fraction ?? null;
  return html`<section class="start-progress" aria-live="polite">
    <h2>${T.start.opening(job.name)}</h2>
    <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow=${frac == null ? undefined : Math.round(frac * 100)}>
      <span style=${`width:${frac == null ? 8 : Math.max(2, frac * 100)}%`} class=${frac == null ? "indeterminate" : ""}></span>
    </div>
    <p class="phase">${p.message || T.start.phases[p.phase] || T.start.preparing}${p.total ? html` <span class="mono">${int(p.done)} / ${int(p.total)}</span>` : null}</p>
    ${p.error ? html`<p class="error-text">${p.error}</p><button class="btn" onClick=${onCancel}>${T.start.back}</button>` : null}
  </section>`;
}

export function StartView() {
  const [fs, setFs] = useState(null);
  const [path, setPath] = useState("");
  const [health, setHealth] = useState(null);
  const [recent, setRecent] = useState(null);
  const [job, setJob] = useState(null);
  const [err, setErr] = useState(null);
  const [drag, setDrag] = useState(false);
  // the list of folders opens only when the operator browses
  const [browsing, setBrowsing] = useState(false);
  const timer = useRef(null);

  // `fsFor` is the text of the path field that the listing in `fs` belongs to
  const [fsFor, setFsFor] = useState(null);
  // A slow scan must never overwrite a newer edit or enable Open for an older path.
  const scan = useRef(0);
  const browse = async (p, typed = false) => {
    const request = ++scan.current;
    setErr(null);
    try {
      const r = await getJSON(`/fs?path=${encodeURIComponent(p)}`);
      if (request !== scan.current) return;
      setFs(r);
      if (!typed) setPath(r.path);
      setFsFor(typed ? p : r.path);
    } catch (e) {
      if (request === scan.current) setErr(e.message);
    }
  };
  useEffect(() => {
    if (path === fsFor || (!path && fsFor === null)) return undefined;
    const t = setTimeout(() => browse(path, true), 250);
    return () => clearTimeout(t);
  }, [path, fsFor]);
  useEffect(() => {
    browse("");
    getJSON("/health").then(setHealth).catch((e) => setErr(e.message));
    getJSON("/sessions").then((r) => setRecent(Array.isArray(r) ? r : r.sessions ?? [])).catch(() => setRecent([]));
    return () => clearTimeout(timer.current);
  }, []);

  const deleteSession = async (s) => {
    if (!window.confirm(`Permanently delete the saved session “${s.name}” and its history? The original data files will remain.`)) return;
    try {
      const res = await apiFetch(`/sessions/${s.id}`, { method: "DELETE" });
      if (!res.ok) throw new Error("The session could not be deleted.");
      setRecent((items) => items.filter((item) => item.id !== s.id));
    } catch (e) { setErr(e.message); }
  };
  const follow = async (created, name) => {
    setErr(null);
    setJob({ id: created.id, name, progress: created.progress || {} });
    const poll = async () => {
      try {
        const p = await getJSON(`/sessions/${created.id}/progress`);
        if (p.status === "ready") {
          history.replaceState(null, "", `?session=${encodeURIComponent(created.id)}`);
          view.step.value = "plate"; // a new plate opens on its plate map
          await openSession(created.id);
          return;
        }
        if (p.status === "error" || p.error) {
          setJob((j) => ({ ...j, progress: { ...p, error: p.error || T.start.failed } }));
          return;
        }
        setJob((j) => ({ ...j, progress: p }));
      } catch (e) {
        if (e.status === 409) { /* still preparing */ } else { setJob((j) => ({ ...j, progress: { error: e.message } })); return; }
      }
      timer.current = setTimeout(poll, 400);
    };
    if (created.status === "ready") {
      history.replaceState(null, "", `?session=${encodeURIComponent(created.id)}`);
      view.step.value = "plate";
      await openSession(created.id);
    } else poll();
  };

  const start = async (body, name) => {
    setErr(null);
    try {
      const r = await postJSON("/sessions", body);
      await follow(r, name);
    } catch (e) {
      setErr(e instanceof ApiError && e.status === 0 ? T.errors.network : e.message);
    }
  };

  const upload = async (files) => {
    const list = [...files].filter((f) => /\.(fcs|lmd|csv|xlsx|ya?ml|txt)$/i.test(f.name));
    if (!list.length) { setErr(T.start.noFcsDropped); return; }
    const form = new FormData();
    for (const f of list) form.append("files", f, f.name);
    form.append("name", T.start.uploadedName(list.length));
    setJob({ id: null, name: T.start.uploadedName(list.length), progress: { message: T.start.sending(list.length) } });
    try {
      const data = await postForm("/sessions/upload", form);
      await follow(data, T.start.uploadedName(list.length));
    } catch (e) {
      setJob(null);
      setErr(e.message);
    }
  };

  const reopen = (s) => {
    if (s.open && s.status === "ready") {
      history.replaceState(null, "", `?session=${encodeURIComponent(s.id)}`);
      view.step.value = "plate"; // match a session reopened from disk
      openSession(s.id);
    } else start({ source: "saved", id: s.id }, s.name);
  };

  // Enter opens the folder when it holds FCS files; otherwise it shows the folder in the browser. The key is
  // handled here because a form whose submit button is disabled ignores Enter.
  const canOpen = !!fs && fsFor === path && (fs.n_fcs > 0 || fs.n_fcs == null);
  const submitPath = () => {
    if (canOpen) start({ source: "folder", path: fs.path }, fs.path.split(/[\\/]/).filter(Boolean).pop());
    else browse(path);
  };

  const isDark = theme.value === "dark";
  const head = html`<${BrandBar}>
    <span style="flex:1"></span>
    <${TextSize} />
    <button class="icon-btn" onClick=${() => setTheme(isDark ? "light" : "dark")} aria-label=${isDark ? T.themeLight : T.themeDark} title=${isDark ? T.themeLight : T.themeDark}><${Icon} name=${isDark ? "sun" : "moon"} /></button>
  <//>`;

  if (job) {
    return html`<div class="start">${head}<main class="start-main"><${Progress} job=${job} onCancel=${() => setJob(null)} /></main></div>`;
  }
  const folders = fs?.folders ?? [];
  return html`<div class="start">
    ${head}
    <main class="start-main">
      <div class="start-hero">
        <div>
          <div class="start-title">
            <h1 class="app-title">${health?.application || T.app}</h1>
            ${health?.version && html`<span class="app-version">v${health.version}</span>`}
          </div>
          <p class="app-line">${T.start.tagline}</p>
          <p class="start-lead">${T.start.lead}</p>
        </div>
        <div class="start-lab">
          <div><strong>${T.start.lab}</strong><span>${T.start.internal}</span></div>
          <img src="img/stanic-badger.webp" width="497" height="640" alt=${T.start.logo} />
        </div>
      </div>
      <${StartStrip} />
      <div class="start-choices">
        <section class=${"choice start-open" + (drag ? " dragging" : "")} aria-labelledby="choice-open"
          onDragOver=${(e) => { e.preventDefault(); setDrag(true); }} onDragLeave=${() => setDrag(false)}
          onDrop=${(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files); }}>
          <h2 id="choice-open">${T.start.openTitle}</h2>
          <p class="choice-lead">${T.start.openLead}</p>
          <form class="path-row" onSubmit=${(e) => { e.preventDefault(); submitPath(); }}>
            <label class="sr-only" for="folder-path">${T.start.pathLabel}</label>
            <input id="folder-path" class="field mono" value=${path} onInput=${(e) => { scan.current++; setPath(e.target.value); setErr(null); }} placeholder=${T.start.pathPlaceholder}
              onKeyDown=${(e) => { if (e.key === "Enter") { e.preventDefault(); submitPath(); } }} spellcheck="false" autocomplete="off" />
            <button type="button" class="btn" aria-expanded=${browsing} onClick=${() => { if (!browsing) browse(path); setBrowsing(!browsing); }}>${browsing ? T.start.hideFolders : T.start.browse}</button>
            <button type="submit" class="btn primary" disabled=${!canOpen}>${canOpen && fs.n_fcs > 0 ? T.start.openN(fs.n_fcs) : T.start.openFolder}</button>
          </form>
          ${err ? html`<p class="error-text start-error" role="alert"><${StatusIcon} status="decide" /> ${err}</p>` : null}
          ${fsFor === path && fs?.exists === false ? html`<p class="error-text start-error" role="alert">${T.start.noFolder}</p>` : null}
          ${browsing ? html`<div class="browser" role="listbox" aria-label=${T.start.browserLabel}>
            <div class="browser-head">
              ${fs?.roots?.length ? html`<select class="field folder-roots" aria-label=${T.start.locations} value=""
                onChange=${(e) => { const dest = e.target.value; e.target.value = ""; if (dest) browse(dest); }}>
                <option value="">${T.start.locations}</option>
                ${fs.roots.map((r) => html`<option value=${r.path}>${r.name}</option>`)}
              </select>` : null}
              ${fs?.parent ? html`<button class="link-row" onClick=${() => browse(fs.parent)}><${Icon} name="up" size=${16} /><span>${T.start.up}</span></button>` : null}
              <span class="here mono" title=${fs?.path}>${shortPath(fs?.path ?? "")}</span>
              <span class="count">${fs ? (fs.exists === false ? "" : fs.n_fcs == null ? T.start.notCounted : T.start.fcsHere(fs.n_fcs)) : ""}</span>
            </div>
            <ul>
              ${folders.length ? folders.map((f) => html`<li>
                <button class=${"folder-row" + (f.n_fcs ? " has-fcs" : "")} onClick=${() => browse(f.path)}
                  onDblClick=${() => f.n_fcs && start({ source: "folder", path: f.path }, f.name)}>
                  <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M1.5 3.5h4.5l1.5 1.5h7v8.5h-13z" fill="none" stroke="currentColor" stroke-width="1.2" /></svg>
                  <span class="name">${f.name}</span>
                  <span class="count">${f.n_fcs == null ? T.start.notCounted : f.n_fcs ? T.start.fcsCount(f.n_fcs) : ""}</span>
                </button>
              </li>`) : html`<li class="muted empty-row">${T.start.noSubfolders}</li>`}
            </ul>
          </div>` : null}
          ${browsing ? html`<p class="drop-hint">${T.start.dropHint}</p>` : html`<div class="drop-zone" aria-hidden="true">
            <svg width="40" height="40" viewBox="0 0 40 40" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6v20M12 18l8 8 8-8" /><path d="M6 28v6h28v-6" /></svg>
            <span>${T.start.dropZone}</span></div>`}
        </section>
        <section class="choice start-demo" aria-labelledby="choice-demo">
          <h2 id="choice-demo">${T.start.demoTitle}</h2>
          <p class="choice-lead">${T.start.demoLead}</p>
          <button class="btn primary big-btn" onClick=${() => start({ source: "demo" }, T.start.demoName)}>${T.start.demoButton}</button>
        </section>
        <section class="choice start-recent" aria-labelledby="choice-recent">
          <h2 id="choice-recent">${T.start.recentTitle}</h2>
          ${recent === null ? html`<p class="choice-lead">${T.start.loadingRecent}</p>`
            : recent.length ? html`<ul class="recent">${recent.slice(0, 8).map((s) => html`<li>
                <button class="recent-row" onClick=${() => reopen(s)}>
                  <span class="name">${s.name}</span>
                  <span class="when">${when(s.modified)}</span>
                  <span class=${"items" + (s.open_items ? " open" : "")}>${s.open_items ? T.start.openItems(s.open_items) : T.start.noOpenItems}</span>
                  ${s.n_wells ? html`<span class="meta">${T.start.wells(s.n_wells)}</span>` : null}
                  ${s.folder_found === false ? html`<span class="meta warn">${T.start.folderMissing}</span>` : null}
                </button>
                <button class="btn quiet small-btn" aria-label=${`Delete session ${s.name}`} onClick=${() => deleteSession(s)}>Delete</button>
              </li>`)}</ul>`
            : html`<p class="choice-lead">${T.start.noRecent}</p>`}
        </section>
      </div>
      <p class="privacy-foot">${T.start.privacy}</p>
    </main>
  </div>`;
}
