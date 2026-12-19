// Entry point: theme, session, keyboard, and the frame around the five steps.
import { html, render, signal, useEffect } from "./lib.js";
import { T } from "./lang.js";
import { setTheme } from "./color.js";
import { applyTextScale } from "./display.js";
import { access, startAccess } from "./api.js";
import {
  analysis, loadError, notice, sel, view, brush, moveWell, stepBead, undo, redo, markInspectedAndNext, openSession,
  sessionId, pending,
} from "./store.js";
import { TopBar, LeftColumn, Guidance, Rail } from "./views/frame.js";
import { BrandBar } from "./views/brand.js";
import { GatesView } from "./views/gates.js";
import { StartView } from "./views/start.js";
import { PlateView } from "./views/plate.js";
import { SignalsView } from "./views/signals.js";
import { ResultsView, ResultsLead } from "./views/results.js";
import { dialog, ExportDialog, KeysDialog, EffectsDialog, ConfirmDialog, EffectsBar } from "./views/dialogs.js";
import { AssistantPanel, assistantOn, FillBar } from "./views/assistant.js";
import { CurvesView } from "./views/curves.js";
import { Chain } from "./views/chain.js";
import { Opening, openingWanted } from "./views/opening.js";

// the look follows the theme: Ink in the light, Night in the dark (setTheme sets both)
try {
  const fromUrl = new URLSearchParams(location.search).get("look");
  if (fromUrl === "night" || fromUrl === "ink") localStorage.setItem("lpa-theme", fromUrl === "night" ? "dark" : "light");
  const saved = localStorage.getItem("lpa-theme");
  setTheme(saved === "dark" ? "dark" : "light");
} catch (e) { setTheme("light"); }
applyTextScale();

const assistant = assistantOn;
// an edit that takes longer than 0.3 s marks the plots it will change as being computed
const computing = signal(false);
let computeTimer = null;
pending.subscribe((n) => {
  clearTimeout(computeTimer);
  if (n > 0) computeTimer = setTimeout(() => { computing.value = true; }, 300);
  else computing.value = false;
});
// with the Assistant open, the left column gives way below this width so that the plots keep their room
const narrow = signal(window.innerWidth < 1700);
window.addEventListener("resize", () => { narrow.value = window.innerWidth < 1700; });

function Placeholder({ step }) {
  return html`<div class="content"><div class="center-note"><p>${T.placeholder[step]}</p></div></div>`;
}

function StepView() {
  const step = view.step.value;
  if (step === "gates") return html`<${GatesView} />`;
  if (step === "curves") return html`<${CurvesView} />`;
  if (step === "plate") return html`<${PlateView} />`;
  if (step === "signals") return html`<${SignalsView} />`;
  if (step === "results") return html`<${ResultsView} />`;
  return html`<${Placeholder} step=${step} />`;
}

function Notice() {
  const n = notice.value;
  useEffect(() => {
    if (!n) return undefined;
    const t = setTimeout(() => { notice.value = null; }, 7000);
    return () => clearTimeout(t);
  }, [n]);
  if (!n) return null;
  return html`<div class="notice" role="alert"><span>${n.text}</span><button onClick=${() => { notice.value = null; }}>${T.close}</button></div>`;
}

function StatusPage({ children }) {
  return html`<div class="start"><${BrandBar} /><main class="center-note">${children}</main></div>`;
}

/** Shown when the page holds no valid token: the user asks the terminal for a new address. */
function AccessPage({ why }) {
  return html`<div class="start"><${BrandBar} />
    <div class="access-page"><main>
      <h1>${T.access.title}</h1>
      <p>${why === "used" ? T.access.used : T.access.missing}</p>
      <p>${T.access.how}</p>
      <p class="muted">${T.access.safe}</p>
    </main></div>
  </div>`;
}

/** Which way the page moves when the step changes: forward slides in from the right, backward from the left. Only
 * the new page moves in; it takes input at once. */
let lastStep = null, lastDir = "", stepFlip = 0;
function stepDir(step) {
  if (lastStep && step !== lastStep) {
    stepFlip ^= 1;
    const dir = STEPS.indexOf(step) > STEPS.indexOf(lastStep) ? "enter-fwd" : "enter-back";
    lastDir = ` ${dir}-${stepFlip ? "a" : "b"}`;
  }
  lastStep = step;
  return lastDir;
}

const accessReady = signal(false);
// the opening runs once per start of the application, above whatever the page shows meanwhile
const opening = signal(openingWanted());
// the dark first paint (first-paint.js) is for the opening only
if (!opening.value) document.documentElement.classList.remove("opening-pending");

function Root() {
  return html`<${App} />${opening.value ? html`<${Opening} onDone=${() => { opening.value = false; }} />` : null}`;
}

function App() {
  if (access.value) return html`<${AccessPage} why=${access.value} />`;
  if (!accessReady.value) return html`<${StatusPage}><p>${T.access.connecting}</p><//>`;
  if (!sessionId.value && !loadError.value) return html`<${StartView} />`;
  if (loadError.value) {
    return html`<${StatusPage}><div><p>${loadError.value}</p><p style="margin-top:16px"><a class="btn" href="/">${T.start.back}</a></p></div><//>`;
  }
  if (!analysis.value) {
    return html`<${StatusPage}><p>${T.ui.opening}</p><//>`;
  }
  const step = view.step.value;
  const chain = step === "curves" || step === "signals" || step === "results";
  const cls = "app" + (assistant.value ? " with-assistant" + (narrow.value ? " narrow" : "") : "") + (computing.value ? " computing" : "");
  return html`<div class=${cls} data-step=${step}>
    <${TopBar} assistant=${assistant} />
    ${assistant.value && narrow.value ? html`<${Rail} />` : html`<${LeftColumn} />`}
    <main class="main">
      <div class="guide-stack">${step === "results" ? html`<${ResultsLead} />` : html`<${Guidance} />`}<${FillBar} /><${EffectsBar} /></div>
      <div class=${"step-area" + stepDir(step)}><${StepView} /></div>
      ${chain ? html`<${Chain} />` : html`<span></span>`}
    </main>
    ${assistant.value ? html`<${AssistantPanel} />` : null}
    <${Notice} />
    ${dialog.value === "export" ? html`<${ExportDialog} />` : dialog.value === "keys" ? html`<${KeysDialog} />` : dialog.value === "effects" ? html`<${EffectsDialog} />` : null}
    <${ConfirmDialog} />
  </div>`;
}

// ------------------------------------------------------------------ keyboard
const STEPS = ["plate", "gates", "signals", "curves", "results"];
window.addEventListener("keydown", (e) => {
  const t = e.target;
  if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
  if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === "z" || e.key === "Z")) {
    if (e.shiftKey) redo(); else undo();
    e.preventDefault();
    return;
  }
  if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key === "y") { redo(); e.preventDefault(); return; }
  if (e.altKey || e.metaKey || e.ctrlKey) return;
  if (t && t.getAttribute && (t.getAttribute("role") === "slider" || t.classList?.contains("oval-focus")) && e.key.startsWith("Arrow")) return;
  const k = e.key;
  if (k.startsWith("Arrow")) {
    const d = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[k];
    moveWell(d[0], d[1]);
    e.preventDefault();
  } else if (k === "[") stepBead(-1);
  else if (k === "]") stepBead(1);
  else if (k >= "1" && k <= "5") view.step.value = STEPS[Number(k) - 1];
  else if (k === "?") dialog.value = dialog.value === "keys" ? null : "keys";
  else if (k === "z") undo();
  else if (k === "Z") redo();
  else if (k === "Escape") {
    if (brush.value) brush.value = null;
    else if (view.step.value === "gates" && view.gatesMode.value === "well") view.gatesMode.value = "plate";
    else if (view.step.value === "curves" && view.curvesMode.value === "detail") view.curvesMode.value = "overview";
  } else if (k === " " && view.step.value === "gates" && view.gatesMode.value === "well") {
    if (t && t.tagName === "A") return;
    markInspectedAndNext();
    e.preventDefault();
  } else if (k === "Enter" && view.step.value === "gates" && view.gatesMode.value === "plate" && t === document.body) {
    view.gatesMode.value = "well";
  }
});

// ------------------------------------------------------------------ start
async function start() {
  // the one-use code of the address is exchanged for the token before anything else is asked of the server
  const ok = await startAccess();
  accessReady.value = true;
  if (!ok) return;
  const params = new URLSearchParams(location.search);
  let id = params.get("session");
  try {
    if (!id) return; // the start page is shown
    if (params.get("step")) view.step.value = params.get("step");
    if (params.get("well") && params.get("well") !== "none") sel.well.value = params.get("well");
    if (params.get("bead")) sel.bead.value = params.get("bead");
    if (params.get("gates")) view.gatesMode.value = params.get("gates");
    if (params.get("curves")) view.curvesMode.value = params.get("curves");
    if (params.get("assistant")) assistant.value = true;
    if (params.get("dialog")) dialog.value = params.get("dialog");
    await openSession(id);
    if (params.get("well") === "none") sel.well.value = null;
  } catch (e) {
    loadError.value = e.status === 0 ? T.errors.network : e.message;
  }
}

render(html`<${Root} />`, document.getElementById("app"));
start();
