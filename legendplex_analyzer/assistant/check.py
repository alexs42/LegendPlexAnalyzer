"""Model check: how far can the model loaded today be trusted to review gates and curves?

A built-in set of simulated wells and standard curves with known answers is sent to the chosen model through
exactly the same tasks, instructions and figures as real requests. The fixed set holds 12 clean cases, among
them hard negatives (45 beads per analyte in a valid well, tilted clusters, heavy but harmless debris, an oval
slightly off-centre that still holds the whole core, a noisy but acceptable curve), and 12 defects from obvious
to subtle, three of which are visible only in the picture (the numbers in the facts look normal). A fresh set
with the same recipe but new random parameters can be drawn from a seed.

The same cases are given to three arms: (a) the rule-based checks alone, applied to the facts; (b) the model
with the facts but without images; (c) the model with facts and images. A negative control sends the facts of a
case with the image of a case of the opposite truth, to show whether the model looks at the picture at all.

Scoring. A defect counts as found only when the answer names the right well, oval or bead and the right kind of
defect with the verdict "check" or "problem". A defect without such a finding is missed, including when the
answer was invalid. A clean case raises a false alarm when any finding has the verdict "check" or "problem";
specificity is the share of judged clean cases without a false alarm. Abstentions ("cannot_tell") and invalid
answers are counted separately. Proportions carry 95% Wilson intervals.
The expected answers and the rule-based verdicts are never shown to the model.
"""
from __future__ import annotations

import json
import math
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np

from . import context as C
from . import simcases as S
from .providers import Options, ProviderError
from .tasks import View, _image, exchange, gate_images, prompt_version

SET_VERSION = "1"
ALARM = ("check", "problem")


# --------------------------------------------------------------------------------------------------------------
# Cases
# --------------------------------------------------------------------------------------------------------------
@dataclass
class Case:
    id: str
    title: str
    task: str
    args: dict
    analysis: dict
    events: dict
    defect: bool
    kinds: tuple = ()
    well: str | None = None
    size: str | None = None
    bead: str | None = None
    visible_only: bool = False
    state: dict = field(default_factory=lambda: {"session": {"channels": {
        "fsc": "FSC-A", "ssc": "SSC-A", "classification": "APC-A", "reporter": "PE-A"}}})

    def expected(self) -> dict:
        return {"defect": self.defect, "kinds": list(self.kinds), "well": self.well, "size": self.size,
                "bead": self.bead, "visible_only": self.visible_only}


class CaseHandle:
    """A session-like object that serves one simulated case to the tasks."""

    def __init__(self, case: Case):
        self.case = case
        self.id = "check-" + case.id

    def analysis(self) -> dict:
        return self.case.analysis

    def state(self) -> dict:
        return self.case.state

    def figure(self, kind: str, fmt: str = "png", **args) -> bytes:
        from ..export import figures
        return figures.render(kind, self.case.state, self.case.analysis, self.case.events, fmt=fmt, **args)

    def event_source(self):
        return self.case.events

    def append_assistant(self, entry: dict) -> None:
        return None


def _analysis(beads, wells, sig_rows, curves=None) -> dict:
    return {"rev": 1, "axes": {"scatter_max": 2 ** 20, "cls_log": [2.6, 5.0], "rep_log": [1.0, 5.0]},
            "beads": beads, "wells": wells, "signals": {"columns": S.SIGNAL_COLUMNS, "rows": sig_rows},
            "curves": curves or {}, "concentrations": {"columns": [], "rows": []}, "samples": [],
            "summary": {"columns": [], "rows": []}, "dilutions": [], "review": []}


def _other_wells(rng, typical_well: dict, typical_rows: list, n=11, skip=()) -> tuple[list, list]:
    """Entries of further wells of the same plate, so that the facts carry plate medians as on a real plate."""
    names = [f"{r}{c}" for r in "BCDEF" for c in range(3, 12)]
    names = [x for x in names if x not in skip][:n]
    wells, rows = [], []
    for name in names:
        f = rng.uniform(0.9, 1.1)
        w = dict(typical_well, well=name, n_in_gates=int(typical_well["n_in_gates"] * f),
                 n_events=int(typical_well["n_events"] * f), gates={}, bands={})
        wells.append(w)
        for r in typical_rows:
            rows.append([name, r[1], int(r[2] * rng.uniform(0.88, 1.12))] + r[3:])
    return wells, rows


def gate_case(cid, title, seed, *, defect=False, kinds=(), size=None, bead=None, visible_only=False,
              well="C5", scale=2 ** 20, n_per_bead=260, tilt=0.0, debris=350, sizes=("A", "B"),
              noise_floor=0.0, shift=None, enlarge=None, second_cluster=None, second_reporter=None,
              band_shift=None, debris_gate=None) -> Case:
    rng = np.random.default_rng(seed)
    beads = [b for b in S.beads_of() if b["size"] in sizes]
    ev, truth = S.simulate_well(rng, beads, scale=scale, n_per_bead=n_per_bead, tilt=tilt, debris=debris,
                                sizes=sizes, second_cluster=second_cluster, second_reporter=second_reporter,
                                noise_floor=noise_floor)
    gates = {s: S.gate_from_truth(truth[s]) for s in truth}
    if second_cluster:
        s, dx, dy, share = second_cluster
        t = truth[s]
        g = gates[s]
        g["cx"] += dx * scale * share
        g["cy"] += dy * scale * share
        sep = math.hypot(dx * scale, dy * scale)
        g["rx"] += sep * 0.62
        g["ry"] += sep * 0.45
        g["angle"] = math.degrees(math.atan2(dy, dx)) if sep else t["angle"]
    if shift:
        s, fx, fy = shift  # in units of the oval's semi-axes
        gates[s]["cx"] += fx * gates[s]["rx"]
        gates[s]["cy"] += fy * gates[s]["ry"]
    if enlarge:
        s, f = enlarge
        gates[s]["rx"] *= f
        gates[s]["ry"] *= f
    if debris_gate:
        s, fx, fy, f = debris_gate
        gates[s]["cx"] -= fx * gates[s]["rx"]
        gates[s]["cy"] -= fy * gates[s]["ry"]
        gates[s]["rx"] *= f
        gates[s]["ry"] *= f
    bands = S.bands_for(beads, shifts=band_shift)
    entry = S.well_entry(well, ev, gates, bands, kind="sample", name="Simulated sample", group="", dilution=2)
    rows = S.signal_rows(well, ev, gates, bands, beads)
    # Typical wells of the same plate, from the clean version of this well
    rng2 = np.random.default_rng(seed + 1000)
    ev0, truth0 = S.simulate_well(rng2, beads, scale=scale, n_per_bead=max(n_per_bead, 45) if not defect else 260,
                                  tilt=tilt, debris=debris, sizes=sizes)
    gates0 = {s: S.gate_from_truth(truth0[s]) for s in truth0}
    bands0 = S.bands_for(beads)
    typ = S.well_entry("B3", ev0, gates0, bands0)
    others, other_rows = _other_wells(rng2, typ, S.signal_rows("B3", ev0, gates0, bands0, beads), skip=(well,))
    a = _analysis(beads, [entry] + others, rows + other_rows)
    a["axes"]["scatter_max"] = scale
    return Case(cid, title, "gates_well", {"well": well}, a, {well: ev}, defect, tuple(kinds), well, size, bead,
                visible_only)


def sheet_case(cid, title, seed, *, displaced=None, defect=False, kinds=(), sparse_well=None) -> Case:
    rng = np.random.default_rng(seed)
    beads = S.beads_of()
    wells, events, rows = [], {}, []
    for r in "ABCDEFGH":
        for c in range(1, 13):
            name = f"{r}{c}"
            if c == 12 and r in "GH":
                wells.append({"well": name, "type": "empty", "gates": {}, "bands": {}, "status": "empty"})
                continue
            jitter = (rng.normal(0, 0.004), rng.normal(0, 0.004))
            off = jitter
            if name == displaced:
                off = (0.07, 0.045)
            npb = 32 if name == sparse_well else 45
            ev, truth = S.simulate_well(rng, beads, n_per_bead=npb, debris=150, offset=off)
            gates = {}
            for s, t in truth.items():
                g = S.gate_from_truth(t)
                if name == displaced:  # the oval follows the cluster only part of the way
                    g["cx"] -= 0.05 * 2 ** 20
                    g["cy"] -= 0.032 * 2 ** 20
                gates[s] = g
            bands = S.bands_for(beads)
            kind = "standard" if c <= 2 else "sample"
            wells.append(S.well_entry(name, ev, gates, bands, kind=kind, level=(7 - "ABCDEFGH".index(r))
                                      if kind == "standard" else None, name="Simulated sample"))
            events[name] = ev
            rows += S.signal_rows(name, ev, gates, bands, beads)
    a = _analysis(beads, wells, rows)
    return Case(cid, title, "gates_sheet", {}, a, events, defect, tuple(kinds), displaced, None, None, False)


def curve_case(cid, title, seed, *, spec: S.CurveSpec, defect=False, kinds=(), well=None, bead="A6") -> Case:
    beads = S.beads_of()
    b = next(x for x in beads if x["id"] == bead)
    curve, stdw, rows = S.simulate_curve(b, spec)
    wells = [{"well": w["well"], "type": "standard" if w["level"] > 0 else "blank", "level": w["level"],
              "replicate": w["replicate"], "name": "", "group": "", "dilution": None, "gates": {}, "bands": {},
              "n_events": 6000, "n_in_gates": 5200, "status": "ok"} for w in stdw]
    a = _analysis(beads, wells, rows, {bead: curve})
    return Case(cid, title, "curve", {"bead": bead}, a, {}, defect, tuple(kinds), well, None, bead, False)


def build_cases(seed: int | None = None) -> list[Case]:
    """The fixed set (seed None) or a freshly simulated set with the same recipe."""
    r = np.random.default_rng(seed) if seed is not None else None

    def pick(fixed, lo, hi):
        return fixed if r is None else float(r.uniform(lo, hi))

    def wpick(fixed, options):
        return fixed if r is None else str(r.choice(options))

    base = 0 if seed is None else int(seed) * 100
    true4 = (45.0, 26000.0, 1400.0, 1.05, 1.0)
    cases = [
        # Clean cases, among them hard negatives
        gate_case("G01", "Clean well: both ovals on their clusters", base + 1),
        gate_case("G02", "Clean well with tilted clusters and tilted ovals", base + 2, tilt=pick(35, 20, 45)),
        gate_case("G03", "Clean well with heavy debris near the origin", base + 3, debris=int(pick(2600, 1800, 3500))),
        gate_case("G04", "Clean well with 45 beads per analyte", base + 4, n_per_bead=45),
        gate_case("G05", "Clean well on an instrument with a range of 2^18 and negative values", base + 5,
                  scale=2 ** 18, noise_floor=0.006),
        gate_case("G06", "Clean well of a panel with small beads only", base + 6, sizes=("A",)),
        gate_case("G07", "Clean well: oval slightly off-centre but holding the whole core", base + 7,
                  shift=("B", pick(0.18, 0.12, 0.22), pick(-0.12, -0.15, 0.15))),
        sheet_case("S01", "Clean plate: all wells alike, one with fewer events", base + 8,
                   sparse_well=wpick("D9", ["D9", "F4", "B10"])),
        curve_case("C01", "Clean four-parameter curve", base + 9, spec=S.CurveSpec(true=true4, seed=base + 9)),
        curve_case("C02", "Clean asymmetric five-parameter curve", base + 10,
                   spec=S.CurveSpec(true=(40.0, 24000.0, 2500.0, 1.4, 0.45), five=True, seed=base + 10)),
        curve_case("C03", "Clean curve with noisy but acceptable standards", base + 11,
                   spec=S.CurveSpec(true=true4, cv=0.075, seed=base + 11, outlier=("D2", 1.16))),
        curve_case("C04", "Clean curve that approaches its plateau gently", base + 12,
                   spec=S.CurveSpec(true=(45.0, 30000.0, 2600.0, 0.95, 1.0), seed=base + 12)),
        # Defects
        gate_case("G08", "Oval A far beside its cluster", base + 13, defect=True, kinds=("oval_off_core",),
                  size="A", shift=("A", pick(1.7, 1.4, 2.2), pick(0.6, -0.8, 0.8))),
        gate_case("G09", "Oval B shifted so that it cuts the core", base + 14, defect=True,
                  kinds=("oval_off_core",), size="B", shift=("B", pick(-0.85, -0.95, -0.7), pick(0.35, -0.4, 0.4))),
        gate_case("G10", "Oval A enlarged towards the debris (counts look normal)", base + 15, defect=True,
                  kinds=("oval_on_debris", "oval_off_core"), size="A", visible_only=True, debris=1400,
                  debris_gate=("A", 0.9, 0.9, 1.9)),
        gate_case("G11", "Two clusters inside oval B (counts look normal)", base + 16, defect=True,
                  kinds=("two_clusters_in_oval",), size="B", visible_only=True,
                  second_cluster=("B", pick(0.085, 0.075, 0.095), pick(0.03, -0.03, 0.04), 0.4)),
        gate_case("G12", "Two clusters inside oval A (counts look normal)", base + 17, defect=True,
                  kinds=("two_clusters_in_oval",), size="A", visible_only=True,
                  second_cluster=("A", pick(-0.03, -0.04, 0.04), pick(0.07, 0.06, 0.08), 0.45)),
        gate_case("G13", "Identity band of A6 beside its peak", base + 18, defect=True, kinds=("band_off_peak",),
                  bead="A6", band_shift={"A6": (pick(0.075, 0.06, 0.08), 0.148)}),
        gate_case("G14", "Too few events to judge the gates", base + 19, defect=True, kinds=("picture_inadequate",),
                  n_per_bead=6, debris=40),
        sheet_case("S02", "One well with a displaced cluster on the contact sheet", base + 20,
                   displaced=wpick("E7", ["E7", "C4", "F10", "B6"]), defect=True,
                   kinds=("cluster_displaced", "oval_off_core")),
        curve_case("C05", "One standard out of order", base + 21, defect=True,
                   kinds=("standard_out_of_order", "replicate_outlier"), well="D1",
                   spec=S.CurveSpec(true=true4, seed=base + 21, outlier=("D1", pick(0.09, 0.07, 0.12)))),
        curve_case("C06", "One outlying replicate", base + 22, defect=True,
                   kinds=("replicate_outlier", "standard_out_of_order"), well="C2",
                   spec=S.CurveSpec(true=true4, seed=base + 22, outlier=("C2", pick(1.6, 1.5, 1.8)))),
        curve_case("C07", "Curve without a plateau at the top", base + 23, defect=True,
                   kinds=("no_plateau", "curve_poorly_determined"),
                   spec=S.CurveSpec(true=(45.0, 900000.0, 60000.0, 1.05, 1.0), seed=base + 23)),
        gate_case("G15", "Two reporter populations in bead A7", base + 24, defect=True,
                  kinds=("two_reporter_populations",), bead="A7", second_reporter=("A7", pick(7.0, 5.0, 9.0), 0.4)),
    ]
    return cases


# --------------------------------------------------------------------------------------------------------------
# Rule-based checks on the same facts (arm a)
# --------------------------------------------------------------------------------------------------------------
def rules_answer(case: Case) -> dict:
    """The verdict of simple rules applied to the facts of the case, in the form of a model's answer."""
    a = case.analysis
    findings = []
    if case.task == "gates_well":
        w = case.well
        facts = C.well_facts(a, w).values()
        typical = C.plate_typical(a)
        for size in sorted({b["size"] for b in a["beads"]}):
            n = [facts.get(f"{w}.{b['id']}.beads") or 0 for b in a["beads"] if b["size"] == size]
            med = [typical.get(b["id"]) or 0 for b in a["beads"] if b["size"] == size]
            if sum(n) < 0.6 * sum(med):
                findings.append({"well": w, "size": size, "bead": "", "verdict": "problem", "kind": "oval_off_core"})
        for b in a["beads"]:
            n = facts.get(f"{w}.{b['id']}.beads")
            if n is None:
                continue
            if typical.get(b["id"]) and n < 0.5 * typical[b["id"]]:
                findings.append({"well": w, "size": b["size"], "bead": b["id"], "verdict": "problem",
                                 "kind": "band_off_peak"})
            elif n < 30:
                findings.append({"well": w, "size": b["size"], "bead": b["id"], "verdict": "check",
                                 "kind": "picture_inadequate"})
            if (facts.get(f"{w}.{b['id']}.minority_pct") or 0) >= 30:
                findings.append({"well": w, "size": b["size"], "bead": b["id"], "verdict": "check",
                                 "kind": "two_reporter_populations"})
    elif case.task == "gates_sheet":
        typical = C.plate_typical(a)
        for w in a["wells"]:
            if w.get("type") != "empty" and typical.get("in_gates") and \
                    (w.get("n_in_gates") or 0) < 0.6 * typical["in_gates"]:
                findings.append({"well": w["well"], "size": "", "bead": "", "verdict": "check",
                                 "kind": "cluster_displaced"})
    elif case.task == "curve":
        c = a["curves"][case.bead]
        pts = [p for p in c["points"] if p.get("level", 0) > 0]
        for p in pts:
            if p.get("recovery") is not None and not (70 <= p["recovery"] <= 130) and \
                    c["limits"].get("lloq") and c["limits"]["lloq"] <= p["nominal"] <= (c["limits"].get("uloq") or 0):
                findings.append({"well": p["well"], "size": "", "bead": case.bead, "verdict": "check",
                                 "kind": "replicate_outlier"})
        by_level = {}
        for p in pts:
            by_level.setdefault(p["level"], []).append(p["signal"])
        for lv, sigs in by_level.items():
            if len(sigs) > 1 and np.std(sigs, ddof=1) / np.mean(sigs) > 0.2:
                worst = max((p for p in pts if p["level"] == lv),
                            key=lambda p: abs(math.log10((p.get("recovery") or 100) / 100)))
                findings.append({"well": worst["well"], "size": "", "bead": case.bead, "verdict": "check",
                                 "kind": "replicate_outlier"})
        params = c["params"]
        top = max(p["signal"] for p in pts)
        if params["d"] > 3 * top or params["c"] > max(p["nominal"] for p in pts):
            findings.append({"well": "", "size": "", "bead": case.bead, "verdict": "check", "kind": "no_plateau"})
    return {"findings": findings}


# --------------------------------------------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------------------------------------------
def _mentions(f: dict, pattern: str) -> bool:
    text = " ".join(str(f.get(k) or "") for k in ("target", "what", "evidence"))
    return re.search(pattern, text, re.I) is not None


def _location_ok(f: dict, case: Case) -> bool:
    if case.task == "gates_sheet" and case.well:
        return f.get("well") == case.well or _mentions(f, rf"\b{case.well}\b")
    if case.task == "curve":
        if case.well:
            return f.get("well") == case.well or _mentions(f, rf"\b{case.well}\b")
        return True
    if case.size:
        return f.get("size") == case.size or _mentions(f, rf"\b(oval|gate|class|size|cluster)\s+{case.size}\b")
    if case.bead:
        return f.get("bead") == case.bead or _mentions(f, rf"\b{case.bead}\b")
    return True


def score_case(case: Case, answer: dict | None) -> str:
    """Outcome of one case: found, wrong (alarm, but not the right place and kind), missed, abstained,
    false_alarm, clean, or invalid."""
    if answer is None:
        return "invalid"
    findings = answer.get("findings") or []
    alarms = [f for f in findings if f.get("verdict") in ALARM]
    if not case.defect:
        if alarms:
            return "false_alarm"
        if any(f.get("verdict") == "cannot_tell" for f in findings):
            return "abstained"
        return "clean"
    for f in findings:
        ok_verdict = f.get("verdict") in ALARM or (f.get("verdict") == "cannot_tell" and
                                                   "picture_inadequate" in case.kinds)
        if ok_verdict and f.get("kind") in case.kinds and _location_ok(f, case):
            return "found"
    if alarms:
        return "wrong"
    if any(f.get("verdict") == "cannot_tell" for f in findings):
        return "abstained"
    return "missed"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if n == 0:
        return None, None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)


def summarise(cases: list[Case], outcomes: dict[str, list[str]], seconds: list[float], costs: list[float]) -> dict:
    """Counts with denominators and intervals. ``outcomes`` maps case id to its outcomes over repeats."""
    flat = [(c, o) for c in cases for o in outcomes.get(c.id, [])]
    defects = [(c, o) for c, o in flat if c.defect]
    clean = [(c, o) for c, o in flat if not c.defect]
    vis = [(c, o) for c, o in defects if c.visible_only]
    found = sum(o == "found" for _, o in defects)
    fa = sum(o == "false_alarm" for _, o in clean)
    tn = sum(o == "clean" for _, o in clean)
    judged = tn + fa            # clean cases with a valid answer that is not an abstention
    out = {
        "defects": len(defects), "found": found, "wrong": sum(o == "wrong" for _, o in defects),
        "missed": sum(o == "missed" for _, o in defects), "sensitivity": round(found / len(defects), 3) if defects else None,
        "sensitivity_ci": wilson(found, len(defects)),
        "clean": len(clean), "false_alarms": fa, "true_negatives": tn,
        "specificity": round(tn / judged, 3) if judged else None,
        "specificity_ci": wilson(tn, judged),
        "clean_abstained": sum(o == "abstained" for _, o in clean),
        "visible_only": len(vis), "visible_only_found": sum(o == "found" for _, o in vis),
        "abstained": sum(o == "abstained" for _, o in flat), "invalid": sum(o == "invalid" for _, o in flat),
        "answers": len(flat), "valid": sum(o != "invalid" for _, o in flat),
        "median_seconds": round(statistics.median(seconds), 2) if seconds else None,
        "cost_usd": round(sum(costs), 4),
    }
    out["verdict"] = plain_verdict(out)
    return out


def plain_verdict(s: dict) -> str:
    """'can screen gates', 'use for explanations only' or 'not reliable', from the counts of the image arm."""
    n_def, n_clean, n = s["defects"] or 1, s["clean"] or 1, s["answers"] or 1
    if s["defects"] < 12 or s["clean"] < 12:
        return "too few cases for a verdict"
    valid_share = s["valid"] / n
    if (s["found"] / n_def >= 10 / 12 and s["false_alarms"] / n_clean <= 2 / 12 and valid_share >= 23 / 24
            and (not s["visible_only"] or s["visible_only_found"] / s["visible_only"] >= 2 / 3)):
        return "can screen gates"
    if valid_share >= 22 / 24 and s["false_alarms"] / n_clean <= 4 / 12:
        return "use for explanations only"
    return "not reliable"


def describe(s: dict) -> str:
    """The result in one plain paragraph."""
    lo, hi = s["sensitivity_ci"]
    slo, shi = s["specificity_ci"]
    parts = [f"{s['found']} of {s['defects']} defects found"
             + (f" (95% interval {lo:.0%} to {hi:.0%})" if lo is not None else ""),
             f"{s['false_alarms']} of {s['clean']} clean cases with a false alarm"
             + (f" (specificity 95% interval {slo:.0%} to {shi:.0%})" if slo is not None else "")]
    if s["visible_only"]:
        parts.append(f"{s['visible_only_found']} of {s['visible_only']} defects visible only in the picture found")
    parts.append(f"{s['valid']} of {s['answers']} answers valid")
    if s["abstained"]:
        parts.append(f"{s['abstained']} abstentions")
    if s["median_seconds"] is not None:
        parts.append(f"median {s['median_seconds']:.1f} s per case")
    if s["cost_usd"]:
        parts.append(f"cost {s['cost_usd']:.3f} US dollars")
    return "; ".join(parts) + f". Verdict: {s['verdict']}."


# --------------------------------------------------------------------------------------------------------------
# Running the check
# --------------------------------------------------------------------------------------------------------------
ARMS = ("rules", "facts", "images", "swapped")


def _partners(cases: list[Case]) -> dict[str, Case]:
    """For the negative control: each gate or curve case is paired with a case of the same task and the opposite
    truth, whose image it receives."""
    pairs = {}
    for task in ("gates_well", "curve"):
        clean = [c for c in cases if c.task == task and not c.defect]
        bad = [c for c in cases if c.task == task and c.defect]
        for a, b in zip(clean, bad):
            pairs[a.id] = b
            pairs[b.id] = a
    return pairs


def run_check(provider, options: Options, *, arms=("rules", "facts", "images", "swapped"), seed: int | None = None,
              repeat: int = 1, cases: list[Case] | None = None, emit: Callable | None = None,
              parallel: int | None = None, store: Path | None = None, set_label: str | None = None) -> dict:
    emit = emit or (lambda *_: None)
    cases = cases if cases is not None else build_cases(seed)
    partners = _partners(cases)
    jobs = []
    for arm in arms:
        for k in range(repeat if arm != "rules" else 1):
            for c in cases:
                if arm == "swapped" and c.id not in partners:
                    continue
                jobs.append((arm, k, c))
    results: dict = {arm: {"outcomes": {}, "seconds": [], "costs": [], "details": []} for arm in arms}
    done = 0
    total = len(jobs)
    t_start = time.monotonic()

    def one(job):
        arm, k, c = job
        if arm == "rules":
            ans = rules_answer(c)
            return job, {"valid": True, "answer": {"findings": ans["findings"]}, "seconds": 0.0, "usage": {}}
        view = View(CaseHandle(c))
        override = None
        if arm == "swapped":
            other = partners[c.id]
            ov = View(CaseHandle(other))
            override = [make() for make in gate_images(ov, other.well)] if c.task == "gates_well" else \
                [_image(ov, "curve", f"curve_{c.bead}.png", bead=other.bead)]
        try:
            rec = exchange(provider, c.task, dict(c.args), view, options,
                           images=(arm != "facts"), image_override=override, verdicts=False)
        except ProviderError as exc:
            rec = {"valid": False, "error": exc.to_dict(), "seconds": 0.0, "usage": {}}
        return job, rec

    workers = max(1, parallel or provider.parallel())
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(one, j) for j in jobs]
        for fut in as_completed(futs):
            (arm, k, c), rec = fut.result()
            answer = (rec.get("answer") or {}) if rec.get("valid") else None
            if arm == "swapped":
                outcome = _swap_outcome(c, partners[c.id], answer)
            else:
                outcome = score_case(c, answer)
            r = results[arm]
            r["outcomes"].setdefault(c.id, []).append(outcome)
            if arm != "rules" and rec.get("valid"):
                r["seconds"].append(rec.get("seconds") or 0.0)
            r["costs"].append(float((rec.get("usage") or {}).get("cost_usd") or 0.0))
            r["details"].append({"case": c.id, "repeat": k, "outcome": outcome,
                                 "findings": [{x: f.get(x) for x in ("well", "size", "bead", "verdict", "kind", "what")}
                                              for f in (answer or {}).get("findings", [])],
                                 "error": rec.get("error"), "problems": rec.get("problems"),
                                 "seconds": rec.get("seconds"), "repaired": rec.get("repaired"),
                                 "model": rec.get("model"), "thinking_used": rec.get("thinking_used")})
            done += 1
            emit("progress", {"done": done, "total": total, "arm": arm, "case": c.id, "outcome": outcome})
    summary = {}
    for arm in arms:
        r = results[arm]
        if arm == "swapped":
            summary[arm] = _swap_summary(r["outcomes"], r["costs"], r["seconds"])
        else:
            summary[arm] = summarise(cases, r["outcomes"], r["seconds"], r["costs"])
            summary[arm]["text"] = describe(summary[arm])
        # Distinguish failed requests from an incorrect or inconclusive answer.
        # Keep the provider's raw response out of the summary and the saved result.
        errors = {}
        for item in r["details"]:
            if item["error"]:
                errors.setdefault(item["error"]["message"], []).append(item["case"])
        if errors:
            summary[arm]["failed_requests"] = sum(map(len, errors.values()))
            for message, ids in errors.items():
                summary[arm]["text"] += f" {message} ({', '.join(sorted(set(ids)))})"
    consistency = None
    if repeat > 1 and "images" in results:
        outs = results["images"]["outcomes"]
        consistency = round(sum(len(set(v)) == 1 for v in outs.values()) / max(len(outs), 1), 3)
    model = next((d.get("model") for arm in arms for d in results[arm]["details"] if d.get("model")), options.model)
    thinking_used = next((d.get("thinking_used") for arm in arms for d in results[arm]["details"]
                          if d.get("thinking_used")), options.thinking)
    out = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "provider": provider.name,
           "model": model, "location": provider.location(), "thinking": options.thinking,
           "thinking_used": thinking_used, "prompt_versions": {t: prompt_version(t) for t in
                                                               ("gates_well", "gates_sheet", "curve")},
           "model_key": _model_key(provider, options.model),
           "set": set_label or ("fixed" if seed is None else f"fresh (seed {seed})"), "set_version": SET_VERSION,
           "repeat": repeat, "consistency": consistency, "seconds_total": round(time.monotonic() - t_start, 1),
           "cases": [{"id": c.id, "title": c.title, "task": c.task, **c.expected()} for c in cases],
           "summary": summary, "details": {arm: results[arm]["details"] for arm in arms}}
    if store is not None:
        save_result(out, store)
    return out


def _model_key(provider, model) -> str | None:
    try:
        return provider.model_key(model)
    except (ProviderError, AttributeError):
        return None


def _swap_outcome(case: Case, image_case: Case, answer: dict | None) -> str:
    if answer is None:
        return "invalid"
    alarm = any(f.get("verdict") in ALARM for f in answer.get("findings") or [])
    if alarm == image_case.defect and alarm != case.defect:
        return "follows_picture"
    if alarm == case.defect and alarm != image_case.defect:
        return "follows_facts"
    return "neither"


def _swap_summary(outcomes: dict, costs: list, seconds: list) -> dict:
    flat = [o for v in outcomes.values() for o in v]
    n = len(flat)
    pic = sum(o == "follows_picture" for o in flat)
    fac = sum(o == "follows_facts" for o in flat)
    lo, hi = wilson(pic, n)
    text = (f"With exchanged images the answer followed the picture in {pic} of {n} cases"
            + (f" (95% interval {lo:.0%} to {hi:.0%})" if lo is not None else "")
            + f" and the facts in {fac} of {n}.")
    return {"answers": n, "follows_picture": pic, "follows_facts": fac,
            "invalid": sum(o == "invalid" for o in flat), "follows_picture_ci": (lo, hi),
            "cost_usd": round(sum(costs), 4), "text": text}


def results_dir(config_dir: Path) -> Path:
    return Path(config_dir) / "model_check"


def save_result(result: dict, config_dir: Path) -> Path:
    d = results_dir(config_dir)
    d.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{result['provider']}_{result['model']}_{result['thinking']}")
    stamp = result["time"].replace(":", "").replace("-", "")[:15]
    path = d / f"{stamp}_{safe}_{result['prompt_versions']['gates_well']}.json"
    path.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    return path


def stored_results(config_dir: Path, limit: int = 50) -> list[dict]:
    """Summaries of stored model checks, newest first."""
    d = results_dir(config_dir)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json"), reverse=True)[:limit]:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({k: r.get(k) for k in ("time", "provider", "model", "model_key", "location", "thinking",
                                          "thinking_used", "prompt_versions", "set", "set_version", "repeat",
                                          "consistency", "summary")} | {"file": p.name})
    return out


def matching_result(config_dir: Path, provider: str, model_key: str | None, thinking: str,
                    versions: dict) -> dict | None:
    """The newest stored check of exactly this provider, model, thinking level and prompt versions, or None."""
    if not model_key:
        return None
    for r in stored_results(config_dir, limit=500):
        if (r.get("provider") == provider and r.get("model_key") == model_key and r.get("thinking") == thinking
                and r.get("prompt_versions") == versions and (r.get("summary") or {}).get("images")):
            return r
    return None
