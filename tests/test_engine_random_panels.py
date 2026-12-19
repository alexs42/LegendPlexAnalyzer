"""Random panels on every instrument profile: sizes, identities, counts and signals are right, or an item says otherwise.

A small version of a broader study (200 panels, every profile, with and without aggregates and debris, and with the
classification signal of one well shifted by 8 to 33%). Each plate holds the standards and four sample wells. A count or
signal counts as wrong when it differs from the truth by more than 10% and by more than the sampling of its few beads
explains (deviations of 5 to 10% in wells with few beads remain in the broad study, all within a few beads); an identity is
wrong when more than 5% of the events of a band belong to another bead. Wrong without an open item that names the well or the bead is the failure this test guards against.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from legendplex_analyzer.engine import analysis, importer, panels, simulate

INSTRUMENTS = ["log4", "lin18", "lin20", "lin22", "lin24"]
LADDER = {"A": [4, 5, 6, 7, 8, 10], "B": [2, 3, 4, 5, 6, 7, 9]}
TOL = 0.10
ID_TOL = 0.05

# panels that failed before: a dim size class a decade below the other (debris rule), a small class of one bead beside an
# elongated large class (its tail took the place of the small cluster), and codes too close to be held apart
FIXED = [
    (["A10", "B3"], {}, "high", []),
    (["A7", "B5", "B6", "B7", "B9"], {"A7": 0.2}, "none", []),
    (["A4", "B3", "B4"], {"A4": 0.2, "B4": 0.6}, "high", []),
    (["A5", "B3", "B4", "B7"], {}, "high", []),
    (["A8", "A9", "A10"], {}, "none", []),
    (["B6"], {}, "high", []),
    # the classification signal of one well shifted by about half the distance between two beads (a dye shift): beads of
    # one identity enter the band of the other, which hides the shift from a check on the events inside the bands
    (["B8", "B9"], {"B8": 1.35}, "none", [{"kind": "class_shift", "well": "A3", "factor": 1.16}]),
    (["A8", "A10"], {"A10": 1.35}, "high", [{"kind": "class_shift", "well": "A3", "factor": 1 / 1.17}]),
    (["B4"], {}, "none", [{"kind": "class_shift", "well": "A3", "factor": 1.30}]),
    (["A4", "A5", "A6", "A7", "A8", "A10", "B2", "B3", "B4", "B5", "B6", "B7", "B9"], {}, "none",
     [{"kind": "class_shift", "well": "B1", "factor": 1.22}]),
]


def _random(seed: int):
    rng = np.random.default_rng(seed)
    pool = [f"{c}{n}" for c in "AB" for n in LADDER[c]]
    kind = seed % 4
    if kind == 1:
        pool = [c for c in pool if c[0] == "A"]
    elif kind == 2:
        pool = [c for c in pool if c[0] == "B"]
    n = int(rng.integers(1, min(14, len(pool)) + 1))
    codes = sorted(rng.choice(pool, n, replace=False).tolist())
    weights = {c: float(rng.uniform(0.2, 1.0)) for c in codes} if rng.integers(0, 2) else {}
    shift = []
    if seed % 3 == 0:
        f = float(rng.uniform(1.08, 1.33))
        shift = [{"kind": "class_shift", "well": "A3", "factor": f if rng.integers(0, 2) else 1 / f}]
    return codes, weights, ["none", "high"][seed % 2], shift


CASES = [(codes, w, lv, INSTRUMENTS[i % 5], dfx) for i, (codes, w, lv, dfx) in enumerate(FIXED)] + \
        [(c, w, lv, INSTRUMENTS[s % 5], dfx) for s in range(9001, 9015) for c, w, lv, dfx in [_random(s)]]


def _plate(codes, weights, level, instrument, folder, seed, defects=()):
    names = list(simulate._DEMO_CONC)
    beads = [{"id": c, "size": c[0], "analyte": names[i % len(names)], "top": 10000} for i, c in enumerate(codes)]
    panel = panels.validate({"name": "Random panel", "top_confirmed": True, "standards": {"levels": 8, "step": 4}, "beads": beads})
    d, b = {"none": (0.0, 0.0), "high": (0.18, 0.30)}[level]
    design = {"name": "Random panel", "panel": panel, "standards": "cols12-side-blank-top", "donors": ["Donor 01", "Donor 02"],
              "groups": ["LPS"], "dilutions": [2], "replicates": 2,
              "concentrations": {a: {"LPS": s} for a, (_u, s) in simulate._DEMO_CONC.items()}, "donor_sd_log10": 0.35,
              "beads_per_analyte": (250, 600), "bead_weights": weights, "doublet_fraction": d, "debris_fraction": b, "defects": []}
    _f, truth = simulate.make_plate(design, instrument, seed, list(defects), folder=folder)
    return truth


def _named(items, well, bead, count_only):
    for i in items:
        if i.get("resolved") or i["stage"] not in ("plate", "gates", "signals"):
            continue
        if i["severity"] not in ("decide", "look") and not (count_only and i["severity"] == "note" and bead in (i.get("beads") or [])):
            continue
        if (not i["wells"] or well in i["wells"]) and (not i.get("beads") or bead in i["beads"]):
            return True
    return False


@pytest.mark.parametrize("case", range(len(CASES)))
def test_random_panels_are_right_or_say_so(case, tmp_path):
    codes, weights, level, instrument, defects = CASES[case]
    truth = _plate(codes, weights, level, instrument, tmp_path, 500 + case, defects)
    state, prov = importer.open_folder(tmp_path)
    eng = analysis.Engine(prov, n_boot=0, strict=True)
    an = eng.compute(state)
    ctx = eng._context(state)
    sig = {(r[0], r[1]): dict(zip(an["signals"]["columns"], r)) for r in an["signals"]["rows"]}
    ids = [b["id"] for b in truth["panel"]["beads"]]
    silent = []
    for t in truth["beads"]:
        w, b = t["well"], t["bead"]
        s = sig.get((w, b))
        why = []
        if s is None:
            why.append("no signal")
        else:
            dn = abs(s["n"] - t["n_core"])
            if t["n_core"] and dn > max(TOL * t["n_core"], 3 * math.sqrt(TOL * t["n_core"])):
                why.append(f"count {s['n']} against {t['n_core']}")
            if t["signal"] and s["signal"]:
                rel = abs(s["signal"] / t["signal"] - 1)
                if rel > max(TOL, 3 * 0.26 / math.sqrt(max(s["n_used"] or 1, 1))):
                    why.append(f"signal {s['signal']:.4g} against {t['signal']:.4g}")
        g = ctx["gating"].get(w)
        got = np.asarray(g["bead"]) == ctx["bead_index"][b]
        tid = np.asarray(truth["events"][w])[got]
        tid = tid[tid >= 0]
        if len(tid) and np.mean(tid == ids.index(b)) < 1 - ID_TOL:
            why.append(f"{100 * (1 - np.mean(tid == ids.index(b))):.0f}% of the band's events belong to other beads")
        if why and not _named(an["review"], w, b, all(x.startswith("count") for x in why)):
            silent.append((w, b, why))
    assert not silent, f"{codes} on {instrument} ({level}, {defects}): wrong without an item: {silent[:4]}"
    # a result whose identity is uncertain is withheld, never reported as quantifiable
    conc = {(r[0], r[1]): dict(zip(an["concentrations"]["columns"], r)) for r in an["concentrations"]["rows"]}
    for w, bs in eng.dye_withheld(state["session"], ctx).items():
        assert all(conc[(w, b)]["status"] in ("identity uncertain", "not reportable") for b in bs if (w, b) in conc)
