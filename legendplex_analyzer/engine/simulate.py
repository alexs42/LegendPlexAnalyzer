"""Simulated plates with known truth, for demonstration and testing.

A simulated plate is written as one FCS file per well, together with its plate map (`layout.csv`) and panel
(`panel.yaml`). Each well holds single beads of every analyte in two scatter clusters (small beads A, large beads
B) with correlated, elliptical scatter; classification levels that rise with the bead number; a reporter signal
that follows a four- or five-parameter logistic curve of the analyte concentration, with bead-to-bead and
well-to-well variation; aggregates of two beads; and debris. Instrument profiles cover logarithmic amplification
(four decades in 1,024 channels) and linear ranges of 2^18 (with negative values), 2^20, 2^22 and 2^24.

Defects can be injected: a displaced scatter cluster, a well whose clusters moved (as a whole, with a few beads left at
the plate position, or during the acquisition, the earlier beads at the plate position and the later ones elsewhere),
few beads, a second reporter population, a standard well pipetted with another level (by default two steps away) or with
a wrong volume, two exchanged standard wells, drift of the reporter during acquisition, a classification level shifted
by a stated factor (by default 1.10), detector saturation, carry-over of beads from the well
acquired before, a step change of the scatter position from one well onward, aggregates inside the gate, and
interference by the sample matrix at the lower dilution. Everything is deterministic for a given seed. All names of donors
and groups are fictitious.
"""
from __future__ import annotations

import copy
import math
import tempfile
from pathlib import Path

import numpy as np

from . import fcs as _fcs, panels as _panels, plate as _plate

INSTRUMENTS: dict[str, dict] = {
    "log4": {"label": "Logarithmic amplifiers: four decades recorded in 1,024 channels", "datatype": "I", "range": 1e4,
             "channels": ["FSC-H", "SSC-H", "FL1-H", "FL2-H", "FL3-H", "FL4-H", "Time"], "stains": {},
             "roles": {"fsc": "FSC-H", "ssc": "SSC-H", "rep": "FL2-H", "cls": "FL4-H", "t": "Time"},
             "scatter_a": (560.0, 200.0), "cls_l0": 0.95, "rep_gain_log10": -1.25, "noise": 0.0, "scatter_noise": 0.0},
    "lin18": {"label": "Linear, 18 bits (up to 262,144), with negative values", "datatype": "F", "range": 2.0 ** 18,
              "channels": ["FSC-A", "FSC-H", "SSC-A", "FITC-A", "PE-A", "PerCP-Cy5.5-A", "APC-A", "APC-H", "Time"], "stains": {},
              "roles": {"fsc": "FSC-A", "ssc": "SSC-A", "rep": "PE-A", "cls": "APC-A", "t": "Time", "cls_h": "APC-H", "fsc_h": "FSC-H"},
              "scatter_a": (0.26 * 2 ** 18, 0.085 * 2 ** 18), "cls_l0": 2.44, "rep_gain_log10": 0.0, "noise": 28.0, "scatter_noise": 120.0},
    "lin20": {"label": "Linear, 20 bits (up to 1,048,576)", "datatype": "F", "range": 2.0 ** 20,
              "channels": ["FSC-A", "SSC-A", "BL1-A", "YL1-A", "RL1-A", "RL1-H", "Time"], "stains": {},
              "roles": {"fsc": "FSC-A", "ssc": "SSC-A", "rep": "YL1-A", "cls": "RL1-A", "t": "Time", "cls_h": "RL1-H"},
              "scatter_a": (0.26 * 2 ** 20, 0.085 * 2 ** 20), "cls_l0": 2.64, "rep_gain_log10": 0.0, "noise": 0.0, "scatter_noise": 0.0},
    "lin22": {"label": "Linear, 22 bits (up to 4,194,304)", "datatype": "F", "range": 2.0 ** 22,
              "channels": ["FSC-A", "SSC-A", "B525-A", "B585-A", "R660-A", "R712-A", "Time"],
              "stains": {"B525-A": "FITC", "B585-A": "PE", "R660-A": "APC", "R712-A": "APC-R700"},
              "roles": {"fsc": "FSC-A", "ssc": "SSC-A", "rep": "B585-A", "cls": "R660-A", "t": "Time"},
              "scatter_a": (0.24 * 2 ** 22, 0.09 * 2 ** 22), "cls_l0": 3.24, "rep_gain_log10": 0.60, "noise": 0.0, "scatter_noise": 0.0},
    "lin24": {"label": "Linear, 24 bits (up to 16,777,216)", "datatype": "F", "range": 2.0 ** 24,
              "channels": ["FSC-A", "SSC-A", "FL1-A", "FL2-A", "FL3-A", "FL4-A", "Time"],
              "stains": {"FL1-A": "FITC", "FL2-A": "PE", "FL3-A": "PerCP", "FL4-A": "APC"},
              "roles": {"fsc": "FSC-A", "ssc": "SSC-A", "rep": "FL2-A", "cls": "FL4-A", "t": "Time"},
              "scatter_a": (0.27 * 2 ** 24, 0.08 * 2 ** 24), "cls_l0": 3.84, "rep_gain_log10": 1.20, "noise": 0.0, "scatter_noise": 0.0},
}

# Concentrations in the undiluted samples (pg/mL): median over donors for unstimulated and stimulated cultures.
_DEMO_CONC = {
    "IL-2": (3, 15), "IL-4": (1, 3), "IL-5": (2, 5), "IL-13": (4, 20), "IL-6": (40, 40000), "IL-10": (10, 1500),
    "IFN-γ": (8, 300), "TNF": (15, 8000), "IL-1β": (5, 3000), "CXCL8 (IL-8)": (800, 150000), "CCL2 (MCP-1)": (2000, 30000),
    "IL-12p70": (2, 60), "IL-17A": (2, 10),
}

DEMO_DESIGN: dict = {
    "name": "Demonstration plate (simulated)",
    "panel": _panels.demo_panel(),
    "standards": "cols12-side-blank-top",
    "donors": [f"Donor {i:02d}" for i in range(1, 11)],
    "groups": ["Unstimulated", "LPS"],
    "dilutions": [2, 20],
    "replicates": 2,
    "concentrations": {a: {"Unstimulated": u, "LPS": s} for a, (u, s) in _DEMO_CONC.items()},
    "donor_sd_log10": 0.35,
    "beads_per_analyte": (250, 600),
    "doublet_fraction": 0.06,
    "debris_fraction": 0.08,
    "defects": [
        {"kind": "displaced", "well": "F7"},
        {"kind": "std_order", "well": "D2", "steps": 1},
        {"kind": "few_beads", "well": "B10"},
        {"kind": "second_population", "well": "G4"},
    ],
}

# A single-analyte kit: one bead of the large size class. Its code is one the reference ladder knows, but a plate of one
# bead shows a single classification peak, from which no code can be told.
SINGLE_DESIGN: dict = {
    "name": "Single-analyte plate (simulated)",
    "panel": _panels.validate({
        "name": "Single analyte, IL-6 (simulated)", "unit": "pg/mL",
        "source": "Simulated by LegendPlex Analyzer for demonstration; not a commercial kit.", "top_confirmed": True,
        "standards": {"levels": 8, "step": 4}, "beads": [{"id": "B4", "size": "B", "analyte": "IL-6", "top": 10000}]}),
    "standards": "cols12-side-blank-top",
    "donors": [f"Donor {i:02d}" for i in range(1, 11)],
    "groups": ["Unstimulated", "LPS"],
    "dilutions": [2, 20],
    "replicates": 2,
    "concentrations": {"IL-6": {"Unstimulated": 40, "LPS": 40000}},
    "donor_sd_log10": 0.35,
    "beads_per_analyte": (600, 1200),
    "doublet_fraction": 0.06,
    "debris_fraction": 0.08,
    "defects": [],
}

# A custom mix of four beads chosen by the laboratory: one small bead and three large beads with a gap in the codes.
MIX4_DESIGN: dict = {
    "name": "Custom mix of four beads (simulated)",
    "panel": _panels.validate({
        "name": "Custom mix of four (simulated)", "unit": "pg/mL",
        "source": "Simulated by LegendPlex Analyzer for demonstration; not a commercial kit.", "top_confirmed": True,
        "standards": {"levels": 8, "step": 4},
        "beads": [{"id": "A5", "size": "A", "analyte": "IL-4", "top": 5000},
                  {"id": "B3", "size": "B", "analyte": "TNF", "top": 10000},
                  {"id": "B4", "size": "B", "analyte": "IL-1β", "top": 10000},
                  {"id": "B7", "size": "B", "analyte": "IL-12p70", "top": 5000}]}),
    "standards": "cols12-side-blank-top",
    "donors": [f"Donor {i:02d}" for i in range(1, 11)],
    "groups": ["Unstimulated", "LPS"],
    "dilutions": [2, 20],
    "replicates": 2,
    "concentrations": {a: {"Unstimulated": u, "LPS": v} for a, (u, v) in _DEMO_CONC.items()},
    "donor_sd_log10": 0.35,
    "beads_per_analyte": (300, 700),
    "doublet_fraction": 0.06,
    "debris_fraction": 0.08,
    "defects": [],
}

DESIGNS: dict[str, dict] = {"demo": DEMO_DESIGN, "single": SINGLE_DESIGN, "mix4": MIX4_DESIGN}

TIGHTNESS, MARGIN = 0.20, 1.05


def _curves(panel: dict, rng: np.random.Generator) -> dict[str, np.ndarray]:
    """True standard curve of every analyte, in units of the 20-bit profile: (a, d, c, b, g)."""
    out = {}
    five = {i for i in rng.choice(len(panel["beads"]), min(3, len(panel["beads"])), replace=False)}
    for i, b in enumerate(panel["beads"]):
        top = b.get("top") or 10000.0
        a = 10 ** rng.uniform(1.95, 2.35)
        d = 10 ** rng.uniform(4.65, 5.1)
        c = top * 10 ** rng.uniform(-1.2, -0.35)
        bb = rng.uniform(0.9, 1.25)
        g = float(rng.choice([0.75, 1.35, 0.85])) if i in five else 1.0
        out[b["id"]] = np.array([a, d, c, bb, g])
    return out


def _f(x, p):
    a, d, c, b, g = p
    x = np.asarray(x, dtype=float)
    z = np.where(x > 0, (np.maximum(x, 1e-300) / c) ** b, 0.0)
    return d + (a - d) / (1 + z) ** g


def _layout(design: dict) -> dict[str, dict]:
    levels = design["panel"]["standards"]["levels"]
    wells = _plate.preset_wells(design["standards"], levels)
    free = [w for w in _plate.WELLS if w not in wells]
    k = 0
    reps = int(design["replicates"])
    for donor in design["donors"]:
        for group in design["groups"]:
            for dil in design["dilutions"]:
                for _r in range(reps):
                    if k >= len(free):
                        break
                    wells[free[k]] = _plate.normalise_entry({"type": "sample", "name": donor, "group": group, "dilution": dil})
                    k += 1
    return _plate.number_replicates(wells)


def _elongated(wrng, mu, cov, n, aspect: float, gradient: float) -> np.ndarray:
    """Scatter of a cluster stretched along its long axis by `aspect`, whose density falls along that axis (`gradient`)."""
    vals, vecs = np.linalg.eigh(cov)
    minor = math.sqrt(vals[0])
    major_dir = vecs[:, 1]
    out = []
    while sum(len(o) for o in out) < n:
        z = wrng.normal(0, 1, 2 * n)
        keep = wrng.uniform(0, 1, 2 * n) < 0.5 * (1 + np.tanh(gradient * z))
        out.append(z[keep])
    u = np.concatenate(out)[:n] * minor * aspect
    v = wrng.normal(0, minor, n)
    minor_dir = vecs[:, 0]
    return mu + u[:, None] * major_dir[None, :] + v[:, None] * minor_dir[None, :]


def make_plate(design: dict | None = None, instrument: str = "lin20", seed: int = 1, defects: list | None = None,
               folder: str | Path | None = None, events_per_well: int | None = None, shapes: dict | None = None) -> tuple[list[Path], dict]:
    """Write a simulated plate. Returns (list of files written, truth).

    `defects`: None uses the defects of the design, [] gives a clean plate. The folder receives one FCS file per
    well, `layout.csv` and `panel.yaml`. `truth` holds the plate map, the true curves, per well and bead the number
    of single beads, the number inside the ideal gate, the median reporter signal and the in-well concentration, and
    per well the true identity of every event (-1 for debris and aggregates).

    A design can set `classification_sd` in decades (one value or a mapping by bead) and
    `classification_sd_spread` (standard deviation of the natural log of the well multiplier).
    `classification_scale` and `acquisition_seconds` optionally specify particular wells.
    These affect width and event rate independently of the peak centres and the reporter.
    """
    design = copy.deepcopy(design or DEMO_DESIGN)
    prof = INSTRUMENTS[instrument]
    rng = np.random.default_rng(seed)
    folder = Path(folder) if folder else Path(tempfile.mkdtemp(prefix="lpa_sim_"))
    folder.mkdir(parents=True, exist_ok=True)
    panel = design["panel"]
    levels = panel["standards"]["levels"]
    wells = _layout(design)
    defects = design.get("defects", []) if defects is None else defects
    dmap: dict[str, list[dict]] = {}
    for d in defects:
        dmap.setdefault(d["well"], []).append(d)
    curves = _curves(panel, np.random.default_rng(seed + 1000))
    # donor concentrations in the undiluted samples
    conc_neat: dict[tuple[str, str, str], float] = {}
    for donor in design["donors"]:
        for group in design["groups"]:
            for b in panel["beads"]:
                med = design["concentrations"].get(b["analyte"], {}).get(group, 10.0)
                conc_neat[(donor, group, b["id"])] = float(med * 10 ** rng.normal(0, design["donor_sd_log10"]))
    # content actually pipetted into each standard well (defects change it)
    content = {w: dict(e) for w, e in wells.items()}
    for w, ds in dmap.items():
        for d in ds:
            if d["kind"] == "std_order" and content.get(w, {}).get("type") == "standard":
                lv = content[w]["level"]
                k = int(d.get("steps", 2))
                content[w] = dict(content[w], level=lv + k if lv + k <= levels - 1 else lv - k)
            if d["kind"] == "swap":
                other = d["with"]
                content[w], content[other] = dict(content[other]), dict(content[w])
    R = prof["range"]
    log_dec = 4.0 if prof["datatype"] == "I" else 0.0
    fa, sa = prof["scatter_a"]
    cls_sd = design.get("classification_sd", .022)
    spread = design.get("classification_sd_spread", 0.)
    width_rng = np.random.default_rng([seed, 528])  # leave all other draws unchanged
    cluster = {"A": {"mu": np.array([fa, sa]), "cv": (0.05, 0.07), "rho": 0.55},
               "B": {"mu": np.array([fa * 1.45, sa * 2.1]), "cv": (0.045, 0.065), "rho": 0.5}}
    for c in cluster.values():
        sx, sy = c["mu"] * np.array(c["cv"])
        c["cov"] = np.array([[sx * sx, c["rho"] * sx * sy], [c["rho"] * sx * sy, sy * sy]])
    from .gating import expected_positions

    ladder = {}
    for size, ids in _panels.classes(panel).items():
        for bid, e in zip(ids, expected_positions(ids, size)):
            ladder[bid] = float(e)
    rep_gain = 10 ** prof["rep_gain_log10"]
    d2_ideal = 2 * math.log(1 / TIGHTNESS) * MARGIN ** 2
    truth = {"instrument": instrument, "wells": {}, "beads": [], "curves": {k: (v * np.array([rep_gain, rep_gain, 1, 1, 1])).tolist() for k, v in curves.items()},
             "events": {}, "clusters": {k: {"mu": v["mu"].tolist(), "cov": v["cov"].tolist()} for k, v in cluster.items()},
             "defects": defects, "panel": panel}
    names = prof["channels"]
    roles = prof["roles"]
    files = []
    order_wells = [f"{r}{c}" for c in _plate.COLS for r in _plate.ROWS]
    step_from = next((order_wells.index(d["well"]) for d in defects if d["kind"] == "step"), None)
    matrix = any(d["kind"] == "matrix" for d in defects)
    min_dil = min(design["dilutions"]) if design.get("dilutions") else None
    prev_signal: dict[str, float] = {}
    t_start = 9 * 3600 + 30 * 60
    position = 0
    for well in order_wells:
        if well not in wells:
            continue
        e = wells[well]
        ct = content[well]
        kinds = {d["kind"] for d in dmap.get(well, [])}
        wrng = np.random.default_rng(seed * 1000 + _plate.WELLS.index(well))
        cols: dict[str, list[np.ndarray]] = {k: [] for k in ("fsc", "ssc", "cls", "rep", "id", "old")}
        jitter = 1 + wrng.normal(0, 0.012, 2)
        shift = np.array([1.25, 1.15]) if "displaced" in kinds else np.array([1.0, 1.0])
        far = next((d for d in dmap.get(well, []) if d["kind"] == "moved"), None)
        if far:
            shift = np.array([float(far.get("fsc", 1.6)), float(far.get("ssc", 1.3))])
        if step_from is not None and order_wells.index(well) >= step_from:
            shift = shift * np.array([1.12, 1.0])
        cls_factor = next((float(d.get("factor", 1.10)) for d in dmap.get(well, []) if d["kind"] == "class_shift"), 1.0)
        scale = float(width_rng.lognormal(0., spread)) * design.get("classification_scale", {}).get(well, 1.)
        rows = []
        for bi, b in enumerate(panel["beads"]):
            cl = cluster[b["size"]]
            lo_n, hi_n = design["beads_per_analyte"]
            n = int(wrng.integers(lo_n, hi_n + 1)) if "few_beads" not in kinds else int(wrng.integers(12, 25))
            # unequal numbers of beads between the identities (a design may scale each bead's number)
            n = max(1, int(round(n * float((design.get("bead_weights") or {}).get(b["id"], 1.0)))))
            mu = cl["mu"] * jitter * shift
            shp = (shapes or {}).get(b["size"])
            if shp:
                xy = _elongated(wrng, mu, cl["cov"] * (jitter[:, None] * jitter[None, :]), n, float(shp.get("aspect", 1)), float(shp.get("gradient", 0)))
            else:
                xy = wrng.multivariate_normal(mu, cl["cov"] * (jitter[:, None] * jitter[None, :]) * np.outer(shift, shift), n)
            if far and far.get("stray"):
                # a few beads stay at the plate position: the oval can follow them although the cluster has moved
                m_ = min(n, int(far["stray"]))
                xy[:m_] = wrng.multivariate_normal(cl["mu"] * jitter, cl["cov"], m_)
            old = np.zeros(n, dtype=bool)
            if far and far.get("split"):
                # the cluster moved during the acquisition: the beads acquired in the first half stay at the old position
                m_ = n // 2
                xy[:m_] = wrng.multivariate_normal(cl["mu"] * jitter, cl["cov"], m_)
                old[:m_] = True
            # classification levels follow the reference ladder of the size class
            lc = prof["cls_l0"] + (0.76 + ladder[b["id"]] if b["size"] == "A" else 0.33 + ladder[b["id"]])
            width = scale * (cls_sd.get(b["id"], .022) if isinstance(cls_sd, dict) else cls_sd)
            cls = 10 ** (lc + wrng.normal(0, width, n)) * cls_factor
            if ct["type"] in ("standard", "blank"):
                x = _panels.nominal(panel, b["id"], ct["level"] or 0)
            elif ct["type"] in ("sample", "control"):
                x = conc_neat.get((ct["name"], ct["group"], b["id"]), 0.0) / (ct["dilution"] or 1.0)
                if matrix and ct.get("dilution") == min_dil:
                    x *= 0.4  # interference by the sample matrix at the lower dilution
            else:
                x = 0.0
            well_factor = 10 ** wrng.normal(0, 0.018)
            vol = next((float(d.get("factor", 1.7)) for d in dmap.get(well, []) if d["kind"] == "std_volume"), None)
            if vol and ct["type"] == "standard":
                x *= vol
            s_true = _f(x, curves[b["id"]]) * rep_gain * well_factor
            rep = s_true * 10 ** wrng.normal(0, 0.09, n)
            if "second_population" in kinds:
                k2 = int(round(0.4 * n))
                rep[:k2] *= 5.0
            if "carryover" in kinds and prev_signal.get(b["id"]):
                k3 = max(5, int(round(0.04 * n)))
                rep[:k3] = prev_signal[b["id"]] * 10 ** wrng.normal(0, 0.09, k3)
            if "saturation" in kinds:
                rep *= 30.0
            ideal = (xy - mu) @ np.linalg.inv(cl["cov"] * (jitter[:, None] * jitter[None, :]) * np.outer(shift, shift))
            m2 = np.einsum("ij,ij->i", ideal, xy - mu)
            core = m2 <= d2_ideal
            rows.append({"well": well, "bead": b["id"], "n_true": n, "n_core": int(core.sum()), "classification_sd": width,
                         "signal": float(np.median(rep)), "signal_core": float(np.median(rep[core])) if core.any() else None,
                         "signal_population": float(s_true), "conc": float(x), "type": e["type"]})
            cols["fsc"].append(xy[:, 0]); cols["ssc"].append(xy[:, 1]); cols["cls"].append(cls); cols["rep"].append(rep)
            cols["id"].append(np.full(n, bi, dtype=np.int16))
            cols["old"].append(old)
        for bi, b in enumerate(panel["beads"]):
            prev_signal[b["id"]] = float(np.median(cols["rep"][bi]))
        fsc = np.concatenate(cols["fsc"]); ssc = np.concatenate(cols["ssc"]); cls = np.concatenate(cols["cls"])
        rep = np.concatenate(cols["rep"]); ident = np.concatenate(cols["id"])
        n_s = len(fsc)
        # aggregates of two beads
        nd = int(design["doublet_fraction"] * n_s)
        i1, i2 = wrng.integers(0, n_s, nd), wrng.integers(0, n_s, nd)
        dfsc, dssc = fsc[i1] + fsc[i2], ssc[i1] + ssc[i2]
        dcls, drep = cls[i1] + cls[i2], rep[i1] + rep[i2]
        # debris
        nb = int(design["debris_fraction"] * n_s)
        bf = fa * 10 ** wrng.normal(-0.9, 0.25, nb)
        bs = sa * 10 ** wrng.normal(-0.5, 0.3, nb)
        bc = 10 ** (prof["cls_l0"] - 0.6 + wrng.normal(0, 0.35, nb))
        a_rep = float(np.median([curves[b["id"]][0] for b in panel["beads"]])) * rep_gain
        br = a_rep * 10 ** wrng.normal(-0.3, 0.3, nb)
        F = np.concatenate([fsc, dfsc, bf]); S = np.concatenate([ssc, dssc, bs])
        C = np.concatenate([cls, dcls, bc]); P = np.concatenate([rep, drep, br])
        ID = np.concatenate([ident, np.full(nd + nb, -1, dtype=np.int16)])
        n_all = len(F)
        perm = wrng.permutation(n_all)
        if far and far.get("split"):
            # beads at the old position come first in time, the others later; other events throughout
            old_all = np.concatenate([np.concatenate(cols["old"]), np.zeros(nd + nb, dtype=bool)])
            is_bead = np.concatenate([np.ones(n_s, dtype=bool), np.zeros(nd + nb, dtype=bool)])
            u = wrng.uniform(0, 1, n_all)
            key = np.where(is_bead, np.where(old_all, 0.5 * u, 0.5 + 0.5 * u), u)
            perm = np.argsort(key, kind="stable")
        F, S, C, P, ID = F[perm], S[perm], C[perm], P[perm], ID[perm]
        duration = float(design.get("acquisition_seconds", {}).get(well, wrng.uniform(50, 70)))
        T = np.sort(wrng.uniform(0, duration, n_all))
        if "drift" in kinds:
            P = P * (1 + 0.6 * T / duration)
        noise = prof["noise"]
        if noise:
            C = C + wrng.normal(0, noise, n_all)
            P = P + wrng.normal(0, noise, n_all)
            F = F + wrng.normal(0, prof["scatter_noise"], n_all)
            S = S + wrng.normal(0, prof["scatter_noise"], n_all)
        # pulse heights: single beads have area/height near 1.2; aggregates of two beads about twice that
        ratio = np.where(ID >= 0, 1.2, 1.2) * 10 ** wrng.normal(0, 0.02, n_all)
        is_doublet = np.zeros(n_all, dtype=bool)
        is_doublet[np.isin(perm, np.arange(n_s, n_s + nd))] = True
        ratio[is_doublet] *= 1.8
        if "aggregates" in kinds:
            # aggregates that sit inside the scatter gate: the pulse shape of two beads, a bright reporter signal
            agg = (ID >= 0) & (wrng.uniform(0, 1, n_all) < 0.15)
            ratio[agg] *= 1.8
            P[agg] *= 3.0
        Ch, Fh = C / ratio, F / ratio
        data_roles = {"fsc": F, "ssc": S, "cls": C, "rep": P, "cls_h": Ch, "fsc_h": Fh}
        columns = []
        for nm in names:
            role = next((r for r, v in roles.items() if v == nm), None)
            if role == "t":
                columns.append(T / 0.01 if prof["datatype"] == "F" else np.minimum(T / 0.01, 65535))
            elif role in data_roles:
                columns.append(data_roles[role])
            else:
                columns.append(np.abs(10 ** (prof["cls_l0"] - 0.5 + wrng.normal(0, 0.4, n_all))))
        data = np.column_stack(columns).astype(np.float64)
        chans = []
        for j, nm in enumerate(names):
            is_time = nm == roles["t"]
            if prof["datatype"] == "I":
                if not is_time:
                    v = np.maximum(data[:, j], 1.0)
                    data[:, j] = np.clip(np.floor(1024 * np.log10(v) / log_dec), 0, 1023)
                    chans.append({"name": nm, "range": 1024, "decades": log_dec, "log_zero": 1.0, "gain": "1"})
                else:
                    chans.append({"name": nm, "range": 65536, "gain": "1"})
            else:
                if not is_time:
                    data[:, j] = np.minimum(data[:, j], R - 1)
                chans.append({"name": nm, "stain": prof["stains"].get(nm, ""), "range": int(R) if not is_time else 2 ** 24, "gain": "1"})
        label = _label(e)
        t0 = t_start + position * 72
        position += 1
        kw = {"$WELLID": well, "TUBE NAME": label, "$SMNO": label, "$CYT": "Simulated cytometer", "$DATE": "16-DEC-2026",
              "$BTIM": f"{t0 // 3600:02d}:{(t0 % 3600) // 60:02d}:{t0 % 60:02d}",
              "$ETIM": f"{(t0 + int(duration)) // 3600:02d}:{((t0 + int(duration)) % 3600) // 60:02d}:{(t0 + int(duration)) % 60:02d}",
              "$TIMESTEP": "0.01", "$SRC": "Simulated plate", "$FIL": f"Plate_{well[0]}{int(well[1:]):02d}.fcs"}
        path = folder / f"Plate_{well[0]}{int(well[1:]):02d}.fcs"
        _fcs.write_fcs(path, data, chans, kw, datatype=prof["datatype"])
        files.append(path)
        rec_rep = np.minimum(P, R - 1) if prof["datatype"] == "F" else P
        # ideal-gate counts from the values as recorded (after quantisation on logarithmic instruments)
        if prof["datatype"] == "I":
            qf = 10 ** (log_dec * np.floor(1024 * np.log10(np.maximum(F, 1.0)) / log_dec) / 1024)
            qs = 10 ** (log_dec * np.floor(1024 * np.log10(np.maximum(S, 1.0)) / log_dec) / 1024)
            rec_rep = 10 ** (log_dec * np.floor(1024 * np.log10(np.maximum(P, 1.0)) / log_dec) / 1024)
        else:
            qf, qs = F, S
        for bi, row in enumerate(rows):
            sel = ID == bi
            row["signal"] = float(np.median(rec_rep[sel])) if sel.any() else None
            b = panel["beads"][bi]
            cl = cluster[b["size"]]
            # the ideal gate has the plate's shape (one shape per plate) and sits on the well's own cluster
            mu = cl["mu"] * jitter * shift
            cov = cl["cov"]
            dxy = np.column_stack([qf[sel], qs[sel]]) - mu
            m2 = np.einsum("ij,jk,ik->i", dxy, np.linalg.inv(cov), dxy)
            row["n_core"] = int((m2 <= d2_ideal).sum())
        truth["wells"][well] = {**e, "pipetted_level": ct.get("level"), "defects": sorted(kinds)}
        truth["beads"].extend(rows)
        truth["events"][well] = ID
    _plate.write_layout({"session": {"wells": wells}}, folder / "layout.csv")
    _panels.write_panel(panel, folder / "panel.yaml")
    return files, truth


def _label(e: dict) -> str:
    if e["type"] == "standard":
        return f"Std C{e['level']}"
    if e["type"] == "blank":
        return "Blank"
    return f"{e['name']} {e['group']} 1:{e['dilution']:g}"
