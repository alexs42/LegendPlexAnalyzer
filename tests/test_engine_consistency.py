"""Regression tests: size classes kept apart in displaced wells, broad distributions, shifted classification, ladders,
messages about dilutions, layouts, sessions, cached results and reopened decisions."""
from __future__ import annotations

import numpy as np
import pytest

from conftest import table
from legendplex_analyzer.engine import analysis, gating, signals
from legendplex_analyzer.engine.session import EditError
from test_engine_warnings import build, ids


def _well(an, w):
    return next(x for x in an["wells"] if x["well"] == w)


def _item(an, iid):
    return next((i for i in an["review"] if i["id"] == iid), None)


# --------------------------------------------------------------------------------------------------
# Size classes of a displaced well are fitted together and never exchanged
# --------------------------------------------------------------------------------------------------
def _exchange_plate(folder):
    """Two analytes of different size classes whose classification levels coincide. In A5 the whole well moved by the
    plate's distance from class A to class B, so the small beads sit in the old oval of the large beads; in C5 the whole
    well moved the other way, so the large beads sit in the old oval of the small beads."""
    def move(w, d, c):
        d[400:, :2] *= [1.46, 2.10]
        if w == "A5":
            d[:, :2] *= [1.46, 2.10]
        if w == "C5":
            d[:, :2] *= [0.68, 0.49]
    return build(folder, ("A5", "B4"), positions=[4.134, 4.135], change=move,
                 examples={w + "5": [1000, 10000] for w in "ABCD"})


def test_a_class_never_reports_the_beads_of_the_other_class(tmp_path):
    en, s = _exchange_plate(tmp_path)
    an = en.compute(s)
    sig = table(an, "signals", "well", "bead")
    conc = table(an, "concentrations", "well", "bead")
    # before the refit: the oval that holds the other class's beads reports nothing
    assert _well(an, "A5")["gates"]["B"].get("withheld") and _well(an, "A5")["gates"]["B"]["n"] == 0
    assert _well(an, "C5")["gates"]["A"].get("withheld") and _well(an, "C5")["gates"]["A"]["n"] == 0
    for w, b in (("A5", "B4"), ("C5", "A5")):
        assert sig[(w, b)]["n_used"] == 0 and conc[(w, b)]["status"] == "not reportable"
    item = _item(an, "gate:A5:displaced")
    assert item["severity"] == "decide" and "holds the beads of size class A" in item["title"]
    assert "never reports the beads of another size class" in item["detail"]
    # the refit assigns the clusters jointly: every event of the right class, the right values
    for w in ("A5", "C5"):
        edit = _item(an, f"gate:{w}:displaced")["actions"][0]["edit"]
        st = en.apply(s, [edit])
        z = en.compute(st)
        lab = en.labels(st, w)
        for i, b in enumerate(("A5", "B4")):
            mine = lab["bead"] == i
            assert mine.sum() > 250 and not np.any((lab["rep"][mine] > 5000) != (i == 1))
        zs = table(z, "signals", "well", "bead")
        assert abs(zs[(w, "A5")]["signal"] / 1000 - 1) < 0.05 and abs(zs[(w, "B4")]["signal"] / 10000 - 1) < 0.05
        assert not [i for i in ids(z, w) if i.startswith("gate:")]


def test_refitting_one_class_onto_the_other_class_is_refused(tmp_path):
    en, s = _exchange_plate(tmp_path)
    with pytest.raises(EditError, match="holds the cluster that belongs to size class A"):
        en.apply(s, [{"type": "refit_gate", "scope": "A5", "size": "A"}])


@pytest.mark.parametrize("levels", [(3.5, 4.0), (4.134, 4.135)])
def test_a_class_whose_cluster_is_missing_gets_no_signal_after_the_refit(tmp_path, levels):
    def move(w, d, c):
        d[400:, :2] *= [1.46, 2.10]
        if w == "A5":
            # only the small beads remain, in the large beads' old oval; the large beads are lost
            d[:, :2] *= [1.46, 2.10]
            d[400:, :2] *= 0.05
            d[400:, 2] *= 0.001
    en, s = build(tmp_path, ("A5", "B4"), positions=list(levels), change=move, examples={w + "5": [1000, 10000] for w in "ABCD"})
    if levels[1] - levels[0] < 0.01:
        # one cluster whose classification fits both classes: its class cannot be told, so the fit is refused
        with pytest.raises(EditError, match="Draw the oval by hand"):
            en.apply(s, [{"type": "refit_gate", "scope": "A5", "size": "all"}])
        return
    st = en.apply(s, [{"type": "refit_gate", "scope": "A5", "size": "all"}])
    z = en.compute(st)
    sig = table(z, "signals", "well", "bead")
    assert sig[("A5", "B4")]["n_used"] == 0
    assert abs(sig[("A5", "A5")]["signal"] / 1000 - 1) < 0.05 and sig[("A5", "A5")]["n_used"] > 250
    w = _well(z, "A5")["gates"]
    assert w["B"]["placement"] == "fitted" and w["B"]["cx"] > w["A"]["cx"]


def test_overlap_is_judged_on_the_outlines(tmp_path):
    p = gating.Ellipse(0, 0, 1, 1, 0)
    ang = np.deg2rad(0.5)
    assert gating.overlaps(p, gating.Ellipse(1.99998 * np.cos(ang), 1.99998 * np.sin(ang), 1, 1, 0))
    assert not gating.overlaps(p, gating.Ellipse(2.00002, 0, 1, 1, 0))

    def mix(w, d, c):
        d[400:, :2] *= [1.46, 2.10]
    en, s = build(tmp_path, ("A4", "B3"), positions=[3.1, 3.1], change=mix, examples={"A5": [1000, 10000]})
    el = {"rx": 16500, "ry": 16500, "angle": 0, "cx": 50000, "cy": 20000}
    st = en.apply(s, [{"type": "set_gate", "size": "A", "scope": "A5", "ellipse": el},
                      {"type": "set_gate", "size": "B", "scope": "A5", "ellipse": dict(el, cx=73000, cy=42000)}])
    a = en.compute(st)
    item = _item(a, "gate:overlap")
    assert item and "A5" in item["wells"] and "No event lies in the shared area" in item["detail"]
    # a plate refit that would overlap the other plate oval is refused
    g = _well(en.compute(s), "A1")["gates"]
    alt = en.apply(s, [{"type": "set_gate", "size": "A", "scope": "plate", "ellipse": dict({k: g["A"][k] for k in ("cx", "cy", "rx", "ry", "angle")}, cx=29000)},
                       {"type": "set_gate", "size": "B", "scope": "plate", "ellipse": {k: g["A"][k] for k in ("cx", "cy", "rx", "ry", "angle")}}])
    with pytest.raises(EditError, match="would overlap the plate oval of size class B"):
        en.apply(alt, [{"type": "refit_gate", "size": "A", "scope": "plate"}])


# --------------------------------------------------------------------------------------------------
# Broad distributions: the observed spread decides, noise only near zero
# --------------------------------------------------------------------------------------------------
def test_a_broad_distribution_reports_its_peak_on_a_plate_with_noisy_blanks(tmp_path):
    rng = np.random.default_rng(5)

    def change(w, d, c):
        if w == "A1":                       # the blank standard: detector noise around zero
            d[:, 3] = d[:, 3] + rng.normal(0, 150, len(d))
        if w == "A5":                       # half the beads near 1,000, half spread around 2,500
            k = len(d) // 2
            d[:k, 3] = 1000 * rng.lognormal(0, 0.12, k)
            d[k:, 3] = 2500 * rng.lognormal(0, 0.3, len(d) - k)
    en, s = build(tmp_path, ("B3",), change=change, examples={"A5": [5000], "B5": [6000]})
    an = en.compute(s)
    r = table(an, "signals", "well", "bead")[("A5", "B3")]
    assert r["basis"].startswith("peak") and abs(r["signal"] / 1000 - 1) < 0.15
    # near zero the noise is removed from the spread before the rule is applied
    v = np.random.default_rng(1).normal(300, 160, 400)
    assert signals.summarize(v, None, {}, w=300.0, noise=150.0)["basis"].startswith("median")


# --------------------------------------------------------------------------------------------------
# Replicates: a number and a bound are not averaged; unavailable limits are never shown as censored
# --------------------------------------------------------------------------------------------------
def test_a_tie_between_numbers_and_bounds_is_not_averaged():
    from legendplex_analyzer.engine import quant
    num = {"status": "quantifiable", "value": 10.0, "bound": None, "draws": None, "well": "A5"}
    low = {"status": "below LOD", "value": None, "bound": 2.0, "draws": None, "well": "B5"}
    c = quant.combine([num, low])
    assert c["value"] is None and c["bound"] is None and c["status"] == "not reportable" and "not averaged" in c["note"]
    assert quant.combine([low, num]) == c
    c = quant.combine([num, dict(num, value=12.0, well="C5"), low])
    assert c["value"] == pytest.approx((10 * 12) ** 0.5) and "not part of the mean" in c["note"]
    unavailable = {"status": "limits unavailable", "value": None, "bound": None, "draws": None, "well": "C5"}
    for entries in ([low, unavailable], [low, low, unavailable], [low, dict(unavailable, value=5.0)]):
        c = quant.combine(entries)
        assert c["status"] == "limits unavailable" and c["value"] is None and c["bound"] is None


# --------------------------------------------------------------------------------------------------
# A plate-wide dilution effect names the samples that go against it
# --------------------------------------------------------------------------------------------------
def test_samples_against_a_plate_wide_dilution_effect_are_named(tmp_path):
    from legendplex_analyzer.engine import importer, simulate
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 5, [{"kind": "matrix", "well": "A3"}], folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    series = {}
    for w, e in st["session"]["wells"].items():
        if e.get("type") == "sample":
            series.setdefault((e["name"], e["group"]), []).append((e["dilution"], w))
    first, fourth = sorted(series)[0], sorted(series)[3]
    (_, w1), (_, w2), (_, w3), (_, w4) = sorted(series[first])
    files = {r["well"]: r["file"] for r in st["session"]["source"]["files"] if r.get("well")}
    relabel = {x: dict(st["session"]["wells"][x], dilution=5.0) for _d, x in sorted(series[fourth])[-2:]}
    st2 = en.apply(st, [{"type": "assign_file", "file": files[w1], "well": w3}, {"type": "assign_file", "file": files[w3], "well": w1},
                        {"type": "assign_file", "file": files[w2], "well": w4}, {"type": "assign_file", "file": files[w4], "well": w2},
                        {"type": "set_wells", "wells": relabel}])
    item = _item(en.compute(st2), "dil:plate")
    n_total = len(series)
    assert f"In {n_total - 2} of {n_total} samples" in item["detail"] and "per sample" in item["detail"] and "per analyte" in item["detail"]
    assert f"{first[0]} ({first[1]}) does not follow this pattern" in item["detail"] and "probably exchanged" in item["detail"]
    assert f"{fourth[0]} ({fourth[1]}) goes the other way" in item["detail"] and "plate map is probably wrong" in item["detail"]


# --------------------------------------------------------------------------------------------------
# A well whose scatter and classification both moved; a well that moved during the acquisition
# --------------------------------------------------------------------------------------------------
def test_shifted_scatter_and_classification_are_found_and_refitted_together(tmp_path):
    from legendplex_analyzer.engine import importer, simulate
    defects = [{"kind": "moved", "well": "E5", "fsc": 0.80, "ssc": 0.85}, {"kind": "class_shift", "well": "E5", "factor": 0.8},
               {"kind": "moved", "well": "E8", "fsc": 1.0, "ssc": 1.4, "split": True}]
    _f, truth = simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 6, defects, folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    a = en.compute(st)
    item = _item(a, "gate:E5:displaced")
    assert item and "classification signal reads -20%" in item["detail"] and "move the bands" in item["actions"][0]["label"]
    st2 = en.apply(st, [item["actions"][0]["edit"]])
    assert "identity bands of well E5 were moved" in st2["log"][-1]["summary"]
    z = en.compute(st2)
    sig = table(z, "signals", "well", "bead")
    rows = [t for t in truth["beads"] if t["well"] == "E5"]
    assert np.median([sig[("E5", t["bead"])]["n"] / t["n_true"] for t in rows]) > 0.75
    assert max(abs(sig[("E5", t["bead"])]["signal"] / t["signal"] - 1) for t in rows) < 0.05
    assert not [i for i in ids(z, "E5") if i.startswith(("gate:", "class-shift:", "count:"))]
    moved = _item(a, "gate:E8:displaced")
    assert moved["title"].endswith("moved during the acquisition") and "the first 50%" in moved["detail"]


# --------------------------------------------------------------------------------------------------
# Ladders: one stretch for both size classes; unusual spacing is confirmed once; few peaks name no bead as known
# --------------------------------------------------------------------------------------------------
def _lv(positions, n=400, seed=0):
    rng = np.random.default_rng(seed)
    return np.concatenate([rng.normal(p, 0.012, n) for p in positions])


def test_the_usual_stretch_is_accepted_silently_and_an_unusual_one_is_confirmed_once():
    ids = ["B2", "B3", "B4", "B5", "B6", "B7", "B9"]
    for stretch, quiet in ((1.15, True), (0.95, True), (0.80, False), (1.30, False)):
        _b, info = gating.derive_bands([_lv(3.0 + stretch * gating.expected_positions(ids, "B"))], ids, "B")
        assert not info["ambiguous"], info["message"]
        assert (info["unusual"] is None) == quiet, (stretch, info["unusual"])
        if not quiet:
            assert f"{stretch:.2f} times as far apart" in info["unusual"]["message"]


def test_the_stretch_of_one_class_identifies_the_beads_of_the_other():
    a_ids = ["A4", "A5", "A6", "A7", "A8", "A10"]
    s = 0.77
    a_lv = _lv(2.6 + s * gating.expected_positions(a_ids, "A"), seed=1)
    # the panel expects B3, B4 and B5; the well holds B3, B5 and B6 (three peaks that alone would fit B3 to B5 at a stretch of 1.17)
    exp_b = dict(zip(["B3", "B4", "B5", "B6"], gating.expected_positions(["B3", "B4", "B5", "B6"], "B")))
    b_lv = _lv([3.0 + s * exp_b[b] for b in ("B3", "B5", "B6")], seed=2)
    alone = gating.derive_bands([b_lv], ["B3", "B4", "B5"], "B")[1]
    assert not alone["ambiguous"], "three peaks alone cannot show the replacement"
    joint = gating.derive_plate_bands({"A": ([a_lv], a_ids), "B": ([b_lv], ["B3", "B4", "B5"])})
    info = joint["B"][1]
    assert info["ambiguous"] and abs(info["ladder"]["common_stretch"] - s) < 0.05
    assert joint["A"][1]["unusual"] and not joint["A"][1]["ambiguous"]


def test_with_two_peaks_a_missing_bead_is_not_named_as_known():
    exp = dict(zip(["B3", "B4", "B5"], gating.expected_positions(["B3", "B4", "B5"], "B")))
    _b, info = gating.derive_bands([_lv([3.0, 3.0 + exp["B5"] - exp["B3"]])], ["B3", "B4", "B5"], "B")
    assert info["ambiguous"] and info["message"].startswith("One of B4 and B5 is missing; the remaining peak fits B5 better")


def test_refitting_an_oval_keeps_the_warning_about_a_missing_bead(tmp_path):
    exp = gating.expected_positions(["B3", "B4", "B5"], "B")
    en, s = build(tmp_path, ("B3", "B4", "B5"), positions=[3.0 + exp[0], 3.0 + exp[2]], examples={"A5": [1000, 2000]})
    assert "band:B:ladder" in ids(en.compute(s))
    st = en.apply(s, [{"type": "refit_gate", "scope": "plate", "size": "B"}])
    assert "band:B:ladder" in ids(en.compute(st))


# --------------------------------------------------------------------------------------------------
# Cached analyses equal fresh ones after any sequence of edits
# --------------------------------------------------------------------------------------------------
def _random_edit(rng, st, en, an):
    s = st["session"]
    wells = sorted(w for w in s["wells"])
    samples = [w for w in wells if s["wells"][w]["type"] in ("sample", "control")]
    stds = [w for w in wells if s["wells"][w]["type"] == "standard"]
    beads = [b["id"] for b in s["panel"]["beads"]]
    w = lambda pool: pool[int(rng.integers(len(pool)))]
    kind = int(rng.integers(19))
    if kind == 0:
        x = w(samples)
        return {"type": "set_wells", "wells": {x: {"name": w(["", "P", "Q", "R"]), "dilution": w([1, 2, 10]), "group": w(["", "g"])}}}
    if kind == 1:
        x = w(samples)
        return {"type": "set_wells", "wells": {x: {"type": "control", "name": "K", "expected": {w(beads): float(w([20, 100, 400]))},
                                                   "tolerance": w([None, 10.0, 50.0])}}}
    if kind == 2:
        p = {**s["panel"], "beads": [dict(b) for b in s["panel"]["beads"]]}
        b = p["beads"][int(rng.integers(len(beads)))]
        if rng.random() < 0.5:
            b["analyte"] = w(["IL-1", "IL-2", "TNF", b["id"]])
        else:
            b["top"] = float(w([2048, 4096, 8192]))
        return {"type": "set_panel", "panel": p}
    if kind == 3:
        return {"type": "exclude_standard", "well": w(stds), "bead": w(beads + ["all"]), "reason": "test"}
    if kind == 4:
        return {"type": "include_standard", "well": w(stds), "bead": w(beads + ["all"])}
    if kind == 5:
        return {"type": "set_curve", "bead": w(beads + ["all"]), "model": w(["auto", "4PL", "5PL"]), "weighting": w(["relative", "none", "1/y", "1/y2"]),
                "blank": bool(rng.random() < 0.7)}
    if kind == 6:
        return {"type": "set_limits", "preset": w(["exploratory", "stricter"])}
    if kind == 7:
        return {"type": "set_quant", "combine": w(["geometric", "arithmetic"])}
    if kind == 8:
        return {"type": "set_signal", "method": w(["main_median", "median", "geometric_mean", "trimmed_mean"]), "min_beads": int(w([20, 30, 60]))}
    if kind == 9:
        return {"type": "choose_population", "well": w(samples), "beads": [w(beads)], "which": w(["main", "lower", "upper"])}
    if kind == 10:
        g = (_well(an, w(samples))["gates"].get(w(["A", "B"])) or {})
        if g.get("cx") is None:
            return None
        f = float(w([0.8, 1.0, 1.3]))
        return {"type": "set_gate", "scope": w(samples + ["plate"]), "size": w(["A", "B"]),
                "ellipse": {"cx": g["cx"] * f, "cy": g["cy"], "rx": g["rx"], "ry": g["ry"], "angle": g["angle"]}}
    if kind == 11:
        return {"type": "refit_gate", "scope": w(samples), "size": "all"}
    if kind == 12:
        return {"type": "clear_well_gate", "well": w(samples), "size": w(["A", "B"])}
    if kind == 13:
        b = w(beads)
        v = s["bands"]["plate"].get(b)
        if not v:
            return None
        f = float(w([0.97, 1.0, 1.03]))
        return {"type": "set_band", "bead": b, "scope": w(samples + ["plate"]), "lo": v["lo"] * f, "hi": v["hi"] * f}
    if kind == 14:
        return {"type": "set_gating", "tightness": float(w([0.15, 0.2, 0.3]))}
    if kind == 15:
        files = [r["file"] for r in s["source"]["files"]]
        return {"type": "assign_file", "file": w(files), "well": w(samples)}
    if kind == 16:
        it = [i for i in an["review"] if not i.get("resolved")]
        return {"type": "resolve_item", "item": w(it)["id"], "resolution": "accepted"} if it else None
    if kind == 17:
        it = [i for i in an["review"] if i.get("resolved")]
        return {"type": "reopen_item", "item": w(it)["id"]} if it else None
    return {"type": "auto_gate"}


def _same(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        assert sorted(a) == sorted(b), path
        for k in a:
            _same(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list) and isinstance(b, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            _same(x, y, f"{path}[{i}]")
    elif isinstance(a, float) and isinstance(b, float):
        assert a == pytest.approx(b, rel=1e-6, abs=1e-9), path
    else:
        assert a == b, path


def test_cached_analyses_equal_fresh_ones_after_300_random_edits(tmp_path):
    def move(w, d, c):
        d[400:, :2] *= [1.46, 2.10]
        if w == "C5":
            d[:200, 3] *= 6.0
    en, s = build(tmp_path, ("A4", "B3"), positions=[3.2, 3.5], change=move,
                  examples={"A5": [400, 3000], "B5": [800, 900], "C5": [2000, 400], "D5": [50, 20000]})
    rng = np.random.default_rng(2026)
    st = s
    an = en.compute(st)
    applied = 0
    for step in range(300):
        e = _random_edit(rng, st, en, an)
        if e is None:
            continue
        try:
            st = en.apply(st, [e])
        except EditError:
            continue
        applied += 1
        an = en.compute(st, intervals="full")
        fresh = analysis.Engine(en.provider, n_boot=0, strict=True).compute(st, intervals="full")
        try:
            _same(an, fresh)
        except AssertionError as exc:
            raise AssertionError(f"edit {step} ({e['type']}): the cached analysis differs at {exc}") from None
    assert applied > 200


# --------------------------------------------------------------------------------------------------
# Layouts, sessions, grouping, decisions, weights and effects
# --------------------------------------------------------------------------------------------------
def test_layout_columns_with_underscores_and_hyphens_and_a_replicate_letter(tmp_path):
    from legendplex_analyzer.engine import plate
    p = tmp_path / "layout.csv"
    p.write_text("Well,sample_type,std_level,display_name,dilution-factor,Condition,Matrix\n"
                 "A1,standard,0,,,,\nA5,sample,,X,10,LPS,plasma\nB5,sample,,X,10,LPS,serum\n")
    lay = plate.read_layout(p)
    assert lay.columns["sample_type"] == "type" and lay.columns["dilution-factor"] == "dilution" and lay.columns["display_name"] == "name"
    assert lay["A5"]["dilution"] == 10 and (lay["A5"]["group"], lay["A5"]["matrix"]) == ("LPS", "plasma")
    assert (lay["B5"]["group"], lay["B5"]["matrix"]) == ("LPS", "serum")
    assert lay["B5"]["replicate"] == 1, "wells that differ in the matrix are not replicates"
    sug = plate.suggest({"A5": "Donor 2 1:10", "A6": "Donor 2 1:10 d"})["wells"]
    assert sug["A6"]["name"] == "Donor 2" and sug["A6"]["dilution"] == 10 and sug["A6"]["replicate"] == 2
    assert plate.parse_label("Std C3 d")[0]["level"] == 3


def test_sessions_of_an_earlier_format_are_refused(tmp_path):
    import json
    from legendplex_analyzer.engine import session
    h = session.History(session.new_state("x", {"files": []}))
    session.save(h, tmp_path)
    assert session.load(tmp_path).state["session"]["format"] == session.FORMAT
    data = json.loads((tmp_path / "session.json").read_text())
    data["format"] = "legendplex-analyzer-session/1"
    (tmp_path / "session.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="earlier session format"):
        session.load(tmp_path)


def test_one_well_twice_in_a_batch_and_unnamed_samples_are_kept_apart(tmp_path):
    en, s = build(tmp_path, ("B3",), examples={"A5": [1000], "B5": [2000]})
    with pytest.raises(EditError, match="given twice"):
        en.apply(s, [{"type": "set_wells", "wells": {"A5": {"dilution": 5}, "A05": {"dilution": 10}}}])
    st = en.apply(s, [{"type": "set_wells", "wells": {"A5": {"name": ""}, "B5": {"name": "unnamed well A5"}}}])
    an = en.compute(st)
    assert all(len(x["wells"]) == 1 for x in an["samples"] if x["wells"][0] in ("A5", "B5"))
    assert len([d for d in an["dilutions"] if d["bead"] == "B3" and d["name"] in ("", "unnamed well A5")]) == 2


def test_decisions_exist_only_for_present_items_and_reopen_on_a_new_file(tmp_path):
    def tiny(w, d, c):
        if w in ("A5", "B5"):
            d[20:, 2] = 0                      # few beads in both wells
    en, s = build(tmp_path, ("B3",), change=tiny, examples={"A5": [1000], "B5": [1100]})
    with pytest.raises(EditError, match="nothing to resolve"):
        en.apply(s, [{"type": "resolve_item", "item": "count:H12", "resolution": "accepted"}])
    st = en.apply(s, [{"type": "resolve_item", "item": "gate:B:A5:missing", "resolution": "accepted"}])
    assert _item(en.compute(st), "gate:B:A5:missing")["resolved"]
    files = {r["well"]: r for r in st["session"]["source"]["files"]}
    st2 = en.apply(st, [{"type": "assign_file", "file": files["B5"]["file"], "well": "A5"},
                        {"type": "assign_file", "file": files["A5"]["file"], "well": "B5"}])
    it = _item(en.compute(st2), "gate:B:A5:missing")
    assert not it["resolved"], "another file in the well reopens the decision"


def test_five_parameter_curves_with_linear_weights_settle_on_their_own_weights():
    from legendplex_analyzer.engine import curves
    x = np.array([0.0, 1, 4, 16, 64, 256, 1024, 4096])
    y = 100 + 50000 * x / (x + 1000)
    y[4] *= 3
    for model in ("5PL", "auto"):
        z = curves.fit_problems([dict(x=x, y=y, n_levels=7, weighting="1/y2", model=model)], n_boot=0)[0]
        f = z["fit"]
        if z["model"] == "5PL":
            pred = curves.curve(x, f["params"])
            assert f["weights_stable"]
            assert np.allclose(f["weights"], np.median(pred) / pred, rtol=1e-4)


def test_effects_follow_the_displayed_value_and_the_analyte_concerned(demo):
    state, eng, an, truth = demo
    out = eng.preview(state, [{"type": "exclude_standard", "well": "D02", "bead": "all", "reason": "test"}])
    assert not [e for e in out["effects"]["rows"] if e["well"] == "D2"]
    from legendplex_analyzer.engine import quant

    def shown(st, v, b):
        return quant.fmt(v) if st in quant.NUMERIC else quant.fmt(b) if st in ("below LOD", "above ULOQ") else ""
    assert out["effects"]["rows"]
    for e in out["effects"]["rows"]:
        assert e["status_before"] != e["status_after"] or \
            shown(e["status_before"], e["before"], e["bound_before"]) != shown(e["status_after"], e["after"], e["bound_after"])
    one = eng.preview(state, [{"type": "exclude_standard", "well": "D2", "bead": "A4", "reason": "test"}])
    assert {e["bead"] for e in one["effects"]["rows"]} <= {"A4"}


def test_dilution_decisions_wait_for_complete_intervals(tmp_path):
    def response(x):
        return 100 + 50000 * x / (x + 1000)
    # sample X at 1:1 in A5 and 1:10 in B5; the 1:10 well reads as if it held three times more than its dilution says
    en, s = build(tmp_path, ("B3", "B4", "B5"), n_boot=200,
                  examples={"A5": [response(40)] * 3, "B5": [response(12)] * 3})
    s = en.apply(s, [{"type": "set_wells", "wells": {"A5": {"name": "X", "dilution": 1}, "B5": {"name": "X", "dilution": 10}}}])
    en.compute(s, intervals="full")
    st = en.apply(s, [{"type": "set_curve", "bead": "all", "model": "4PL", "weighting": "none", "blank": True}])
    quick = en.compute(st)
    assert quick["intervals_pending"]
    assert all(d["disagree"] is None for d in quick["dilutions"] if d["name"] == "X" and d["max_fold"] and d["max_fold"] > 1.5)
    assert not [i for i in ids(quick) if i.startswith("dil:X")]
    full = en.compute(st, intervals="full")
    assert any(d["disagree"] for d in full["dilutions"] if d["name"] == "X")
    assert [i for i in ids(full) if i.startswith("dil:X")]
