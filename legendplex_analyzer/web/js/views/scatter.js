// Forward against side scatter with the size ovals as draggable shapes. Used large in Gates and small elsewhere.
import { remPx, axisRoom } from "../display.js";
import { html, useRef, useState, useEffect, useLayoutEffect, useMemo } from "../lib.js";
import { linear } from "../plot/scale.js";
import { Axis } from "../plot/axis.js";
import { drawDensity, debrisTest } from "../plot/density.js";
import { containsFn, ellipsePath, handles, dragTo, round } from "../plot/geometry.js";
import { useSize, reducedMotion } from "../plot/size.js";
import { theme, identityMid } from "../color.js";
import { brushTest } from "../brush.js";
import { T } from "../lang.js";
import { textWidth, FONT_TEXT_BOLD } from "../format.js";

/**
 * Square domain around both bead clusters, the same for every well of the plate, so that drift is visible.
 * `room` is the margin around the ovals in multiples of their larger radius. Both axes share one span, so the
 * oval keeps its true shape and angle on screen.
 */
export function scatterDomain(plateGates, scatterMax, room = 2.4) {
  const gs = Object.values(plateGates || {}).filter(Boolean);
  if (!gs.length) return { x: [0, scatterMax || 1], y: [0, scatterMax || 1] };
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const g of gs) {
    const r = Math.max(g.rx, g.ry) * room;
    x0 = Math.min(x0, g.cx - r); x1 = Math.max(x1, g.cx + r);
    y0 = Math.min(y0, g.cy - r); y1 = Math.max(y1, g.cy + r);
  }
  const span = Math.max(x1 - x0, y1 - y0);
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  // scatter values of bead clusters are positive; the view starts at zero at the lowest
  const lo = (c) => Math.max(0, c - span / 2);
  return { x: [lo(cx), lo(cx) + span], y: [lo(cy), lo(cy) + span] };
}

/** Count of events inside each oval. */
export function countIn(ev, gates) {
  const out = {};
  if (!ev) return out;
  for (const [size, g] of Object.entries(gates || {})) {
    if (!g) continue;
    const f = containsFn(g);
    let n = 0;
    for (let i = 0; i < ev.n; i++) if (f(ev.fsc[i], ev.ssc[i])) n++;
    out[size] = n;
  }
  return out;
}

export function ScatterPlot({
  ev, gates, ghosts, domain, editable = false, onDraft, onCommit, brush, small = false,
  xTitle, yTitle, onlySize = null, label = true, displaced = null, onLasso = null, caption = null, proposed = null, proposedKind = "assistant",
}) {
  const box = useRef(null);
  const svg = useRef(null);
  const canvas = useRef(null);
  const { w, h } = useSize(box);
  const drag = useRef(null);
  const [active, setActive] = useState(null);
  const [lassoPath, setLassoPath] = useState(null);
  const nudge = useRef(null);

  const k = Math.max(1, remPx() / 16);
  const m = small ? { l: 6, r: 6, t: 6, b: 6 } : { l: Math.round(62 * k), r: 14, t: Math.max(10, Math.round(0.7 * 0.8125 * remPx()) + 2), b: Math.max(Math.round(50 * k), axisRoom(34)) };
  const side = Math.max(0, Math.min(w - m.l - m.r, h - m.t - m.b));
  const ox = m.l + Math.max(0, (w - m.l - m.r - side) / 2) * (small ? 1 : 0);
  const sx = linear(domain.x[0], domain.x[1], ox, ox + side);
  const sy = linear(domain.y[0], domain.y[1], m.t + side, m.t);
  const mode = theme.value;

  useLayoutEffect(() => {
    const c = canvas.current;
    if (!c || side <= 0) return;
    c.style.left = `${ox}px`;
    c.style.top = `${m.t}px`;
    c.style.width = `${side}px`;
    c.style.height = `${side}px`;
    if (!ev) { c.getContext("2d").clearRect(0, 0, c.width, c.height); return; }
    const fs = Object.entries(gates || {}).filter(([s, g]) => g && (!onlySize || s === onlySize)).map(([s, g]) => [s, containsFn(g)]);
    const inside = (i) => fs.some(([, f]) => f(ev.fsc[i], ev.ssc[i]));
    const test = brushTest(brush, ev, gates);
    const highlight = test ? { color: identityMid(mode), test } : null;
    drawDensity(c, {
      x: ev.fsc, y: ev.ssc, n: ev.n, width: side, height: side, mode,
      sx: (v) => sx(v) - ox, sy: (v) => sy(v) - m.t,
      inside, highlight, dot: small ? 1 : ev.n > 30000 ? 1 : 1.5, dim: !!test, debris: debrisTest(ev, gates),
    });
  }, [ev, gates, side, ox, mode, brush, onlySize]);

  useEffect(() => () => nudge.current && clearTimeout(nudge.current.t), []);

  const toData = (e) => {
    const r = svg.current.getBoundingClientRect();
    return [sx.invert(e.clientX - r.left), sy.invert(e.clientY - r.top)];
  };
  const down = (e, size, hname) => {
    if (!editable) return;
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    const [x0, y0] = toData(e);
    drag.current = { size, hname, g0: { ...gates[size] }, x0, y0, last: null };
    setActive(size);
  };
  const lassoDown = (e) => {
    if (!onLasso) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { lasso: [toData(e)], px: [e.clientX, e.clientY] };
    setLassoPath([toData(e)]);
  };
  const move = (e) => {
    const d = drag.current;
    if (!d) return;
    if (d.lasso) {
      if (Math.hypot(e.clientX - d.px[0], e.clientY - d.px[1]) < 3) return;
      d.px = [e.clientX, e.clientY];
      d.lasso.push(toData(e));
      setLassoPath([...d.lasso]);
      return;
    }
    const [x, y] = toData(e);
    d.last = dragTo(d.g0, d.hname, x, y, d.x0, d.y0);
    onDraft && onDraft(d.size, d.last);
  };
  const up = () => {
    const d = drag.current;
    drag.current = null;
    setActive(null);
    if (d && d.lasso) {
      setLassoPath(null);
      onLasso(d.lasso.length > 4 ? { kind: "lasso", poly: d.lasso } : null);
      return;
    }
    if (d && d.last) onCommit && onCommit(d.size, round(d.last));
    else onDraft && onDraft(null);
  };
  const key = (e, size) => {
    const step = (domain.x[1] - domain.x[0]) * (e.shiftKey ? 0.02 : 0.004);
    const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key];
    if (!dir || !editable) return;
    e.preventDefault();
    e.stopPropagation();
    const base = nudge.current?.size === size ? nudge.current.g : { ...gates[size] };
    const g = { ...base, cx: base.cx + dir[0] * step, cy: base.cy + dir[1] * step };
    if (nudge.current) clearTimeout(nudge.current.t);
    onDraft && onDraft(size, g);
    nudge.current = { size, g, t: setTimeout(() => { nudge.current = null; onCommit && onCommit(size, round(g)); }, 450) };
  };

  const entries = Object.entries(gates || {}).filter(([s, g]) => g && (!onlySize || s === onlySize));
  const glide = !reducedMotion() && !active;
  return html`<div class="plot" ref=${box} style="height:100%">
    <canvas ref=${canvas} aria-hidden="true"></canvas>
    <svg ref=${svg} width=${w} height=${h} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${up}
      role=${small ? "img" : "group"} aria-label=${small ? `${xTitle} against ${yTitle}` : `${xTitle} against ${yTitle}, with the size ovals`}>
      ${side > 0 && onLasso ? html`<rect x=${ox} y=${m.t} width=${side} height=${side} fill="transparent" style="cursor:crosshair" onPointerDown=${lassoDown}>
        <title>${T.ui.lassoHelp}</title></rect>` : null}
      ${caption && side > 0 ? html`<text x=${ox + 6} y=${m.t + 14} class="plot-caption">${caption}</text>` : null}
      ${!small && side > 0 ? html`
        <${Axis} scale=${sx} orient="bottom" at=${m.t + side} title=${xTitle} labels="compact" count=${5} />
        <${Axis} scale=${sy} orient="left" at=${ox} title=${yTitle} labels="compact" count=${5} />` : null}
      ${side > 0 && ghosts ? Object.entries(ghosts).filter(([s, g]) => g && (!onlySize || s === onlySize)).map(([s, g]) =>
        html`<path class="oval-plate" d=${ellipsePath(g, sx, sy)}><title>${T.gates.plateOval}</title></path>`) : null}
      ${side > 0 && (lassoPath || brush?.kind === "lasso") ? html`<path class="lasso" d=${(lassoPath || brush.poly).map(([x, y], i) => (i ? "L" : "M") + sx(x).toFixed(1) + "," + sy(y).toFixed(1)).join("") + (lassoPath ? "" : "Z")} />` : null}
      ${side > 0 && proposed ? Object.entries(proposed).filter(([, g]) => g).map(([s2, g]) => html`<path class=${"proposal-oval" + (proposedKind === "review" ? " review" : "")} d=${ellipsePath(g, sx, sy)}><title>${T.gates.proposed}</title></path>`) : null}
      ${side > 0 && displaced ? (() => {
        const fs = 0.8125 * remPx();
        const th = Math.ceil(fs * 1.32);
        const pad = 4;
        const left = Math.min(...sx.range) + 4, right = Math.max(...sx.range) - 4;
        const top = Math.min(...sy.range) + 4, bottom = Math.max(...sy.range) - 4;
        // boxes to stay clear of: every oval, every oval label, every displaced marker, and labels already placed
        const avoid = [];
        for (const [sz, g] of entries) {
          const a = (g.angle * Math.PI) / 180;
          const hx = Math.hypot(g.rx * Math.cos(a), g.ry * Math.sin(a)), hy = Math.hypot(g.rx * Math.sin(a), g.ry * Math.cos(a));
          const xs = [sx(g.cx - hx), sx(g.cx + hx)], ys = [sy(g.cy - hy), sy(g.cy + hy)];
          avoid.push([Math.min(...xs) - 5, Math.min(...ys) - 5, Math.max(...xs) + 5, Math.max(...ys) + 5]);
          let lb = [sx(g.cx + Math.max(g.rx, g.ry) * 0.75), sy(g.cy + Math.max(g.rx, g.ry) * 0.95)];
          lb = [Math.min(Math.max(lb[0], ox + 6), ox + side - 14), Math.min(Math.max(lb[1], m.t + 14), m.t + side - 4)];
          avoid.push([lb[0] - 4, lb[1] - th, lb[0] + 18, lb[1] + 4]);
        }
        for (const d of Object.values(displaced)) {
          const cx = sx(d[0]), cy = sy(d[1]);
          avoid.push([cx - 16, cy - 16, cx + 16, cy + 16]);
        }
        const hits = (bx) => avoid.some(([a0, b0, a1, b1]) => bx[2] > a0 && bx[0] < a1 && bx[3] > b0 && bx[1] < b1);
        const inside = (bx) => bx[0] >= left && bx[2] <= right && bx[1] >= top && bx[3] <= bottom;
        return Object.entries(displaced).map(([size, d]) => {
          const cx = sx(d[0]), cy = sy(d[1]);
          const t = T.gates.clusterHere(size);
          const tw = Math.ceil(textWidth(t, `650 ${fs.toFixed(2)}px 'IBM Plex Sans'`)) + 6;
          // candidate positions around the marker (anchor, x, baseline y)
          const cands = [
            ["start", cx + 18, cy + 18 + fs],
            ["start", cx + 18, cy + fs * 0.35],
            ["start", cx + 18, cy - 16],
            ["end", right, cy + 44 + fs],
            ["end", right, cy - 38],
            ["middle", cx, cy + 20 + fs],
            ["middle", cx, cy - 20],
            ["middle", cx, cy - 42],
            ["middle", cx, cy + 44 + fs],
            ["end", cx - 18, cy + 18 + fs],
            ["end", cx - 18, cy - 16],
            ["end", cx - 18, cy + fs * 0.35],
          ];
          const boxOf = ([anchor, x, y]) => {
            const x0 = anchor === "start" ? x : anchor === "end" ? x - tw : x - tw / 2;
            return [x0 - pad, y - fs - 2, x0 + tw + pad, y + 4];
          };
          let pick = cands.find((c) => { const bx = boxOf(c); return inside(bx) && !hits(bx); });
          if (!pick) pick = cands.find((c) => inside(boxOf(c)));
          if (pick) avoid.push(boxOf(pick));
          return html`<g class="displaced" pointer-events="none">
            <circle cx=${cx} cy=${cy} r="14" />
            <line x1=${cx - 5} x2=${cx + 5} y1=${cy} y2=${cy} /><line x1=${cx} x2=${cx} y1=${cy - 5} y2=${cy + 5} />
            ${pick ? html`<text x=${pick[1]} y=${pick[2]} text-anchor=${pick[0]}>${t}</text>` : html`<title>${t}</title>`}
          </g>`;
        });
      })() : null}
      ${side > 0 ? entries.map(([size, g]) => {
        const d = ellipsePath(g, sx, sy);
        const hs = handles(g);
        const top = [sx(hs.centre[0]), sy(hs.centre[1])];
        let lab = [sx(g.cx + Math.max(g.rx, g.ry) * 0.75), sy(g.cy + Math.max(g.rx, g.ry) * 0.95)];
        lab = [Math.min(Math.max(lab[0], ox + 6), ox + side - 14), Math.min(Math.max(lab[1], m.t + 14), m.t + side - 4)];
        return html`<g class="oval-focus" tabindex=${editable ? 0 : -1} onKeyDown=${(e) => key(e, size)}
            role=${editable ? "button" : undefined} aria-label=${editable ? `${T.sizeName[size]}: ${T.gates.dragHelp}` : undefined}>
          ${editable ? html`<path class="oval-body" d=${d} onPointerDown=${(e) => down(e, size, "centre")} />` : null}
          <path class="oval-halo" d=${glide ? undefined : d} style=${glide ? `d: path("${d}"); transition: d var(--t-draw) var(--ease)` : undefined} />
          <path class=${"oval" + (active === size ? " dragging" : "")} d=${glide ? undefined : d} style=${glide ? `d: path("${d}"); transition: d var(--t-draw) var(--ease)` : undefined} />
          ${editable ? html`<path class="oval-hit" d=${d} onPointerDown=${(e) => down(e, size, "centre")} />` : null}
          ${label && !small ? html`<text class="oval-label" x=${lab[0]} y=${lab[1]}>${size}</text>` : null}
          ${editable ? ["u1", "u2", "v1", "v2"].map((hn) => {
            const [px, py] = [sx(hs[hn][0]), sy(hs[hn][1])];
            const rot = hn[0] === "u";
            return html`<g>
              ${rot ? html`<circle class="handle" cx=${px} cy=${py} r="4" />` : html`<rect class="handle" x=${px - 3.5} y=${py - 3.5} width="7" height="7" />`}
              <circle class=${"handle-hit" + (rot ? " rot" : "")} cx=${px} cy=${py} r="12" onPointerDown=${(e) => down(e, size, hn)}>
                <title>${rot ? T.ui.dragRot : T.ui.dragWiden}</title></circle>
            </g>`;
          }) : null}
          ${editable ? html`<circle cx=${top[0]} cy=${top[1]} r="2" fill="var(--ink)" pointer-events="none" />` : null}
        </g>`;
      }) : null}
    </svg>
  </div>`;
}
