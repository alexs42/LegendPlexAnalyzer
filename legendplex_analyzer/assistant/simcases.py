"""Simulated wells and standard curves with known answers, for the model check and for tests.

Everything here is simulated from stated parameters with a seeded random generator, so that a case is the same
on every computer. A case contains the analysis object (in the form of ``GET /analysis``), the events of its
wells, the task it belongs to, and the expected answer, which is never shown to the model.

Gate cases show one well (task ``gates_well``) or the whole plate (task ``gates_sheet``); curve cases show one
standard curve (task ``curve``). Defects are of the kinds listed in ``tasks.FINDING_KINDS``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import least_squares

PANEL = [  # a 13-plex in the usual arrangement: 6 small beads (class A) and 7 large beads (class B)
    ("A4", "A", "IL-1β"), ("A5", "A", "IFN-α2"), ("A6", "A", "IFN-γ"), ("A7", "A", "TNF-α"),
    ("A8", "A", "MCP-1"), ("A10", "A", "IL-6"),
    ("B2", "B", "IL-8"), ("B3", "B", "IL-10"), ("B4", "B", "IL-12p70"), ("B5", "B", "IL-17A"),
    ("B6", "B", "IL-18"), ("B7", "B", "IL-23"), ("B9", "B", "IL-33"),
]
UNIT = "pg/mL"
TOP = 10000.0
STEP = 4.0
SCATTER_CENTRES = {"A": (0.20, 0.15), "B": (0.42, 0.26)}     # as fractions of the instrument range
SCATTER_SD = {"A": (0.018, 0.020), "B": (0.024, 0.028)}


def beads_of(panel=PANEL) -> list[dict]:
    out = []
    for size in ("A", "B"):
        members = [p for p in panel if p[1] == size]
        for rank, (bid, s, analyte) in enumerate(members):
            out.append({"id": bid, "size": s, "analyte": analyte, "rank": rank, "of": len(members), "top": TOP,
                        "unit": UNIT})
    return out


def class_peak(bead: dict) -> float:
    """log10 classification level of a bead: rises steadily with its rank inside its size class."""
    return (3.15 if bead["size"] == "A" else 3.05) + 0.235 * bead["rank"]


# --------------------------------------------------------------------------------------------------------------
# Events of one well
# --------------------------------------------------------------------------------------------------------------
def _cov(sd, angle_deg):
    a = math.radians(angle_deg)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return r @ np.diag(np.square(sd)) @ r.T


def simulate_well(rng, beads, *, scale=2 ** 20, n_per_bead=260, tilt=0.0, debris=350, offset=(0.0, 0.0),
                  rep_levels=None, second_cluster=None, second_reporter=None, sizes=("A", "B"),
                  noise_floor=0.0) -> tuple[dict, dict]:
    """Events of one well and the true cluster of each size class.

    ``offset`` moves the clusters (fraction of the range); ``second_cluster`` = (size, dx, dy, share) adds a
    second scatter cluster of the same beads; ``second_reporter`` = (bead, factor, share) splits the reporter
    signal of one bead into two populations.
    """
    fsc, ssc, cls, rep = [], [], [], []
    truth = {}
    rep_levels = rep_levels or {}
    for size in sizes:
        members = [b for b in beads if b["size"] == size]
        if not members:
            continue
        cx = (SCATTER_CENTRES[size][0] + offset[0]) * scale
        cy = (SCATTER_CENTRES[size][1] + offset[1]) * scale
        sd = (SCATTER_SD[size][0] * scale, SCATTER_SD[size][1] * scale)
        cov = _cov(sd, tilt)
        truth[size] = {"cx": cx, "cy": cy, "sd": sd, "angle": tilt}
        for b in members:
            n = int(n_per_bead)
            xy = rng.multivariate_normal([cx, cy], cov, n)
            if second_cluster and second_cluster[0] == size:
                k = int(n * second_cluster[3])
                xy[:k, 0] += second_cluster[1] * scale
                xy[:k, 1] += second_cluster[2] * scale
            fsc.append(xy[:, 0])
            ssc.append(xy[:, 1])
            cls.append(10 ** rng.normal(class_peak(b), 0.032, n))
            level = rep_levels.get(b["id"], 2.2 + 0.15 * b["rank"])
            r = rng.normal(level, 0.09, n)
            if second_reporter and second_reporter[0] == b["id"]:
                k = int(n * second_reporter[2])
                r[:k] += math.log10(second_reporter[1])
            rep.append(10 ** r)
    if debris:
        fsc.append(rng.gamma(2.0, 0.025 * scale, debris))
        ssc.append(rng.gamma(2.0, 0.02 * scale, debris))
        cls.append(10 ** rng.normal(2.6, 0.35, debris))
        rep.append(10 ** rng.normal(1.7, 0.35, debris))
    ev = {"fsc": np.concatenate(fsc), "ssc": np.concatenate(ssc), "cls": np.concatenate(cls),
          "rep": np.concatenate(rep)}
    if noise_floor:
        ev["fsc"] = ev["fsc"] + rng.normal(0, noise_floor * scale, len(ev["fsc"]))
        ev["ssc"] = ev["ssc"] + rng.normal(0, noise_floor * scale, len(ev["ssc"]))
    return ev, truth


def gate_from_truth(t: dict, k: float = 2.7, shift=(0.0, 0.0), scale_factor=1.0, placement="cluster") -> dict:
    """The oval a careful operator would draw: k standard deviations around the true cluster."""
    sd_major, sd_minor = t["sd"]
    return {"cx": t["cx"] + shift[0], "cy": t["cy"] + shift[1], "rx": k * sd_major * scale_factor,
            "ry": k * sd_minor * scale_factor, "angle": t["angle"], "placement": placement, "shift": [0.0, 0.0]}


def bands_for(beads, half_width=0.085, shifts=None) -> dict:
    """Identity bands around the classification peaks. ``shifts`` maps a bead to (low, high) offsets from its
    peak in log10 units, for a band that does not sit on its peak."""
    shifts = shifts or {}
    out = {}
    for b in beads:
        p = class_peak(b)
        lo, hi = shifts.get(b["id"], (-half_width, half_width))
        out[b["id"]] = [round(10 ** (p + lo), 3), round(10 ** (p + hi), 3)]
    return out


def _inside(g, x, y):
    a = math.radians(g.get("angle") or 0.0)
    dx, dy = x - g["cx"], y - g["cy"]
    u = dx * math.cos(a) + dy * math.sin(a)
    v = -dx * math.sin(a) + dy * math.cos(a)
    return (u / g["rx"]) ** 2 + (v / g["ry"]) ** 2 <= 1.0


def signal_rows(well: str, ev: dict, gates: dict, bands: dict, beads) -> list[list]:
    """Rows of the signal table for one well, computed from the events as the engine reports them."""
    rows = []
    for b in beads:
        g = gates.get(b["size"])
        band = bands.get(b["id"])
        if not g or not band:
            rows.append([well, b["id"], 0, None, None, None, "main_median", None, None, None, None, None, False])
            continue
        sel = _inside(g, ev["fsc"], ev["ssc"]) & (ev["cls"] >= band[0]) & (ev["cls"] <= band[1])
        r = ev["rep"][sel]
        n = int(sel.sum())
        if n == 0:
            rows.append([well, b["id"], 0, None, None, None, "main_median", None, None, None, None, None, False])
            continue
        med_all = float(np.median(r))
        main = r[(r >= med_all / 3.2) & (r <= med_all * 3.2)]
        sig = float(np.median(main)) if len(main) else med_all
        q1, q3 = np.percentile(r, [25, 75])
        cv = float((q3 - q1) / 1.349 / max(sig, 1e-9) * 100)
        minority = float(1 - len(main) / n) * 100
        se = 1.2533 * np.std(main) / math.sqrt(max(len(main), 1)) if len(main) > 1 else 0.0
        rows.append([well, b["id"], n, round(sig, 2), round(sig - 1.96 * se, 2), round(sig + 1.96 * se, 2),
                     "main_median", round(cv, 1), round(minority, 1), 0.0, round(med_all, 2), 0.0, False])
    return rows


SIGNAL_COLUMNS = ["well", "bead", "n", "signal", "lo", "hi", "basis", "cv", "minority", "drift_pct", "median_all",
                  "class_shift_pct", "saturated"]


def well_entry(well, ev, gates, bands, *, kind="sample", name="", group="", dilution=2, level=None, replicate=1):
    in_any = np.zeros(len(ev["fsc"]), dtype=bool)
    for g in gates.values():
        in_any |= _inside(g, ev["fsc"], ev["ssc"])
    return {"well": well, "type": kind, "label": (f"Standard C{level}" if kind == "standard" else name),
            "name": name, "group": group, "dilution": dilution if kind == "sample" else None, "level": level,
            "replicate": replicate, "file": f"{well}.fcs", "n_events": int(len(ev["fsc"])),
            "n_bead_like": int(in_any.sum() * 1.04), "n_in_gates": int(in_any.sum()), "duration_s": 60.0,
            "gates": gates, "bands": bands, "status": "ok"}


# --------------------------------------------------------------------------------------------------------------
# Standard curves
# --------------------------------------------------------------------------------------------------------------
def logistic(x, p):
    a, d, c, b = p[:4]
    g = p[4] if len(p) > 4 else 1.0
    x = np.asarray(x, dtype=float)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        z = np.where(x > 0, (x / c) ** b, 0.0)
        return d + (a - d) / (1.0 + z) ** g


def inverse(y, p):
    a, d, c, b = p[:4]
    g = p[4] if len(p) > 4 else 1.0
    y = np.asarray(y, dtype=float)
    out = np.full(y.shape, np.nan)
    low, high = y <= a, y >= d
    mid = ~low & ~high
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        out[mid] = c * (((a - d) / (y[mid] - d)) ** (1.0 / g) - 1.0) ** (1.0 / b)
    out[low] = 0.0
    out[high] = np.inf
    return out


def fit_logistic(x, y, five=False):
    """Least squares on log10 signal; parameters kept in their natural ranges through a log transformation."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    xpos = x[x > 0]
    a0 = max(np.min(y), 1e-3)
    d0 = np.max(y) * 1.2
    c0 = np.exp(np.mean(np.log(xpos)))

    def unpack(t):
        a = 10 ** t[0]
        p = [a, a * (1 + 10 ** t[1]), 10 ** t[2], 10 ** t[3]]
        if five:
            p.append(10 ** t[4])
        return p

    def resid(t):
        return np.log10(np.clip(logistic(x, unpack(t)), 1e-9, None)) - np.log10(y)

    t0 = [math.log10(a0), math.log10(max(d0 / a0 - 1, 1e-3)), math.log10(c0), 0.0] + ([0.0] if five else [])
    lo = [math.log10(a0) - 1.5, -3, math.log10(xpos.min()) - 2, -1] + ([-1.3] if five else [])
    hi = [math.log10(np.max(y)) + 0.5, 6, math.log10(xpos.max()) + 3, 1] + ([1.3] if five else [])
    t0 = np.clip(t0, np.array(lo) + 1e-6, np.array(hi) - 1e-6)
    r = least_squares(resid, t0, bounds=(lo, hi), x_scale="jac")
    return unpack(r.x), float(np.sum(r.fun ** 2))


@dataclass
class CurveSpec:
    true: tuple = (45.0, 26000.0, 1400.0, 1.05, 1.0)
    cv: float = 0.045
    swap: tuple | None = None          # (well_a, well_b): signals exchanged between two standard wells
    outlier: tuple | None = None       # (well, factor)
    replicates: int = 2
    five: bool = False
    seed: int = 0
    samples: list = field(default_factory=list)


def standard_wells(replicates=2):
    """Standards down columns 1 and 2: top standard (C7) in row A, blank (C0) in row H."""
    out = []
    for r, row in enumerate("ABCDEFGH"):
        level = 7 - r
        for k in range(replicates):
            out.append((f"{row}{k + 1}", level, k + 1))
    return out


def nominal(level: int) -> float:
    return 0.0 if level == 0 else TOP / STEP ** (7 - level)


def simulate_curve(bead: dict, spec: CurveSpec) -> tuple[dict, list[dict], list[list]]:
    """A fitted standard curve object, its standard wells, and signal rows, as the engine would report them."""
    rng = np.random.default_rng(spec.seed)
    wells = standard_wells(spec.replicates)
    true = list(spec.true)
    sig = {}
    for w, level, rep in wells:
        mu = logistic(np.array([nominal(level)]), true)[0]
        sig[w] = float(mu * math.exp(rng.normal(0, spec.cv)))
    if spec.swap:
        a, b = spec.swap
        sig[a], sig[b] = sig[b], sig[a]
    if spec.outlier:
        sig[spec.outlier[0]] *= spec.outlier[1]
    x = np.array([nominal(level) for _, level, _ in wells])
    y = np.array([sig[w] for w, _, _ in wells])
    p4, sse4 = fit_logistic(x, y, five=False)
    p, sse = p4, sse4
    model, reason = "4PL", "The four-parameter curve describes the standards; a fifth parameter did not improve the fit."
    if spec.five:
        p5, sse5 = fit_logistic(x, y, five=True)
        p, sse, model = p5, sse5, "5PL"
        reason = "The five-parameter curve was chosen because the standards are asymmetric about the midpoint."
    fitted = logistic(x, p)
    back = inverse(y, p)
    points = []
    for (w, level, rep), xi, yi, fi, bi in zip(wells, x, y, fitted, back):
        rec = (float(bi) / xi * 100) if xi > 0 and np.isfinite(bi) else None
        points.append({"well": w, "level": level, "nominal": float(xi), "signal": round(float(yi), 2), "used": True,
                       "fitted": round(float(fi), 2), "back": (round(float(bi), 3) if np.isfinite(bi) else None),
                       "recovery": (round(rec, 1) if rec is not None else None),
                       "residual": round(float(math.log10(yi) - math.log10(fi)), 4), "influence_pct": 0.0,
                       "reason": ""})
    # Band from refits to resampled residuals
    res = np.log10(y) - np.log10(fitted)
    gx = np.logspace(math.log10(nominal(1)) - 1.2, math.log10(TOP) + 0.35, 121)
    draws = []
    brng = np.random.default_rng(spec.seed + 1)
    for _ in range(40):
        yb = fitted * 10 ** brng.choice(res, len(res), replace=True)
        try:
            pb, _ = fit_logistic(x, yb, five=spec.five)
            draws.append(logistic(gx, pb))
        except (ValueError, FloatingPointError):
            continue
    draws = np.array(draws)
    gy = logistic(gx, p)
    lo = np.percentile(draws, 2.5, axis=0) if len(draws) else gy
    hi = np.percentile(draws, 97.5, axis=0) if len(draws) else gy
    blanks = y[x == 0]
    blank_mean = float(np.mean(blanks))
    blank_sd = max(float(np.std(blanks, ddof=1)) if len(blanks) > 1 else 0.0, 0.05 * blank_mean)
    lod_signal = blank_mean + 3 * blank_sd
    lod = float(inverse(np.array([lod_signal]), p)[0])
    levels = []
    passing = []
    for level in range(1, 8):
        recs = [pt["recovery"] for pt in points if pt["level"] == level and pt["recovery"] is not None]
        sigs = [pt["signal"] for pt in points if pt["level"] == level]
        cv = float(np.std(sigs, ddof=1) / np.mean(sigs) * 100) if len(sigs) > 1 else None
        ok = bool(recs) and all(75 <= r <= 125 for r in recs) and (cv is None or cv <= 20)
        levels.append({"level": level, "nominal": nominal(level), "recovery": recs, "cv": cv, "passes": ok})
        passing.append(ok)
    lloq = uloq = None
    for i, ok in enumerate(passing):
        if ok and lloq is None:
            lloq = nominal(i + 1)
        if ok:
            uloq = nominal(i + 1)
    curve = {"bead": bead["id"], "set": "1", "model": model, "reason": reason,
             "params": {"a": p[0], "d": p[1], "c": p[2], "b": p[3], "g": p[4] if len(p) > 4 else 1.0},
             "points": points,
             "grid": {"x": gx.tolist(), "y": gy.tolist(), "lo": lo.tolist(), "hi": hi.tolist()},
             "limits": {"blank_signal": blank_mean, "lob_signal": blank_mean + 1.645 * blank_sd,
                        "lod_signal": lod_signal, "lod": lod if np.isfinite(lod) else None, "lloq": lloq,
                        "uloq": uloq},
             "levels": levels, "models": {"4PL": {"sse": sse4, "aicc": None}}, "with_all_points": None,
             "quality": "good", "message": ""}
    sig_rows = [[pt["well"], bead["id"], 300, pt["signal"], None, None, "main_median", 18.0, 2.0, 0.0,
                 pt["signal"], 0.0, False] for pt in points]
    return curve, [{"well": w, "level": level, "replicate": rep} for w, level, rep in wells], sig_rows
