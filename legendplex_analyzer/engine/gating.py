"""Bead gates.

Two gates define every bead population, in the same order as in the manufacturer's software:

1. A size gate: an oval (ellipse) around each bead cluster on forward scatter against side scatter, on linear
   axes; one oval per size class (A, the smaller beads, and B, the larger beads).
2. An identity band on the classification channel inside each size gate; one band per bead identity.

The reporter signal of a bead identity is computed from exactly the events inside its oval and its band. The
oval is an analytic ellipse in data coordinates; the interface draws the same ellipse.

How the oval is obtained. The bead clusters are found on log10 forward against side scatter, pooled over all wells.
For each cluster a robust centre and covariance (concentration steps of the minimum covariance determinant) are
estimated; each well is then aligned on the median of its own cluster, and the events of all wells are pooled relative
to these medians. In the metric of the robust covariance the density of the pooled events is averaged over rings of
equal Mahalanobis distance; the core ends where this radial density falls to the `tightness` (default 0.20) times its
value at the centre, and the oval is that contour enlarged by the `margin`. The oval therefore has the shape and
orientation of the cluster and one size for the whole plate. In each well it follows the median of that well's cluster,
within a bound set both as a fraction of the cluster's position and as a multiple of the cluster's width. The plate
ovals of the two size classes never overlap; a well whose ovals overlap (judged on their outlines) is reported.

A well whose clusters lie elsewhere is judged for both size classes together: its compact clusters of bead-like events
are assigned to the classes so that the smaller beads stay nearer the origin, at the plate's distance from the larger
beads and with the plate's relative widths. An automatic oval that holds the cluster of the other class reports no
beads, and a fit to the well's own clusters keeps these rules or is refused.

Nothing here depends on the absolute scale of a channel: bin widths, windows and search ranges are derived from
the positions and widths of the clusters and peaks found in the data, so that instruments that record up to
ten thousand, a quarter of a million or sixteen million units, with or without negative values, are treated alike.

Identity bands are assigned by fitting a reference ladder: the typical distances between the classification levels of
the beads A4 to A10 and B2 to B9, measured on public plates acquired on an Attune NxT cytometer (HKU data repository,
https://doi.org/10.25442/hku.12858269.v1) and checked on the CytoFLEX example data of the R package beadplexr
(Stervbo, Westhoff and Babel, PeerJ 2018, https://doi.org/10.7717/peerj.5794). Only the rounded distances are kept here.

When the data do not show what the panel expects (fewer clusters or classification peaks), the best attempt is
returned with a message, and the operator can place the gate by hand.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter, gaussian_filter1d
from scipy.spatial import ConvexHull
from scipy.stats import chi2

from . import GATING_ALGORITHM

ALGORITHM = GATING_ALGORITHM
LOCATOR_D2 = float(chi2.ppf(0.99, 2))
CORE_D2 = float(chi2.ppf(0.5, 2))   # the central half of a cluster


# --------------------------------------------------------------------------------------------------
# Ellipse
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Ellipse:
    """Ellipse with centre (cx, cy), semi-axes rx (along the direction `angle`) and ry, and `angle` in degrees
    counter-clockwise from the forward-scatter axis, all in data coordinates."""

    cx: float
    cy: float
    rx: float
    ry: float
    angle: float

    def contains(self, x, y) -> np.ndarray:
        t = math.radians(self.angle)
        ct, st = math.cos(t), math.sin(t)
        dx = np.asarray(x, dtype=np.float64) - self.cx
        dy = np.asarray(y, dtype=np.float64) - self.cy
        u = (dx * ct + dy * st) / self.rx
        v = (-dx * st + dy * ct) / self.ry
        return u * u + v * v <= 1.0

    def matrix(self) -> np.ndarray:
        """Matrix M with (p - c)^T M^-1 (p - c) <= 1 inside the ellipse."""
        t = math.radians(self.angle)
        r = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
        return r @ np.diag([self.rx ** 2, self.ry ** 2]) @ r.T

    @classmethod
    def from_matrix(cls, center, m) -> "Ellipse":
        m = 0.5 * (np.asarray(m, dtype=float) + np.asarray(m, dtype=float).T)
        vals, vecs = np.linalg.eigh(m)
        order = np.argsort(vals)[::-1]
        vals, vecs = np.maximum(vals[order], 1e-300), vecs[:, order]
        angle = math.degrees(math.atan2(vecs[1, 0], vecs[0, 0]))
        if angle <= -90:
            angle += 180
        elif angle > 90:
            angle -= 180
        return cls(float(center[0]), float(center[1]), float(math.sqrt(vals[0])), float(math.sqrt(vals[1])), float(angle))

    def moved_to(self, cx: float, cy: float) -> "Ellipse":
        return Ellipse(float(cx), float(cy), self.rx, self.ry, self.angle)

    def scaled(self, f: float) -> "Ellipse":
        return Ellipse(self.cx, self.cy, self.rx * f, self.ry * f, self.angle)

    def boundary(self, n: int = 361) -> tuple[np.ndarray, np.ndarray]:
        t = math.radians(self.angle)
        th = np.linspace(0, 2 * np.pi, n)
        u, v = self.rx * np.cos(th), self.ry * np.sin(th)
        return self.cx + u * math.cos(t) - v * math.sin(t), self.cy + u * math.sin(t) + v * math.cos(t)

    def to_dict(self) -> dict:
        return {"cx": self.cx, "cy": self.cy, "rx": self.rx, "ry": self.ry, "angle": self.angle}

    @classmethod
    def from_dict(cls, d: dict) -> "Ellipse":
        return cls(float(d["cx"]), float(d["cy"]), float(d["rx"]), float(d["ry"]), float(d.get("angle", 0.0)))


def overlap_depth(a: Ellipse, b: Ellipse) -> float:
    """How far the outline of `a` enters `b`, in units of `b`'s size: 1 minus the smallest value of the radius
    sqrt((p - c)^T M^-1 (p - c)) of `b` over the region of `a`. Positive when the two ovals share any area, zero when
    they touch, negative when they are apart. Computed from the outlines themselves, so a shallow intersection that
    contains no events counts as an overlap."""
    if a.contains(b.cx, b.cy) or b.contains(a.cx, a.cy):
        return 1.0
    # ovals whose enclosing circles are apart cannot share any area
    if math.hypot(a.cx - b.cx, a.cy - b.cy) > max(a.rx, a.ry) + max(b.rx, b.ry):
        return -1.0
    # map b onto the unit circle; a becomes an ellipse whose nearest point to the origin is sought
    tb = math.radians(b.angle)
    rb = np.array([[math.cos(tb), math.sin(tb)], [-math.sin(tb), math.cos(tb)]])
    ta = math.radians(a.angle)
    ra = np.array([[math.cos(ta), -math.sin(ta)], [math.sin(ta), math.cos(ta)]])
    sb = np.diag([1.0 / b.rx, 1.0 / b.ry])
    m = sb @ rb @ ra @ np.diag([a.rx, a.ry])
    c = sb @ rb @ np.array([a.cx - b.cx, a.cy - b.cy])

    def r2(t):
        p = c[:, None] + m @ np.vstack([np.cos(t), np.sin(t)])
        return np.einsum("ij,ij->j", p, p)

    th = np.linspace(0.0, 2.0 * np.pi, 1441)
    v = r2(th)
    i = int(np.argmin(v))
    lo, hi = th[i] - 2 * np.pi / 1440, th[i] + 2 * np.pi / 1440
    g = (math.sqrt(5.0) - 1.0) / 2.0
    for _ in range(60):
        x1, x2 = hi - g * (hi - lo), lo + g * (hi - lo)
        if r2(np.array([x1]))[0] < r2(np.array([x2]))[0]:
            hi = x2
        else:
            lo = x1
    best = min(float(v[i]), float(r2(np.array([0.5 * (lo + hi)]))[0]))
    return 1.0 - math.sqrt(max(best, 0.0))


def overlaps(a: Ellipse, b: Ellipse) -> bool:
    """Whether two ellipses share any area (judged on the outlines, not on events)."""
    return overlap_depth(a, b) > 1e-12


# --------------------------------------------------------------------------------------------------
# Robust location and scatter (concentration steps, as in the fast minimum covariance determinant)
# --------------------------------------------------------------------------------------------------
def _mahal2(pts: np.ndarray, c: np.ndarray, s: np.ndarray) -> np.ndarray:
    inv = np.linalg.pinv(s)
    d = pts - c
    return inv[0, 0] * d[:, 0] ** 2 + 2 * inv[0, 1] * d[:, 0] * d[:, 1] + inv[1, 1] * d[:, 1] ** 2


def robust_center_cov(pts: np.ndarray, start=None, h: float = 0.8, n_iter: int = 30) -> tuple[np.ndarray, np.ndarray]:
    """Robust centre and covariance of the main cluster of a 2-D point set.

    Starting from `start` (or the coordinate-wise median) the subset of the `h` share of points nearest the current
    estimate is taken repeatedly, and the estimate recomputed from it, until the subset no longer changes. The
    covariance is then made consistent for a normal distribution and refined once from the points within the
    97.5% region.
    """
    pts = np.asarray(pts, dtype=np.float64)
    n = len(pts)
    c = np.median(pts, axis=0) if start is None else np.asarray(start, dtype=np.float64)
    if n < 8:
        s = np.cov(pts.T) if n > 2 else np.eye(2)
        return c, np.atleast_2d(s) + np.eye(2) * 1e-12
    mad = 1.4826 * np.median(np.abs(pts - c), axis=0)
    mad = np.where(mad > 0, mad, np.std(pts, axis=0) + 1e-12)
    s = np.diag(mad ** 2)
    hn = max(int(h * n), 5)
    prev = None
    for _ in range(n_iter):
        d2 = _mahal2(pts, c, s)
        idx = np.argpartition(d2, hn - 1)[:hn]
        c = pts[idx].mean(axis=0)
        s = np.cov(pts[idx].T)
        sig = float(d2[idx].sum())
        if prev is not None and abs(prev - sig) <= 1e-9 * max(prev, 1.0):
            break
        prev = sig
    s = s * h / chi2.cdf(chi2.ppf(h, 2), 4)
    d2 = _mahal2(pts, c, s)
    keep = d2 <= chi2.ppf(0.975, 2)
    if keep.sum() >= 5:
        c = pts[keep].mean(axis=0)
        s = np.cov(pts[keep].T) * 0.975 / chi2.cdf(chi2.ppf(0.975, 2), 4)
    return c, s + np.eye(2) * 1e-12 * float(np.trace(s) + 1e-300)


# --------------------------------------------------------------------------------------------------
# Smallest enclosing ellipse
# --------------------------------------------------------------------------------------------------
def min_volume_ellipse(points: np.ndarray, max_iter: int = 20000, tol: float = 1e-3) -> tuple[np.ndarray, np.ndarray]:
    """Smallest ellipse enclosing a set of points.

    Khachiyan's algorithm with the away steps of Todd and Yildirim, on the convex hull of the points, until the
    optimality gap is below `tol` (the default gives an area within about 0.1% of the smallest); the result is then
    scaled up just enough that every point is enclosed. Returns
    (centre, matrix M) with (p - c)^T M^-1 (p - c) <= 1 for every point.
    """
    pts = np.asarray(points, dtype=float)
    shift = pts.mean(axis=0)
    scale = np.abs(pts - shift).max(axis=0)
    scale = np.where(scale > 0, scale, 1.0)
    p = (pts - shift) / scale
    try:
        p = p[ConvexHull(p).vertices]
    except Exception:  # degenerate point sets have no hull; use all points
        pass
    n, d = p.shape
    q = np.column_stack([p, np.ones(n)])
    u = np.full(n, 1.0 / n)
    for _ in range(max_iter):
        x = (q * u[:, None]).T @ q
        m = np.einsum("ij,jk,ik->i", q, np.linalg.inv(x), q)
        j = int(np.argmax(m))
        mj = m[j]
        sup = np.flatnonzero(u > 1e-12)
        k = sup[int(np.argmin(m[sup]))]
        mk = m[k]
        e_plus, e_minus = mj / (d + 1.0) - 1.0, 1.0 - mk / (d + 1.0)
        if max(e_plus, e_minus) <= tol:
            break
        if e_plus >= e_minus:
            step = (mj - d - 1.0) / ((d + 1.0) * (mj - 1.0))
            u *= 1.0 - step
            u[j] += step
        else:
            step = min((d + 1.0 - mk) / ((d + 1.0) * (mk - 1.0)), u[k] / (1.0 - u[k]))
            u *= 1.0 + step
            u[k] -= step
    c = p.T @ u
    a = np.linalg.inv(p.T @ (p * u[:, None]) - np.outer(c, c)) / d
    cov = np.linalg.inv(a)
    worst = float(np.max(np.einsum("ij,jk,ik->i", p - c, a, p - c)))
    cov = cov * max(worst, 1.0)
    dsc = np.diag(scale)
    return c * scale + shift, dsc @ cov @ dsc


# --------------------------------------------------------------------------------------------------
# Finding the bead clusters on scatter, and the bead-like threshold on the classification channel
# --------------------------------------------------------------------------------------------------
def _log_positive(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64)
    out = np.full(v.shape, np.nan)
    pos = v > 0
    out[pos] = np.log10(v[pos])
    return out


TAIL_LEVEL = 0.6    # a candidate cluster whose path to a higher one never falls below this share of its height is its tail
SHARP_BEADS = 0.6   # share of a cluster's events in sharp classification peaks above which the cluster is taken as beads


def _sharpness(log_cls: np.ndarray) -> float:
    """How sharply the log10 classification signals of a cluster's events are peaked (about 1 for beads, 0.35 for debris).

    The highest maxima of the distribution are taken one after the other (each with the events within 0.12 decades
    around it set aside); the result is the share of those events that lie within 0.04 decades of their maximum. A
    bead code gives a peak a few hundredths of a decade wide, so nearly all of them do; debris carries no dye and
    spreads over a decade or more, so about a third do, as for any broad distribution.
    """
    v = np.asarray(log_cls, dtype=float)
    v = v[np.isfinite(v)]
    if len(v) < 30:
        return 0.0
    lo, hi = np.percentile(v, [0.5, 99.5])
    edges = np.arange(lo - 0.15, hi + 0.16, 0.01)
    h, _ = np.histogram(v, bins=edges)
    hs = gaussian_filter1d(h.astype(float), 1.5)
    mid = 0.5 * (edges[:-1] + edges[1:])
    inner = outer = 0
    first = None
    free = np.ones(len(v), dtype=bool)
    for _ in range(16):
        j = int(np.argmax(hs))
        if first is None:
            first = hs[j]
        if hs[j] <= 0.1 * first:
            break
        d = np.abs(v - mid[j])
        inner += int((free & (d <= 0.04)).sum())
        outer += int((free & (d <= 0.12)).sum())
        free &= d > 0.12
        hs[np.abs(mid - mid[j]) <= 0.12] = 0.0
    return float(inner / outer) if outer else 0.0


def find_clusters(fsc: np.ndarray, ssc: np.ndarray, cls: np.ndarray, n_expected: int, swap: bool = False) -> dict:
    """Find the bead clusters on forward against side scatter.

    Works on log10 of the scatter values, where a fixed bin width means the same relative width at every scale.
    Candidate peaks of the smoothed density are ranked by height; a candidate joined to a higher one without a valley is
    its tail and is dropped; candidates whose events carry a classification
    signal far below that of the brightest dense candidate and spread without sharp peaks (debris) and candidates that sit at about twice the position of
    a denser one (aggregates of two beads) are set aside. The smaller beads are the cluster nearer the origin: the
    clusters are ordered on the scatter axis along which they are separated most.

    Returns {"centers": [(x, y) linear, ...] from small to large beads, "found": n, "message": text, "axis": "fsc"|"ssc"}.
    """
    ok = (fsc > 0) & (ssc > 0)
    lx = np.log10(fsc[ok].astype(np.float64))
    ly = np.log10(ssc[ok].astype(np.float64))
    lc = _log_positive(cls[ok])
    if len(lx) < 200:
        return {"centers": [], "found": 0, "axis": "fsc", "message": "Too few events with positive scatter values to find bead clusters."}
    xlo, xhi = np.percentile(lx, [0.5, 99.8])
    ylo, yhi = np.percentile(ly, [0.5, 99.8])
    xlo, xhi, ylo, yhi = xlo - 0.1, xhi + 0.1, ylo - 0.1, yhi + 0.1
    nbx = int(np.clip((xhi - xlo) / 0.01, 60, 500))
    nby = int(np.clip((yhi - ylo) / 0.01, 60, 500))
    h, xe, ye = np.histogram2d(lx, ly, bins=[nbx, nby], range=[[xlo, xhi], [ylo, yhi]])
    bx, by = (xhi - xlo) / nbx, (yhi - ylo) / nby
    d = gaussian_filter(h, (0.02 / bx, 0.02 / by))
    xm, ym = 0.5 * (xe[:-1] + xe[1:]), 0.5 * (ye[:-1] + ye[1:])
    work = d.copy()
    cands = []
    first = None
    gx, gy = np.meshgrid(xm, ym, indexing="ij")
    for _ in range(n_expected + 5):
        i, j = np.unravel_index(np.argmax(work), work.shape)
        top = work[i, j]
        if first is None:
            first = top
        if top <= 0.02 * first:
            break
        cx, cy = xm[i], ym[j]
        sel = (np.abs(lx - cx) <= 0.05) & (np.abs(ly - cy) <= 0.05)
        cl = lc[sel]
        cl = cl[np.isfinite(cl)]
        cands.append({"lx": float(cx), "ly": float(cy), "height": float(d[i, j]), "n": int(sel.sum()),
                      "cls": float(np.median(cl)) if len(cl) else -np.inf, "sharp": _sharpness(cl)})
        work[((gx - cx) / 0.08) ** 2 + ((gy - cy) / 0.08) ** 2 <= 1.0] = 0.0
    cands = [c for c in cands if c["n"] >= 30]
    # a candidate that is joined to a higher one without a valley in between is the tail of that cluster (an elongated
    # cluster reaches beyond the disc set aside around its maximum); it would otherwise take the place of a small cluster
    def path_min(a, b):
        t = np.linspace(0.0, 1.0, 25)
        px, py = a["lx"] + t * (b["lx"] - a["lx"]), a["ly"] + t * (b["ly"] - a["ly"])
        ix = np.clip(np.rint((px - xm[0]) / bx).astype(int), 0, len(xm) - 1)
        iy = np.clip(np.rint((py - ym[0]) / by).astype(int), 0, len(ym) - 1)
        return float(d[ix, iy].min())
    joined = []
    for c in cands:
        if any(path_min(k, c) >= TAIL_LEVEL * c["height"] for k in joined):
            continue
        joined.append(c)
    cands = joined
    if not cands:
        return {"centers": [], "found": 0, "axis": "fsc", "message": "No dense cluster of events was found on the scatter plot."}
    # the classification level of the beads is taken from the dense candidates only: a sparse candidate of aggregates of
    # bright beads can lie a decade above a size class whose beads carry low codes (a custom mix of few beads)
    top_h = max(c["height"] for c in cands)
    top_cls = max(c["cls"] for c in cands if c["height"] >= 0.2 * top_h)
    # debris is dim and broad on the classification channel; beads of low codes can be a decade dimmer than the brightest
    # beads of the other size, but their classification signal forms sharp peaks
    beads = [c for c in cands if c["cls"] >= top_cls - 1.0 or c["sharp"] >= SHARP_BEADS]
    keep = []
    for c in sorted(beads, key=lambda c: -c["height"]):
        doublet = any(0.18 <= c["lx"] - k["lx"] <= 0.42 and 0.18 <= c["ly"] - k["ly"] <= 0.42 and c["height"] < 0.5 * k["height"]
                      for k in keep)
        if not doublet:
            keep.append(c)
    chosen = keep[:n_expected]
    axis = "fsc"
    if len(chosen) >= 2:
        dx = max(c["lx"] for c in chosen) - min(c["lx"] for c in chosen)
        dy = max(c["ly"] for c in chosen) - min(c["ly"] for c in chosen)
        axis = "ssc" if dy > dx else "fsc"
    chosen.sort(key=lambda c: c["ly"] if axis == "ssc" else c["lx"], reverse=bool(swap))
    msg = ""
    if len(chosen) < n_expected:
        msg = (f"The panel has beads of {n_expected} sizes, but only {len(chosen)} bead cluster"
               f"{' was' if len(chosen) == 1 else 's were'} found on the scatter plot.")
    return {"centers": [(10 ** c["lx"], 10 ** c["ly"]) for c in chosen], "found": len(chosen), "axis": axis, "message": msg}


def bead_threshold(cls_near_clusters: np.ndarray) -> tuple[float, dict]:
    """Lowest classification value accepted as bead-like: 0.35 decades below the lowest bead peak.

    The peaks are taken from the events that lie within the bead clusters on scatter, so that no fixed range of
    the classification channel is assumed. The threshold is used to locate clusters and to count bead-like events
    outside the gates; it does not select events for the statistics.
    """
    lv = _log_positive(cls_near_clusters)
    lv = lv[np.isfinite(lv)]
    if len(lv) < 50:
        return 0.0, {"method": "too few events near the clusters; every event counts as bead-like"}
    lo, hi = np.percentile(lv, [0.5, 99.9])
    edges = np.arange(lo - 0.2, hi + 0.22, 0.02)
    h, _ = np.histogram(lv, bins=edges)
    hs = gaussian_filter1d(h.astype(float), 2.0)
    mid = 0.5 * (edges[:-1] + edges[1:])
    pk = np.where((hs[1:-1] > hs[:-2]) & (hs[1:-1] >= hs[2:]))[0] + 1
    pk = [p for p in pk if hs[p] >= 0.05 * hs.max()]
    if not pk:
        thr = float(np.percentile(lv, 2))
        return float(10 ** thr), {"method": "no peak; second percentile of the events near the clusters", "threshold_log10": thr}
    lowest = float(mid[min(pk)])
    thr = lowest - 0.35
    return float(10 ** thr), {"method": "lowest bead peak minus 0.35 decades", "lowest_peak_log10": lowest, "threshold_log10": thr}


def cluster_median(locator: dict, x: np.ndarray, y: np.ndarray, bead_like: np.ndarray, start, min_events: int = 30):
    """Median of a well's bead cluster: bead-like events inside the locator region, iterated until it settles.

    Returns (median or None, number of events used, whether the iteration settled).
    """
    cov = np.asarray(locator["cov"], dtype=float)
    d2max = float(locator.get("d2", LOCATOR_D2))
    inv = np.linalg.pinv(cov)
    tol = 1e-4 * np.sqrt(np.diag(cov))
    c = np.asarray(start, dtype=float).copy()
    xb = x[bead_like].astype(np.float64)
    yb = y[bead_like].astype(np.float64)
    n_sel = 0
    for _ in range(10):
        dx, dy = xb - c[0], yb - c[1]
        sel = inv[0, 0] * dx * dx + 2 * inv[0, 1] * dx * dy + inv[1, 1] * dy * dy <= d2max
        n_sel = int(sel.sum())
        if n_sel < min_events:
            return None, n_sel, True
        c_new = np.array([np.median(xb[sel]), np.median(yb[sel])])
        if np.all(np.abs(c_new - c) <= tol):
            return c_new, n_sel, True
        c = c_new
    return c, n_sel, False


# --------------------------------------------------------------------------------------------------
# The outline of the dense core
# --------------------------------------------------------------------------------------------------
def density_image(resid: np.ndarray, coarse: bool = False) -> dict:
    """Smoothed 2-D histogram of events relative to their cluster median, with bins relative to the cluster width."""
    s = 1.4826 * np.median(np.abs(resid - np.median(resid, axis=0)), axis=0)
    s = np.where(s > 0, s, np.std(resid, axis=0) + 1e-12)
    binw = s / (4.0 if coarse else 8.0)
    ext = np.minimum(np.percentile(np.abs(resid), 99.9, axis=0) + 4 * binw, 10 * s)
    ex = np.arange(-ext[0], ext[0] + binw[0], binw[0])
    ey = np.arange(-ext[1], ext[1] + binw[1], binw[1])
    h, _, _ = np.histogram2d(resid[:, 0], resid[:, 1], bins=[ex, ey])
    sig = 2.0 if coarse else 1.5
    d = gaussian_filter(h, sig)
    return {"image": d, "ex": ex, "ey": ey, "n": int(len(resid)), "kernel_var": (sig * binw) ** 2}


def core_ellipse(dens: dict, tightness: float, margin: float) -> tuple[Ellipse | None, str]:
    """Smallest ellipse around the region whose density exceeds `tightness` times the peak, enlarged by `margin`.

    The outline is the contour of the smoothed density at that level (interpolated between bins), so that the result
    does not depend on the bin width. Returns the ellipse relative to the cluster median, and a message.
    """
    import contourpy
    from matplotlib.path import Path as MplPath

    d, ex, ey = dens["image"], dens["ex"], dens["ey"]
    xm, ym = 0.5 * (ex[:-1] + ex[1:]), 0.5 * (ey[:-1] + ey[1:])
    pi, pj = np.unravel_index(np.argmax(d), d.shape)
    peak = (xm[pi], ym[pj])
    level = float(tightness) * float(d[pi, pj])
    if level <= 0:
        return None, "The density image is empty."
    gen = contourpy.contour_generator(xm, ym, d.T)
    best = None
    for line in gen.lines(level):
        if len(line) < 8:
            continue
        closed = np.allclose(line[0], line[-1])
        if not closed:
            continue
        if MplPath(line).contains_point(peak):
            area = 0.5 * abs(np.dot(line[:-1, 0], line[1:, 1]) - np.dot(line[1:, 0], line[:-1, 1]))
            if best is None or area > best[0]:
                best = (area, line)
    if best is None:
        # the region reaches the edge of the image: fall back to the bins above the level
        from scipy.ndimage import label

        lab, _ = label(d >= level)
        region = lab == lab[pi, pj]
        ii, jj = np.where(region)
        pts = np.column_stack([xm[ii], ym[jj]])
        msg = "The dense region reaches the edge of the image; its bins were outlined instead of its contour."
    else:
        pts = best[1]
        msg = ""
    if len(pts) < 3:
        return None, "The dense core is too small to outline."
    c, m = min_volume_ellipse(pts)
    # the smoothing kernel widens the outline; remove its share (exact for an elliptical normal cluster)
    kv = dens.get("kernel_var")
    if kv is not None:
        corr = m - np.diag(np.asarray(kv, dtype=float)) * 2.0 * math.log(1.0 / float(tightness))
        if np.all(np.linalg.eigvalsh(corr) > 0.25 * np.linalg.eigvalsh(m).min()):
            m = corr
    return Ellipse.from_matrix(c, m * float(margin) ** 2), msg


# --------------------------------------------------------------------------------------------------
# Identity bands: matching the ladder of classification peaks
# --------------------------------------------------------------------------------------------------
# The level of the classification dye is a property of each bead (its dye content), so the distances between the
# bead identities of a size class are much the same on every instrument, up to a shift and a small stretch of the
# scale. Typical distances in log10 units relative to the dimmest bead of each class, measured on two public plates
# acquired on an Attune NxT cytometer (HKU data repository, https://doi.org/10.25442/hku.12858269.v1; bead identities
# checked against the analysis report published with the data). On a third public plate, acquired on a CytoFLEX
# cytometer (example data of the R package beadplexr; Stervbo, Westhoff and Babel, PeerJ 2018,
# https://doi.org/10.7717/peerj.5794), the same distances held after a stretch of 0.96 to 1.00 with residual
# differences of 0.02 to 0.06 log10 units.
REFERENCE_LADDER = {
    "A": {4: 0.00, 5: 0.25, 6: 0.50, 7: 0.78, 8: 0.95, 10: 1.10},
    "B": {2: 0.00, 3: 0.53, 4: 0.94, 5: 1.17, 6: 1.49, 7: 1.84, 9: 2.11},
}
LADDER_SD = 0.08          # tolerated difference between an observed and a predicted peak position (log10 units)
SPARSE_RANGE = (0.9, 1.12)     # a class with at most three beads whose stretch lies outside gets a note to check the bead codes
STRETCH_RANGE = (0.85, 1.25)   # stretches seen on real instruments; outside it the identities are confirmed once


def bead_numbers(bead_ids: list[str]) -> np.ndarray:
    import re

    nums = []
    for i, b in enumerate(bead_ids):
        m = re.search(r"(\d+)", str(b))
        nums.append(int(m.group(1)) if m else i)
    nums = np.asarray(nums, dtype=float)
    if len(set(nums.tolist())) != len(nums):
        nums = np.arange(len(bead_ids), dtype=float)
    return nums


def expected_positions(bead_ids: list[str], size: str | None = None) -> np.ndarray:
    """Expected log10 classification level of each bead relative to the reference ladder of its size class.

    Beads in the reference ladder take its values; others are interpolated or extrapolated along the bead numbers.
    Without a reference ladder for the class, the levels are taken as evenly spaced by bead number.
    """
    nums = bead_numbers(bead_ids)
    ref = REFERENCE_LADDER.get(str(size or (bead_ids[0][:1] if bead_ids else "")).upper())
    if not ref:
        return 0.25 * nums
    kn = np.array(sorted(ref))
    kv = np.array([ref[k] for k in kn])
    slope, icpt = np.polyfit(kn, kv, 1)
    out = []
    for n in nums:
        if n in ref:
            out.append(ref[int(n)])
        elif kn[0] < n < kn[-1]:
            out.append(float(np.interp(n, kn, kv)))
        elif n < kn[0]:
            out.append(kv[0] - slope * (kn[0] - n))
        else:
            out.append(kv[-1] + slope * (n - kn[-1]))
    return np.asarray(out, dtype=float)


def classification_peaks(per_well_logc: list[np.ndarray], *, close=False) -> dict:
    """Candidate peaks of the classification channel, with every well weighted equally."""
    arrs = [a[np.isfinite(a)] for a in per_well_logc if a is not None and np.isfinite(a).sum() >= 20]
    if not arrs:
        return {"positions": np.array([]), "heights": np.array([]), "x": np.array([]), "density": np.array([]), "pooled": np.array([]), "weights": np.array([])}
    lv = np.concatenate(arrs)
    w = np.concatenate([np.full(len(a), 1.0 / len(a)) for a in arrs])
    lo, hi = np.percentile(lv, [0.2, 99.8])
    edges = np.arange(lo - 0.15, hi + 0.16, .005 if close else .01)
    h, _ = np.histogram(lv, bins=edges, weights=w)
    hs = gaussian_filter1d(h, 1.35 if close else 2.)
    mid = 0.5 * (edges[:-1] + edges[1:])
    pk = np.where((hs[1:-1] > hs[:-2]) & (hs[1:-1] >= hs[2:]))[0] + 1
    pk = [p for p in pk if hs[p] >= 0.03 * hs.max()]
    pk.sort(key=lambda p: -hs[p])
    kept: list[int] = []
    for p in pk:
        if all(abs(mid[p] - mid[q]) >= 0.04 for q in kept):
            kept.append(p)
    kept.sort(key=lambda p: mid[p])
    return {"positions": mid[kept], "heights": hs[kept], "x": mid, "density": hs, "pooled": lv, "weights": w}


def _stretch_prior(stretch: float) -> float:
    """Cost of a stretch of the ladder: none within the range seen on real instruments, rising outside it."""
    lo, hi = STRETCH_RANGE
    if lo <= stretch <= hi:
        return 0.0
    edge = lo if stretch < lo else hi
    return float(min(((stretch - edge) / 0.1) ** 2, 4.0))


def _assign_cost(pos, hts, exp, shift, stretch, fixed: bool = False):
    """Assignment of candidate peaks to beads for one placement of the reference ladder, and its cost.

    With `fixed` the stretch is kept (it was chosen for all size classes together) and only the shift is refined.
    """
    k = len(exp)
    for _round in range(2):
        pred = shift + stretch * exp
        gaps = np.diff(pred)
        near = np.minimum(np.r_[gaps, np.inf], np.r_[np.inf, gaps]) if k > 1 else np.array([0.3])
        tol = np.clip(0.45 * near, 0.03, 0.15)
        dist = np.abs(pos[None, :] - pred[:, None])
        j = np.argmin(dist, axis=1)
        ok = dist[np.arange(k), j] <= tol
        match = np.where(ok, j, -1)
        for cand in sorted(set(match[match >= 0].tolist())):
            beads = np.where(match == cand)[0]
            if len(beads) > 1:
                keep = beads[np.argmin(dist[beads, cand])]
                match[beads[beads != keep]] = -1
        m = match >= 0
        if m.sum() >= 2 and not fixed:
            a = np.vstack([np.ones(m.sum()), exp[m]]).T
            coef, *_ = np.linalg.lstsq(a, pos[match[m]], rcond=None)
            stretch = float(np.clip(coef[1], 0.5, 2.0))
            shift = float(np.mean(pos[match[m]] - stretch * exp[m]))
        elif m.sum() >= 1:
            shift = float(np.mean(pos[match[m]] - stretch * exp[m]))
    pred = shift + stretch * exp
    m = match >= 0
    resid = np.where(m, (pos[np.maximum(match, 0)] - pred) / LADDER_SD, 0.0)
    cost = float(np.minimum(resid ** 2, 4.0).sum())
    if not fixed:
        cost += _stretch_prior(stretch)
    cost += 8.0 * float((~m).sum())
    if m.any():
        hm = float(np.median(hts[match[m]]))
        cost += 0.5 * float(np.minimum(np.log(hts[match[m]] / hm) ** 2, 4.0).sum())
        used = set(match[m].tolist())
        for c in range(len(pos)):
            if c not in used and hts[c] >= 0.2 * hm and pred.min() - 0.6 <= pos[c] <= pred.max() + 0.6:
                cost += min(4.0, 4.0 * hts[c] / hm)
    return match, cost, (shift, stretch), float(np.max(np.abs(np.where(m, pos[np.maximum(match, 0)] - pred, 0.0))))


def match_ladder(pos: np.ndarray, hts: np.ndarray, exp: np.ndarray, stretch: float | None = None) -> dict:
    """Assign candidate peaks to the expected beads by fitting the reference ladder.

    Every pair of candidate peaks matched to every pair of beads proposes a placement (shift and stretch) of the
    ladder; with a given `stretch` (chosen for all size classes together) every peak matched to every bead proposes a
    shift. Each placement assigns the nearest peak to each bead and is scored by the misfit of the positions, the
    stretch, a cost for every bead without a peak, a cost for every sizeable unassigned peak near the ladder and a cost
    for unequal peak heights. Returns the best assignment and the best different one.
    """
    k, nc = len(exp), len(pos)
    empty = {"match": np.full(k, -1), "cost": float("inf"), "alt": None, "alt_cost": float("inf"), "ladder": None, "worst": 0.0}
    if nc == 0:
        return empty
    if k == 1:
        order = np.argsort(-hts)
        alt = np.array([order[1]]) if nc > 1 else None
        alt_cost = 0.5 if (alt is not None and hts[order[1]] >= 0.5 * hts[order[0]]) else float("inf")
        return {"match": np.array([order[0]]), "cost": 0.0, "alt": alt, "alt_cost": alt_cost,
                "ladder": (float(pos[order[0]] - exp[0]), float(stretch or 1.0)), "worst": 0.0}
    results: dict[tuple, tuple] = {}

    def keep(match, cost, lad, worst):
        key = tuple(match.tolist())
        if key not in results or cost < results[key][0]:
            results[key] = (cost, lad, worst)

    if stretch is not None:
        for a in range(nc):
            for i in range(k):
                keep(*_assign_cost(pos, hts, exp, float(pos[a] - stretch * exp[i]), float(stretch), fixed=True))
    else:
        for a in range(nc):
            for b in range(a + 1, nc):
                for i in range(k):
                    for j in range(i + 1, k):
                        st = (pos[b] - pos[a]) / (exp[j] - exp[i]) if exp[j] != exp[i] else 0.0
                        if not 0.5 <= st <= 2.0:
                            continue
                        keep(*_assign_cost(pos, hts, exp, float(pos[a] - st * exp[i]), float(st)))
        if not results:  # one peak only, or no pair gives a plausible stretch: place by each peak
            for a in range(nc):
                for i in range(k):
                    keep(*_assign_cost(pos, hts, exp, float(pos[a] - exp[i]), 1.0))
    ranked = sorted(results.items(), key=lambda kv: (kv[1][0], kv[0]))
    best_key, (best_cost, lad, worst) = ranked[0]
    alt = ranked[1] if len(ranked) > 1 else None
    return {"match": np.array(best_key), "cost": best_cost, "ladder": lad, "worst": worst,
            "alt": np.array(alt[0]) if alt else None, "alt_cost": alt[1][0] if alt else float("inf")}


def _joint_ladders(items: list[tuple[np.ndarray, np.ndarray, np.ndarray]]) -> tuple[list[dict], float | None]:
    """Ladder fits for the size classes of a plate, which share one stretch because they are read on one channel.

    Each class keeps its own shift: the distance between the ladders of the two classes differs between instruments
    (on the public plates of two instruments it differed by 0.4 decades), the stretch much less (0.92 against 0.87 on
    one instrument). A class whose own fit is reliable (at least four peaks, every bead found, no close alternative,
    every peak within 0.06 decades of its place) gives the common stretch. A class with few peaks, or whose own spacing
    differs from the common stretch by more than 10%, is assigned again with the common stretch; when that changes the
    assignment, the own fit is kept as the alternative and the class is marked for a decision.
    Returns (one match_ladder result per class, the common stretch or None).
    """
    free = [match_ladder(p, h, e) for p, h, e in items]
    multi = [i for i, (p, h, e) in enumerate(items) if len(e) > 1 and len(p)]
    if len(multi) < 2:
        return free, None
    reliable, wts = [], []
    for i in multi:
        r, e = free[i], items[i][2]
        m = int((np.asarray(r["match"]) >= 0).sum())
        if r["ladder"] is not None and m >= 4 and m == len(e) and r["alt_cost"] - r["cost"] >= 3.0 and r["worst"] <= 0.06:
            reliable.append(i)
            wts.append(m - 1.0)
    if not reliable:
        return free, None
    common = float(np.average([free[i]["ladder"][1] for i in reliable], weights=wts))
    out = list(free)
    for i in multi:
        if i in reliable:
            continue
        r = free[i]
        m = int((np.asarray(r["match"]) >= 0).sum())
        own = r["ladder"][1] if r["ladder"] is not None else None
        if m <= 2 or own is None or abs(math.log(own / common)) > math.log(1.1):
            rf = match_ladder(*items[i], stretch=common)
            if not np.array_equal(np.asarray(rf["match"]), np.asarray(r["match"])):
                rf["alt"], rf["alt_cost"] = np.asarray(r["match"]), float(r["cost"])
                rf["own_stretch"] = own
            out[i] = rf
    return out, common


def derive_bands(per_well_logc: list[np.ndarray], bead_ids: list[str], size: str | None = None) -> tuple[dict, dict]:
    """One band on log10 of the classification signal per bead identity of a size class (see `derive_plate_bands`)."""
    return derive_plate_bands({str(size or (bead_ids[0][:1] if bead_ids else "")): (per_well_logc, bead_ids)})[
        str(size or (bead_ids[0][:1] if bead_ids else ""))]


def derive_plate_bands(per_class: dict[str, tuple[list[np.ndarray], list[str]]]) -> dict[str, tuple[dict, dict]]:
    """One band on log10 of the classification signal per bead identity, for all size classes of a plate together.

    Peaks are assigned to the beads by fitting the reference ladder of each size class (`match_ladder`), with one
    stretch for all classes (`_joint_ladders`), also when the number of peaks equals the number of beads. Before a bead
    is declared missing, a weak peak is searched for at its predicted place.

    Two kinds of doubt are reported. An assignment is `ambiguous` (the operator decides) when a bead is missing, a
    sizeable peak is left over, or a different assignment fits almost as well; with one or two peaks left in a class, a
    missing bead is named together with the bead it could be exchanged with. An assignment is `unusual` (the operator
    confirms once for the plate) when the stretch against the reference ladder lies outside 0.85 to 1.25 or a peak lies
    far from the place the ladder predicts for its bead.

    Returns {size: (bands, info)}. `bands[bead]` holds `lo`, `hi` (linear), `center` and `halfwidth` (log10) and
    `found`. `info` holds the candidate peaks, the assignment, the best alternative, the ladder, `ambiguous`,
    `unusual` and the plain `message`.
    """
    sizes = list(per_class)
    exps = {c: expected_positions(per_class[c][1], c) for c in sizes}
    # A broad kernel merges close neighbours even in a well sampled plate.
    pks = {c: classification_peaks(per_class[c][0], close=np.any(np.diff(exps[c]) < .1))
           for c in sizes}
    live = [c for c in sizes if len(pks[c]["positions"])]
    fits, common = _joint_ladders([(pks[c]["positions"], pks[c]["heights"], exps[c]) for c in live])
    out = {}
    for c in sizes:
        res = fits[live.index(c)] if c in live else None
        bands, info = _bands_from_fit(pks[c], per_class[c][1], exps[c], res, common)
        if bands:
            info["reference"] = _dye_reference(bands, per_class[c][0])
        out[c] = bands, info
    return out


def _bands_from_fit(pk: dict, bead_ids: list[str], exp: np.ndarray, res: dict | None, common: float | None) -> tuple[dict, dict]:
    pos, hts = pk["positions"], pk["heights"]
    k = len(bead_ids)
    info: dict = {"peaks": [{"log10": float(p), "height": float(h)} for p, h in zip(pos, hts)], "ambiguous": False, "unusual": None,
                  "message": ""}
    if res is None or len(pos) == 0:
        info["message"] = "No peaks were found on the classification channel inside this size gate."
        info["ambiguous"] = True
        return {}, info
    match = np.array(res["match"])
    lad = res["ladder"]
    lv = pk["pooled"]
    centers = np.full(k, np.nan)
    found = match >= 0
    weak = []
    pred = None
    if lad is not None:
        shift, stretch = lad
        pred = shift + stretch * exp
        # a weak peak at the predicted place, before a bead is declared missing
        x, dens = pk["x"], pk["density"]
        maxima = np.where((dens[1:-1] > dens[:-2]) & (dens[1:-1] >= dens[2:]))[0] + 1
        taken = {float(pos[match[j]]) for j in range(k) if found[j]}
        for i in np.where(~found)[0]:
            cand = [m_ for m_ in maxima if abs(x[m_] - pred[i]) <= 0.15 and dens[m_] >= 0.005 * dens.max()
                    and all(abs(x[m_] - t) >= 0.04 for t in taken)]
            if cand:
                m_ = min(cand, key=lambda j: abs(x[j] - pred[i]))
                centers[i] = float(x[m_])
                taken.add(float(x[m_]))
                weak.append(bead_ids[i])
        for i in range(k):
            if found[i]:
                p = pos[match[i]]
                gap = min((abs(p - q) for q in pos if p != q), default=1.)
                sel = np.abs(lv - p) <= min(.05, .4 * gap)
                centers[i] = float(np.median(lv[sel])) if sel.sum() >= 5 else float(p)
            elif not np.isfinite(centers[i]):
                centers[i] = float(pred[i])
    bands = {}
    present = found | np.isin(np.array(bead_ids), weak)
    for i, b in enumerate(bead_ids):
        c = centers[i]
        if not np.isfinite(c):
            continue
        sel = np.abs(lv - c) <= 0.05
        if present[i] and sel.sum() >= 5:
            sd = float(1.4826 * np.median(np.abs(lv[sel] - c)))
            hw = float(np.clip(6.0 * sd, 0.06, 0.12))
        else:
            sd, hw = float("nan"), 0.06
        others = [abs(c - o) for j, o in enumerate(centers) if j != i and np.isfinite(o)]
        if others:
            hw = min(hw, 0.45 * min(others))
        bands[b] = {"center": float(c), "halfwidth": float(hw), "sd": sd, "lo": float(10 ** (c - hw)), "hi": float(10 ** (c + hw)),
                    "found": bool(present[i])}
    hm = float(np.median(hts[match[found]])) if found.any() else float(hts.max())
    used = set(match[found].tolist())
    lo_span = np.nanmin(centers) - 0.6 if np.isfinite(centers).any() else -np.inf
    hi_span = np.nanmax(centers) + 0.6 if np.isfinite(centers).any() else np.inf
    left_over = [float(p) for j, (p, h) in enumerate(zip(pos, hts)) if j not in used and h >= 0.2 * hm and lo_span <= p <= hi_span
                 and all(abs(p - c) >= 0.04 for c in centers if np.isfinite(c))]
    info["assignment"] = {b: (float(centers[i]) if present[i] else None) for i, b in enumerate(bead_ids)}
    if res["alt"] is not None:
        info["alternative"] = {b: (float(pos[res["alt"][i]]) if res["alt"][i] >= 0 else None) for i, b in enumerate(bead_ids)}
    info["cost"], info["alt_cost"] = float(res["cost"]), float(res["alt_cost"])
    if lad is not None:
        info["ladder"] = {"shift": float(lad[0]), "stretch": float(lad[1]), "common_stretch": common}
    missing = [i for i in range(k) if not present[i]]
    reasons = []
    if missing:
        n_peaks = int(present.sum())
        alt = res["alt"]
        named = False
        if n_peaks <= 2 and pred is not None and alt is not None:
            # with one or two peaks the missing bead cannot be named as known: give the bead it could be exchanged with
            for i in missing:
                j = next((j for j in range(k) if found[j] and alt[i] == match[j] and alt[j] < 0), None)
                if j is None:
                    continue
                p = pos[match[j]]
                a_, b_ = sorted([i, j])
                text = f"one of {bead_ids[a_]} and {bead_ids[b_]} is missing"
                # the distances are measured from another peak of the class with a stretch that does not depend on this choice
                anchor = next((q for q in range(k) if found[q] and q != j), None)
                if anchor is not None:
                    s_ = common or 1.0
                    pa = pos[match[anchor]]
                    dj, di = abs(p - pa - s_ * (exp[j] - exp[anchor])), abs(p - pa - s_ * (exp[i] - exp[anchor]))
                    better, worse, d1, d2 = (j, i, dj, di) if dj <= di else (i, j, di, dj)
                    text += (f"; the remaining peak fits {bead_ids[better]} better (distance {d1:.2f} against {d2:.2f} decades from the "
                             f"places the ladder predicts from {bead_ids[anchor]})")
                    if better != j:
                        text += f", although it was assigned to {bead_ids[j]} because the other peaks fit better that way"
                else:
                    text += "; its position alone cannot tell which"
                reasons.append(text)
                named = True
        if not named:
            ms = [bead_ids[i] for i in missing]
            reasons.append(f"no classification peak was found for {', '.join(ms)}; "
                           f"{'its band was' if len(ms) == 1 else 'their bands were'} placed where the ladder of the other beads predicts")
    if lad is not None and k > 1 and not STRETCH_RANGE[0] <= lad[1] <= STRETCH_RANGE[1] and res["alt"] is not None \
            and res["alt_cost"] - res["cost"] < 6.0:
        # an unusual spacing is a decision when another assignment of the same peaks, nearly as good, has the usual spacing
        am = np.asarray(res["alt"])
        mm = am >= 0
        if mm.sum() >= 2:
            coef, *_ = np.linalg.lstsq(np.vstack([np.ones(mm.sum()), exp[mm]]).T, pos[am[mm]], rcond=None)
            if STRETCH_RANGE[0] <= coef[1] <= STRETCH_RANGE[1]:
                reasons.append(f"the peaks are spaced {lad[1]:.2f} times as far apart as on the reference ladder, while the alternative "
                               f"assignment has the usual spacing ({coef[1]:.2f})")
    if weak:
        reasons.append(f"only a weak peak was found for {', '.join(weak)}")
    if left_over:
        reasons.append(f"{len(left_over)} further sizeable peak{'s were' if len(left_over) > 1 else ' was'} not assigned to a bead")
    if res.get("own_stretch") is not None and common:
        reasons.append(f"alone, the peaks of this size class would be spaced {res['own_stretch']:.2f} times as far apart as on the reference "
                       f"ladder, but the other size class, read on the same channel, shows {common:.2f}; with that spacing the peaks are "
                       "assigned as shown, and the assignment of the peaks alone is given as the alternative")
    elif res["alt"] is not None and res["alt_cost"] - res["cost"] < 3.0 and not any(r.startswith("one of") for r in reasons):
        reasons.append("a different assignment of peaks to beads fits almost as well")
    if reasons:
        info["ambiguous"] = True
        text = "; ".join(reasons)
        info["message"] = text[:1].upper() + text[1:] + "."
    info["sparse"] = None
    if lad is not None and 1 < k <= 3 and int(found.sum()) >= 2 and STRETCH_RANGE[0] <= lad[1] <= STRETCH_RANGE[1] \
            and not SPARSE_RANGE[0] <= lad[1] <= SPARSE_RANGE[1]:
        # few beads: the spacing fits the ladder only loosely and cannot confirm the identities by itself
        fi = [i for i in range(k) if found[i]]
        obs = [float(pos[match[b]] - pos[match[a]]) for a, b in zip(fi, fi[1:])]
        typ = [float(exp[b] - exp[a]) for a, b in zip(fi, fi[1:])]
        info["sparse"] = {"stretch": float(lad[1]), "beads": [bead_ids[i] for i in fi], "observed": obs, "typical": typ}
    unusual = []
    if lad is not None and k > 1 and int(found.sum()) >= 2 and not STRETCH_RANGE[0] <= lad[1] <= STRETCH_RANGE[1]:
        unusual.append(f"the peaks are spaced {lad[1]:.2f} times as far apart as on the reference ladder")
    if res.get("worst", 0.0) > 0.12:
        unusual.append(f"a peak lies {res['worst']:.2f} decades from the place the ladder predicts for its bead")
    if unusual:
        info["unusual"] = {"stretch": float(lad[1]) if lad is not None else None, "worst": float(res.get("worst", 0.0)),
                           "message": "; ".join(unusual)}
    info["crowded"] = crowded_bands(bands, lv)
    return bands, info


CROWD_LIMIT = 0.05   # share of a bead's events outside its band, or of foreign events inside it, above which it is said


def crowded_bands(bands: dict, lv: np.ndarray) -> list[dict]:
    """Neighbouring beads whose classification peaks lie so close that their bands cannot hold them apart.

    For each bead with a measured peak, the spread is taken from the events nearest its centre (a window of half the
    distance to the next peak, at most 0.05 decades) and the peak is treated as normal on log10 of the signal. Given
    the band, this predicts the share of the bead's events that fall outside its band (`loss`: its count is lower, its
    median signal unchanged) and the share of events inside the band that belong to a neighbour (`foreign`: the
    neighbour's signals are mixed in). Pairs where either exceeds CROWD_LIMIT are returned, worst first.
    """
    from scipy.stats import norm

    lv = np.asarray(lv, dtype=float)
    lv = lv[np.isfinite(lv)]
    pres = {b: v for b, v in bands.items() if v.get("found") and np.isfinite(v.get("center", np.nan))}
    if len(pres) < 2 or not len(lv):
        return []
    order = sorted(pres, key=lambda b: pres[b]["center"])
    cen = {b: pres[b]["center"] for b in order}
    sd, w = {}, {}
    for i, b in enumerate(order):
        gaps = [abs(cen[b] - cen[o]) for o in order if o != b]
        win = min(0.05, 0.5 * min(gaps))
        sel = lv[np.abs(lv - cen[b]) <= win]
        if len(sel) < 20:
            return []
        # the median absolute deviation inside a window of +-k sd is smaller than for the whole normal: correct for it
        mad = float(np.median(np.abs(sel - cen[b])))
        s_ = 1.4826 * mad
        for _ in range(3):
            k = win / max(s_, 1e-9)
            frac = 2 * norm.cdf(k) - 1
            q = norm.ppf(0.5 + 0.5 * 0.5 * frac)       # the median of |z| for a normal truncated at +-k
            s_ = mad / max(q, 1e-9)
        sd[b] = max(s_, 1e-4)
        w[b] = float(len(sel)) / max(2 * norm.cdf(win / sd[b]) - 1, 1e-6)
    out = []
    for a, b in zip(order, order[1:]):
        rep = {}
        for x, y in ((a, b), (b, a)):
            lo, hi = math.log10(pres[x]["lo"]), math.log10(pres[x]["hi"])
            loss = 1.0 - (norm.cdf((hi - cen[x]) / sd[x]) - norm.cdf((lo - cen[x]) / sd[x]))
            inside_y = w[y] * (norm.cdf((hi - cen[y]) / sd[y]) - norm.cdf((lo - cen[y]) / sd[y]))
            inside_x = w[x] * (1.0 - loss)
            rep[x] = (loss, inside_y / max(inside_x + inside_y, 1e-9))
        worst = max(max(rep[a]), max(rep[b]))
        if worst > CROWD_LIMIT:
            out.append({"beads": [a, b], "distance": float(cen[b] - cen[a]), "sd": [float(sd[a]), float(sd[b])],
                        "loss": {a: float(rep[a][0]), b: float(rep[b][0])}, "foreign": {a: float(rep[a][1]), b: float(rep[b][1])},
                        "worst": float(worst)})
    return sorted(out, key=lambda x: -x["worst"])


def bands_overlap(bands: dict[str, tuple[float, float]], order: list[str]) -> list[tuple[str, str]]:
    """Pairs of beads of one size class whose bands overlap."""
    present = [b for b in order if b in bands and bands[b] is not None]
    out = []
    for i in range(len(present)):
        for j in range(i + 1, len(present)):
            a, b = bands[present[i]], bands[present[j]]
            if a[0] < b[1] and b[0] < a[1]:
                out.append((present[i], present[j]))
    return out


# --------------------------------------------------------------------------------------------------
# Deriving the plate gates
# --------------------------------------------------------------------------------------------------
def _subsample(n: int, k: int, seed: int) -> np.ndarray:
    if n <= k:
        return np.arange(n)
    return np.sort(np.random.default_rng(seed).choice(n, k, replace=False))


def structure(wells: dict[str, dict], n_classes: int, swap: bool = False, per_well: int = 3000) -> dict:
    """The part of the derivation that does not depend on the tightness: clusters, threshold, locators, medians.

    `wells` maps a well to a dict of arrays `fsc`, `ssc`, `cls`. Returns a dict with `centers`, `threshold`,
    `locators` (one per cluster found), `medians` (per class and well), `resid` (pooled events relative to their
    well's median, per class) and messages.
    """
    names = sorted(wells)
    pf, ps, pc = [], [], []
    for i, w in enumerate(names):
        d = wells[w]
        idx = _subsample(len(d["fsc"]), per_well, 11 + i)
        pf.append(d["fsc"][idx]); ps.append(d["ssc"][idx]); pc.append(d["cls"][idx])
    if not pf:
        return {"centers": [], "found": 0, "threshold": 0.0, "threshold_info": {}, "locators": [], "medians": [], "resid": [],
                "axis": "fsc", "messages": ["No events were loaded."]}
    pf, ps, pc = (np.concatenate(a).astype(np.float64) for a in (pf, ps, pc))
    cl = find_clusters(pf, ps, pc, n_classes, swap)
    messages = [cl["message"]] if cl["message"] else []
    centers = cl["centers"]
    # bead-like threshold from the events near the clusters
    near = np.zeros(len(pf), dtype=bool)
    for cx, cy in centers:
        near |= (np.abs(np.log10(np.clip(pf, 1e-300, None)) - math.log10(cx)) <= 0.06) & \
                (np.abs(np.log10(np.clip(ps, 1e-300, None)) - math.log10(cy)) <= 0.06)
    thr, thr_info = bead_threshold(pc[near]) if near.any() else (0.0, {"method": "no clusters"})
    bl = pc >= thr
    pts = np.column_stack([pf, ps])
    locators, medians, resid, settled = [], [], [], []
    for k, (cx, cy) in enumerate(centers):
        seed = np.array([cx, cy])
        win = (np.abs(pts[:, 0] - cx) <= 0.25 * abs(cx)) & (np.abs(pts[:, 1] - cy) <= 0.25 * abs(cy)) & bl
        sub = pts[win]
        if len(sub) > 8000:
            sub = sub[_subsample(len(sub), 8000, 101 + k)]
        if len(sub) < 50:
            messages.append(f"Too few bead-like events near the scatter cluster {k + 1} to outline it.")
            locators.append(None); medians.append({}); resid.append(np.empty((0, 2))); settled.append({})
            continue
        c, s = robust_center_cov(sub, start=seed)
        for it in range(2):
            d2 = _mahal2(pts[bl], c, s)
            sub = pts[bl][d2 <= 20.0]
            if len(sub) > 8000:
                sub = sub[_subsample(len(sub), 8000, 201 + k + it)]
            if len(sub) >= 50:
                c, s = robust_center_cov(sub, start=c)
        loc = {"cx": float(c[0]), "cy": float(c[1]), "cov": s.tolist(), "d2": LOCATOR_D2}
        locators.append(loc)
        meds, sett = {}, {}
        for w in names:
            d = wells[w]
            m, _n, st = cluster_median(loc, d["fsc"], d["ssc"], d["cls"] >= thr, c)
            if m is not None:
                meds[w] = m
                sett[w] = st
        medians.append(meds)
        settled.append(sett)
    # pooled residuals per class, from wells whose cluster lies near the plate position
    for k, loc in enumerate(locators):
        if loc is None or not medians[k]:
            if len(resid) <= k:
                resid.append(np.empty((0, 2)))
            continue
        ref = np.median(np.vstack(list(medians[k].values())), axis=0)
        cov = np.asarray(loc["cov"])
        inv = np.linalg.pinv(cov)
        rs = []
        for i, w in enumerate(names):
            if w not in medians[k]:
                continue
            m = medians[k][w]
            if not shift_ok(m, ref, cov, 0.15, 4.0):
                continue
            d = wells[w]
            sel = d["cls"] >= thr
            x, y = dequantise(d["fsc"][sel], 401 + i), dequantise(d["ssc"][sel], 501 + i)
            dx, dy = x - m[0], y - m[1]
            q = inv[0, 0] * dx * dx + 2 * inv[0, 1] * dx * dy + inv[1, 1] * dy * dy
            inn = q <= LOCATOR_D2 * 2.25
            r = np.column_stack([dx[inn], dy[inn]])
            if len(r) > per_well:
                r = r[_subsample(len(r), per_well, 301 + i)]
            rs.append(r)
        if len(resid) <= k:
            resid.append(np.vstack(rs) if rs else np.empty((0, 2)))
        else:
            resid[k] = np.vstack(rs) if rs else np.empty((0, 2))
        loc["ref"] = [float(ref[0]), float(ref[1])]
    return {"centers": centers, "found": len(centers), "threshold": float(thr), "threshold_info": thr_info, "locators": locators,
            "medians": medians, "settled": settled, "resid": resid, "axis": cl["axis"], "messages": messages}


def dequantise(v: np.ndarray, seed: int) -> np.ndarray:
    """Spread values recorded on a coarse grid of channels uniformly within their channel.

    Used only for density images (the outline of the dense core), never to select events: with values on a grid
    whose spacing is close to the width of the density bins, the image shows a beat pattern that distorts the outline.
    Values that are not on a coarse grid are returned unchanged.
    """
    v = np.asarray(v, dtype=np.float64)
    if len(v) < 200:
        return v
    sample = v[:: max(1, len(v) // 5000)]
    u = np.unique(sample)
    if len(u) >= 0.25 * len(sample) or len(u) < 3:
        return v
    uu = np.unique(v)
    gaps = np.diff(uu)
    idx = np.clip(np.searchsorted(uu, v), 0, len(gaps) - 1)
    rng = np.random.default_rng(seed)
    return v + rng.uniform(-0.5, 0.5, len(v)) * gaps[idx]


def shift_ok(m, ref, cov, max_frac: float, max_sd: float) -> bool:
    """Whether a cluster median lies within the bound around the plate position: at most `max_frac` of the
    position along each axis and at most `max_sd` cluster widths (standard deviations) away."""
    m, ref = np.asarray(m, dtype=float), np.asarray(ref, dtype=float)
    frac = np.abs(m - ref) / np.maximum(np.abs(ref), 1e-300)
    d = m - ref
    d2 = float(d @ np.linalg.pinv(np.asarray(cov, dtype=float)) @ d)
    return bool(np.all(frac <= max_frac) and d2 <= max_sd ** 2)


def radial_profile(resid: np.ndarray) -> tuple | None:
    """The radial density profile of a pooled cluster: robust centre and covariance, and the density of events in rings of
    equal Mahalanobis distance (squared distance in steps of 0.1 up to 16, smoothed). None with too few events."""
    r = np.asarray(resid, dtype=np.float64)
    if len(r) < 200:
        return None
    sub = r if len(r) <= 20000 else r[_subsample(len(r), 20000, 17)]
    c, cov = robust_center_cov(sub, start=np.median(sub, axis=0), h=0.8)
    d2 = _mahal2(r, c, cov)
    edges = np.arange(0.0, 16.0 + 1e-9, 0.1)
    counts, _ = np.histogram(d2, bins=edges)
    dens = gaussian_filter1d(counts.astype(float), 1.5)
    mid = 0.5 * (edges[:-1] + edges[1:])
    return c, cov, dens, mid


def core_from_profile(profile: tuple, tightness: float, margin: float) -> tuple[Ellipse | None, str]:
    """The oval of the dense core from a radial profile (see `radial_core_ellipse`)."""
    c, cov, dens, mid = (np.asarray(x, dtype=np.float64) for x in profile)
    sel = (mid <= 1.5) & (dens > 0)
    if sel.sum() < 5:
        return None, "The core of the cluster could not be measured."
    slope, icpt = np.polyfit(mid[sel], np.log(dens[sel]), 1)
    f0 = math.exp(icpt)
    below = np.where(dens < float(tightness) * f0)[0]
    below = below[mid[below] > 0.2]
    if not len(below):
        return None, "The density of the cluster does not fall off; it could not be outlined."
    i = int(below[0])
    if i > 0 and dens[i - 1] != dens[i]:
        t = (dens[i - 1] - float(tightness) * f0) / (dens[i - 1] - dens[i])
        r2 = float(mid[i - 1] + t * (mid[i] - mid[i - 1]))
    else:
        r2 = float(mid[i])
    # with few events a single ring can dip below the level by chance and end the core too early (the oval is then
    # too small and every count too low): the crossing is taken from a straight line fitted to the log density of
    # the rings around it, which no single ring decides
    win = (mid >= max(0.2, r2 - 1.0)) & (mid <= r2 + 1.0) & (dens > 0)
    if win.sum() >= 8:
        sl, ic = np.polyfit(mid[win], np.log(dens[win]), 1)
        if sl < 0:
            r2_fit = (math.log(float(tightness) * f0) - ic) / sl
            if abs(r2_fit - r2) <= 1.0:
                r2 = float(r2_fit)
    return Ellipse.from_matrix(c, cov * r2 * float(margin) ** 2), ""


def radial_core_ellipse(resid: np.ndarray, tightness: float, margin: float, cache: dict | None = None) -> tuple[Ellipse | None, str]:
    """The oval of the dense core, with the shape and orientation of the cluster.

    The robust covariance of the cluster gives the shape and the direction of its long axis. In that metric the density
    is averaged over rings of equal Mahalanobis distance, and the core ends where this radial density falls below
    `tightness` times its value at the centre. Averaging over rings means that a cluster whose density falls along its
    long axis is still outlined along its whole length. For an elliptical normal cluster the result equals the contour
    of the density at that level.
    """
    if cache is not None and "radial" in cache:
        prof = cache["radial"]
    else:
        prof = radial_profile(resid)
        if prof is None:
            return None, "Too few events to outline the cluster."
        if cache is not None:
            cache["radial"] = prof
    return core_from_profile(prof, tightness, margin)


def plate_gates(struct: dict, tightness: float, margin: float) -> tuple[list[Ellipse | None], list[str]]:
    """The oval of each cluster at the plate reference position, for a given tightness and margin."""
    profiles, refs = [], []
    for k, loc in enumerate(struct["locators"]):
        r = struct["resid"][k] if k < len(struct["resid"]) else np.empty((0, 2))
        cache = struct.setdefault("_radial", {}).setdefault(k, {})
        if loc is None or len(r) < 200:
            profiles.append(None)
            refs.append(None)
            continue
        if "radial" not in cache:
            cache["radial"] = radial_profile(r)
        profiles.append(cache["radial"])
        refs.append(loc["ref"])
    return gates_from_profiles(profiles, refs, tightness, margin)


def gates_from_profiles(profiles: list, refs: list, tightness: float, margin: float) -> tuple[list[Ellipse | None], list[str]]:
    """The plate ovals from the radial profiles of the clusters and their reference positions; ovals of two size
    classes that would overlap are reduced together until they no longer do."""
    gates, messages = [], []
    for prof, ref in zip(profiles, refs):
        if prof is None or ref is None:
            gates.append(None)
            continue
        e, msg = core_from_profile(prof, tightness, margin)
        if msg:
            messages.append(msg)
        gates.append(None if e is None else Ellipse(ref[0] + e.cx, ref[1] + e.cy, e.rx, e.ry, e.angle))
    for i in range(len(gates)):
        for j in range(i + 1, len(gates)):
            a, b = gates[i], gates[j]
            if a is None or b is None:
                continue
            n = 0
            while overlaps(a, b) and n < 40:
                a, b = a.scaled(0.97), b.scaled(0.97)
                n += 1
            if n:
                messages.append(f"The ovals of the two size classes overlapped and were reduced by {100 * (1 - 0.97 ** n):.0f}%.")
                gates[i], gates[j] = a, b
    return gates, messages


def outside_beads(fsc, ssc, cls, size, k: int, bands: list[tuple[float, float]], gate: Ellipse | None = None,
                  cov=None, single: np.ndarray | None = None) -> dict:
    """Events whose classification lies in a band of size class k but that fall outside every oval, and where they sit.

    Returns {"share": share of such events among all events in the bands of the class that are not inside another
    class's oval, "n": their number, "where": [fsc, ssc] median position, "compact": whether most of them form one
    cluster, "capture": share of the single beads of the dense core that the oval holds}. The dense core is the region
    that holds the central half of a normal cluster with the robust covariance `cov` of the class, centred on the oval, so
    that a wide fringe of scattered events does not count: the share falls only when the oval cuts through the core.
    Single beads are the in-band events of that region that `single` marks (pulse shape of one bead), when it is given.
    """
    c = np.asarray(cls, dtype=np.float64)
    inb = np.zeros(len(c), dtype=bool)
    for lo, hi in bands:
        inb |= (c >= lo) & (c < hi)
    mine = inb & ((size == k) | (size < 0))
    out = mine & (size < 0)
    n_in, n_out = int((mine & (size == k)).sum()), int(out.sum())
    res = {"share": float(n_out / max(n_in + n_out, 1)), "n": n_out, "where": None, "compact": False, "capture": None}
    if gate is not None:
        if cov is not None:
            inv = np.linalg.pinv(np.asarray(cov, dtype=float))
            dx = np.asarray(fsc, dtype=np.float64) - gate.cx
            dy = np.asarray(ssc, dtype=np.float64) - gate.cy
            near = (inv[0, 0] * dx * dx + 2 * inv[0, 1] * dx * dy + inv[1, 1] * dy * dy <= CORE_D2) & mine
        else:
            # without a cluster covariance: beads within three times the oval (aggregates of two beads lie further out)
            near = gate.scaled(3.0).contains(fsc, ssc) & mine
        if single is not None:
            near &= single
        n_near = int(near.sum())
        if n_near >= 20:
            res["capture"] = float((near & (size == k)).sum() / n_near)
    if n_out >= 20:
        x, y = np.asarray(fsc, dtype=np.float64)[out], np.asarray(ssc, dtype=np.float64)[out]
        okp = (x > 0) & (y > 0)
        if okp.sum() >= 20:
            lx, ly = np.log10(x[okp]), np.log10(y[okp])
            mx, my = float(np.median(lx)), float(np.median(ly))
            res["where"] = [float(10 ** mx), float(10 ** my)]
            res["compact"] = bool(np.mean((np.abs(lx - mx) <= 0.1) & (np.abs(ly - my) <= 0.1)) >= 0.5)
    return res


# --------------------------------------------------------------------------------------------------
# One well's own clusters, judged for all size classes together
# --------------------------------------------------------------------------------------------------
VECTOR_TOL = 0.07     # decades on each scatter axis: tolerance on the plate's distance from one size class to the next
SIZE_FACTOR = 2.5     # tolerance on the ratio of the widths of the clusters of two size classes, against the plate
COUNT_FACTOR = 4.0    # tolerance on the ratio of the bead numbers of two size classes, against the panel


def bead_clusters(x, y, sel, max_peaks: int = 6, min_frac: float = 0.08, min_n: int = 30) -> list[dict]:
    """Compact clusters among the selected events of one well, on log10 scatter.

    Returns one dict per cluster, largest first: "lx", "ly" (log10 of the centre), "sx", "sy" (robust standard
    deviations in decades), "n" (events within 0.08 decades of the centre on both axes) and "idx" (their indices).
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    sel = np.asarray(sel, dtype=bool) & (x > 0) & (y > 0)
    ix = np.flatnonzero(sel)
    if len(ix) < min_n:
        return []
    lx, ly = np.log10(x[ix]), np.log10(y[ix])
    xr = (float(np.percentile(lx, 0.2)) - 0.1, float(np.percentile(lx, 99.8)) + 0.1)
    yr = (float(np.percentile(ly, 0.2)) - 0.1, float(np.percentile(ly, 99.8)) + 0.1)
    nbx = int(np.clip((xr[1] - xr[0]) / 0.01, 20, 500))
    nby = int(np.clip((yr[1] - yr[0]) / 0.01, 20, 500))
    h, xe, ye = np.histogram2d(lx, ly, bins=[nbx, nby], range=[xr, yr])
    h = gaussian_filter(h, (0.02 / ((xr[1] - xr[0]) / nbx), 0.02 / ((yr[1] - yr[0]) / nby)))
    xm, ym = 0.5 * (xe[:-1] + xe[1:]), 0.5 * (ye[:-1] + ye[1:])
    gx, gy = np.meshgrid(xm, ym, indexing="ij")
    work = h.copy()
    out: list[dict] = []
    top = None
    for _ in range(max_peaks + 4):
        i, j = np.unravel_index(np.argmax(work), work.shape)
        v = float(work[i, j])
        if v <= 0 or (top is not None and v < min_frac * top):
            break
        top = v if top is None else top
        work[((gx - xm[i]) / 0.08) ** 2 + ((gy - ym[j]) / 0.08) ** 2 <= 1.0] = 0.0
        cx, cy = float(xm[i]), float(ym[j])
        for _r in range(3):
            box = (np.abs(lx - cx) <= 0.08) & (np.abs(ly - cy) <= 0.08)
            if box.sum() < min_n:
                break
            cx, cy = float(np.median(lx[box])), float(np.median(ly[box]))
        box = (np.abs(lx - cx) <= 0.08) & (np.abs(ly - cy) <= 0.08)
        n = int(box.sum())
        if n < min_n or any(abs(cx - p["lx"]) <= 0.04 and abs(cy - p["ly"]) <= 0.04 for p in out):
            continue
        sx = max(1.4826 * float(np.median(np.abs(lx[box] - cx))), 0.002)
        sy = max(1.4826 * float(np.median(np.abs(ly[box] - cy))), 0.002)
        out.append({"lx": cx, "ly": cy, "sx": sx, "sy": sy, "n": n, "idx": ix[box]})
        if len(out) >= max_peaks:
            break
    out.sort(key=lambda p: -p["n"])
    return out


def _pair_ok(pk, pl, rk, rl, wk, wl, ek, el) -> bool:
    """Whether clusters pk (smaller class k) and pl (larger class l) keep the plate's geometry of the two classes."""
    v = np.array([rl[0] - rk[0], rl[1] - rk[1]])
    d = np.array([pl["lx"] - pk["lx"], pl["ly"] - pk["ly"]])
    if float(d @ v) <= 0.25 * float(v @ v):
        return False
    if np.any(np.abs(d - v) > VECTOR_TOL):
        return False
    if wk and wl:
        q = (math.sqrt(pl["sx"] * pl["sy"]) / math.sqrt(pk["sx"] * pk["sy"])) / (wl / wk)
        if not 1.0 / SIZE_FACTOR <= q <= SIZE_FACTOR:
            return False
    if ek and el:
        q = (pl["n"] / pk["n"]) / (el / ek)
        if not 1.0 / COUNT_FACTOR <= q <= COUNT_FACTOR:
            return False
    return True


def joint_assign(peaks: list[dict], refs: list, widths: list, expected: list, fracs: list | None = None) -> dict:
    """Which cluster of a well belongs to which size class, judged on all classes together.

    `refs` holds each class's plate position as log10 (x, y) (None when the class has no plate oval); `widths` the
    plate's cluster widths (geometric mean of the robust standard deviations, in decades); `expected` the relative number
    of beads of each class (its number of analytes); `fracs[p][k]` the share of cluster p's events whose classification
    lies in a band of class k (None to ignore the classification).

    For every two classes found, an assignment must keep the order (the smaller beads nearer the origin), the plate's
    distance between the two clusters within VECTOR_TOL decades on each axis, the ratio of their widths within
    SIZE_FACTOR and the ratio of their bead numbers within COUNT_FACTOR of what the plate and the panel lead one to
    expect. A cluster whose classification lies almost entirely in the bands of another class cannot be given to a class.
    Among the assignments that keep these conditions, the one that finds most classes wins, then the one that holds most
    beads, then the one whose events lie best in the class's bands, then the one nearest the plate positions. A single
    cluster is never given to a class by its position alone, because a whole well can move by the distance between two
    classes: unless its classification fits one class clearly better, the assignment is ambiguous.

    Returns {"assign": [cluster index or None per class], "n_found", "alternatives": other valid assignments that
    find as many classes with other clusters, "ambiguous": True when a single cluster could belong to more than one
    class and nothing tells which, "conflict": True when two large clusters exist that no assignment can place together}.
    """
    K = len(refs)
    res = {"assign": [None] * K, "n_found": 0, "alternatives": [], "ambiguous": False, "conflict": False}
    if not peaks:
        return res
    choices = list(range(len(peaks))) + [None]
    scored = []
    for combo in itertools.product(choices, repeat=K):
        used = [p for p in combo if p is not None]
        if not used or len(set(used)) < len(used):
            continue
        ok = True
        for k, p in enumerate(combo):
            if p is None:
                continue
            if refs[k] is None:
                ok = False
                break
            if fracs is not None:
                f = fracs[p]
                if f[k] < 0.3 and max((f[j] for j in range(K) if j != k), default=0.0) >= 0.7:
                    ok = False
                    break
        if not ok:
            continue
        for k in range(K):
            for l_ in range(k + 1, K):
                if combo[k] is None or combo[l_] is None:
                    continue
                if not _pair_ok(peaks[combo[k]], peaks[combo[l_]], refs[k], refs[l_], widths[k], widths[l_], expected[k], expected[l_]):
                    ok = False
                    break
            if not ok:
                break
        if not ok:
            continue
        shift = max(max(abs(peaks[p]["lx"] - refs[k][0]), abs(peaks[p]["ly"] - refs[k][1])) for k, p in enumerate(combo) if p is not None)
        fit = float(np.mean([fracs[p][k] for k, p in enumerate(combo) if p is not None])) if fracs is not None else 0.0
        scored.append(((len(used), sum(peaks[p]["n"] for p in used), round(fit, 1), -shift), list(combo), fit))
    if not scored:
        return res
    scored.sort(key=lambda t: t[0], reverse=True)
    best = scored[0]
    res["assign"] = best[1]
    res["n_found"] = best[0][0]
    used_best = {p for p in best[1] if p is not None}
    res["alternatives"] = [c for key, c, _s in scored[1:] if key[0] == best[0][0] and not ({p for p in c if p is not None} & used_best)]
    if K > 1 and best[0][0] == 1:
        # a single cluster: its class must be told by its classification, since a whole well can move by the distance
        # between two classes
        p = next(q for q in best[1] if q is not None)
        others = [c for key, c, f in scored[1:] if key[0] == 1 and p in c and c != best[1] and f >= best[2] - 0.3]
        if others:
            res["ambiguous"] = True
        big = [i for i, q in enumerate(peaks) if q["n"] >= 0.25 * peaks[0]["n"]]
        if len(big) >= 2:
            res["conflict"] = True
    return res


def _box(x, y, sel, lx, ly, half):
    with np.errstate(divide="ignore", invalid="ignore"):
        return sel & (np.abs(np.log10(np.clip(x, 1e-300, None)) - lx) <= half) & (np.abs(np.log10(np.clip(y, 1e-300, None)) - ly) <= half)


def _outline(x, y, sel, peak: dict, tightness: float, margin: float, plate_gate: Ellipse, ref) -> tuple[Ellipse, bool]:
    """The oval of one cluster of one well, outlined in the same way as the plate oval. Returns (oval, outlined)."""
    near = _box(x, y, sel, peak["lx"], peak["ly"], 0.08)
    pts = np.column_stack([x[near], y[near]])
    cen, cov = robust_center_cov(pts, start=[10 ** peak["lx"], 10 ** peak["ly"]])
    loc = {"cov": cov.tolist(), "d2": LOCATOR_D2}
    here = _box(x, y, sel, peak["lx"], peak["ly"], 0.12)
    m, _n, _st = cluster_median(loc, x, y, here, cen)
    if m is None:
        m = cen
    inv = np.linalg.pinv(cov)
    dx, dy = dequantise(x[here], 7) - m[0], dequantise(y[here], 8) - m[1]
    q = inv[0, 0] * dx * dx + 2 * inv[0, 1] * dx * dy + inv[1, 1] * dy * dy
    r = np.column_stack([dx[q <= LOCATOR_D2 * 2.25], dy[q <= LOCATOR_D2 * 2.25]])
    if len(r) >= 300:
        e, _msg = radial_core_ellipse(r, tightness, margin)
        if e is not None:
            return Ellipse(m[0] + e.cx, m[1] + e.cy, e.rx, e.ry, e.angle), True
    off = np.array([plate_gate.cx, plate_gate.cy]) - np.asarray(ref, dtype=float)
    return plate_gate.moved_to(m[0] + off[0], m[1] + off[1]), False


def class_shift(logc_by_class: list[np.ndarray], bands: list[list[tuple[float, float]]]) -> dict:
    """One common shift of the classification signal of a well against the plate bands.

    `logc_by_class[k]` holds log10 classification values of the events of class k's cluster, `bands[k]` the plate
    bands of that class (linear lower and upper edges). The shift that places most events inside a band is found within
    0.3 decades (a factor of two), first in steps of 0.01 and then of 0.0025 decades; among shifts that do almost as well
    the smallest wins, and the result is centred on the events it places inside the bands.
    Returns {"shift": decades, "inside": share inside the shifted bands, "inside_plate": share inside the plate bands}.
    """
    vals, cen, hw = [], [], []
    for v, bl in zip(logc_by_class, bands):
        v = np.asarray(v, dtype=np.float64)
        v = v[np.isfinite(v)]
        if len(v) < 20 or not bl:
            continue
        c = np.array([0.5 * (math.log10(lo) + math.log10(hi)) for lo, hi in bl])
        h_ = np.array([0.5 * (math.log10(hi) - math.log10(lo)) for lo, hi in bl])
        vals.append(v); cen.append(c); hw.append(h_)
    if not vals:
        return {"shift": 0.0, "inside": None, "inside_plate": None}
    vals = [v if len(v) <= 1500 else v[_subsample(len(v), 1500, 5)] for v in vals]
    total = sum(len(v) for v in vals)

    def inside(grid):
        sc = np.zeros(len(grid))
        for v, c, h_ in zip(vals, cen, hw):
            # nearest band centre of every shifted value, found by sorting rather than by comparing with every band
            order = np.argsort(c)
            cs, hs = c[order], h_[order]
            x = v[None, :] - grid[:, None]
            j = np.clip(np.searchsorted(cs, x), 1, len(cs) - 1) if len(cs) > 1 else np.zeros(x.shape, dtype=int)
            ok = np.abs(x - cs[j]) <= hs[j]
            if len(cs) > 1:
                ok |= np.abs(x - cs[j - 1]) <= hs[j - 1]
            sc += ok.sum(axis=1)
        return sc / total

    grid = np.arange(-0.3, 0.3 + 1e-9, 0.01)
    coarse = inside(grid)
    near_best = np.flatnonzero(coarse >= coarse.max() - 0.01)
    j0 = int(near_best[np.argmin(np.abs(grid[near_best]))])
    grid = np.unique(np.concatenate([np.arange(grid[j0] - 0.01, grid[j0] + 0.01 + 1e-9, 0.0025), [0.0]]))
    score = inside(grid)
    i0 = int(np.argmin(np.abs(grid)))
    good = np.flatnonzero(score >= score.max() - 0.01)
    i = int(good[np.argmin(np.abs(grid[good]))])
    shift, inside_s = float(grid[i]), float(score[i])
    # bands are wider than the peaks: centre the shift on the events it places inside the bands
    res = []
    for v, c, h_ in zip(vals, cen, hw):
        d = v[:, None] - shift - c[None, :]
        j = np.argmin(np.abs(d), axis=1)
        dj = d[np.arange(len(v)), j]
        res.append(dj[np.abs(dj) <= h_[j]])
    res = np.concatenate(res) if res else np.empty(0)
    if len(res) >= 20:
        cand = shift + float(np.median(res))
        sc = float(inside(np.array([cand]))[0])
        if sc >= inside_s - 0.01:
            shift, inside_s = cand, sc
    return {"shift": shift, "inside": inside_s, "inside_plate": float(score[i0])}


def _plate_view(plate: list) -> tuple[list, list]:
    refs, widths = [], []
    for p in plate:
        if p is None:
            refs.append(None); widths.append(None)
            continue
        r = np.asarray(p["ref"], dtype=float)
        refs.append((math.log10(r[0]), math.log10(r[1])))
        cov = np.asarray(p.get("cov") if p.get("cov") is not None else p["gate"].matrix() / 3.5, dtype=float)
        sx = math.sqrt(max(cov[0, 0], 1e-300)) / (r[0] * math.log(10))
        sy = math.sqrt(max(cov[1, 1], 1e-300)) / (r[1] * math.log(10))
        widths.append(math.sqrt(sx * sy))
    return refs, widths


def _band_fracs(c, peaks, bands) -> list:
    out = []
    for p in peaks:
        v = c[p["idx"]]
        row = []
        for bl in bands:
            ins = np.zeros(len(v), dtype=bool)
            for lo, hi in bl or []:
                ins |= (v >= lo) & (v < hi)
            row.append(float(ins.mean()) if len(v) else 0.0)
        out.append(row)
    return out


def _moved(t, peaks, chosen: list, alts: list[list]) -> dict | None:
    """Whether the beads of a well lie at a second position, and whether that position was taken at another time.

    Returns None, or {"share_here": share of the beads at the chosen position, "here" and "other": per size class the
    position [x, y] or None, "other_n", "in_time": whether the two positions belong to different parts of the
    acquisition, "earlier": whether the other position was acquired earlier}.
    """
    if not alts:
        return None
    alt = alts[0]
    here = [p for p in chosen if p is not None]
    other = [p for p in alt if p is not None]
    n_here = sum(peaks[p]["n"] for p in here)
    n_other = sum(peaks[p]["n"] for p in other)
    if n_other < 0.1 * (n_here + n_other):
        return None
    pos = lambda p: None if p is None else [10 ** peaks[p]["lx"], 10 ** peaks[p]["ly"]]
    res = {"share_here": n_here / (n_here + n_other), "here": [pos(p) for p in chosen], "other": [pos(p) for p in alt],
           "in_time": False, "earlier": None}
    if t is not None:
        th = np.concatenate([t[peaks[p]["idx"]] for p in here]).astype(np.float64)
        to = np.concatenate([t[peaks[p]["idx"]] for p in other]).astype(np.float64)
        if len(th) >= 20 and len(to) >= 20 and np.ptp(np.concatenate([th, to])) > 0:
            # probability that a bead at the other position was acquired before a bead at the chosen position
            allv = np.concatenate([to, th])
            ranks = np.argsort(np.argsort(allv, kind="stable"), kind="stable") + 1.0
            auc = (ranks[:len(to)].sum() - len(to) * (len(to) + 1) / 2) / (len(to) * len(th))
            p_before = 1.0 - auc
            if p_before >= 0.85 or p_before <= 0.15:
                res["in_time"] = True
                res["earlier"] = bool(p_before >= 0.85)
    return res


def positions_text(positions: list, names: list[str]) -> str:
    """Plain words for the positions of the clusters of the size classes, e.g. "size class A near forward scatter 50,000
    and side scatter 20,000; size class B near ..."."""
    return "; ".join(f"size class {n} near forward scatter {p[0]:,.0f} and side scatter {p[1]:,.0f}"
                     for n, p in zip(names, positions) if p is not None)


def well_clusters(d: dict, threshold: float, plate: list, bands: list, expected: list) -> dict:
    """The clusters of one well and the size class each belongs to, judged for all classes together.

    `plate[k]` is None or {"gate": plate oval, "ref": plate position (x, y), "cov": plate covariance of the cluster};
    `bands[k]` lists the plate bands of class k; `expected[k]` its number of analytes. The search uses every bead-like
    event (classification above the debris), anywhere on the scatter plot and whatever its band.
    """
    x, y, c = d["fsc"].astype(np.float64), d["ssc"].astype(np.float64), d["cls"].astype(np.float64)
    sel = c >= threshold
    peaks = bead_clusters(x, y, sel)
    refs, widths = _plate_view(plate)
    fracs = _band_fracs(c, peaks, bands)
    ja = joint_assign(peaks, refs, widths, expected, fracs)
    logc = []
    for k, p in enumerate(ja["assign"]):
        if p is None:
            logc.append(np.empty(0))
        else:
            v = c[peaks[p]["idx"]]
            logc.append(np.log10(v[v > 0]))
    cs = class_shift(logc, bands)
    t = d.get("t")
    ja["moved"] = _moved(None if t is None else np.asarray(t), peaks, ja["assign"], ja["alternatives"])
    ja["peaks"] = peaks
    ja["refs"] = refs
    ja["class_shift"] = cs
    ja["positions"] = [None if p is None else [10 ** peaks[p]["lx"], 10 ** peaks[p]["ly"]] for p in ja["assign"]]
    ja["sel"] = sel
    return ja


def fit_well_gates(d: dict, threshold: float, plate: list, tightness: float, margin: float, bands: list,
                   expected: list, names: list[str]) -> dict:
    """Ovals for every size class of one well, fitted to the well's own clusters jointly.

    The clusters are assigned to the size classes with `joint_assign`, so that the small beads stay nearer the origin
    than the large ones, at the plate's distance and with the plate's relative widths. A class whose cluster is not
    found receives the plate oval at the position the other classes predict, where it holds no beads and so reports no
    signal (never the beads of another class). When the classification of the well is shifted against the plate, the
    shifted bands are proposed together with the ovals.

    Returns {"ovals": [Ellipse or None per class], "found": [bool], "positions", "band_shift": decades or None,
    "message": plain text, "refuse": plain text when no fit keeps the geometry (then the ovals are None)}.
    """
    K = len(plate)
    out = {"ovals": [None] * K, "found": [False] * K, "positions": [None] * K, "band_shift": None, "message": "", "refuse": ""}
    x, y = d["fsc"].astype(np.float64), d["ssc"].astype(np.float64)
    ja = well_clusters(d, threshold, plate, bands, expected)
    peaks, refs = ja["peaks"], ja["refs"]
    sel = ja["sel"]
    if not peaks or ja["n_found"] == 0:
        out["refuse"] = "No compact cluster of beads was found in this well; draw the ovals by hand if the beads are visible."
        return out
    if ja["conflict"]:
        out["refuse"] = ("The bead clusters of this well do not keep the distance between the size classes that the plate shows, "
                         "so they cannot be told apart safely. Draw the ovals by hand.")
        return out
    if ja["ambiguous"]:
        p = next(q for q in ja["assign"] if q is not None)
        out["refuse"] = (f"Only one bead cluster was found (near forward scatter {10 ** peaks[p]['lx']:,.0f} and side scatter "
                         f"{10 ** peaks[p]['ly']:,.0f}); neither its position nor its classification shows which size class it is. "
                         "Draw the oval by hand.")
        return out
    parts = []
    found = [k for k, p in enumerate(ja["assign"]) if p is not None]
    for k, p in enumerate(ja["assign"]):
        if plate[k] is None:
            continue
        pg, ref = plate[k]["gate"], plate[k]["ref"]
        if p is not None:
            e, _outlined = _outline(x, y, sel, peaks[p], tightness, margin, pg, ref)
            out["ovals"][k] = e
            out["found"][k] = True
            out["positions"][k] = [10 ** peaks[p]["lx"], 10 ** peaks[p]["ly"]]
            parts.append(f"the oval of size class {names[k]} holds the cluster near forward scatter {10 ** peaks[p]['lx']:,.0f} "
                         f"and side scatter {10 ** peaks[p]['ly']:,.0f}")
        else:
            j = found[0]
            q = ja["assign"][j]
            plx = peaks[q]["lx"] - (refs[j][0] - refs[k][0])
            ply = peaks[q]["ly"] - (refs[j][1] - refs[k][1])
            fx, fy = 10 ** (plx - refs[k][0]), 10 ** (ply - refs[k][1])
            off = np.array([pg.cx - ref[0], pg.cy - ref[1]])
            out["ovals"][k] = Ellipse(10 ** plx + off[0] * fx, 10 ** ply + off[1] * fy, pg.rx * fx, pg.ry * fy, pg.angle)
            parts.append(f"no cluster of size class {names[k]} was found, so its oval was placed where the plate's distance from size "
                         f"class {names[j]} predicts it; it holds no beads and reports no signal")
    ov = [e for e in out["ovals"] if e is not None]
    for i in range(len(ov)):
        for j in range(i + 1, len(ov)):
            if overlaps(ov[i], ov[j]):
                out["ovals"] = [None] * K
                out["refuse"] = ("The ovals fitted to the clusters of this well would overlap each other. Draw the ovals by hand "
                                 "around the beads instead.")
                return out
    msg = "; ".join(parts)
    msg = msg[:1].upper() + msg[1:] + "."
    mv = ja["moved"]
    if mv:
        where = positions_text(mv["other"], names)
        if mv["in_time"]:
            msg += (f" The beads moved during the acquisition: {100 * (1 - mv['share_here']):.0f}% of them were acquired "
                    f"{'earlier' if mv['earlier'] else 'later'} at a second position ({where}); the ovals hold the position with "
                    f"{'more' if mv['share_here'] >= 0.5 else 'fewer'} beads.")
        else:
            msg += (f" {100 * (1 - mv['share_here']):.0f}% of the beads lie at a second position ({where}); "
                    "the ovals hold the position with more beads.")
    cs = ja["class_shift"]
    if cs["inside"] is not None and abs(cs["shift"]) >= 0.02 and cs["inside"] - (cs["inside_plate"] or 0) >= 0.15:
        out["band_shift"] = cs["shift"]
        msg += (f" The classification signal of this well reads {100 * (10 ** cs['shift'] - 1):+.0f}% against the plate, so "
                f"{100 * (cs['inside_plate'] or 0):.0f}% of its beads lie inside the plate's identity bands; bands moved by the "
                f"same amount would hold {100 * cs['inside']:.0f}%.")
    out["message"] = msg
    out["joint"] = ja
    return out


DYE_FOREIGN = 0.10   # maximum fraction of events attributable to other bead peaks
DYE_MEDIAN = 0.10    # maximum relative change in the median reporter signal
DYE_LOSS = 0.05      # excess loss relative to the usual share outside this band
DYE_MIN_SHIFT = 0.01  # decades; smaller common shifts are within the variation between wells
PEAK_SD = 0.025      # spread of a classification peak (log10) when the plate did not measure it


def _fit_dye_ladder(cen, pos, heights, tol):
    """Fit offset at the centre of the ladder and slope together, allowing missing and extra peaks.

    A peak and a centre propose a translation. Every ordered pair also proposes an affine
    map. Score each centre once and each peak once so a bright neighbour cannot stand in
    for an entire ladder. Refine on reciprocal nearest neighbours only.
    """
    x = cen - cen.mean()
    offsets = pos[:, None] - cen
    shifts = np.r_[0., offsets.ravel()]
    slopes = np.ones_like(shifts)
    if len(cen) > 1 and len(pos) > 1:
        i, j = np.triu_indices(len(cen), 1)
        a, b = np.triu_indices(len(pos), 1)
        scale = (pos[b] - pos[a])[:, None] / (cen[j] - cen[i])
        delta = offsets[a[:, None], i] - (scale - 1) * x[i]
        valid = (scale >= .8) & (scale <= 1.25)
        shifts = np.r_[shifts, delta[valid]]
        slopes = np.r_[slopes, scale[valid]]
    ok = np.abs(shifts) <= .3
    shifts, slopes = shifts[ok], slopes[ok]
    pred = cen + shifts[:, None] + (slopes[:, None] - 1) * x
    dist = np.abs(pos[None, :, None] - pred[:, None, :])
    score = np.exp(-.5 * (dist.min(axis=1) / tol)**2).sum(axis=1)
    score += np.exp(-.5 * (dist.min(axis=2) / tol)**2) @ np.sqrt(heights / heights.max())
    best = np.argmax(score - .25 * np.abs(slopes - 1) - .2 * np.abs(shifts))
    d = dist[best]
    k = d.argmin(axis=1)
    paired = (d.argmin(axis=0)[k] == np.arange(len(pos))) & (d.min(axis=1) <= 2 * tol)
    shift, stretch = shifts[best], slopes[best]
    if paired.sum() >= 2:
        xx, yy = x[k[paired]], pos[paired] - cen[k[paired]]
        slope = np.dot(xx - xx.mean(), yy - yy.mean()) / np.sum((xx - xx.mean())**2)
        stretch = np.clip(1 + slope, .8, 1.25)
        shift = np.mean(yy - (stretch - 1) * xx)
    return float(shift), float(stretch), cen + shift + (stretch - 1) * x


def _residuals(v, centers):
    # Include events in the gaps and beyond both ends. Limit the leverage of debris.
    j = np.searchsorted((centers[1:] + centers[:-1]) / 2, v)
    return j, np.clip(v - centers[j], -.09, .09)


def _dye_reference(bands, wells):
    """Plate edges, RMS distance, signed bias and usual fraction outside each band.

    The first four entries also occur in sessions saved before loss was measured.
    """
    ids = sorted(bands, key=lambda b: bands[b]["center"])
    centers = np.array([bands[b]["center"] for b in ids])
    edges = np.log10([[bands[b]["lo"], bands[b]["hi"]] for b in ids])
    moments, means, losses, shares = [], [], [], []
    for v in wells:
        v = v[np.isfinite(v)]
        j, r = _residuals(v, centers)
        n = np.bincount(j, minlength=len(ids))
        shares.append(n / max(1, len(v)))
        denom = np.where(n >= 20, n, np.nan)
        outside = (v < edges[j, 0]) | (v >= edges[j, 1])
        losses.append(np.bincount(j, outside, minlength=len(ids)) / denom)
        means.append(np.bincount(j, r, minlength=len(ids)) / denom)
        moments.append(np.bincount(j, r*r, minlength=len(ids)) / denom)
    out = {}
    for b, samples, offsets, loss, share in zip(ids, np.asarray(moments).T, np.asarray(means).T, np.asarray(losses).T,
                                                np.median(shares, axis=0)):
        valid = samples[np.isfinite(samples)]
        typical = float(np.nanmedian(loss)) if len(valid) else 0.
        out[b] = [bands[b]["lo"], bands[b]["hi"], float(np.sqrt(np.median(valid))) if len(valid) else PEAK_SD,
                  float(np.nanmedian(offsets)) if len(valid) else 0., typical if bands[b]["found"] else None, float(share)]
    return out


def _dye_consistency(v, centers, scale, bias):
    """Test the pooled well and contiguous slices against the same reference.

    Subdivide by event index, preserving acquisition order within each size class.
    Compare both the occupancy (a shift of a whole band can leave small residuals)
    and the signed residuals. Check second moments separately for broadening.
    """
    k = len(centers)
    j, r = _residuals(v, centers)
    z = r / scale[j]
    slices = min(4, max(2, len(v) // 20))
    index = j + k * (np.arange(len(v)) * slices // len(v))
    def totals(weights):
        return np.bincount(index, weights, minlength=k*slices).reshape(slices, k)
    n, first, second = totals(None), totals(z), totals(z*z)
    count = n.sum(axis=0)
    share = n.sum(axis=1, keepdims=True) / len(v)
    expected = share * count
    # Six standard errors protect the many simultaneous slice comparisons.
    varied = np.any(abs(n - expected) > 6 * np.sqrt(expected * (1-share) * (1-count/len(v))) + 2)
    fraction = n / np.maximum(count, 1)
    spread = np.maximum(1., second.sum(axis=0) / np.maximum(count, 1))
    varied |= np.any(abs(first - fraction * first.sum(axis=0)) > 6 * np.sqrt(spread*n*(1-fraction)) + 2)
    # A common change may be visible across the ladder before it is clear at any one peak.
    varied |= np.any(abs(first.sum(axis=1) - share[:, 0] * first.sum()) >
                     6 * np.sqrt(np.maximum(second.sum(), len(v)) * share[:, 0] * (1-share[:, 0])))
    def wide(q, m, margin):
        return np.sqrt(q) > 1.12*np.sqrt(m) + margin
    broad = (wide(second.sum(), len(v), 3.6) or np.any(wide(second.sum(axis=0), count, 4.0))
             or np.any(wide(second.sum(axis=1), n.sum(axis=1), 4.1)) or np.any(wide(second, n, 4.5)))
    # Asymmetric crowding can bias the nearest-centre residual even on the
    # plate. Compare to its conditional mean, not to an isolated Gaussian.
    shifted = np.any(abs(first.sum(axis=0) - count * bias / scale) > .24 * count + 5 * np.sqrt(count))
    return bool(varied), bool(broad), bool(shifted)


def _well_ladder(v, cen, tol):
    """Map the plate peaks to one acquisition or slice, before cutting any bands."""
    pk = classification_peaks([v], close=np.any(np.diff(cen) < .1))
    pos, hts = pk["positions"], pk["heights"]
    if not len(pos):
        return 0., 1., cen, 0
    # Limit the pair search on an unstructured channel.
    strong = np.argsort(hts)[-min(16, len(cen) + 3):]
    strong = np.sort(strong[hts[strong] >= .08 * hts.max()])
    shift, stretch, pred = _fit_dye_ladder(cen, pos[strong], hts[strong], tol)
    return shift, stretch, pred, len(strong)


def _peak_weights(v, pred, prior, group, refine):
    """Estimate event membership before cutting the bands.

    Each row of pred is one fitted ladder (pooled or time slice). Use the
    nearest peak for initial counts and moments. Shrink sparse estimates
    towards the pooled ladder, then share the events by Gaussian likelihood.
    Ignore isolated points beyond four widths of every peak.
    """
    rows, k = pred.shape
    idx = np.zeros(len(v), dtype=int)
    for r, centers in enumerate(pred):
        sel = group == r
        idx[sel] = r*k + np.searchsorted((centers[1:] + centers[:-1]) / 2, v[sel])
    delta = v - pred.ravel()[idx]
    near = abs(delta) <= .18

    def totals(w=None):
        return np.bincount(idx[near], w, minlength=rows*k).reshape(rows, k)

    n = totals().astype(float)
    first, second = totals(delta[near]), totals(delta[near]**2)
    # Nearest-centre bins truncate overlapping peaks. Re-estimate the
    # moments with soft membership to recover the tails at these boundaries.
    for step in range(refine + 1):
        offset = first / (n + 10)
        width = np.sqrt(np.maximum(.006**2, (second + 10 * prior**2) / (n + 10) - offset**2))
        mu = pred + offset
        z = (v[:, None] - mu[group]) / width[group]
        prob = (n / width)[group] * np.exp(-.5 * z**2)
        prob[abs(z) > 4] = 0.
        prob /= np.maximum(prob.sum(axis=1, keepdims=True), 1e-30)
        if step < refine:
            for r, center in enumerate(pred):
                sel = group == r
                d = v[sel, None] - center
                w = prob[sel]
                n[r] = w.sum(axis=0)
                first[r] = (w * d).sum(axis=0)
                second[r] = (w * d**2).sum(axis=0)
    return prob, mu, width


def _median_change(values, weights):
    """Relative change in the observed median versus weighting by own-peak membership."""
    ok = np.isfinite(values)
    values, weights = values[ok], weights[ok]
    if weights.sum() < 5:
        return np.nan
    order = np.argsort(values)
    order = order[weights[order] > 0]
    w = weights[order]
    own = np.interp(.5 * w.sum(), np.cumsum(w) - .5 * w, values[order])
    return float(abs(np.median(values) - own) / max(abs(own), 1e-12))


def _band_mixing(v, edges, prob, reporter):
    """Rows are actual bands, columns are peaks of origin. Gaps are losses, never foreign events."""
    k = len(edges)
    band = np.searchsorted(edges.ravel(), v, side="right")
    mass = np.zeros((k, k))
    counts = np.zeros(k)
    effect = np.zeros(k) if reporter is not None else np.full(k, np.nan)
    for i in range(k):
        sel = band == 2*i + 1
        counts[i] = sel.sum()
        if counts[i]:
            weights = prob[sel]
            mass[i] = weights.sum(axis=0)
            if reporter is not None and mass[i].sum() - mass[i, i] >= 1:
                effect[i] = _median_change(reporter[sel], weights[:, i])
    total = prob.sum(axis=0)
    loss = np.where(total >= 5, 1 - mass.diagonal() / np.maximum(total, 1.), 0.)
    own = mass.diagonal().copy()
    np.fill_diagonal(mass, 0.)
    foreign = mass.sum(axis=1) / np.maximum(counts, 1)
    return foreign, effect, loss, mass, own, counts


def _pulse_train(elapsed, gain):
    """Find a recurring interval of support for the displacement fitted to the pooled data."""
    best, selected = 18., None
    for cycles in range(3, 33):
        t = elapsed * cycles
        phase = t % 1
        order = np.argsort(phase)
        # Cut at the least supportive phase so a pulse spanning zero can
        # stay together. Do not split simultaneous events at an endpoint.
        cut = np.searchsorted(phase[order], phase[gain.argmin()])
        order = np.roll(order, -cut)
        total = np.r_[0., gain[order].cumsum()]
        boundaries = np.r_[0, np.flatnonzero(np.diff(phase[order])) + 1, len(t)]
        total = total[boundaries]
        scores = total - np.minimum.accumulate(total)
        end = scores.argmax()
        if scores[end] <= best:
            continue
        start = total[:end].argmin()
        events = order[boundaries[start]:boundaries[end]]
        if (4 <= len(events) <= len(t) - 4 and
                len(np.unique(np.floor(t[events[gain[events] > 0]]))) >= 3):
            best, selected = scores[end], events
    return selected


def _transient_weights(v, centers, scale, prior, mu, width, pooled, elapsed=None, *, periodic_only=False):
    """Compare a second position of the plate ladder with a single, possibly broad, well ladder.

    A step has an unknown start and end. The largest cumulative log likelihood
    gain over a preceding minimum finds both without a time bin. For scattered
    pulses, fit the mixture over the whole acquisition instead. Both comparisons
    use the uncut events, including beads that moved beyond the outer peaks.
    """
    # Evaluate a translated density by lookup. Limits on offset and grid size
    # keep the cost bounded even with outliers and very large files.
    step = .005
    grid = np.arange(centers[0] - .7, centers[-1] + .71, step)
    pos = np.clip(np.rint((v - grid[0]) / step).astype(int), 60, len(grid) - 61)
    def density(x, m, sd, weights):
        z = (x[:, None] - m) / sd
        return np.exp(-.5 * np.minimum(z*z, 50)) * (weights / sd)
    # Noise floor limits the influence of a single isolated event.
    floor = .0003
    table = density(grid, centers, scale, prior).sum(axis=1) + floor
    single = density(grid, mu, width, pooled.mean(axis=0)).sum(axis=1) + floor
    offsets = np.r_[np.arange(-60, -6, 2), np.arange(8, 61, 2)]
    bins, counts = np.unique(pos, return_counts=True)
    original = table[bins]
    moved = table[bins - offsets[:, None]]
    base = np.log(single[bins]) @ counts
    def fit_mixture(stationary, translated, fractions):
        result = (-np.inf, 0., 0)
        for q in fractions:
            gain = np.log((1-q)*stationary + q*translated) @ counts - base
            idx = gain.argmax()
            if gain[idx] > result[0]:
                result = gain[idx], q, offsets[idx]
        return result

    def joint_gain(ratio, null_gain, q):
        # Nearby events in a pulse train share a position. Use overlapping
        # triples for this test but count each observation just once.
        triple = ratio[..., :-2] + ratio[..., 1:-1] + ratio[..., 2:]
        return np.log1p(q*np.expm1(triple)).sum(axis=-1)/3 + null_gain

    fitted_scale = scale
    best, fraction, offset = fit_mixture(original, moved, (.04, .12, .25, .45, .7, .9))
    # Pulses shorter than a few events can be diluted by their neighbours.
    # Test the pooled displacement in phase order as well as acquisition order.
    if elapsed is not None and 0 < best < 18 and fraction <= .25:
        gain = np.log(table[pos - offset] / single[pos])
        events = _pulse_train(elapsed, gain)
        if events is not None:
            prob = pooled.copy()
            moved = density(v[events], centers + offset * step, scale, prior)
            prob[events] = moved / np.maximum(moved.sum(axis=1, keepdims=True), 1.e-12)
            yield prob
    if periodic_only:
        return
    # A transient and a change of width can occur in the same well.
    # A single broad peak can otherwise beat two sharply resolved peaks
    # merely because both have wider tails than the plate. Require strong
    # evidence before allowing a common extra width in the alternative.
    if (width > 1.35*scale).any():
        for multiplier in (1.3, 1.5, 1.8, 2.):
            wide = density(grid, centers, scale*multiplier, prior).sum(axis=1) + floor
            alt = fit_mixture(wide[bins], wide[bins-offsets[:, None]], (.12, .25, .35, .5, .6, .7, .85))
            # Test the best displaced ladder at this width in acquisition
            # order too. A broad mixture can look unimodal after pooling.
            gain, q, shift = alt
            ratio = np.log(wide[pos-shift] / wide[pos])
            joint = joint_gain(ratio, np.log(wide[bins]) @ counts - base, q)
            alt = max(gain, joint), q, shift
            if alt[0] > max(18., best):
                best, fraction, offset = alt
                fitted_scale = scale * multiplier
    # An interval can be compelling even when the two positions are
    # indistinguishable after pooling (e.g. exactly one rung apart).
    run, run_score = None, 18.
    # When the bulk of the acquisition shifted, the shorter interval
    # may be at the original plate position, even after recentring.
    if np.any(abs(mu - centers) >= .03):
        offsets = np.append(offsets, 0)
    # Bound scratch space without truncating the acquisition.
    batch = max(1, 1_000_000 // len(v))
    for start in range(0, len(offsets), batch):
        shifts = offsets[start:start+batch]
        gain = np.log(table[pos - shifts[:, None]] / single[pos])
        ratio = gain + np.log(single[pos] / table[pos])
        for q in (.08, .22, .5):
            joint = joint_gain(ratio, np.log(original) @ counts - base, q)
            idx = joint.argmax()
            if joint[idx] > best:
                best, fraction, offset = joint[idx], q, shifts[idx]
                fitted_scale = scale
        np.cumsum(gain, axis=1, out=gain)
        low = np.minimum.accumulate(np.minimum(gain, 0.), axis=1)
        scores = gain - low
        row, last = np.unravel_index(scores.argmax(), scores.shape)
        if scores[row, last] > run_score:
            first = 0 if low[row, last] == 0 else int(gain[row, :last].argmin()) + 1
            if last + 1 - first >= 4 and last + 1 - first <= len(v) - 4:
                run = (first, last + 1)
                run_score, run_offset = scores[row, last], shifts[row]
    if run is not None and run_score > best:
        offset = run_offset
        fitted_scale = scale
    elif best < 7:
        return None
    else:
        run = None
    delta = offset * step
    home = density(v, centers, fitted_scale, prior)
    away = density(v, centers + delta, fitted_scale, prior)
    if run is not None:
        prob = home if offset else pooled.copy()
        prob[slice(*run)] = away[slice(*run)]
    else:
        # Refine the duty fraction, then condition each event on its own
        # classification and on the evidence from its immediate neighbours.
        h, a = home.sum(axis=1) + floor, away.sum(axis=1) + floor
        for _ in range(5):
            fraction = np.mean(fraction*a / ((1-fraction)*h + fraction*a))
        odds = np.clip(np.log(a/h), -6., 6.)
        local = np.convolve(odds, [.35, .65, 0., .65, .35], mode="same")
        ratio = (fraction / max(1-fraction, .001)) * np.exp(local)
        prob = home + ratio[:, None]*away
    yield prob / np.maximum(prob.sum(axis=1, keepdims=True), 1.e-12)


def _reporter_mixing(v, edges, reporter):
    """A second, resolved reporter population must agree with a neighbouring bead.

    Compare two normal populations in log reporter with one broad peak. Charge
    for their relative frequencies and require both modes to be supported.
    """
    band = np.searchsorted(edges.ravel(), v, side="right")
    inside = (band % 2 == 1) & (reporter > 0)
    index = band[inside] // 2
    x = np.log10(reporter[inside])
    n = np.bincount(index, minlength=len(edges))
    avg = np.bincount(index, x, minlength=len(edges)) / np.maximum(n, 1)
    var = np.bincount(index, (x-avg[index])**2, minlength=len(edges)) / np.maximum(n, 1)
    for i in np.flatnonzero((n >= 20) & (var > .12**2)):
        y = x[index == i]
        # Initialise the smaller component from the neighbouring band, then
        # separate the two modes at their midpoint.
        for j in (i-1, i+1):
            if not 0 <= j < len(n) or n[j] < 10 or var[j] > .18**2 or abs(avg[i]-avg[j]) < .21:
                continue
            own, other = avg[i], avg[j]
            for _ in range(4):
                foreign = abs(y-other) < abs(y-own)
                k = foreign.sum()
                if min(k, len(y)-k) < max(5, .05*len(y)):
                    break
                own, other = y[~foreign].mean(), y[foreign].mean()
            else:
                q = k / len(y)
                residual = y - np.where(foreign, other, own)
                sd = max(.06, np.sqrt(np.mean(residual**2)))
                gain = .5*np.log(var[i]/sd**2) + q*np.log(q) + (1-q)*np.log(1-q)
                if (q <= .5 and sd < .18 and gain*len(y) > 14 and abs(own-other) > 4.5*sd and abs(other-avg[j]) < sd and
                        max(y[foreign].std(), y[~foreign].std()) < 1.6*sd):
                    yield i, j, q, _median_change(10**y, (~foreign).astype(float))
                    break


def well_dye_shift(logc: np.ndarray, bands: dict[str, tuple[float, float]], sd: dict[str, float] | None = None,
                   *, effective=None, reference=None, reporter=None, elapsed=None,
                   foreign_limit=DYE_FOREIGN, median_limit=DYE_MEDIAN) -> dict | None:
    """Check the events entering each actual band against the well's own peaks.

    Plate centres anchor the identities even if a band was edited. A change
    of width, position or occupancy alone cannot establish contamination.
    """
    v = np.asarray(logc, dtype=float)
    valid = np.isfinite(v)
    if reporter is not None:
        reporter = np.asarray(reporter, dtype=float)[valid]
    v = v[valid]
    if len(v) < 20 or not bands:
        return None
    ids = sorted(bands, key=lambda b: bands[b][0])
    cen = np.log10([bands[b] for b in ids]).mean(axis=1)
    edges = np.log10([(effective or bands)[b] for b in ids])
    sds = np.array([float((sd or {}).get(b) or PEAK_SD) for b in ids])
    scale = np.maximum(.012, [reference[b][2] for b in ids] if reference else sds)
    bias = np.array([reference[b][3] for b in ids]) if reference else np.zeros(len(ids))
    varied, broad, shifted = _dye_consistency(v, cen, scale, bias)
    tol = float(np.clip(np.median(sds), .012, .03))
    if reference and not (shifted or varied):
        # Keep a weak or missing peak from moving its well measured neighbours.
        shift, stretch, pred = 0., 1., cen
    else:
        shift, stretch, pred, _ = _well_ladder(v, cen, tol)
    edited = not np.allclose(edges, np.log10([bands[b] for b in ids]), rtol=0, atol=1e-7)
    changed = not reference or varied or broad or shifted or edited
    refine = changed and len(ids) > 1
    pooled, mu, width = _peak_weights(v, pred[None, :], scale, np.zeros(len(v), dtype=int), 3 if refine else 0)
    whole = _band_mixing(v, edges, pooled, reporter)

    # Re-estimate the widths, centres and abundances within each contiguous
    # slice. A step or ramp can move a peak by a whole band. Re-align such
    # slices separately so the moved events retain their original identity.
    slices = min(4, max(2, len(v) // 20))
    group = np.arange(len(v)) * slices // len(v)
    ladders = np.tile(pred, (slices, 1))
    if varied:
        for r in range(slices):
            _, _, local, n = _well_ladder(v[group == r], cen, tol)
            if n >= min(2, len(ids)):
                ladders[r] = local
    sliced, _, _ = _peak_weights(v, ladders, width[0], group, 2 if refine else 0)
    by_time = _band_mixing(v, edges, sliced, reporter)
    # Combine event weights across time, never a maximum of noisy short slices.
    foreign, effect, loss, mass, own, counts = by_time if varied or broad else whole
    foreign, effect, mass = foreign.copy(), effect.copy(), mass.copy()
    transient = False
    if len(ids) > 1 and reference:
        prior = np.array([reference[b][5] if len(reference[b]) > 5 else pooled[:, i].mean()
                          for i, b in enumerate(ids)])
        prior = np.maximum(prior, .01)
        prior /= prior.sum()
        # A departure may consist only of a missing peak for a short run.
        # Test the order of occupancy even if the residual RMS looks normal.
        nearest, residual = _residuals(v, cen)
        # Weight each gap by the frequency of the peak that disappeared.
        # Using the rarest peak's frequency here would hide a run from
        # an abundant bead that lands on a sparse neighbour.
        stride = len(v) + 1
        positions = np.sort(np.r_[nearest*stride + np.arange(len(v)) + 1,
                                  np.arange(len(ids)+1)*stride])
        gaps = np.diff(positions) - 1
        gap_peak = positions[:-1] // stride
        sparse_run = np.any(gaps * -np.log1p(-prior[gap_peak]) > 12)
        check_run = changed or sparse_run or np.sum(abs(residual) > 3.5*scale[nearest]) >= 2
        # One outlier can prompt a search for recurrence, never a run or
        # a mixture on its own.
        if check_run or (elapsed is not None and np.any(abs(v - cen[nearest]) > 4*scale[nearest])):
            timing = np.asarray(elapsed)[valid] if elapsed is not None else None
            for prob in _transient_weights(v, cen+bias, scale, prior, mu[0], width[0], pooled, timing,
                                           periodic_only=not check_run):
                transient = True
                changed = True
                alt = _band_mixing(v, edges, prob, reporter)
                higher = alt[0] > foreign
                foreign = np.maximum(foreign, alt[0])
                effect = np.fmax(effect, alt[1])
                loss = np.maximum(loss, alt[2])
                mass = np.where(higher[:, None], alt[3], mass)
        if reporter is not None:
            for i, j, fraction, change in _reporter_mixing(v, edges, reporter):
                # An ordinary tail from a crowded neighbouring peak can
                # have a very different reporter. Its overlap is assessed
                # on the plate. Require local evidence of movement there.
                if not (transient or varied or shifted or edited):
                    neighbours = range(max(0, i-1), min(len(ids), i+2))
                    # The reporter cannot identify a donor whose own
                    # reference band routinely misses most of its peak.
                    if any(len(reference[b]) > 4 and (reference[b][4] or 0.) >= .5
                           for b in (ids[i], ids[j])):
                        continue
                    if whole[0][i] > .01 or any(
                            abs(cen[i]-cen[k]) < 5 * max(scale[i], scale[k]) for k in neighbours if k != i):
                        continue
                if fraction > foreign[i]:
                    changed = True
                    foreign[i] = fraction
                    mass[i] = 0.
                    mass[i, j] = counts[i]*fraction
                    effect[i] = np.fmax(effect[i], change)
        # Events attributed to a neighbouring band are also missing from
        # their source. The source loss inferred this way is a lower bound:
        # it does not include any events that fell in a gap.
        misplaced = mass.sum(axis=0)
        retained = counts * (1. - foreign)
        loss = np.maximum(loss, misplaced / np.maximum(misplaced + retained, 1.))
    source = mass.argmax(axis=1)
    plausible = foreign.copy()
    # A close pair following its usual plate pattern already has a plate
    # warning. Edits always require checking the new edges, even when the
    # original bands and peaks agreed.
    mixed, lost, look = set(), set(), set()
    shared = {}
    outside = (mu[0] < edges[:, 0]) | (mu[0] >= edges[:, 1])
    if changed:
        for i, b in enumerate(ids):
            typical = reference[b][4] if reference and len(reference[b]) > 4 else 0.
            # A missing plate peak has a separate ladder/count item.
            excess = loss[i] - typical if typical is not None else 0.
            moved = abs(pred[i] - edges[i].mean()) >= DYE_MIN_SHIFT
            if excess >= DYE_LOSS and (moved or varied or transient or edited or excess >= .10):
                lost.add(i)
            # A singleton has no competing identity. Isolated events alone
            # are insufficient evidence even with more than one bead.
            if len(ids) == 1 or mass[i].sum() < 3:
                continue
            if foreign[i] > foreign_limit or effect[i] > median_limit:
                mixed.add(i)
            elif foreign[i] >= .03 and (varied or transient or abs(shift) >= DYE_MIN_SHIFT or edited):
                look.add(i)
            # At a half-step shift neither band may contain a centre. If
            # the same peak spans both, test the alternative ownership of
            # that peak as well. A clear source peak is never held merely
            # because its tail reaches another band.
            j = source[i]
            lo, hi = sorted((i, j))
            if (hi == lo + 1 and outside[i] and outside[j] and own[j] >= 3 and
                    edges[lo, 1] <= mu[0, j] < edges[hi, 0] and
                    mass[i, j] > foreign_limit * counts[i] and own[j] > foreign_limit * counts[j]):
                mixed.add(j)
                shared[ids[j]] = ids[i]
                plausible[j] = max(plausible[j], own[j] / counts[j])

    def values(a):
        return dict(zip(ids, a.tolist()))

    return {"varied": varied, "transient": transient, "broad": broad, "shift": shift, "stretch": stretch, "offsets": values(pred - cen),
            "loss": values(loss), "foreign": values(plausible),
            "effect": {b: float(e) if np.isfinite(e) else None for b, e in zip(ids, effect)},
            "from": {ids[i]: ids[j] for i, j in enumerate(source) if mass[i, j] > 0} | shared,
            "shared": shared, "pooled_foreign": values(whole[0]), "slice_foreign": values(by_time[0]),
            "foreign_limit": foreign_limit, "median_limit": median_limit,
            "uncertain": [ids[i] for i in sorted(mixed)], "review": [ids[i] for i in sorted(mixed | look)],
            "affected": [ids[i] for i in sorted(mixed | look | lost)]}


def check_capture(chk, prior, size, original, bead, bead_index, arrays, bands):
    """Compare the final assignment against the plate on the same well.

    Count changes from recentering a displaced ladder are expected. Separate
    losses due to the oval by applying the new edges inside the plate oval.
    Test exchanges against previously secure bands, not suspected contaminants.
    """
    before = original["bead"]
    rep = arrays.get("rep")
    # A steady displacement can be corrected by moving several bands
    # together. When a donor band is still unresolved, neither it nor a
    # recipient of a material fraction of its events has been cleared.
    unresolved = set(chk["review"])
    transfers = set()
    # Count assignments in one pass, including events entering or leaving
    # the gates (index zero). Each side of an exchange has its own total.
    dim = len(bead_index) + 1
    pairs = (before.astype(np.intp) + 1) * dim + (bead + 1)
    shared = np.bincount(pairs, minlength=dim*dim).reshape(dim, dim)
    previous, current = shared.sum(axis=1), shared.sum(axis=0)
    for donor in chk["loss"]:
        if donor in prior["review"] and donor not in unresolved:
            continue
        i = bead_index[donor] + 1
        for recipient in chk["loss"]:
            if recipient == donor:
                continue
            j = bead_index[recipient] + 1
            if shared[i, j] >= max(3, .10 * min(previous[i], current[j])):
                transfers.update((donor, recipient))
    for b in chk["loss"]:
        idx = bead_index[b]
        lo, hi = bands[b]
        ref = (original["size"] == size) & (arrays["cls"] >= lo) & (arrays["cls"] < hi)
        now = bead == idx
        old = before == idx
        n, expected = int(current[idx+1]), int(ref.sum())
        original_count = int(previous[idx+1])
        secure = b not in prior["review"]
        if secure:
            expected = max(expected, original_count)
            # For a band already losing events the original count is
            # itself low. Estimate its population from the own events and
            # the fraction of its peak inside the band. Do not extrapolate
            # from a nearly empty band.
            retained = 1. - prior["loss"][b]
            if b in prior["affected"] and retained >= .5:
                own = original_count * (1. - prior["foreign"][b])
                expected = max(expected, round(own / retained))
        # If identities were in doubt, loss after refitting cannot by
        # itself establish that the remaining population is the right one.
        loss = chk["loss"][b]
        lost = expected - n >= max(3, .10 * expected)
        moved = b in transfers
        change = 0.
        # The handful of events in an empty oval cannot establish a
        # baseline reporter median for a recovered cluster.
        if rep is not None and original_count >= max(5, .5*n) and n >= 5 and secure:
            m = np.median(rep[old])
            change = float(abs(np.median(rep[now])-m) / max(abs(m), 1.e-12))
        if lost or moved or change > chk["median_limit"] or (loss >= .10 and b in prior["uncertain"]):
            chk.setdefault("capture", {})[b] = dict(plate=expected, count=n, change=change, transferred=bool(moved))
            if b not in chk["affected"]:
                chk["affected"].append(b)
            if b in prior["uncertain"] and b not in chk["uncertain"]:
                chk["uncertain"].append(b)
                if b not in chk["review"]:
                    chk["review"].append(b)


def dye_verdict(chk: dict | None) -> str | None:
    if chk and chk["affected"]:
        return "mixed" if chk["uncertain"] else "look" if chk["review"] else "loss"
    return None


def refit_band(logc: np.ndarray, plate_band: dict) -> tuple[dict, str]:
    """A band centred on one well's own classification peak, with the width of the plate band."""
    c0 = 0.5 * (math.log10(plate_band["lo"]) + math.log10(plate_band["hi"]))
    hw = 0.5 * (math.log10(plate_band["hi"]) - math.log10(plate_band["lo"]))
    v = logc[np.isfinite(logc)]
    sel = np.abs(v - c0) <= 2.5 * hw
    if sel.sum() < 10:
        return dict(plate_band), "Too few events near the plate band to centre it on this well; the plate band is kept."
    v = v[sel]
    # densest point near the plate band
    edges = np.arange(c0 - 2.5 * hw, c0 + 2.5 * hw + 0.005, 0.005)
    h, _ = np.histogram(v, bins=edges)
    hs = gaussian_filter1d(h.astype(float), 3.0)
    p = 0.5 * (edges[:-1] + edges[1:])[int(np.argmax(hs))]
    near = np.abs(v - p) <= hw
    c = float(np.median(v[near])) if near.sum() >= 5 else float(p)
    return {"lo": float(10 ** (c - hw)), "hi": float(10 ** (c + hw))}, ""


# --------------------------------------------------------------------------------------------------
# Applying the gates to one well
# --------------------------------------------------------------------------------------------------
def assign(fsc: np.ndarray, ssc: np.ndarray, cls: np.ndarray, gates: list[Ellipse | None],
           bands: list[tuple[int, int, float, float]]) -> tuple[np.ndarray, np.ndarray, int]:
    """Label every event with its size class (index into `gates`, -1 for none) and its bead (index, -1 for none).

    `bands` lists (bead index, size class index, lower edge, upper edge) in linear units. An event inside two ovals
    belongs to neither, so that no event is ever counted twice; the number of such events is returned.
    """
    n = len(fsc)
    hits = np.zeros(n, dtype=np.int8)
    size = np.full(n, -1, dtype=np.int8)
    for k, g in enumerate(gates):
        if g is None:
            continue
        inside = g.contains(fsc, ssc)
        hits += inside.astype(np.int8)
        size[inside] = k
    both = hits > 1
    size[both] = -1
    overlap = int(both.sum())
    bead = np.full(n, -1, dtype=np.int16)
    c = cls.astype(np.float64)
    for bi, k, lo, hi in bands:
        bead[(size == k) & (c >= lo) & (c < hi)] = bi
    return size, bead, overlap
