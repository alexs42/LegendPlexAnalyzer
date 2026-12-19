"""The facts sent to the model: short lines ``key = value`` taken from the analysis object.

Every fact has a key, for example ``C4.A6.signal`` (well C4, bead A6, reported reporter signal) or
``A6.curve.lloq`` (lower limit of quantification of the curve of bead A6). The model refers to a number by
writing its key in braces, ``{C4.A6.signal}``, and the application inserts the value, so that a number in an
answer is always a number from the data.

Text that comes from files or from the plate map (sample names, groups, notes, file names) is written as a
quoted value and never as part of the instructions. When the model's verdict is meant to be independent (review
of gates and curves, and the model check), the rule-based verdicts of the application (well status, review
items, curve quality, which levels pass) are left out.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import math
import re
from dataclasses import dataclass, field
from typing import Any

WELL_RE = re.compile(r"^[A-H](?:[1-9]|1[0-2])$")


def fmt_fact(v: Any) -> str:
    """A value as it appears in the facts: numbers with three significant digits and no separators."""
    if v is None:
        return "none"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            return "none"
        if v == 0:
            return "0"
        mag = math.floor(math.log10(abs(v)))
        r = round(v, -mag + 2)
        if abs(r) >= 100:
            return str(int(round(r)))
        return f"{r:.{max(0, 2 - mag)}f}"
    return quote(str(v))


def quote(text: str, limit: int = 200) -> str:
    """Text from files, as a quoted value that cannot close the facts block or pass for an instruction."""
    t = re.sub(r"[\x00-\x1f\x7f]", " ", str(text))[:limit]
    t = t.replace("<", "‹").replace(">", "›").replace("{", "(").replace("}", ")").replace('"', "'")
    return f'"{t}"'


@dataclass
class Facts:
    lines: list[tuple[str, str, Any, str]] = field(default_factory=list)   # (heading, key, value, note)
    heading: str = ""

    def section(self, title: str) -> "Facts":
        self.heading = title
        return self

    def add(self, key: str, value: Any, note: str = "") -> None:
        self.lines.append((self.heading, key, value, note))

    def extend(self, other: "Facts") -> "Facts":
        self.lines.extend(other.lines)
        return self

    def values(self) -> dict[str, Any]:
        return {k: v for _, k, v, _ in self.lines}

    def text(self) -> str:
        out, last = [], None
        for heading, key, value, note in self.lines:
            if heading != last:
                if out:
                    out.append("")
                out.append(f"# {heading}")
                last = heading
            out.append(f"{key} = {fmt_fact(value)}" + (f"   ({note})" if note else ""))
        return "\n".join(out)

    def block(self) -> str:
        return "<facts>\n" + self.text() + "\n</facts>"

    def __bool__(self) -> bool:
        return bool(self.lines)


# --------------------------------------------------------------------------------------------------------------
# Access to the analysis object
# --------------------------------------------------------------------------------------------------------------
def rows(table: dict | None) -> list[dict]:
    if not table:
        return []
    cols = table.get("columns") or []
    return [dict(zip(cols, r)) if isinstance(r, (list, tuple)) else dict(r) for r in table.get("rows") or []]


def wells_by_id(analysis: dict) -> dict:
    return {w["well"]: w for w in analysis.get("wells") or []}


def bead_ids(analysis: dict) -> list[str]:
    return [b["id"] for b in analysis.get("beads") or []]


def bead_info(analysis: dict, bead: str) -> dict:
    return next((b for b in analysis.get("beads") or [] if b.get("id") == bead), {})


def curve_keys(analysis: dict) -> list[str]:
    return list((analysis.get("curves") or {}).keys())


def curve_prefix(key: str, curve: dict | None = None) -> str:
    """The prefix of the facts of one curve: B3.curve for the default calibration set, B3@K1.curve for another,
    so that two curves of one analyte never share a key."""
    bead = (curve or {}).get("bead") or str(key).split("@")[0]
    cal = str((curve or {}).get("set") or (str(key).split("@")[1] if "@" in str(key) else "1"))
    return f"{bead}.curve" if cal in ("", "1") else f"{bead}@{cal}.curve"


def sample_codes(analysis: dict) -> dict[str, str]:
    """A stable short code for every line of results, that is one sample in one group at one dilution (R01, R02,
    ...), in the order of the analysis."""
    return {s["key"]: f"R{i + 1:02d}" for i, s in enumerate(analysis.get("samples") or []) if s.get("key")}


def _median(values):
    v = sorted(x for x in values if isinstance(x, (int, float)) and math.isfinite(x))
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def plate_typical(analysis: dict) -> dict:
    """Median bead count per bead and median number of events in the gates over all non-empty wells."""
    sig = rows(analysis.get("signals"))
    wells = wells_by_id(analysis)
    out = {"in_gates": _median([w.get("n_in_gates") for w in wells.values() if w.get("type") != "empty"])}
    for b in bead_ids(analysis):
        out[b] = _median([r.get("n") for r in sig if r.get("bead") == b])
    return out


# --------------------------------------------------------------------------------------------------------------
# Facts for each task
# --------------------------------------------------------------------------------------------------------------
def panel_facts(analysis: dict, facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    f.section("Panel: beads in order of classification within each size class (A small, B large)")
    for b in analysis.get("beads") or []:
        f.add(f"{b['id']}.analyte", b.get("analyte") or "", f"size class {b.get('size')}")
    unit = next((b.get("unit") for b in analysis.get("beads") or [] if b.get("unit")), None)
    if unit:
        f.add("unit", unit)
    return f


def well_facts(analysis: dict, well: str, *, verdicts: bool = False, names: bool = True,
               facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    w = wells_by_id(analysis).get(well)
    f.section(f"Well {well}")
    if not w:
        f.add(f"{well}.exists", False)
        return f
    f.add(f"{well}.type", w.get("type") or "")
    if w.get("type") == "standard":
        f.add(f"{well}.level", w.get("level"), "standard level; 0 is the blank")
    if names and w.get("name"):
        f.add(f"{well}.name", w.get("name"))
    if names and w.get("group"):
        f.add(f"{well}.group", w.get("group"))
    if w.get("dilution"):
        f.add(f"{well}.dilution", w.get("dilution"))
    if w.get("set") not in (None, "", "1"):
        f.add(f"{well}.set", w.get("set"), "calibration set")
    f.add(f"{well}.events", w.get("n_events"), "all recorded events")
    f.add(f"{well}.in_gates", w.get("n_in_gates"), "events inside the ovals")
    typical = plate_typical(analysis)
    if typical.get("in_gates") is not None:
        f.add("plate.in_gates_median", typical["in_gates"], "median over the wells of the plate")
    for size, g in sorted((w.get("gates") or {}).items()):
        if isinstance(g, dict):
            f.add(f"{well}.gate_{size}.placement", g.get("placement") or "", "how the oval was placed")
    if verdicts and w.get("status"):
        f.add(f"{well}.status", w.get("status"), "rule-based status")
    f.section(f"Beads in well {well}")
    statuses = {r["bead"]: r.get("status") for r in rows(analysis.get("concentrations"))
                if r.get("well") == well} if verdicts else {}
    for r in rows(analysis.get("signals")):
        if r.get("well") != well:
            continue
        b = r.get("bead")
        analyte = bead_info(analysis, b).get("analyte")
        if analyte:
            f.add(f"{well}.{b}.analyte", analyte)
        if statuses.get(b):
            f.add(f"{well}.{b}.result_status", statuses[b])
        f.add(f"{well}.{b}.beads", r.get("n"), "beads counted")
        if r.get("n_used") is not None:
            f.add(f"{well}.{b}.used_beads", r["n_used"], "beads contributing to this signal")
        if typical.get(b) is not None:
            f.add(f"plate.{b}.beads_median", typical[b])
        f.add(f"{well}.{b}.signal", r.get("signal"), "reported reporter signal")
        if r.get("cv") is not None:
            f.add(f"{well}.{b}.cv_pct", r.get("cv"), "robust CV of the reporter signal, %")
        if r.get("split"):
            f.add(f"{well}.{b}.populations", r.get("basis") or r.get("choice") or "split", "review in Signals")
        if r.get("minority") is not None:
            f.add(f"{well}.{b}.minority_pct", r.get("minority"), "% of beads outside the main population")
        if r.get("drift_pct"):
            f.add(f"{well}.{b}.drift_pct", r.get("drift_pct"), "change of signal during acquisition, %")
        if r.get("class_shift_pct"):
            f.add(f"{well}.{b}.class_shift_pct", r.get("class_shift_pct"), "shift of the classification signal, %")
        if r.get("saturated"):
            f.add(f"{well}.{b}.saturated", True)
    if verdicts:
        review_facts(analysis, wells=[well], facts=f)
    return f


def sheet_facts(analysis: dict, *, verdicts: bool = False, facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    f.section("Plate")
    wells = wells_by_id(analysis)
    f.add("plate.wells_with_events", sum(1 for w in wells.values() if w.get("type") not in ("empty", None)))
    typical = plate_typical(analysis)
    if typical.get("in_gates") is not None:
        f.add("plate.in_gates_median", typical["in_gates"], "median events inside the ovals")
    f.section("Events inside the ovals, per well")
    for name in sorted(wells, key=lambda x: (x[0], int(x[1:]) if x[1:].isdigit() else 0)):
        w = wells[name]
        if w.get("type") == "empty":
            continue
        f.add(f"{name}.in_gates", w.get("n_in_gates"), w.get("type") or "")
        if verdicts and w.get("status") not in (None, "ok"):
            f.add(f"{name}.status", w.get("status"), "rule-based status")
    return f


def curve_facts(analysis: dict, key: str, *, verdicts: bool = True, facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    c = (analysis.get("curves") or {}).get(key)
    bead = (c or {}).get("bead") or key.split("@")[0]
    b = bead_info(analysis, bead)
    f.section(f"Standard curve of {bead} ({b.get('analyte', '')})")
    if not c:
        f.add(f"{bead}.curve.exists", False)
        return f
    p = curve_prefix(key, c)
    f.add(f"{p}.model", c.get("model") or "")
    if c.get("objective"):
        f.add(f"{p}.objective", c.get("objective"))
    lim = c.get("limits") or {}
    for k, note in (("lod", "limit of detection, concentration"), ("lloq", "lower limit of quantification"),
                    ("uloq", "upper limit of quantification"), ("blank_signal", "mean signal of the blanks")):
        if k in lim:
            f.add(f"{p}.{k}", lim.get(k), note)
    params = c.get("params") or {}
    for k, note in (("a", "signal without analyte (lower asymptote)"), ("d", "signal at saturation (upper asymptote)"),
                    ("c", "concentration at the midpoint"), ("b", "steepness")):
        if k in params:
            f.add(f"{p}.{k}", params.get(k), note)
    if b.get("top"):
        f.add(f"{bead}.top_standard", b.get("top"), "nominal concentration of the top standard")
    if c.get("reason"):
        f.add(f"{p}.model_choice", c.get("reason"), "how the program chose between 4PL and 5PL")
    if verdicts:
        if c.get("quality"):
            f.add(f"{p}.quality", c.get("quality"), "rule-based quality")
        if c.get("message"):
            f.add(f"{p}.message", c.get("message"))
        limits_basis(c, p, f, analysis)
    f.section(f"Standard wells of {bead}")
    for pt in c.get("points") or []:
        w = pt.get("well")
        f.add(f"{w}.{bead}.level", pt.get("level"))
        f.add(f"{w}.{bead}.nominal", pt.get("nominal"), "nominal concentration")
        f.add(f"{w}.{bead}.signal", pt.get("signal"))
        if pt.get("recovery") is not None:
            f.add(f"{w}.{bead}.recovery_pct", pt.get("recovery"), "back-calculated / nominal, %")
        if not pt.get("used", True):
            f.add(f"{w}.{bead}.used", False, "not used in the fit")
        if verdicts and pt.get("influence_pct"):
            f.add(f"{w}.{bead}.influence_pct", pt.get("influence_pct"), "largest change of a result if left out, %")
    return f


def remaining_upper_bounds(c: dict, analysis: dict) -> tuple[int, list[str]] | None:
    """Check the same sample signals against the alternate fit, without making an edit.

    Only consider wells already reported above the upper limit for this calibration set.
    Both logistic models increase with concentration, so a signal above the fitted signal
    at the alternative ULOQ will still be reported as a lower bound.
    """
    from ..engine.curves import curve

    alt = c.get("without_pending") or {}
    params = alt.get("params") or {}
    upper = (alt.get("limits") or {}).get("uloq")
    coefficients = [params.get(k) for k in ("a", "d", "c", "b", "g")]
    if not upper or any(x is None for x in coefficients):
        return None
    samples = {w["well"] for w in analysis.get("wells", []) if w.get("type") == "sample"
               and (w.get("set") or "1") == (c.get("set") or "1")}
    high = {r["well"] for r in rows(analysis.get("concentrations")) if r.get("well") in samples
            and r.get("bead") == c.get("bead") and r.get("status") == "above ULOQ"}
    if not high:
        return None
    signals = {r["well"]: r["signal"] for r in rows(analysis.get("signals")) if r.get("well") in high
               and r.get("bead") == c.get("bead") and r.get("signal") is not None}
    if len(signals) != len(high):
        return None
    threshold = float(curve(upper, coefficients))
    remaining = [w for w in high if signals[w] > threshold]
    return len(high), sorted(remaining, key=lambda well: (well[0], int(well[1:])))


def limits_basis(c: dict, p: str, f: Facts, analysis: dict | None = None) -> None:
    """What the limits of a curve depend on: the standard wells that await a decision (and the limits without
    them), and the levels that fail the criteria of the quantifiable range, with the reason."""
    current = c.get("limits") or {}
    if current.get("basis"):
        f.add(f"{p}.lod_basis", current["basis"])
    if c.get("waits_for"):
        wp = c.get("without_pending") or {}
        lim = wp.get("limits") or {}
        f.add(f"{p}.waits_for", " ".join(c["waits_for"]),
              "standard wells awaiting the scientist's decision (keep or leave out); the limits are computed with them")
        for well in c["waits_for"]:
            point = next((pt for pt in c.get("points", []) if pt.get("well") == well), {})
            level = point.get("level")
            reason = next((item.get("title") for item in (analysis or {}).get("review", [])
                           if item.get("kind") == "standard_pending" and well in item.get("wells", [])), None)
            why = [reason or "awaiting a decision on the standard"]
            if level is not None:
                why.append(f"standard C{level}")
            if point.get("recovery") is not None:
                why.append(f"recovery {fmt_fact(point['recovery'])}%")
            f.add(f"{p}.pending.{well}", ", ".join(why), "included until the scientist decides")
        if lim:
            for key in ("lod", "lloq", "uloq"):
                f.add(f"{p}.{key}_without_waiting_wells", lim.get(key))
            effect = remaining_upper_bounds(c, analysis or {})
            if effect:
                total, remaining = effect
                f.add(f"{p}.currently_above_uloq", total, "sample wells above the current ULOQ")
                f.add(f"{p}.still_above_uloq_without_waiting_wells", len(remaining),
                      "sample wells still above the alternative ULOQ after refitting")
                if remaining:
                    f.add(f"{p}.remaining_upper_range_wells", " ".join(remaining),
                          "these wells would still read > even if the pending standards were excluded")
    crit = c.get("criteria") or {}
    lo, hi = (crit.get("recovery") or [75, 125])[:2]
    max_cv = crit.get("max_cv")
    fails = []
    if c.get("levels"):
        f.add(f"{p}.range_rule", "Longest run of qualifying levels. An internal failure may split the range. "
              "A signal above the ULOQ alone does not establish saturation.")
    for lv in c.get("levels") or []:
        if lv.get("passes") or lv.get("level") in (0, None):
            continue
        why = []
        if lv.get("below_lod"):
            why.append("nominal concentration below LOD")
        if lv.get("passes_as_end"):
            why.append("acceptable at an endpoint only")
        rec = [r for r in lv.get("recovery") or [] if r is not None]
        if any(r < lo or r > hi for r in rec):
            why.append(f"recovery {', '.join(f'{r:g}%' for r in rec)} outside {lo:g} to {hi:g}%")
        if max_cv is not None and lv.get("cv") is not None and lv["cv"] > max_cv:
            why.append(f"predicted CV {lv['cv']:g}% above {max_cv:g}%")
        if lv.get("missing"):
            why.append("no usable recovery")
        wells = ", ".join(pt["well"] for pt in c.get("points", []) if pt.get("level") == lv["level"]
                          and pt.get("used", True) and pt.get("well"))
        label = f"C{lv['level']}" + (f" ({wells})" if wells else "")
        fails.append(label + ": " + ("; ".join(why) or "fails the criteria"))
    if fails:
        f.add(f"{p}.levels_outside_range", " | ".join(fails),
              "standard levels that do not meet the criteria of the quantifiable range")


def curves_brief(analysis: dict, *, facts: Facts | None = None) -> Facts:
    """One short block per curve: limits, model choice, what the limits depend on (for questions about results)."""
    f = facts if facts is not None else Facts()
    curves = analysis.get("curves") or {}
    if not curves:
        return f
    f.section("Standard curves: limits and what they depend on")
    for key, c in curves.items():
        p = curve_prefix(key, c)
        lim = c.get("limits") or {}
        for k in ("lod", "lloq", "uloq"):
            if lim.get(k) is not None:
                f.add(f"{p}.{k}", lim.get(k))
        if c.get("model"):
            f.add(f"{p}.model", c.get("model"))
        if c.get("reason"):
            f.add(f"{p}.model_choice", c["reason"])
        if c.get("quality"):
            f.add(f"{p}.quality", c.get("quality"))
        limits_basis(c, p, f, analysis)
    return f


def sample_facts(analysis: dict, sample_key: str, *, facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    codes = sample_codes(analysis)
    code = codes.get(sample_key, "R??")
    s = next((x for x in analysis.get("samples") or [] if x.get("key") == sample_key), None)
    f.section(f"Sample {code}")
    if not s:
        f.add(f"{code}.exists", False)
        return f
    f.add(f"{code}.name", s.get("name") or "")
    if s.get("group"):
        f.add(f"{code}.group", s.get("group"))
    f.add(f"{code}.dilution", s.get("dilution"))
    f.add(f"{code}.wells", " ".join(s.get("wells") or []))
    for r in rows(analysis.get("summary")):
        if r.get("key") != sample_key:
            continue
        b = r.get("bead")
        f.add(f"{code}.{b}.in_well", r.get("in_well"), "concentration in the well")
        f.add(f"{code}.{b}.adjusted", r.get("adjusted"), "adjusted for dilution")
        result_status(f, code, b, r)
        if r.get("cv") is not None:
            f.add(f"{code}.{b}.cv_pct", r.get("cv"), "CV between replicate wells, %")
    return f


def result_status(f: Facts, code: str, bead: str, r: dict) -> None:
    key = f"{code}.{bead}"
    f.add(f"{key}.status", r.get("status") or "")
    if r.get("adjusted_bound") is not None:
        f.add(f"{key}.adjusted_bound", r["adjusted_bound"], "limit in the well times dilution")
    if r.get("n_wells") and r.get("n_used") != r.get("n_wells"):
        f.add(f"{key}.contributing", f"{r.get('n_used', 0)} of {r['n_wells']} wells")


def group_facts(analysis: dict, f: Facts, beads=None) -> list[str]:
    """Summarise comparable samples only. Keep dilutions, calibration sets and matrices separate."""
    samples = {s["key"]: s for s in analysis.get("samples", []) if s.get("group") and s.get("type") == "sample"}
    if len({s["group"] for s in samples.values()}) < 2:
        return []
    groups = defaultdict(list)
    for r in rows(analysis.get("summary")):
        s = samples.get(r.get("key"))
        if s and (not beads or r["bead"] in beads):
            groups[r["bead"], s["group"], s.get("dilution"), s.get("set"), s.get("matrix")].append(r)
    codes = sample_codes(analysis)
    f.section("Group comparisons at the same dilution. Medians and maxima use only quantifiable adjusted results")
    lines = []
    for i, ((bead, group, dilution, cal, matrix), items) in enumerate(groups.items(), 1):
        tag = f"{group}, 1:{dilution:g}" if dilution else str(group)
        if matrix:
            tag += f", {matrix}"
        if cal and cal != "1":
            tag += f", set {cal}"
        info = bead_info(analysis, bead)
        unit = info.get("unit") or ""
        counts = Counter(r.get("status") for r in items)
        tag += f", {len(items)} sample{'s' if len(items) != 1 else ''}, "
        tag += ", ".join(f"{n} {status}" for status, n in counts.items())
        for status, op in (("below LOD", "<"), ("above ULOQ", ">")):
            bounds = {r["adjusted_bound"] for r in items if r.get("status") == status
                      and r.get("adjusted_bound") is not None}
            if len(bounds) == 1:
                tag += f", {op} {fmt_fact(bounds.pop())} {unit}".rstrip()
        k = f"group{i}.{bead}"
        f.add(k, tag)
        quant = [(r["adjusted"], codes[r["key"]]) for r in items
                 if r.get("status") == "quantifiable" and r.get("adjusted") is not None]
        line = f"{info.get('analyte') or bead} · {tag}"
        if quant:
            median = _median(x for x, code in quant)
            f.add(k + ".median", median)
            value = max(x for x, _ in quant)
            leaders = ", ".join(code for x, code in quant if x == value)
            f.add(k + ".maximum", value, f"{leaders} in this group")
            line += f", median {fmt_fact(median)}, highest {fmt_fact(value)} {unit} ({leaders})"
        lines.append(line)
    return lines


def results_facts(analysis: dict, *, facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    codes = sample_codes(analysis)
    f.section("Samples")
    for s in analysis.get("samples") or []:
        code = codes.get(s.get("key"))
        if not code:
            continue
        f.add(f"{code}.name", s.get("name") or "")
        if s.get("group"):
            f.add(f"{code}.group", s.get("group"))
        f.add(f"{code}.dilution", s.get("dilution"))
        f.add(f"{code}.wells", " ".join(s.get("wells") or []))
    f.section("Results adjusted for dilution, with status")
    for r in rows(analysis.get("summary")):
        code = codes.get(r.get("key"))
        if not code:
            continue
        b = r.get("bead")
        f.add(f"{code}.{b}.adjusted", r.get("adjusted"))
        result_status(f, code, b, r)
    curves_brief(analysis, facts=f)
    group_facts(analysis, f)
    return f


def dilution_facts(analysis: dict, *, facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    f.section("Samples measured at several dilutions")
    for i, d in enumerate(analysis.get("dilutions") or []):
        name = d.get("name") or f"sample {i + 1}"
        k = f"D{i + 1:02d}"
        f.add(f"{k}.name", name)
        if d.get("group"):
            f.add(f"{k}.group", d.get("group"))
        f.add(f"{k}.bead", d.get("bead"))
        for pt in d.get("points") or []:
            f.add(f"{k}.at_{fmt_fact(pt.get('dilution'))}.adjusted", pt.get("adjusted"), pt.get("status") or "")
        f.add(f"{k}.max_fold", d.get("max_fold"), "largest ratio between dilutions")
        if d.get("suggested_dilution"):
            f.add(f"{k}.suggested_dilution", d.get("suggested_dilution"), "suggested by the rules")
    out_of_range = {}
    for r in rows(analysis.get("summary")):
        st = r.get("status") or ""
        if st in ("above ULOQ", "below LOD", "detected, below LLOQ"):
            out_of_range.setdefault(st, 0)
            out_of_range[st] += 1
    f.section("Results outside the quantifiable range")
    for st, n in out_of_range.items():
        f.add(f"count.{st.replace(' ', '_').replace(',', '')}", n)
    return f


def review_facts(analysis: dict, *, item: str | None = None, wells: list[str] | None = None,
                 facts: Facts | None = None) -> Facts:
    f = facts if facts is not None else Facts()
    items = analysis.get("review") or []
    chosen = [i for i in items if (item is None or i.get("id") == item) and
              (wells is None or set(i.get("wells") or []) & set(wells))]
    if not chosen:
        return f
    f.section("Items for review raised by the rules of the application")
    for i, it in enumerate(chosen):
        k = f"item{i + 1}"
        f.add(f"{k}.id", it.get("id") or "")
        f.add(f"{k}.kind", it.get("kind") or "")
        f.add(f"{k}.severity", it.get("severity") or "")
        f.add(f"{k}.title", it.get("title") or "")
        if it.get("detail"):
            f.add(f"{k}.detail", (it.get("detail") or "")[:300])
        if it.get("wells"):
            f.add(f"{k}.wells", " ".join(it.get("wells") or []))
        if it.get("beads"):
            f.add(f"{k}.beads", " ".join(it.get("beads") or []))
    return f
