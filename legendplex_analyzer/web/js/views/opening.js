// The opening: once per start of the application, about two seconds. Beads of two sizes drift in, cross the laser
// line, sort into their two clusters, the gates close around them, and the title appears. A click or a key skips it;
// with reduced motion it is not shown. Drawn on one canvas, without a library.
import { html, useEffect, useRef, useState } from "../lib.js";
import { T } from "../lang.js";
import { BrandMark } from "./brand.js";

const KEY = "lpa-opened";
const DURATION = 2000;

/** Whether the opening should run now: not yet in this start of the application, and motion is welcome. */
export function openingWanted() {
  try {
    if (sessionStorage.getItem(KEY)) return false;
    if (new URLSearchParams(location.search).has("session")) return false;
  } catch (e) { return false; }
  return !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function rng(seed) {
  let s = seed;
  return () => { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; };
}

/** The beads: their size, the height at which they travel, their start, and the place they take in their cluster. */
function makeBeads(n) {
  const r = rng(11);
  const gauss = () => { let u = 0; while (!u) u = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * r()); };
  return Array.from({ length: n }, (_, i) => {
    const big = i % 2 === 0;
    const a = gauss(), b = gauss();
    return {
      big,
      lane: 0.5 + gauss() * 0.06,
      delay: r() * 0.32,
      speed: 0.9 + r() * 0.25,
      // place in the cluster, along the tilted axis of the gate: every bead inside its own oval, except three strays
      // that lie just outside it, as in a real well
      ...(() => {
        const stray = i === 13 || i === 76 || i === 121;
        let u = a, v = 0.11 * a + b;
        const rr = Math.hypot(u, v) || 1;
        if (stray) { u = (u / rr) * 3; v = (v / rr) * 3; } else if (rr > 1.5) { u = (u / rr) * 1.5; v = (v / rr) * 1.5; }
        return { u, v };
      })(),
    };
  });
}

const ease = (t) => (t <= 0 ? 0 : t >= 1 ? 1 : 1 - (1 - t) ** 3);

export function Opening({ onDone }) {
  const cv = useRef(null);
  const [phase, setPhase] = useState("run"); // run, title, leave
  const done = useRef(false);
  const rafRef = useRef(0);
  const finish = () => {
    if (done.current) return;
    done.current = true;
    cancelAnimationFrame(rafRef.current);
    try { sessionStorage.setItem(KEY, "1"); } catch (e) { /* storage may be unavailable */ }
    // lift the dark first-paint background before fading out, so the real page surface shows cleanly underneath
    document.documentElement.classList.remove("opening-pending");
    setPhase("leave");
    setTimeout(() => { onDone(); }, 260);
  };
  useEffect(() => {
    const skip = (e) => { e.preventDefault(); e.stopPropagation(); finish(); };
    window.addEventListener("keydown", skip, true);
    const c = cv.current;
    const ctx = c.getContext("2d");
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    let W = 0, H = 0;
    const size = () => { W = c.clientWidth; H = c.clientHeight; c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); };
    size();
    window.addEventListener("resize", size);
    const dark = document.documentElement.dataset.look === "night";
    const col = { bg: dark ? "#070d1a" : "#0f2742", small: "#ff5a6e", big: "#ffd23f", laser: "#3fd6ff", gate: "#ffffff" };
    const beads = makeBeads(150);
    // the time of the first frame starts the opening; every frame is placed by its own timestamp
    let t0 = null;
    let titleShown = false;
    const draw = (now) => {
      if (done.current) return;
      if (t0 == null) t0 = now;
      const t = (now - t0) / DURATION; // 0..1 over the whole opening
      const s = Math.min(W, H * 1.6) / 1000; // one unit of the drawing
      const laserX = W * 0.34;
      // the two clusters: small beads lower left, large beads upper right, gates tilted like the scatter of a real well
      // the two clusters stand well apart, as small and large beads do on forward and side scatter
      const cl = { small: { x: W * 0.5, y: H * 0.64, rx: 70 * s, ry: 24 * s, ang: -0.5 }, big: { x: W * 0.73, y: H * 0.31, rx: 90 * s, ry: 32 * s, ang: -0.55 } };
      ctx.fillStyle = col.bg;
      ctx.fillRect(0, 0, W, H);
      // the laser line, with a soft glow; it fades when the beads have passed and the title comes
      ctx.globalAlpha = 1 - ease((t - 0.55) / 0.2);
      const lg = ctx.createLinearGradient(laserX - 14 * s, 0, laserX + 14 * s, 0);
      lg.addColorStop(0, "rgba(63,214,255,0)"); lg.addColorStop(0.5, "rgba(63,214,255,0.35)"); lg.addColorStop(1, "rgba(63,214,255,0)");
      ctx.fillStyle = lg;
      ctx.fillRect(laserX - 14 * s, 0, 28 * s, H);
      ctx.fillStyle = col.laser;
      ctx.fillRect(laserX - 1, 0, 2, H);
      ctx.globalAlpha = 1;
      for (const b of beads) {
        const k = (t - b.delay) / (0.3 / b.speed); // travel to the laser, each bead at its own speed
        if (k <= 0) continue;
        const c0 = b.big ? cl.big : cl.small;
        // 1.5 units (the farthest bead inside) reach 0.7 of the oval; the strays at 3 units lie beyond it
        const tx = c0.x + (b.u * Math.cos(c0.ang) * c0.rx - b.v * Math.sin(c0.ang) * c0.ry) * 0.47;
        const ty = c0.y + (b.u * Math.sin(c0.ang) * c0.rx + b.v * Math.cos(c0.ang) * c0.ry) * 0.47;
        let x, y, flash = 0;
        if (k < 1) { x = -20 + (laserX + 20) * k; y = H * b.lane; }
        else {
          const m = ease((k - 1) / 1.6);
          const x0 = laserX, y0 = H * b.lane;
          x = x0 + (tx - x0) * m; y = y0 + (ty - y0) * m;
          flash = Math.max(0, 1 - (k - 1) * 3);
        }
        const r = (b.big ? 4.4 : 3) * Math.max(0.8, s * 1.2);
        if (flash > 0) { ctx.fillStyle = `rgba(63,214,255,${0.5 * flash})`; ctx.beginPath(); ctx.arc(x, y, r * 2.6, 0, Math.PI * 2); ctx.fill(); }
        ctx.fillStyle = b.big ? col.big : col.small;
        ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
      }
      // the gates close around the clusters
      const g = ease((t - 0.5) / 0.25);
      if (g > 0) {
        ctx.strokeStyle = col.gate; ctx.lineWidth = Math.max(2, 2.5 * s * 1.2);
        for (const c0 of [cl.small, cl.big]) {
          ctx.beginPath(); ctx.ellipse(c0.x, c0.y, c0.rx, c0.ry, c0.ang, -Math.PI / 2, -Math.PI / 2 + g * Math.PI * 2); ctx.stroke();
        }
      }
      if (t >= 0.62 && !titleShown) { titleShown = true; setPhase("title"); }
      if (t >= 1) { finish(); return; }
      rafRef.current = requestAnimationFrame(draw);
    };
    rafRef.current = requestAnimationFrame(draw);
    return () => { cancelAnimationFrame(rafRef.current); window.removeEventListener("keydown", skip, true); window.removeEventListener("resize", size); };
  }, []);
  return html`<div class=${"opening " + phase} onPointerDown=${(e) => { e.preventDefault(); finish(); }} role="presentation" aria-hidden="true">
    <canvas ref=${cv}></canvas>
    <div class="opening-title">
      <div class="opening-lab"><${BrandMark} />${T.wordmark}</div>
      <h1>${T.app}</h1><p>${T.start.tagline}</p>
    </div>
    <p class="opening-skip">${T.ui.skipOpening}</p>
  </div>`;
}
