"""Figures rendered on the server: for the report, for downloads and for the Assistant.

This is the only module that uses matplotlib. Every figure is drawn from the session state, the analysis object
(as returned by ``GET /analysis``) and a source of events, and the same inputs always give the same bytes.

Kinds
    ``gates``          one well (or the overlaid plate): forward against side scatter with the ovals of the size
                       classes, the classification histogram of each size class with its identity bands, and
                       classification against reporter (the "ladder") of each size class.
    ``contact_sheet``  all 96 wells as small scatter plots with their ovals, in plate order.
    ``curve``          one standard curve: standards, fitted curve with its 95% band, limits, samples, and the
                       recovery of every standard below.
    ``curves``         all standard curves as small multiples on identical axes.
    ``results``        samples by analytes, with the concentration and its position between the limits.

Colour follows the physics: identity (classification dye) is a ramp from light rose through red to dark plum,
always printed with the bead code; the reporter is amber; concentrations are teal; scatter is slate, with bead-like
events outside the ovals in a clear slate and only debris faint; standards run on a deep-blue scale from the blank
to the top level. Blue marks what the Assistant proposes. The colours are those of the interface's looks Ink
(``theme="light"``) and Night (``"dark"``), and the type is IBM Plex Sans, condensed in the dense figures.
``for_model=True`` gives a version for a vision model: light background, larger text, plain axes, few colours,
axes cropped to the bead clusters, standards labelled with their wells, and no rule-based verdicts.

Previews. ``preview`` is the analysis that would result from proposed edits; the proposed oval, band or curve
is drawn dashed beside the present one. A caller that holds a session obtains it with
``handle.preview(edits)["analysis"]`` (or passes ``preview_edits`` together with ``preview_fn``).
"""
from __future__ import annotations

import io
import logging
import math
import threading
import zlib
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np
import matplotlib
import matplotlib.ticker

matplotlib.use("Agg", force=False)
matplotlib.rcParams["svg.hashsalt"] = "legendplex-analyzer"
matplotlib.rcParams["svg.fonttype"] = "none"
matplotlib.rcParams["path.simplify"] = True

from matplotlib import font_manager  # noqa: E402
from matplotlib import patheffects  # noqa: E402
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.backends.backend_svg import FigureCanvasSVG  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, to_rgb  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.gridspec import GridSpec  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

KINDS = ("gates", "contact_sheet", "curve", "curves", "results")

# --------------------------------------------------------------------------------------------------------------
# Typefaces and colours
# --------------------------------------------------------------------------------------------------------------
_FONT_DIR = Path(__file__).resolve().parent / "fonts"
# Each list is a fallback chain: a character missing from the first font (for example a status mark) is taken from
# the next one that has it. IBM Plex Sans, the type of the interface, has tabular figures, so it also serves where
# numbers stand in columns; its condensed width (75 %) serves the dense figures.
TEXT_FONTS = ["IBM Plex Sans", "DejaVu Sans"]
MONO_FONTS = ["IBM Plex Sans", "DejaVu Sans"]
NARROW_FONTS = ["IBM Plex Sans Condensed", "IBM Plex Sans", "DejaVu Sans"]
_fonts_loaded = False
# The fallback fonts have no semibold; the figure library's note about choosing their bold instead is not news.
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
_FONT_LOCK = threading.Lock()


def _load_fonts() -> None:
    """Register the typefaces in ``export/fonts`` (IBM Plex Sans, regular and semibold, normal and condensed)."""
    global _fonts_loaded
    with _FONT_LOCK:
        if not _fonts_loaded:
            _register_fonts()
            _fonts_loaded = True


def _register_fonts() -> None:
    if _FONT_DIR.is_dir():
        for path in sorted(_FONT_DIR.rglob("*")):
            if path.suffix.lower() in (".ttf", ".otf"):
                try:
                    font_manager.fontManager.addfont(str(path))
                except (OSError, RuntimeError, ValueError):
                    pass
    installed = {f.name for f in font_manager.fontManager.ttflist}
    TEXT_FONTS[:] = [f for f in TEXT_FONTS if f in installed] or ["DejaVu Sans"]
    MONO_FONTS[:] = [f for f in MONO_FONTS if f in installed] or ["DejaVu Sans Mono"]
    NARROW_FONTS[:] = [f for f in NARROW_FONTS if f in installed] or ["DejaVu Sans"]


# The colours of the interface's two looks (web/css): "light" is Ink, "dark" is Night. Events in an oval run on the
# slate density ramp; bead-like events outside the ovals are a clear slate (dot_out), so that beads lying away from
# their oval stand out; only debris near the origin stays faint. Standards run on a deep-blue scale in two halves,
# light for the lower levels and deep for the upper ones.
THEMES = {
    "light": {
        "surface": "#ffffff", "text": "#0b121b", "muted": "#364352", "faint": "#8795a4", "debris": "#d3d8dd",
        "grid": "#e3e8ee",
        "frame": "#c8d2dc", "slate_lo": "#b3c3d6", "slate_hi": "#66849f", "dot_out": "#74879a", "line": "#364352",
        "amber": "#c98200", "teal": "#008074", "teal_text": "#005a51", "assistant": "#1546b8", "decide": "#c8283f",
        "look": "#9a6a00", "band_alpha": 0.30, "ramp": ["#f3b4c0", "#d7263d", "#4a1238"],
        "std": ["#dbe7fb", "#7fa6e6", "#1d4fb0", "#0a2a6e"],
    },
    "dark": {
        "surface": "#0d1628", "text": "#f4f8fd", "muted": "#b8c7dc", "faint": "#5d7398", "debris": "#2a3546",
        "grid": "#172540",
        "frame": "#22324f", "slate_lo": "#2f4a70", "slate_hi": "#9fd0ff", "dot_out": "#8fa6c7", "line": "#b8c7dc",
        "amber": "#ffb547", "teal": "#2ee6cc", "teal_text": "#5af0da", "assistant": "#6aa1ff", "decide": "#f0506a",
        "look": "#e0a420", "band_alpha": 0.34, "ramp": ["#f7c3cd", "#f0475b", "#a23c8c"],
        "std": ["#13284d", "#1f4588", "#6fa8ff", "#cfe3ff"],
    },
}
# Figures for a model are always light; inside an oval they run from a dark slate to ink, so that every event in an
# oval is darker than the clear slate of the beads outside.
MODEL_INSIDE = ("#3c5268", "#0b121b")


def standard_shade(level, top, theme: str = "light") -> tuple:
    """Colour of a standard level on the deep-blue scale of the interface, in two halves."""
    a0, a1, b0, b1 = THEMES[theme]["std"]
    n = max(2, int(round(top)) + 1)
    lv = max(0, min(n - 1, int(level or 0)))
    first = -(-n // 2)

    def mix(p, q, t):
        cp, cq = np.array(to_rgb(p)), np.array(to_rgb(q))
        return tuple(cp + (cq - cp) * t)
    if lv < first:
        return mix(a0, a1, lv / (first - 1) if first > 1 else 0.0)
    rest = n - first
    return mix(b0, b1, (lv - first) / (rest - 1) if rest > 1 else 1.0)


STATUS_ICON = {"decide": "◆", "look": "○"}   # filled diamond, open circle; fine has no mark


def _srgb_to_oklab(rgb):
    c = np.asarray(rgb, dtype=float)
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566],
                   [0.0883024619, 0.2817188376, 0.6299787005]])
    lms = np.cbrt(m1 @ lin)
    m2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099],
                   [0.0259040371, 0.7827717662, -0.8086757660]])
    return m2 @ lms


def _oklab_to_srgb(lab):
    m2i = np.array([[1.0, 0.3963377774, 0.2158037573], [1.0, -0.1055613458, -0.0638541728],
                    [1.0, -0.0894841775, -1.2914855480]])
    lms = (m2i @ np.asarray(lab, dtype=float)) ** 3
    m1i = np.array([[4.0767416621, -3.3077115913, 0.2309699292], [-1.2684380046, 2.6097574011, -0.3413193965],
                    [-0.0041960863, -0.7034186147, 1.7076147010]])
    lin = np.clip(m1i @ lms, 0, 1)
    return np.clip(np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055), 0, 1)


def identity_color(t: float, theme: str = "light") -> tuple:
    """Colour of the identity ramp at position t (0 = dimmest bead, 1 = brightest), interpolated in OKLab."""
    stops = [_srgb_to_oklab(to_rgb(c)) for c in THEMES[theme]["ramp"]]
    t = float(min(max(t, 0.0), 1.0)) * (len(stops) - 1)
    i = min(int(t), len(stops) - 2)
    f = t - i
    return tuple(_oklab_to_srgb(stops[i] * (1 - f) + stops[i + 1] * f))


def bead_color(bead: dict, theme: str = "light") -> tuple:
    rank, of = bead.get("rank", 0) or 0, bead.get("of", 1) or 1
    return identity_color(rank / max(of - 1, 1), theme)


# --------------------------------------------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------------------------------------------
def fmt_num(v: Any, digits: int = 3) -> str:
    """Three significant digits, thousands separated; a dash for a missing value."""
    if v is None:
        return "–"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    if not math.isfinite(v):
        return "–"
    if v == 0:
        return "0"
    mag = math.floor(math.log10(abs(v)))
    rounded = round(v, -mag + digits - 1)
    if abs(rounded) >= 1000:
        return f"{rounded:,.0f}"
    decimals = max(0, digits - 1 - mag)
    return f"{rounded:.{decimals}f}"


def _short_axis(v: float) -> str:
    a = abs(v)
    if a >= 1e6:
        return f"{v / 1e6:g}M"
    if a >= 1e3:
        return f"{v / 1e3:g}k"
    return f"{v:g}"


def _decade_label(k: float) -> str:
    """10 with a raised exponent, set in the type of the figure (IBM Plex Sans has no superscript digits)."""
    return r"$\mathregular{10^{%d}}$" % int(round(k))


# --------------------------------------------------------------------------------------------------------------
# Reading the analysis and the events
# --------------------------------------------------------------------------------------------------------------
def _wells(analysis: dict) -> dict:
    return {w["well"]: w for w in analysis.get("wells") or []}


def _beads(analysis: dict) -> list[dict]:
    return list(analysis.get("beads") or [])


def _sizes(analysis: dict) -> list[str]:
    out = []
    for b in _beads(analysis):
        if b.get("size") not in out:
            out.append(b.get("size"))
    return sorted(out) or ["A"]


def _rows(table: dict | None) -> list[dict]:
    if not table:
        return []
    cols = table.get("columns") or []
    out = []
    for r in table.get("rows") or []:
        out.append(dict(zip(cols, r)) if isinstance(r, (list, tuple)) else dict(r))
    return out


def _curve_key(analysis: dict, bead: str | None) -> str | None:
    curves = analysis.get("curves") or {}
    if bead in curves:
        return bead
    if bead is None and curves:
        return next(iter(curves))
    return None


def _channel_label(state: dict | None, role: str, default: str) -> str:
    for source in ((state or {}).get("session") or {}, state or {}):
        ch = source.get("channels") if isinstance(source, dict) else None
        if isinstance(ch, dict) and ch.get(role):
            name = ch[role] if isinstance(ch[role], str) else ch[role].get("name", "")
            if name:
                return f"{default} ({name})"
    return default


def _events_for(source: Any, well: str) -> dict | None:
    if source is None:
        return None
    try:
        if hasattr(source, "events") and callable(source.events):
            ev = source.events(well)
        elif callable(source):
            ev = source(well)
        elif isinstance(source, Mapping):
            ev = source.get(well)
        else:
            return None
    except (KeyError, LookupError, FileNotFoundError):
        return None
    if ev is None:
        return None
    out = {}
    for key in ("fsc", "ssc", "cls", "rep"):
        try:
            out[key] = np.asarray(ev[key], dtype=float)
        except (KeyError, TypeError, IndexError):
            out[key] = np.zeros(0)
    # Labels from the engine: size class index and bead index of every event (-1 = none). With them, the figure
    # shows exactly the events that the engine counts.
    try:
        if ev.get("size") is not None and ev.get("classes"):
            out["size"] = np.asarray(ev["size"], dtype=int)
            out["classes"] = list(ev["classes"])
        if ev.get("bead") is not None and ev.get("beads"):
            out["bead"] = np.asarray(ev["bead"], dtype=int)
            out["beads"] = list(ev["beads"])
    except (AttributeError, TypeError, ValueError):
        pass
    return out


def _in_class(ev: dict, size: str, g: dict | None) -> np.ndarray:
    """Events in the oval of a size class: the engine's labels when present, otherwise the drawn ellipse."""
    if "size" in ev and size in ev.get("classes", []) and len(ev["size"]) == len(ev["fsc"]):
        return ev["size"] == ev["classes"].index(size)
    if g is None:
        return np.zeros(len(ev["fsc"]), dtype=bool)
    return _inside(g, ev["fsc"], ev["ssc"])


def _subsample(ev: dict, n: int, salt: str) -> dict:
    size = len(ev["fsc"])
    if size <= n:
        return ev
    rng = np.random.default_rng(zlib.crc32(salt.encode("utf-8")))
    idx = np.sort(rng.choice(size, n, replace=False))
    return {k: (v[idx] if isinstance(v, np.ndarray) and len(v) == size else v) for k, v in ev.items()}


def _ellipse_xy(g: dict, n: int = 361) -> tuple[np.ndarray, np.ndarray]:
    t = np.linspace(0, 2 * np.pi, n)
    a = math.radians(float(g.get("angle") or 0.0))
    u, v = float(g["rx"]) * np.cos(t), float(g["ry"]) * np.sin(t)
    return (float(g["cx"]) + u * math.cos(a) - v * math.sin(a),
            float(g["cy"]) + u * math.sin(a) + v * math.cos(a))


def _inside(g: dict, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    a = math.radians(float(g.get("angle") or 0.0))
    dx, dy = x - float(g["cx"]), y - float(g["cy"])
    u = dx * math.cos(a) + dy * math.sin(a)
    v = -dx * math.sin(a) + dy * math.cos(a)
    rx, ry = max(float(g["rx"]), 1e-12), max(float(g["ry"]), 1e-12)
    return (u / rx) ** 2 + (v / ry) ** 2 <= 1.0


def _valid_gate(g: Any) -> bool:
    return isinstance(g, dict) and all(isinstance(g.get(k), (int, float)) for k in ("cx", "cy", "rx", "ry")) \
        and g.get("placement") != "none" and g["rx"] > 0 and g["ry"] > 0


def _gate_extent(g: dict) -> tuple[float, float, float, float]:
    x, y = _ellipse_xy(g, 73)
    return x.min(), x.max(), y.min(), y.max()


def _log10(v: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.log10(np.clip(v, 1e-3, None))


# --------------------------------------------------------------------------------------------------------------
# Figure scaffolding
# --------------------------------------------------------------------------------------------------------------
class _Style:
    def __init__(self, theme: str, for_model: bool, dense: bool = False):
        self.theme = "light" if for_model else (theme if theme in THEMES else "light")
        self.c = THEMES[self.theme]
        self.model = for_model
        self.base = 13.0 if for_model else 9.0
        self.small = 11.5 if for_model else 7.5
        self.tsize = 14.5 if for_model else 10.0
        _load_fonts()
        self.font = NARROW_FONTS if dense else TEXT_FONTS
        self.mono = NARROW_FONTS if dense else MONO_FONTS

    def text(self, size=None, color=None, mono=False, weight="normal"):
        weight = "semibold" if weight == "bold" else weight      # the type comes in regular and semibold
        return {"fontsize": size or self.base, "color": color or self.c["text"],
                "fontfamily": self.mono if mono else self.font, "fontweight": weight}

    def slate_cmap(self):
        return LinearSegmentedColormap.from_list("slate", [self.c["slate_lo"], self.c["slate_hi"]])

    def bead(self, bead: dict):
        return bead_color(bead, self.theme)

    def axes(self, ax, grid: bool = False):
        ax.set_facecolor(self.c["surface"])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(self.c["frame"])
            ax.spines[side].set_linewidth(0.8)
        ax.tick_params(colors=self.c["muted"], labelsize=self.small, length=3, width=0.7)
        for lab in ax.get_xticklabels() + ax.get_yticklabels():
            lab.set_fontfamily(self.font)
        if grid and not self.model:
            ax.grid(True, color=self.c["grid"], linewidth=0.6)
            ax.set_axisbelow(True)

    def label(self, ax, xlabel=None, ylabel=None):
        if xlabel is not None:
            ax.set_xlabel(xlabel, **self.text(self.small + 0.5, self.c["muted"]))
        if ylabel is not None:
            ax.set_ylabel(ylabel, **self.text(self.small + 0.5, self.c["muted"]))

    def title(self, ax, text, loc="left", pad=6):
        ax.set_title(text, loc=loc, pad=pad, **self.text(self.tsize if self.model else self.base + 0.5,
                                                         weight="bold"))

    def glyph(self, ax, x, y, bead: dict, transform=None, label: str | None = None, size=None):
        """The bead glyph: a small circle (size class A) or a larger circle (class B) in its identity colour,
        followed by the printed bead code."""
        transform = transform or ax.transAxes
        ms = (6.0 if bead.get("size") == "A" else 9.0) * (1.35 if self.model else 1.0)
        ax.plot([x], [y], marker="o", ms=ms, mfc=self.bead(bead), mec=self.c["text"], mew=0.5,
                transform=transform, clip_on=False, zorder=6)
        if label is not None:
            ax.annotate(label, (x, y), xycoords=transform, xytext=(ms * 0.75 + 3, 0), textcoords="offset points",
                        va="center", ha="left", annotation_clip=False, **self.text(size or self.base, mono=True))


def _new_figure(style: _Style, w: float, h: float) -> Figure:
    _load_fonts()
    fig = Figure(figsize=(w, h), facecolor=style.c["surface"])
    return fig


def _finish(fig: Figure, fmt: str, dpi: float) -> bytes:
    buf = io.BytesIO()
    if fmt == "svg":
        FigureCanvasSVG(fig)
        fig.savefig(buf, format="svg", facecolor=fig.get_facecolor(), metadata={"Date": None, "Creator": None})
    elif fmt == "pdf":
        from matplotlib.backends.backend_pdf import FigureCanvasPdf
        FigureCanvasPdf(fig)
        fig.savefig(buf, format="pdf", facecolor=fig.get_facecolor(),
                    metadata={"CreationDate": None, "ModDate": None, "Producer": None, "Creator": None})
    else:
        FigureCanvasAgg(fig)
        fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor(), metadata={"Software": None})
    return buf.getvalue()


def _message_figure(style: _Style, text: str, fmt: str, dpi: float, w=6.0, h=2.0) -> bytes:
    fig = _new_figure(style, w, h)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.text(0.5, 0.5, text, ha="center", va="center", wrap=True, **style.text(style.base, style.c["muted"]))
    return _finish(fig, fmt, dpi)


# --------------------------------------------------------------------------------------------------------------
# Gates of one well
# --------------------------------------------------------------------------------------------------------------
def _cluster_box(ev: dict | None) -> tuple | None:
    """Bounding box of the dense regions of a scatter plot (the bead clusters), from a smoothed 2D histogram."""
    if ev is None or len(ev["fsc"]) < 30:
        return None
    x, y = ev["fsc"], ev["ssc"]
    xr = (float(np.percentile(x, 0.5)), float(np.percentile(x, 99.5)))
    yr = (float(np.percentile(y, 0.5)), float(np.percentile(y, 99.5)))
    if xr[1] <= xr[0] or yr[1] <= yr[0]:
        return None
    h, xe, ye = np.histogram2d(x, y, bins=60, range=[xr, yr])
    k = np.array([0.25, 0.5, 0.25])
    h = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 0, h)
    h = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 1, h)
    ix, iy = np.nonzero(h >= 0.12 * h.max())
    if not len(ix):
        return None
    return xe[ix.min()], xe[ix.max() + 1], ye[iy.min()], ye[iy.max() + 1]


def _scatter_range(gates: list[dict], ev: dict | None, analysis: dict, crop: bool) -> tuple:
    """Axis range of the scatter plot: the instrument range, or (cropped) the region of the clusters and ovals."""
    if crop and (gates or ev is not None):
        boxes = [_gate_extent(g) for g in gates]
        cb = _cluster_box(ev)
        if cb is not None:
            boxes.append(cb)
        if not boxes:
            return _scatter_range(gates, ev, analysis, crop=False)
        ext = np.array(boxes)
        x0, x1, y0, y1 = ext[:, 0].min(), ext[:, 1].max(), ext[:, 2].min(), ext[:, 3].max()
        w, h = x1 - x0, y1 - y0
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        half_w, half_h = max(w, h * 0.75) * 0.5 * 1.25, max(h, w * 0.75) * 0.5 * 1.25
        return cx - half_w, cx + half_w, cy - half_h, cy + half_h
    view = (analysis.get("axes") or {}).get("scatter_view")
    if isinstance(view, dict) and view.get("fsc") and view.get("ssc"):
        x0, x1 = view["fsc"]
        y0, y1 = view["ssc"]
        if gates:
            ext = np.array([_gate_extent(g) for g in gates])
            x1, y1 = max(x1, ext[:, 1].max() * 1.08), max(y1, ext[:, 3].max() * 1.08)
        return x0, x1, y0, y1
    if ev is not None and len(ev["fsc"]):
        hi_x = float(np.percentile(ev["fsc"], 99.7)) * 1.08
        hi_y = float(np.percentile(ev["ssc"], 99.7)) * 1.08
        lo_x = min(0.0, float(np.percentile(ev["fsc"], 0.3)))
        lo_y = min(0.0, float(np.percentile(ev["ssc"], 0.3)))
        if gates:
            ext = np.array([_gate_extent(g) for g in gates])
            hi_x, hi_y = max(hi_x, ext[:, 1].max() * 1.15), max(hi_y, ext[:, 3].max() * 1.15)
        return lo_x, hi_x, lo_y, hi_y
    smax = float((analysis.get("axes") or {}).get("scatter_max") or 1.0)
    return 0.0, smax, 0.0, smax


def _debris(x: np.ndarray, gates: list[dict]) -> np.ndarray | None:
    """Debris: events smaller in forward scatter than half the left edge of the smallest oval (as in the interface).
    What lies beyond is bead-like, inside an oval or not."""
    gs = [g for g in gates if _valid_gate(g)]
    if not gs:
        return None
    edge = min(_gate_extent(g)[0] for g in gs)
    return x < edge * 0.5 if edge > 0 else None


def _outside_events(ax, style: _Style, x, y, inside, gates, size):
    """Events outside every oval: debris in the faint neutral first, then bead-like events in the clear slate above
    it, so that beads lying away from their oval stand out."""
    deb = _debris(x, gates)
    out = ~inside
    if deb is None:
        ax.scatter(x[out], y[out], s=size, c=style.c["dot_out"], linewidths=0, rasterized=True, zorder=2)
        return
    ax.scatter(x[out & deb], y[out & deb], s=size, c=style.c["debris"], linewidths=0, rasterized=True, zorder=2)
    ax.scatter(x[out & ~deb], y[out & ~deb], s=size, c=style.c["dot_out"], linewidths=0, rasterized=True,
               zorder=2.5)


def _selection_scatter(ax, style: _Style, x, y, masks, rng, size=3.0, gates=()):
    """Events selected by an oval shaded dark by density (scaled within each oval); bead-like events outside the
    ovals in a clear slate and debris faint: what the gate takes is plain to see, beads it misses stand out, and two
    dense cores inside one oval show as two dark spots."""
    inside = np.zeros(len(x), dtype=bool)
    for m in masks:
        inside |= m
    _outside_events(ax, style, x, y, inside, list(gates), size)
    for m in masks:
        _density_dark(ax, x[m], y[m], rng, size)


def _density_dark(ax, xi, yi, rng, size):
    if not len(xi):
        return
    bins = 80
    h, xe, ye = np.histogram2d(xi, yi, bins=bins, range=[[rng[0], rng[1]], [rng[2], rng[3]]])
    k = np.array([0.25, 0.5, 0.25])
    h = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 0, h)
    h = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 1, h)
    ix = np.clip(np.searchsorted(xe, xi) - 1, 0, bins - 1)
    iy = np.clip(np.searchsorted(ye, yi) - 1, 0, bins - 1)
    d = h[ix, iy] / max(h.max(), 1e-9)
    order = np.argsort(d, kind="stable")
    cmap = LinearSegmentedColormap.from_list("selected", list(MODEL_INSIDE))
    ax.scatter(xi[order], yi[order], s=size, c=d[order], cmap=cmap, vmin=0, vmax=1, linewidths=0,
               rasterized=True, zorder=3)


def _density_scatter(ax, style: _Style, x, y, rng, size=1.6, masks=None, gates=()):
    """Events in the ovals on the slate density ramp of the interface (sparse light, dense deep); bead-like events
    outside the ovals in the clear slate, debris faint. Without ovals every event is drawn by density."""
    x0, x1 = rng[0], rng[1]
    y0, y1 = rng[2], rng[3]
    keep = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
    inside = None
    if masks:
        inside = np.zeros(len(x), dtype=bool)
        for m in masks:
            inside |= m
        _outside_events(ax, style, x[keep], y[keep], inside[keep], list(gates), size)
        keep &= inside
    x, y = x[keep], y[keep]
    if not len(x):
        return
    bins = 96
    h, xe, ye = np.histogram2d(x, y, bins=bins, range=[[x0, x1], [y0, y1]])
    ix = np.clip(np.searchsorted(xe, x) - 1, 0, bins - 1)
    iy = np.clip(np.searchsorted(ye, y) - 1, 0, bins - 1)
    d = np.log1p(h[ix, iy])
    d = (d / max(d.max(), 1e-9)) ** 0.85
    order = np.argsort(d, kind="stable")
    ax.scatter(x[order], y[order], c=d[order], cmap=style.slate_cmap(), vmin=0, vmax=1, s=size, linewidths=0,
               rasterized=True, zorder=3)


def _draw_oval(ax, style: _Style, g: dict, label: str, kind: str = "present"):
    x, y = _ellipse_xy(g)
    if kind == "present":
        lw = 2.0 if style.model else 1.8
        ax.plot(x, y, color=style.c["text"], lw=lw, zorder=5, solid_capstyle="round",
                path_effects=[patheffects.Stroke(linewidth=lw + 3.0, foreground=style.c["surface"], alpha=0.85),
                              patheffects.Normal()])
    elif kind == "plate":
        ax.plot(x, y, color=style.c["muted"], lw=1.0, ls=(0, (4, 3)), zorder=4, alpha=0.8)
        return
    else:
        color = style.c["assistant"] if kind == "assistant" else style.c["text"]
        ax.plot(x, y, color=color, lw=2.0 if style.model else 1.6, ls=(0, (5, 3)), zorder=6)
    i = int(np.argmax(x + y)) if kind == "present" else int(np.argmax(x - y))
    ha = "left"
    txt = label if kind == "present" else f"{label} proposed"
    color = style.c["text"] if kind == "present" else (style.c["assistant"] if kind == "assistant" else style.c["text"])
    ax.annotate(txt, (x[i], y[i]), xytext=(4, 4 if kind == "present" else -4), textcoords="offset points", ha=ha,
                va="bottom" if kind == "present" else "top",
                annotation_clip=False, zorder=7, **style.text(style.tsize if style.model else style.base, color,
                                                              weight="bold"))


def _class_hist(ax, style: _Style, values_log, beads, bands_now, bands_prev, cls_range, preview_kind):
    bins = np.linspace(cls_range[0], cls_range[1], 301)
    mids = (bins[:-1] + bins[1:]) / 2
    if len(values_log):
        h, _ = np.histogram(values_log, bins=bins)
        kernel = np.exp(-0.5 * (np.arange(-6, 7) / 1.6) ** 2)
        h = np.convolve(h, kernel / kernel.sum(), mode="same")
        ax.fill_between(mids, h, color=style.c["slate_lo"] if not style.model else "#b9c2cd", lw=0, zorder=2)
        ax.plot(mids, h, color=style.c["slate_hi"] if not style.model else "#334155", lw=0.9, zorder=3)
        top = max(h.max(), 1e-9)
    else:
        top = 1
    ax.set_ylim(0, top * 1.08)
    for b in beads:
        band = bands_now.get(b["id"])
        if not band or band[0] is None or band[1] is None:
            continue
        lo, hi = math.log10(max(band[0], 1e-3)), math.log10(max(band[1], 1e-3))
        col = style.bead(b) if not style.model else "#d7263d"
        alpha = 0.22 if not style.model else 0.16
        ax.axvspan(lo, hi, color=col, alpha=alpha, lw=0, zorder=1)
        for edge in (lo, hi):
            ax.axvline(edge, color=col if not style.model else "#9b1c2e", lw=1.0, zorder=4)
        ax.annotate(b["id"], ((lo + hi) / 2, 1.0), xycoords=("data", "axes fraction"), xytext=(0, 2),
                    textcoords="offset points", ha="center", va="bottom", annotation_clip=False,
                    **style.text(style.small, mono=True))
        prev = (bands_prev or {}).get(b["id"])
        if prev and prev != band and prev[0] and prev[1]:
            pcol = style.c["assistant"] if preview_kind == "assistant" else style.c["text"]
            for edge in (math.log10(prev[0]), math.log10(prev[1])):
                ax.axvline(edge, color=pcol, lw=1.4, ls=(0, (4, 2)), zorder=5)
    ax.set_xlim(*cls_range)
    _decade_ticks(ax, "x", cls_range)
    ax.set_yticks([])
    ax.spines["left"].set_visible(False)


def _decade_ticks(ax, axis: str, rng):
    lo, hi = math.ceil(rng[0] - 1e-9), math.floor(rng[1] + 1e-9)
    ticks = list(range(int(lo), int(hi) + 1))
    if axis == "x":
        ax.set_xticks(ticks)
        ax.set_xticklabels([_decade_label(t) for t in ticks])
    else:
        ax.set_yticks(ticks)
        ax.set_yticklabels([_decade_label(t) for t in ticks])


def _ladder(ax, style: _Style, cls_log, rep_log, beads, bands, cls_range, rep_range, labels=None, label_ids=None):
    assigned = np.full(len(cls_log), -1)
    if labels is not None and label_ids:
        for i, b in enumerate(beads):
            if b["id"] in label_ids:
                assigned[labels == label_ids.index(b["id"])] = i
    else:
        for i, b in enumerate(beads):
            band = bands.get(b["id"])
            if band and band[0] and band[1]:
                inb = (cls_log >= math.log10(band[0])) & (cls_log <= math.log10(band[1]))
                assigned[inb & (assigned < 0)] = i
    out = assigned < 0
    size = 4.0 if style.model else 2.2
    ax.scatter(rep_log[out], cls_log[out], s=size * 0.7, c=style.c["faint"] if not style.model else "#c4cad2",
               linewidths=0, rasterized=True, zorder=2, alpha=0.6)
    for i, b in enumerate(beads):
        sel = assigned == i
        if sel.any():
            col = style.bead(b) if not style.model else "#b3172c"
            ax.scatter(rep_log[sel], cls_log[sel], s=size, c=[col], linewidths=0, rasterized=True, zorder=3)
        band = bands.get(b["id"])
        if band and band[0] and band[1]:
            mid = (math.log10(band[0]) + math.log10(band[1])) / 2
            ax.text(1.01, (mid - cls_range[0]) / (cls_range[1] - cls_range[0]), b["id"], transform=ax.transAxes,
                    ha="left", va="center", **style.text(style.small, mono=True))
    ax.set_xlim(*rep_range)
    ax.set_ylim(*cls_range)
    _decade_ticks(ax, "x", rep_range)
    _decade_ticks(ax, "y", cls_range)


def _log_range(values: np.ndarray, fallback, pad=0.25):
    v = values[np.isfinite(values)]
    if len(v) < 20:
        return tuple(fallback)
    lo, hi = np.percentile(v, 0.5), np.percentile(v, 99.5)
    return (math.floor((lo - pad) * 4) / 4, math.ceil((hi + pad) * 4) / 4)


def render_gates(state, analysis, events, *, well=None, theme="light", for_model=False, preview=None,
                 preview_by="operator", fmt="png", dpi=None, rename=None, part="all") -> bytes:
    """Gates of one well. ``part`` is "all", "scatter" (the size gates only) or "identity" (bands and ladders)."""
    st = _Style(theme, for_model)
    dpi = dpi or (100 if for_model else 144)
    wells = _wells(analysis)
    beads = _beads(analysis)
    sizes = _sizes(analysis)
    w = wells.get(well) if well else None
    if well and w is None:
        return _message_figure(st, f"There is no well {well} in this plate.", fmt, dpi)
    ev = _events_for(events, well) if well else _overlay(events, wells)
    plate = analysis.get("plate") or {}
    gates = {s: (w or {}).get("gates", {}).get(s) for s in sizes} if w else \
        {s: (plate.get("gates") or {}).get(s) for s in sizes}
    gates = {s: g for s, g in gates.items() if _valid_gate(g)}
    bands = dict((w or {}).get("bands") or plate.get("bands") or {})
    pw = _wells(preview).get(well) if (preview and well) else None
    pgates = {s: g for s, g in ((pw or {}).get("gates") or {}).items() if _valid_gate(g)}
    pbands = (pw or {}).get("bands") or {}
    plate_gates = {s: g for s, g in (plate.get("gates") or {}).items() if _valid_gate(g)} if w else {}

    n_cls = len(sizes)
    if part == "scatter":
        fig = _new_figure(st, 9.0 if for_model else 7.0, 8.0 if for_model else 6.4)
        H = fig.get_figheight()
        gs = GridSpec(1, 1, figure=fig, left=0.12, right=0.95, top=1 - 1.0 / H, bottom=0.75 / H)
    elif part == "identity":
        fig = _new_figure(st, 12.0 if for_model else 9.0, (5.0 if for_model else 3.9) * n_cls + 1.0)
        H = fig.get_figheight()
        gs = GridSpec(n_cls, 2, figure=fig, left=0.08, right=0.93, top=1 - 1.25 / H, bottom=0.62 / H, wspace=0.34,
                      hspace=0.62)
    else:
        fig = _new_figure(st, 15.5 if for_model else 12.8, (5.0 if for_model else 3.9) * n_cls + 1.0)
        H = fig.get_figheight()
        gs = GridSpec(n_cls, 3, figure=fig, width_ratios=[1.3, 1.0, 1.0], left=0.065, right=0.955,
                      top=1 - 1.0 / H, bottom=0.62 / H, wspace=0.34, hspace=0.62)
    head = _well_heading(w, well, rename, for_model)
    fig.text(0.065, 1 - 0.2 / H, head, va="top", ha="left", **st.text(st.tsize + 2, weight="bold"))
    if ev is None or not len(ev["fsc"]):
        ax = fig.add_subplot(gs[:, :])
        ax.set_axis_off()
        ax.text(0.5, 0.5, "No events are available for this well.", ha="center", va="center",
                **st.text(st.base, st.c["muted"]))
        return _finish(fig, fmt, dpi)

    col0 = 0 if part != "identity" else None
    panel = 1
    if col0 is not None:
        _gate_scatter(fig, gs[:, 0] if part == "all" else gs[0, 0], st, state, analysis, ev, gates, pgates,
                      plate_gates, preview_by, for_model)
        panel = 2
    if part == "scatter":
        return _finish(fig, fmt, dpi)
    first_col = 1 if part == "all" else 0
    _identity_panels(fig, gs, first_col, panel, st, state, analysis, ev, gates, bands, pbands, sizes, beads,
                     preview_by, for_model)
    return _finish(fig, fmt, dpi)


def _gate_scatter(fig, cell, st, state, analysis, ev, gates, pgates, plate_gates, preview_by, for_model):
    ax = fig.add_subplot(cell)
    st.axes(ax)
    rng = _scatter_range(list(gates.values()) + list(pgates.values()), ev, analysis, crop=for_model)
    masks = [_in_class(ev, s_, g) for s_, g in gates.items()]
    if for_model:
        _selection_scatter(ax, st, ev["fsc"], ev["ssc"], masks, rng, size=4.0, gates=gates.values())
    else:
        _density_scatter(ax, st, ev["fsc"], ev["ssc"], rng, size=1.6, masks=masks, gates=gates.values())
    for s, g in plate_gates.items():
        if not for_model and s in gates:
            _draw_oval(ax, st, g, s, "plate")
    for s, g in gates.items():
        _draw_oval(ax, st, g, s, "present")
    for s, g in pgates.items():
        if s not in gates or any(abs(float(g[k]) - float(gates[s][k])) > 1e-9 * max(1.0, abs(float(gates[s][k])))
                                 for k in ("cx", "cy", "rx", "ry", "angle") if k in g):
            _draw_oval(ax, st, g, s, "assistant" if preview_by == "assistant" else "operator")
    ax.set_xlim(rng[0], rng[1])
    ax.set_ylim(rng[2], rng[3])
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: _short_axis(v)))
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: _short_axis(v)))
    ax.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(5))
    ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(5))
    st.label(ax, _channel_label(state, "fsc", "Forward scatter"), _channel_label(state, "ssc", "Side scatter"))
    st.title(ax, "Panel 1. Size gates. Dark: events inside an oval (darker = denser)" if for_model else
             "Size gates: forward against side scatter")


def _identity_panels(fig, gs, first_col, panel, st, state, analysis, ev, gates, bands, pbands, sizes, beads,
                     preview_by, for_model):
    axes_info = analysis.get("axes") or {}
    cls_all = _log10(ev["cls"])
    rep_all = _log10(ev["rep"])
    cls_range = tuple(axes_info.get("cls_log") or _log_range(cls_all, (2, 6)))
    rep_range = tuple(axes_info.get("rep_log") or _log_range(rep_all, (1, 6)))
    panel = 2  # the scatter is always Panel 1, also when it is sent as a separate image
    for row, s in enumerate(sizes):
        g = gates.get(s)
        inside = _in_class(ev, s, g)
        class_beads = [b for b in beads if b.get("size") == s]
        name = "small beads" if s == "A" else "large beads" if s == "B" else "beads"
        ah = fig.add_subplot(gs[row, first_col])
        st.axes(ah)
        _class_hist(ah, st, cls_all[inside], class_beads, bands, pbands, cls_range, preview_by)
        st.label(ah, _channel_label(state, "classification", "Classification"), None)
        st.title(ah, (f"Panel {panel}. Bands, class {s}" if for_model else f"Identity bands, class {s} ({name})"),
                 pad=st.small + 10)
        panel += 1
        al = fig.add_subplot(gs[row, first_col + 1])
        st.axes(al)
        labels = None
        if "bead" in ev and len(ev["bead"]) == len(ev["fsc"]):
            labels = ev["bead"][inside]
        _ladder(al, st, cls_all[inside], rep_all[inside], class_beads, bands, cls_range, rep_range, labels,
                ev.get("beads"))
        st.label(al, _channel_label(state, "reporter", "Reporter"), "Classification")
        st.title(al, (f"Panel {panel}. Reporter, class {s}" if for_model else f"Reporter by bead, class {s}"))
        panel += 1
        if not g:
            ah.text(0.5, 0.5, f"No oval for class {s}", transform=ah.transAxes, ha="center", va="center",
                    **st.text(st.base, st.c["muted"]))


def _well_heading(w: dict | None, well: str | None, rename: dict | None, for_model: bool) -> str:
    if not well:
        return "All wells overlaid"
    if not w:
        return f"Well {well}"
    kind = w.get("type") or ""
    parts = [f"Well {well}"]
    if kind == "standard":
        parts.append(f"standard, level {w.get('level')}" if w.get("level") is not None else "standard")
    elif kind:
        parts.append(kind)
    name = w.get("name") or ""
    if name and kind == "sample":
        if rename:
            name = rename.get(name, name if not for_model else "")
        elif for_model:
            name = ""
        if name:
            parts.append(name)
    return "  ·  ".join(parts)


def _overlay(events, wells: dict) -> dict | None:
    parts = []
    for name, w in sorted(wells.items()):
        if w.get("type") == "empty":
            continue
        ev = _events_for(events, name)
        if ev is not None and len(ev["fsc"]):
            parts.append(_subsample(ev, 1500, name))
    if not parts:
        return None
    return {k: np.concatenate([p[k] for p in parts]) for k in ("fsc", "ssc", "cls", "rep")}


# --------------------------------------------------------------------------------------------------------------
# Contact sheet
# --------------------------------------------------------------------------------------------------------------
ROWS = "ABCDEFGH"


def render_contact_sheet(state, analysis, events, *, theme="light", for_model=False, preview=None,
                         preview_by="operator", fmt="png", dpi=None, rename=None, **_ignored) -> bytes:
    st = _Style(theme, for_model, dense=True)
    dpi = dpi or (100 if for_model else 144)
    wells = _wells(analysis)
    all_gates = [g for w in wells.values() for g in (w.get("gates") or {}).values() if _valid_gate(g)]
    if not all_gates:
        return _message_figure(st, "No gates have been placed yet.", fmt, dpi)
    x0, x1, y0, y1 = _scatter_range(_typical_gates(all_gates), None, analysis, crop=True)
    pad_x, pad_y = (x1 - x0) * 0.10, (y1 - y0) * 0.10
    rng = (x0 - pad_x, x1 + pad_x, y0 - pad_y, y1 + pad_y)
    W, H = (16.0, 11.2) if for_model else (13.0, 9.0)
    fig = _new_figure(st, W, H)
    left, right, top, bottom = 0.035, 0.995, 0.93, 0.015
    gs = GridSpec(8, 12, figure=fig, left=left, right=right, top=top, bottom=bottom, wspace=0.06, hspace=0.06)
    fig.text(left, 0.985, ("Contact sheet: forward against side scatter of every well, with its ovals"),
             va="top", ha="left", **st.text(st.tsize + 1, weight="bold"))
    cmap = st.slate_cmap()
    cmap = cmap.with_extremes(under=st.c["surface"])
    pw = _wells(preview) if preview else {}
    for r, row in enumerate(ROWS):
        for c in range(12):
            name = f"{row}{c + 1}"
            ax = fig.add_subplot(gs[r, c])
            ax.set_xticks([])
            ax.set_yticks([])
            ax.set_facecolor(st.c["surface"])
            for sp in ax.spines.values():
                sp.set_color(st.c["frame"])
                sp.set_linewidth(0.6)
            w = wells.get(name)
            if r == 0:
                ax.set_title(str(c + 1), pad=3, **st.text(st.base, st.c["muted"], mono=True))
            if c == 0:
                ax.set_ylabel(row, rotation=0, labelpad=10, va="center", **st.text(st.base, st.c["muted"], mono=True))
            if w is None or w.get("type") == "empty":
                ax.text(0.5, 0.5, "empty" if w is not None else "", transform=ax.transAxes, ha="center",
                        va="center", **st.text(st.small, st.c["faint"]))
                ax.set_xlim(rng[0], rng[1])
                ax.set_ylim(rng[2], rng[3])
                continue
            ev = _events_for(events, name)
            if ev is not None and len(ev["fsc"]):
                ev = _subsample(ev, 4000, name)
                cell_gates = [g for g in (w.get("gates") or {}).values() if _valid_gate(g)]
                _sheet_cell(ax, st, ev, w.get("gates") or {}, cell_gates, rng, cmap)
            for s, g in (w.get("gates") or {}).items():
                if _valid_gate(g):
                    gx, gy = _ellipse_xy(g, 121)
                    ax.plot(gx, gy, color=st.c["text"], lw=1.1 if for_model else 0.8, zorder=3)
            pg = (pw.get(name) or {}).get("gates") or {}
            for s, g in pg.items():
                if _valid_gate(g) and g != (w.get("gates") or {}).get(s):
                    gx, gy = _ellipse_xy(g, 121)
                    ax.plot(gx, gy, color=st.c["assistant"] if preview_by == "assistant" else st.c["text"],
                            lw=1.1, ls=(0, (3, 2)), zorder=4)
            ax.set_xlim(rng[0], rng[1])
            ax.set_ylim(rng[2], rng[3])
            ax.text(0.04, 0.96, name, transform=ax.transAxes, ha="left", va="top", zorder=5,
                    **st.text(st.base if for_model else st.small, st.c["text"], mono=True, weight="bold"))
            status = w.get("status")
            if not for_model and status in STATUS_ICON:
                col = st.c["decide"] if status == "decide" else st.c["look"]
                ax.text(0.96, 0.96, STATUS_ICON[status], transform=ax.transAxes, ha="right", va="top", zorder=5,
                        **st.text(st.base, col))
                for sp in ax.spines.values():
                    sp.set_color(col)
                    sp.set_linewidth(1.4 if status == "decide" else 1.0)
    if not for_model:
        fig.text(right, 0.985, "◆ needs a decision    ○ worth a look", ha="right", va="top",
                 **st.text(st.small, st.c["muted"]))
    return _finish(fig, fmt, dpi)


def _sheet_cell(ax, st: _Style, ev: dict, gates: dict, cell_gates: list[dict], rng, cmap) -> None:
    """One cell of the contact sheet: events in an oval by density on the slate ramp; bead-like events outside the
    ovals as cells of the clear slate, debris as cells of the faint neutral (as in the interface)."""
    rr = [[rng[0], rng[1]], [rng[2], rng[3]]]
    x, y = ev["fsc"], ev["ssc"]
    inside = np.zeros(len(x), dtype=bool)
    for s_, g in gates.items():
        if _valid_gate(g):
            inside |= _in_class(ev, s_, g)
    deb = _debris(x, cell_gates)
    deb = np.zeros(len(x), dtype=bool) if deb is None else deb
    for sel, color in ((~inside & deb, st.c["debris"]), (~inside & ~deb, st.c["dot_out"])):
        if sel.any():
            h, _, _ = np.histogram2d(x[sel], y[sel], bins=56, range=rr)
            ax.imshow(np.ma.masked_less(h.T, 1), origin="lower", extent=rng, aspect="auto", interpolation="nearest",
                      cmap=LinearSegmentedColormap.from_list("one", [color, color]), vmin=0, vmax=1, zorder=1)
    if inside.any():
        h, _, _ = np.histogram2d(x[inside], y[inside], bins=56, range=rr)
        d = np.log1p(h.T)
        d = (d / max(d.max(), 1e-9)) ** 0.85
        ax.imshow(np.ma.masked_less_equal(d, 0), origin="lower", extent=rng, aspect="auto", interpolation="nearest",
                  cmap=cmap, vmin=0, vmax=1, zorder=1.5)


def _typical_gates(gates: list[dict]) -> list[dict]:
    """Gates of the plate without the most displaced ones, so that one stray well does not widen every cell."""
    if len(gates) < 8:
        return gates
    cx = np.array([g["cx"] for g in gates])
    cy = np.array([g["cy"] for g in gates])
    mx, my = np.median(cx), np.median(cy)
    d = np.hypot(cx - mx, cy - my)
    keep = d <= np.percentile(d, 90)
    return [g for g, k in zip(gates, keep) if k]


# --------------------------------------------------------------------------------------------------------------
# Standard curves
# --------------------------------------------------------------------------------------------------------------
def curve_value(x, params: dict) -> np.ndarray:
    a, d, c, b = (float(params[k]) for k in ("a", "d", "c", "b"))
    g = float(params.get("g") or 1.0)
    x = np.asarray(x, dtype=float)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        z = np.where(x > 0, (x / c) ** b, 0.0)
        return d + (a - d) / (1.0 + z) ** g


def _curve_grid(curve: dict, x_range) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]:
    """The curve on a grid of concentrations: the line from the fitted parameters, the band from the engine."""
    grid = curve.get("grid") or {}
    params = curve.get("params")
    if grid.get("x"):
        gx = np.asarray(grid["x"], dtype=float)
        lo = np.asarray(grid["lo"], dtype=float) if grid.get("lo") else None
        hi = np.asarray(grid["hi"], dtype=float) if grid.get("hi") else None
        gy = curve_value(gx, params) if params else np.asarray(grid.get("y") or [], dtype=float)
        return gx, gy, lo, hi
    if not params:
        return np.zeros(0), np.zeros(0), None, None
    gx = np.logspace(x_range[0], x_range[1], 161)
    return gx, curve_value(gx, params), None, None


def _sample_signals(analysis: dict, bead: str, curve_set: str) -> list[tuple[float, float]]:
    sig = {(r.get("well"), r.get("bead")): r.get("signal") for r in _rows(analysis.get("signals"))}
    wells = _wells(analysis)
    out = []
    for r in _rows(analysis.get("concentrations")):
        if r.get("bead") != bead:
            continue
        w = wells.get(r.get("well")) or {}
        if w.get("type") not in ("sample", "control"):
            continue
        if str(w.get("set") or "1") != curve_set:
            continue
        out.append((r.get("in_well"), sig.get((r.get("well"), bead))))
    return out


def _x_range(points: list[dict], limits: dict) -> tuple[float, float]:
    xs = [p["nominal"] for p in points if p.get("nominal") and p["nominal"] > 0]
    for k in ("lod", "lloq", "uloq"):
        v = limits.get(k)
        if v and v > 0 and math.isfinite(v):
            xs.append(v)
    if not xs:
        return (-1.0, 4.0)
    return (math.floor(math.log10(min(xs)) - 0.35), math.ceil(math.log10(max(xs)) + 0.15))


def _y_range(points: list[dict], extra: list[float]) -> tuple[float, float]:
    ys = [p["signal"] for p in points if p.get("signal") and p["signal"] > 0] + [v for v in extra if v and v > 0]
    if not ys:
        return (1.0, 5.0)
    return (math.log10(min(ys)) - 0.25, math.log10(max(ys)) + 0.25)


def _bead_for_curve(analysis: dict, curve: dict, key: str) -> dict:
    bid = curve.get("bead") or key.split("@")[0]
    return next((b for b in _beads(analysis) if b.get("id") == bid), {"id": bid, "size": "A", "rank": 0, "of": 1,
                                                                       "analyte": ""})


def render_curve(state, analysis, events=None, *, bead=None, theme="light", for_model=False, preview=None,
                 preview_by="operator", fmt="png", dpi=None, rename=None, **_ignored) -> bytes:
    st = _Style(theme, for_model)
    dpi = dpi or (100 if for_model else 144)
    key = _curve_key(analysis, bead)
    if key is None:
        return _message_figure(st, f"There is no standard curve for {bead}.", fmt, dpi)
    curve = analysis["curves"][key]
    b = _bead_for_curve(analysis, curve, key)
    points = list(curve.get("points") or [])
    limits = curve.get("limits") or {}
    unit = b.get("unit") or ""
    fig = _new_figure(st, 11.5 if for_model else 8.6, 8.4 if for_model else 6.4)
    gs = GridSpec(2, 2, figure=fig, width_ratios=[1, 11], height_ratios=[3.1, 1.15], left=0.1, right=0.97,
                  top=0.88, bottom=0.1, wspace=0.04, hspace=0.22)
    ax0 = fig.add_subplot(gs[0, 0])
    ax = fig.add_subplot(gs[0, 1], sharey=ax0)
    ar = fig.add_subplot(gs[1, 1], sharex=ax)
    ar0 = fig.add_subplot(gs[1, 0], sharey=ar)
    for a in (ax0, ax, ar, ar0):
        st.axes(a)
    ar0.set_axis_off()

    x_rng = _x_range(points, limits)
    samples = [] if for_model else _sample_signals(analysis, b["id"], str(curve.get("set") or "1"))
    y_rng = _y_range(points, [s for _, s in samples if s])
    gx, gy, glo, ghi = _curve_grid(curve, x_rng)
    lx = _log10(gx) if len(gx) else gx
    # Quantifiable range
    lloq, uloq, lod = limits.get("lloq"), limits.get("uloq"), limits.get("lod")
    if lloq and uloq and lloq > 0 and uloq > lloq:
        ax.axvspan(math.log10(lloq), math.log10(uloq), color=st.c["teal"], alpha=0.10, lw=0, zorder=0)
        ar.axvspan(math.log10(lloq), math.log10(uloq), color=st.c["teal"], alpha=0.10, lw=0, zorder=0)
        label = "Quantifiable range, LLOQ to ULOQ" if for_model else \
            f"Quantifiable range {fmt_num(lloq)} to {fmt_num(uloq)}"
        ax.annotate(label, ((math.log10(lloq) + math.log10(uloq)) / 2, 1.0), xycoords=("data", "axes fraction"),
                    xytext=(0, 3), textcoords="offset points", ha="center", va="bottom", annotation_clip=False,
                    **st.text(st.small, st.c["teal"], weight="bold"))
    if lod and lod > 0 and math.isfinite(lod):
        ax.axvline(math.log10(lod), color=st.c["muted"], lw=1.0, ls=(0, (1.5, 2)), zorder=1)
        ax.text(math.log10(lod), y_rng[0] + 0.03, " LOD", ha="left", va="bottom", rotation=90,
                **st.text(st.small, st.c["muted"]))
    # Band and curve
    if glo is not None and ghi is not None and len(glo) == len(gx):
        ok = np.isfinite(glo) & np.isfinite(ghi) & (glo > 0) & (ghi > 0)
        ax.fill_between(lx[ok], _log10(glo[ok]), _log10(ghi[ok]), color=st.c["muted"], alpha=0.14, lw=0, zorder=1)
    if len(gx):
        ok = np.isfinite(gy) & (gy > 0)
        ax.plot(lx[ok], _log10(gy[ok]), color=st.c["text"], lw=1.8, zorder=3)
    other = curve.get("with_all_points")
    if isinstance(other, dict) and other.get("params"):
        oy = curve_value(gx, other["params"])
        ok = np.isfinite(oy) & (oy > 0)
        ax.plot(lx[ok], _log10(oy[ok]), color=st.c["muted"], lw=1.0, ls=(0, (4, 3)), zorder=2)
        ax.text(lx[ok][-1], _log10(oy[ok])[-1], " with all points", ha="left", va="center",
                **st.text(st.small, st.c["muted"]))
    if preview:
        pc = (preview.get("curves") or {}).get(key)
        if pc and pc.get("params") and pc.get("params") != curve.get("params"):
            pgx, pgy, _, _ = _curve_grid(pc, x_rng)
            ok = np.isfinite(pgy) & (pgy > 0)
            col = st.c["assistant"] if preview_by == "assistant" else st.c["text"]
            ax.plot(_log10(pgx[ok]), _log10(pgy[ok]), color=col, lw=1.8, ls=(0, (5, 3)), zorder=4)
            ax.text(_log10(pgx[ok])[-1], _log10(pgy[ok])[-1], " proposed", ha="left", va="center",
                    **st.text(st.small, col, weight="bold"))
    # Standards
    by_level: dict = {}
    for p in points:
        by_level.setdefault(p.get("level"), []).append(p)
    top_level = max([int(p.get("level") or 0) for p in points] or [7])
    for p in points:
        sig = p.get("signal")
        if not sig or sig <= 0:
            continue
        ys = math.log10(sig)
        used = p.get("used", True)
        target = ax0 if not p.get("nominal") else ax
        xv = 0.0 if not p.get("nominal") else math.log10(p["nominal"])
        reps = by_level.get(p.get("level"), [p])
        k = reps.index(p) if p in reps else 0
        dx = (k - (len(reps) - 1) / 2) * (0.05 if target is ax else 0.25)
        ms = 9.5 if for_model else 7.0
        # for a model the standards stay amber, which stands apart from the ink of the curve; on screen they run on
        # the deep-blue scale of the levels, as on the plate map
        shade = st.c["amber"] if for_model else standard_shade(p.get("level"), top_level, st.theme)
        target.plot([xv + dx], [ys], marker="o", ms=ms, mfc=shade if used else st.c["surface"],
                    mec=(st.c["amber"] if for_model else st.c["text"]) if not used else
                    (st.c["surface"] if for_model else st.c["text"]),
                    mew=0.8 if (used and for_model) else 0.9 if used else 1.6, zorder=5, ls="none")
        if for_model and p.get("well"):
            target.annotate(p["well"], (xv + dx, ys), xytext=(-6 if k % 2 == 0 else 6, 7), textcoords="offset points",
                            ha="right" if k % 2 == 0 else "left", va="bottom",
                            **st.text(st.small, st.c["text"], mono=True))
    # Samples as ticks along the axes
    if samples:
        for conc, sig in samples:
            if conc and conc > 0 and math.isfinite(conc):
                ax.plot([math.log10(conc)], [y_rng[0]], marker="|", ms=9, color=st.c["teal"], mew=1.0, zorder=4,
                        clip_on=False)
            if sig and sig > 0:
                ax.plot([x_rng[1]], [math.log10(sig)], marker="_", ms=9, color=st.c["amber"], mew=1.0, zorder=4,
                        clip_on=False)
    ax.set_xlim(*x_rng)
    ax.set_ylim(*y_rng)
    ax0.set_xlim(-0.6, 0.6)
    ax0.set_xticks([0])
    ax0.set_xticklabels(["blank"])
    _decade_ticks(ax0, "y", y_rng)
    ax.tick_params(labelleft=False, left=False)
    ax.spines["left"].set_visible(False)
    ax0.spines["right"].set_visible(False)
    _axis_break(ax0, ax, st)
    _decade_ticks(ax, "x", x_rng)
    ax.tick_params(labelbottom=False)
    st.label(ax0, None, "Reporter signal")
    # Recovery strip
    ar.axhspan(75, 125, color=st.c["grid"] if not for_model else "#e7eaee", lw=0, zorder=0)
    ar.axhline(100, color=st.c["muted"], lw=0.8, zorder=1)
    for p in points:
        rec, nominal = p.get("recovery"), p.get("nominal")
        if rec is None or not nominal:
            continue
        reps = by_level.get(p.get("level"), [p])
        k = reps.index(p) if p in reps else 0
        dx = (k - (len(reps) - 1) / 2) * 0.05
        rv = min(max(float(rec), 20.0), 200.0)
        used = p.get("used", True)
        marker = "o" if 20 < float(rec) < 200 else ("^" if rec >= 200 else "v")
        ar.plot([math.log10(nominal) + dx], [rv], marker=marker, ms=7.5 if for_model else 5.5,
                mfc=(st.c["amber"] if for_model else standard_shade(p.get("level"), top_level, st.theme)) if used
                else st.c["surface"], mec=st.c["amber"] if for_model else st.c["text"], mew=0.9 if used else 1.4,
                ls="none", zorder=4)
        if for_model and (rec < 75 or rec > 125) and p.get("well"):
            ar.annotate(p["well"], (math.log10(nominal) + dx, rv), xytext=(5, 0), textcoords="offset points",
                        va="center", **st.text(st.small, st.c["text"], mono=True))
    ar.set_ylim(20, 200)
    ar.set_yticks([50, 100, 150])
    ar.set_yticklabels(["50%", "100%", "150%"])
    _decade_ticks(ar, "x", x_rng)
    st.label(ar, f"Concentration{(' (' + unit + ')') if unit else ''}", "Recovery")
    ar.text(0.0, 1.04, ("Panel 2. " if for_model else "") + "Recovery of each standard (back-calculated / nominal; "
            "shaded 75 to 125%). Where the curve is flat, recovery scatters widely.", transform=ar.transAxes,
            ha="left", va="bottom", **st.text(st.small, st.c["muted"]))
    # Title with glyph
    model = curve.get("model") or ""
    head = f"{b['id']}  {b.get('analyte', '')}"
    st.glyph(ax0, 0.1 + 0.008, 0.955, b, transform=fig.transFigure)
    fig.text(0.1 + 0.026, 0.955, ("Panel 1. Standard curve of " if for_model else "Standard curve of ") + head,
             ha="left", va="center", **st.text(st.tsize + 1, weight="bold"))
    set_name = str(curve.get("set")) if curve.get("set") not in (None, "1") else ""
    if set_name and (rename or for_model):
        set_name = (rename or {}).get(set_name, set_name if set_name.isdigit() else "")
    sub = [f"{model} fit" if model else "", f"calibration set {set_name}" if set_name else ""]
    quality = curve.get("quality")
    if not for_model and quality in ("check", "none"):
        sub.append(("○ curve worth a look" if quality == "check" else "◆ curve not usable"))
    fig.text(0.1 + 0.022, 0.918, "   ".join(s for s in sub if s) + ("   Filled: used in the fit; open: left out."
             if any(not p.get("used", True) for p in points) else ""), ha="left", va="center",
             **st.text(st.small, st.c["muted"]))
    return _finish(fig, fmt, dpi)


def _axis_break(ax0, ax, st: _Style):
    d = 0.012
    kw = dict(color=st.c["frame"], lw=0.9, clip_on=False, transform=ax.transAxes)
    ax.plot((-d, d), (-0.02, 0.02), **kw)
    ax.plot((-d * 2.4, -d * 0.4), (-0.02, 0.02), **kw)


def render_curves(state, analysis, events=None, *, theme="light", for_model=False, preview=None,
                  preview_by="operator", fmt="png", dpi=None, rename=None, **_ignored) -> bytes:
    st = _Style(theme, for_model, dense=True)
    dpi = dpi or (100 if for_model else 144)
    curves = analysis.get("curves") or {}
    if not curves:
        return _message_figure(st, "No standard curves have been fitted yet.", fmt, dpi)
    keys = list(curves)
    n = len(keys)
    ncols = min(5 if not for_model else 4, n)
    nrows = math.ceil(n / ncols)
    all_points = [p for c in curves.values() for p in (c.get("points") or [])]
    all_limits = {}
    x_rng = _x_range(all_points, all_limits)
    y_rng = _y_range(all_points, [])
    fig = _new_figure(st, 2.75 * ncols + 0.6, 2.35 * nrows + 0.75)
    gs = GridSpec(nrows, ncols, figure=fig, left=0.6 / fig.get_figwidth(), right=0.985,
                  top=1 - 0.62 / fig.get_figheight(), bottom=0.42 / fig.get_figheight(), wspace=0.12, hspace=0.42)
    fig.text(0.6 / fig.get_figwidth(), 1 - 0.18 / fig.get_figheight(),
             "Standard curves of all analytes on identical axes; shaded: quantifiable range (LLOQ to ULOQ)",
             ha="left", va="top", **st.text(st.base + 1, weight="bold"))
    for i, key in enumerate(keys):
        c = curves[key]
        b = _bead_for_curve(analysis, c, key)
        ax = fig.add_subplot(gs[i // ncols, i % ncols])
        st.axes(ax)
        lim = c.get("limits") or {}
        if lim.get("lloq") and lim.get("uloq") and lim["uloq"] > lim["lloq"] > 0:
            ax.axvspan(math.log10(lim["lloq"]), math.log10(lim["uloq"]), color=st.c["teal"], alpha=0.12, lw=0)
        gx, gy, _, _ = _curve_grid(c, x_rng)
        if len(gx):
            ok = np.isfinite(gy) & (gy > 0) & (gx > 0)
            ax.plot(_log10(gx[ok]), _log10(gy[ok]), color=st.c["text"], lw=1.3, zorder=3)
        top_level = max([int(p.get("level") or 0) for p in c.get("points") or []] or [7])
        for p in c.get("points") or []:
            if p.get("signal") and p["signal"] > 0 and p.get("nominal"):
                used = p.get("used", True)
                ax.plot([math.log10(p["nominal"])], [math.log10(p["signal"])], "o", ms=3.8,
                        mfc=standard_shade(p.get("level"), top_level, st.theme) if used else st.c["surface"],
                        mec=st.c["text"], mew=0.6 if used else 1.0, zorder=4)
        ax.set_xlim(*x_rng)
        ax.set_ylim(*y_rng)
        _decade_ticks(ax, "x", x_rng)
        _decade_ticks(ax, "y", y_rng)
        if i % ncols:
            ax.tick_params(labelleft=False)
        if i // ncols < nrows - 1 and i + ncols < n:
            ax.tick_params(labelbottom=False)
        st.glyph(ax, 0.02, 1.09, b, label=f"{b['id']} {b.get('analyte', '')}", size=st.base)
        q = c.get("quality")
        if not for_model and q in ("check", "none"):
            col = st.c["look"] if q == "check" else st.c["decide"]
            ax.text(0.98, 1.09, ("○ look" if q == "check" else "◆ not usable"), transform=ax.transAxes,
                    ha="right", va="center", **st.text(st.small, col))
    return _finish(fig, fmt, dpi)


# --------------------------------------------------------------------------------------------------------------
# Results overview
# --------------------------------------------------------------------------------------------------------------
def render_results(state, analysis, events=None, *, theme="light", for_model=False, scale="adjusted", fmt="png",
                   dpi=None, rename=None, preview=None, preview_by="operator", **_ignored) -> bytes:
    st = _Style(theme, for_model, dense=True)
    dpi = dpi or (100 if for_model else 144)
    summary = _rows(analysis.get("summary"))
    beads = [b for b in _beads(analysis)]
    samples = [s for s in analysis.get("samples") or [] if s.get("type", "sample") in ("sample", "control")]
    if not summary or not samples:
        return _message_figure(st, "No results are available yet.", fmt, dpi)
    by = {(r.get("key"), r.get("bead")): r for r in summary}
    curves = analysis.get("curves") or {}
    rename = rename or {}
    ncol = len(beads)
    cell_w, name_w, row_h = 1.3, 2.3, 0.3
    W = name_w + cell_w * ncol + 0.3
    H = 1.5 + row_h * len(samples) + 0.45
    fig = _new_figure(st, W, H)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)
    adjusted = scale != "in_well"
    title = "Concentrations adjusted for dilution (in-well concentration × dilution factor)" if adjusted else \
        "Concentrations in the well (not adjusted for dilution)"
    ax.text(0.2, 0.3, title, va="center", ha="left", **st.text(st.base + 1.5, weight="bold"))
    ax.text(0.2, 0.62, "Dot: position between LLOQ and ULOQ (log scale).  < below the limit of detection;  "
            "* detected, below LLOQ;  > above ULOQ;  ? limits of the curve unavailable;  \u2013 not reportable;  "
            "withheld: bead identity uncertain in this well.",
            va="center", ha="left", **st.text(st.small, st.c["muted"]))
    y_head = 1.2
    for j, b in enumerate(beads):
        x = name_w + j * cell_w
        st.glyph(ax, x + 0.14, y_head - 0.3, b, transform=ax.transData)
        ax.text(x + 0.3, y_head - 0.3, b["id"], va="center", ha="left", **st.text(st.small, mono=True))
        ax.text(x + 0.08, y_head - 0.1, (b.get("analyte") or "")[:14], va="center", ha="left",
                **st.text(st.small + 0.5, weight="bold"))
    ax.plot([0.2, W - 0.1], [y_head + 0.04, y_head + 0.04], color=st.c["frame"], lw=0.8)
    for j in range(1, ncol):
        xs = name_w + j * cell_w - 0.02
        ax.plot([xs, xs], [y_head - 0.45, y_head + 0.2 + row_h * len(samples)], color=st.c["grid"], lw=0.8,
                zorder=0.5)
    for i, s in enumerate(samples):
        y = y_head + 0.2 + row_h * (i + 0.5)
        if i % 2 == 1:
            ax.add_patch(Rectangle((0.15, y - row_h / 2), W - 0.25, row_h, color=st.c["grid"], lw=0, zorder=0))
        name = rename.get(s.get("name"), s.get("name") or "")
        group = rename.get(s.get("group"), s.get("group") or "")
        label = "  ".join(t for t in (name, group) if t)
        dil = s.get("dilution")
        ax.text(0.22, y, label[:28], va="center", ha="left", **st.text(st.small))
        if dil:
            ax.text(name_w - 0.1, y, f"1:{float(dil):g}", va="center", ha="right",
                    **st.text(st.small, st.c["muted"], mono=True))
        for j, b in enumerate(beads):
            r = by.get((s.get("key"), b["id"]))
            x = name_w + j * cell_w
            if not r:
                continue
            _result_cell(ax, st, r, curves.get(b["id"]) or {}, x, y, cell_w, row_h, adjusted, dil)
    unit = next((b.get("unit") for b in beads if b.get("unit")), "")
    if unit:
        ax.text(W - 0.12, H - 0.2, f"Unit: {unit}", va="center", ha="right", **st.text(st.small, st.c["muted"]))
    return _finish(fig, fmt, dpi)


def _result_cell(ax, st: _Style, r: dict, curve: dict, x, y, w, h, adjusted: bool, dil):
    status = str(r.get("status") or "")
    lim = curve.get("limits") or {}
    lloq, uloq, lod = lim.get("lloq"), lim.get("uloq"), lim.get("lod")
    factor = float(dil) if (adjusted and dil) else 1.0
    value = r.get("adjusted") if adjusted else r.get("in_well")
    bound = r.get("adjusted_bound") if adjusted else r.get("bound")
    if status == "below LOD":
        b = bound if isinstance(bound, (int, float)) else (lod * factor if lod else None)
        text = f"< {fmt_num(b)}" if b else "< LOD"
        color = st.c["muted"]
    elif status == "above ULOQ":
        b = bound if isinstance(bound, (int, float)) else (uloq * factor if uloq else None)
        text = f"> {fmt_num(b)}" if b else "> ULOQ"
        color = st.c["text"]
    elif status == "limits unavailable" and value is not None:
        text = fmt_num(value) + "?"
        color = st.c["muted"]
    elif status == "identity uncertain":                      # bead identity uncertain in this well: never a number
        text = "withheld"
        color = st.c["muted"]
    elif status == "not reportable" or value is None:
        text = "–"
        color = st.c["muted"]
    else:
        text = fmt_num(value) + ("*" if status.startswith("detected") else "")
        color = st.c["text"] if status == "quantifiable" else st.c["muted"]
    ax.text(x + w * 0.56, y, text, va="center", ha="right", **st.text(st.small, color, mono=True))
    # Track from LLOQ to ULOQ on a log scale, the same for the whole column.
    tx0, tx1 = x + w * 0.64, x + w * 0.93
    ty = y + 0.005
    ax.plot([tx0, tx1], [ty, ty], color=st.c["frame"], lw=1.2, solid_capstyle="butt", zorder=1)
    if not (lloq and uloq and uloq > lloq > 0):
        return
    for tick in (tx0, tx1):
        ax.plot([tick, tick], [ty - 0.05, ty + 0.05], color=st.c["muted"], lw=0.7, zorder=1)
    iw = r.get("in_well")
    if status == "below LOD" or iw is None or not (isinstance(iw, (int, float)) and iw > 0):
        ax.plot([tx0 - 0.03], [ty], marker="<", ms=3.5, color=st.c["muted"], zorder=2)
        return
    f = (math.log10(iw) - math.log10(lloq)) / (math.log10(uloq) - math.log10(lloq))
    if f > 1:
        ax.plot([tx1 + 0.03], [ty], marker=">", ms=4, color=st.c["teal"], zorder=2)
        return
    f = max(f, -0.25)
    ax.plot([tx0 + (tx1 - tx0) * f], [ty], marker="o", ms=4.2, mfc=st.c["teal"] if f >= 0 else st.c["surface"],
            mec=st.c["teal"], mew=1.0, zorder=2)


# --------------------------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------------------------
_RENDERERS: dict[str, Callable] = {
    "gates": render_gates,
    "contact_sheet": render_contact_sheet,
    "curve": render_curve,
    "curves": render_curves,
    "results": render_results,
}


def render(kind: str, state: dict | None, analysis: dict, engine: Any = None, *, fmt: str = "png",
           theme: str = "light", for_model: bool = False, well: str | None = None, bead: str | None = None,
           preview: dict | None = None, preview_edits: list | None = None, preview_fn: Callable | None = None,
           preview_by: str = "operator", rename: dict | None = None, dpi: float | None = None,
           **kwargs) -> bytes:
    """Render one figure and return its bytes (PNG, SVG or PDF).

    ``engine`` supplies the events of a well: an object with a method ``events(well)``, a function of the well,
    or a mapping from well to events. Events are a mapping with the linear arrays ``fsc``, ``ssc``, ``cls``
    (classification) and ``rep`` (reporter). ``preview`` is the analysis after proposed edits; alternatively
    ``preview_edits`` with ``preview_fn(edits) -> analysis``. ``preview_by`` is "assistant" when the edits
    were proposed by the Assistant (drawn in electric blue) and "operator" otherwise. ``rename`` maps sample
    and group names to the codes that replace them in a figure sent outside the user's network.
    """
    if kind not in _RENDERERS:
        raise ValueError(f"There is no figure of the kind '{kind}'. Choose one of {', '.join(KINDS)}.")
    fmt = (fmt or "png").lower()
    if fmt not in ("png", "svg", "pdf"):
        raise ValueError("Figures are available as PNG, SVG or PDF.")
    if preview is None and preview_edits and preview_fn is not None:
        result = preview_fn(preview_edits)
        preview = result.get("analysis", result) if isinstance(result, dict) else None
    args = dict(theme=theme, for_model=for_model, preview=preview, preview_by=preview_by, fmt=fmt, dpi=dpi,
                rename=rename)
    if kind == "gates":
        return render_gates(state, analysis, engine, well=well, part=kwargs.get("part", "all"), **args)
    if kind == "curve":
        return render_curve(state, analysis, engine, bead=bead, **args)
    if kind == "results":
        return render_results(state, analysis, engine, scale=kwargs.get("scale", "adjusted"), **args)
    return _RENDERERS[kind](state, analysis, engine, **args)
