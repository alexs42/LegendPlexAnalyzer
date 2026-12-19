"""Regression tests: cases in which a wrong number could appear without a warning, and wrong or missing messages."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from conftest import table
from legendplex_analyzer.engine import analysis, channels, curves, fcs, gating, importer, panels, plate, quant, session, signals, simulate
from legendplex_analyzer.engine.session import EditError

ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------------------------------
# A small synthetic plate: one standard series in column 1 and sample wells, the same beads in every well
# --------------------------------------------------------------------------------------------------
def response(x):
    return 100 + 50000 * x / (x + 1000)


def panel(ids, top=4096):
    return {"name": "Test", "top_confirmed": True, "beads": [{"id": b, "size": b[0], "analyte": b, "top": top} for b in ids]}


def build(folder, ids=("B3",), reps=1, examples=None, change=None, positions=None, wellid=True, n_boot=0, names=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7641)
    n = 400
    exp = gating.expected_positions(list(ids), ids[0][0])
    pos = positions or list(3.0 + exp)
    base = np.vstack([np.column_stack((rng.normal(50000, 1800, n), rng.normal(20000, 830, n), 10 ** rng.normal(m, .012, n))) for m in pos])
    template = rng.lognormal(0, .055, len(base))
    perm = rng.permutation(len(base))
    wells = {}
    for j in range(reps):
        for i, row in enumerate("ABCDEFGH"):
            wells[row + str(j + 1)] = {"type": "standard", "level": i}
    examples = examples or {"A5": 5000, "B5": 6000}
    files = []
    for ii, w in enumerate(list(wells) + list(examples)):
        if w in wells:
            lv = wells[w]["level"]
            y = response(4 ** (lv - 1) if lv else 0) * [1.005, .995, 1.004, .996, 1.002, .998, 1.004, .997][lv] * (1 + .01 * (int(w[1]) - 1))
            v = np.full(len(base), y)
        else:
            wells[w] = {"type": "sample", "name": w, "dilution": 1}
            y = examples[w]
            v = np.repeat(y, n) if np.ndim(y) == 1 else np.full(len(base), y)
        p = template * v
        data = np.column_stack([base, p, p * .5, np.arange(len(base))])
        chans = [{"name": k, "range": 262144} for k in ("FSC-A", "SSC-A", "APC-A", "PE-A", "FITC-A", "Time")]
        if change:
            change(w, data, chans)
        kw = {"$DATE": "05-JAN-2026", "$BTIM": f"09:{ii:02d}:00"}
        if wellid:
            kw["$WELLID"] = w
        name = (names or {}).get(w, w + ".fcs")
        fcs.write_fcs(folder / name, data[perm], chans, kw)
        files.append(folder / name)
    st, pr = importer.open_files(files)
    en = analysis.Engine(pr, n_boot=n_boot, strict=True)
    state = en.apply(st, [{"type": "set_panel", "panel": panel(ids)}, {"type": "set_wells", "wells": wells}])
    return en, state


def read(an, w="A5", b="B3"):
    r = table(an, "concentrations", "well", "bead")[(w, b)]
    return r["status"], r["in_well"], r["bound"]


def ids(an, well=None):
    return [i["id"] for i in an["review"] if not i.get("resolved") and (not well or well in i["wells"])]


# --------------------------------------------------------------------------------------------------
# 1. A wrong number without a warning
# --------------------------------------------------------------------------------------------------
def test_files_with_the_same_name_keep_their_wells(tmp_path):
    en, s = build(tmp_path / "p")
    p = tmp_path / "p"
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    (tmp_path / "x" / "sample.fcs").write_bytes((p / "A5.fcs").read_bytes())
    (tmp_path / "y" / "sample.fcs").write_bytes((p / "B5.fcs").read_bytes())
    files = [tmp_path / "x" / "sample.fcs", tmp_path / "y" / "sample.fcs"] + [p / f"{r}1.fcs" for r in "ABCDEFGH"]
    st, pr = importer.open_files(files)
    names = [r["file"] for r in st["session"]["source"]["files"][:2]]
    assert len(set(names)) == 2
    en2 = analysis.Engine(pr, n_boot=0, strict=True)
    st = en2.apply(st, [{"type": "set_panel", "panel": panel(["B3"])}, {"type": "set_wells", "wells": s["session"]["wells"]}])
    a, a0 = en2.compute(st), en.compute(s)
    assert read(a, "A5")[1] == pytest.approx(read(a0, "A5")[1]) and read(a, "B5")[1] == pytest.approx(read(a0, "B5")[1])


@pytest.mark.parametrize("counts,levels", [([300, 50, 300, 300], [3.3, 3.6, 3.9, 4.2]), ([300, 300, 300], [3.3, 3.9, 4.2]),
                                           ([300, 300], [3.3, 3.9]), ([300, 300, 300], [3.3, 3.6, 4.2])])
def test_identities_that_do_not_fit_the_reference_ladder_are_flagged(counts, levels):
    rng = np.random.default_rng(9)
    lv = np.hstack([rng.normal(x, .013, j) for x, j in zip(levels, counts)])
    bands, info = gating.derive_bands([lv], ["B3", "B4", "B5"], "B")
    # a decision (ambiguous), or a spacing outside the usual range that is confirmed once for the plate (unusual)
    assert (info["ambiguous"] and info["message"]) or (info["unusual"] and info["unusual"]["message"])


def test_beads_on_the_reference_ladder_are_assigned_without_comment_and_a_weak_peak_is_found():
    rng = np.random.default_rng(2)
    exp = gating.expected_positions(["B2", "B3", "B4", "B5", "B6", "B7", "B9"], "B")
    pos = 3.1 + 0.97 * exp
    counts = [400] * 7
    lv = np.hstack([rng.normal(x, .015, j) for x, j in zip(pos, counts)])
    _bands, info = gating.derive_bands([lv], ["B2", "B3", "B4", "B5", "B6", "B7", "B9"], "B")
    assert not info["ambiguous"]
    assert all(abs(info["assignment"][b] - p) < 0.03 for b, p in zip(info["assignment"], pos))
    counts[-1] = 6  # B9 nearly absent: a weak peak where the ladder predicts it
    lv = np.hstack([rng.normal(x, .015, j) for x, j in zip(pos, counts)])
    bands, info = gating.derive_bands([lv], ["B2", "B3", "B4", "B5", "B6", "B7", "B9"], "B")
    assert bands["B9"]["center"] == pytest.approx(pos[-1], abs=0.05) and info["ambiguous"]


def test_band_edits_keep_the_order_of_the_beads_in_every_well(tmp_path):
    en, s = build(tmp_path, ("B3", "B5"), examples={"A5": [1000, 10000]})
    B = en.compute(s)["plate"]["bands"]

    def setb(b, edges, scope="A5"):
        return {"type": "set_band", "scope": scope, "bead": b, "lo": edges[0], "hi": edges[1]}

    with pytest.raises(EditError, match="order of the beads|overlap"):
        en.apply(s, [setb("B3", [300, 400]), setb("B5", B["B3"]), setb("B3", B["B5"])])
    with pytest.raises(EditError, match="overlap"):
        en.apply(s, [setb("B5", [B["B3"][1] * 0.9, B["B5"][1]]), setb("B3", B["B3"], "plate")])


def test_cached_results_follow_reassigned_files_and_restored_channels(tmp_path):
    def shift(w, d, c):
        if w == "A5":
            d[:, 0] *= 1.09
            d[:, 3] *= np.where(d[:, 0] > 54500, 1.1, .9)
    en, s = build(tmp_path, change=shift)
    en.compute(s)
    st = en.apply(s, [{"type": "assign_file", "file": "B5.fcs", "well": "A5"}, {"type": "assign_file", "file": "A5.fcs", "well": "B5"}])
    en.compute(st)
    st = en.apply(st, [{"type": "set_gating", "max_shift": .16}])
    warm = en.compute(st)
    cold = analysis.Engine(en.provider, n_boot=0, strict=True).compute(st)
    assert warm["concentrations"] == cold["concentrations"]
    orig = en.labels(s, "A5")["rep"].copy()
    en.compute(en.apply(s, [{"type": "set_channels", "reporter": "FITC-A"}]))
    en.compute(s)
    assert np.array_equal(en.labels(s, "A5")["rep"], orig)


@pytest.mark.parametrize("case", ["gain_on_other_channel", "range"])
def test_settings_and_ranges_of_the_current_channels_are_compared(tmp_path, case):
    def change(w, d, c):
        if w != "A5":
            return
        if case == "gain_on_other_channel":
            c[4]["gain"] = "2"
            d[:, 4] *= 2
        else:
            c[3]["range"] = 4096
            d[:, 3] = 4095
    en, s = build(tmp_path, change=change)
    if case == "gain_on_other_channel":
        s = en.apply(s, [{"type": "set_channels", "reporter": "FITC-A"}])
    a = en.compute(s)
    assert "plate:settings" in ids(a)
    if case == "range":
        assert table(a, "signals", "well", "bead")[("A5", "B3")]["saturated"] == 1.0 and "saturation:A5" in ids(a)


def test_replicates_are_grouped_by_their_complete_content(tmp_path):
    en, s = build(tmp_path)
    for wl in ({"A5": {"name": "X"}, "B5": {"type": "control", "name": "X"}},
               {"A5": {"name": "X|Y", "group": "Z"}, "B5": {"name": "X", "group": "Y|Z"}},
               {"A5": {"name": "X", "dilution": 2.000001}, "B5": {"name": "X", "dilution": 2}}):
        a = en.compute(en.apply(s, [{"type": "set_wells", "wells": wl}]))
        assert len(a["samples"]) == 2 and len({x["key"] for x in a["samples"]}) == 2


def test_the_analysis_does_not_depend_on_the_hash_seed(tmp_path):
    folder = tmp_path / "plate"
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 4, None, folder=folder)
    code = ("import json,sys; sys.path.insert(0, %r); from legendplex_analyzer.engine import importer, analysis;"
            "st, pr = importer.open_folder(%r); a = analysis.Engine(pr, n_boot=100).compute(st, intervals='full');"
            "a.pop('rev'); print(json.dumps(a, sort_keys=True))") % (str(ROOT), str(folder))
    outs = []
    for seed in ("1", "2"):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONDONTWRITEBYTECODE="1")
        outs.append(subprocess.check_output([sys.executable, "-c", code], env=env, text=True))
    assert outs[0] == outs[1]


def test_replicates_on_opposite_sides_of_the_range_are_withheld(tmp_path):
    en, s = build(tmp_path, reps=2, examples={"A5": 40, "B5": 90000})
    a = en.compute(en.apply(s, [{"type": "set_wells", "wells": {"A5": {"name": "X"}, "B5": {"name": "X"}}}]))
    row = table(a, "summary", "key", "bead")[("X||1", "B3")]
    assert row["status"] == "not reportable" and row["in_well"] is None and row["bound"] is None and row["note"]
    assert any(i.startswith("rep-conflict:") for i in ids(a))


def test_choosing_a_population_changes_only_the_split_analytes(tmp_path):
    def mix(w, d, c):
        if w == "A5":
            d[:160, 3] *= 7
    en, s = build(tmp_path, ("B3", "B5"), examples={"A5": [1000, 6000]}, change=mix)
    a = en.compute(s)
    item = next(i for i in a["review"] if i["id"] == "split:A5")
    upper = next(x for x in item["actions"] if x["edit"].get("which") == "upper")
    z = en.compute(en.apply(s, [upper["edit"]]))
    before, after = table(a, "signals", "well", "bead"), table(z, "signals", "well", "bead")
    assert after[("A5", "B5")]["n_used"] == before[("A5", "B5")]["n_used"]
    assert after[("A5", "B3")]["choice"] == "upper"
    z2 = en.compute(en.apply(s, [{"type": "choose_population", "well": "A5", "bead": "all", "which": "upper"}]))
    assert table(z2, "signals", "well", "bead")[("A5", "B5")]["choice"] == "main"


@pytest.mark.parametrize("scale", [0.1, 1.0, 10.0])
def test_two_groups_are_found_at_any_scale_and_separation(scale):
    v = 1000 * scale * np.r_[np.ones(60), 2.8 * np.ones(40)] * np.random.default_rng(1).lognormal(0, 0.05, 100)
    assert signals.summarize(v, None, {})["split"]
    one = 1000 * scale * np.random.default_rng(2).lognormal(0, 0.1, 400)
    assert not signals.summarize(one, None, {})["split"]


def test_inputs_are_checked(tmp_path):
    en, s = build(tmp_path)
    with pytest.raises(EditError, match="level"):
        en.apply(s, [{"type": "set_wells", "wells": {"A1": {"level": -1}}}])
    with pytest.raises(EditError, match="must be a number"):
        en.apply(s, [{"type": "set_wells", "wells": {"A5": {"dilution": "bad"}}}])
    bad = tmp_path / "map.csv"
    bad.write_text("well,type,name,dilution\nA5,sample,X,5\nA05,sample,Y,10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="twice"):
        plate.read_layout(bad)
    p = panel(["B3"])
    p["beads"][0]["top"] = float("nan")
    with pytest.raises(panels.PanelError):
        panels.validate(p)
    p["beads"][0]["top"] = 4096
    p["beads"][0]["concentrations"] = [2, 4, 16, 64, 256, 1024, 4096]
    panels.write_panel(p, tmp_path / "p.csv")
    assert panels.nominal(panels.read_panel(tmp_path / "p.csv"), "B3", 1) == 2.0


def test_geometric_mean_uses_the_positive_values():
    assert signals.summarize(np.repeat([1.0, 9.0], 50), None, {"method": "geometric_mean"})["signal"] == pytest.approx(3.0)
    r = signals.summarize(np.r_[np.full(60, -50.0), np.full(40, 100.0)], None, {"method": "geometric_mean"})
    assert r["signal"] is None and r["nonpositive"] == pytest.approx(0.6)


def test_statuses_require_valid_limits_and_censored_controls_are_judged(tmp_path):
    p = [100, 1000, 50, 1, 1]
    assert quant.status(99, 100, 30, True, p, 1200, None, 10, 50)[0] == "limits unavailable"
    st, val, _b = quant.status(95, 100, 30, True, p, 90, 0, 10, 50)
    assert st == "limits unavailable" and val is None
    en, s = build(tmp_path, reps=2, examples={"A5": 40, "B5": 90000})
    a = en.compute(en.apply(s, [{"type": "set_wells", "wells": {"A5": {"type": "control", "expected": {"B3": 500}, "tolerance": 10}}}]))
    assert read(a)[0] == "below LOD" and "control:A5:B3" in ids(a)
    assert table(a, "concentrations", "well", "bead")[("A5", "B3")]["recovery"] is None


def test_the_range_starts_above_the_limit_of_detection_and_variability_is_per_set(tmp_path):
    def blanks(w, d, c):
        if w in ("A1", "A2"):
            d[:, 3] = 85 if w == "A1" else 115
    en, s = build(tmp_path, reps=2, examples={"A5": 405}, change=blanks)
    z = en.compute(en.apply(s, [{"type": "set_limits", "preset": "stricter", "method": "blank_sd"},
                                {"type": "set_wells", "wells": {"C1": None, "C2": None}}]))
    lim = z["curves"]["B3"]["limits"]
    assert lim["lloq"] is None or lim["lloq"] >= lim["lod"]

    def vary(w, d, c):
        if w.endswith("2"):
            d[:, 3] *= .7
        if w.endswith("3"):
            d[:, 3] *= 1.4
    en, s = build(tmp_path / "sets", reps=3, change=vary)
    m = {w: {"set": "2"} for w in s["session"]["wells"] if w[-1] in "23" and w[0] in "ABCDEFGH" and len(w) == 2}
    a = en.compute(en.apply(s, [{"type": "set_wells", "wells": {**m, "B5": {"set": "2"}}}]))
    assert a["curves"]["B3"]["quality"] == "good" and a["curves"]["B3"]["limits"]["lod"] < 1


def test_resolved_items_reopen_when_their_evidence_changes(tmp_path):
    def move(w, d, c):
        if w == "D1":
            d[:, 3] *= 10
    en, s = build(tmp_path, change=move)
    assert "std-order:D1" in ids(en.compute(s))
    st = en.apply(s, [{"type": "resolve_item", "item": "std-order:D1", "resolution": "keep"}])
    assert "std-order:D1" not in ids(en.compute(st))
    st2 = en.apply(st, [{"type": "set_wells", "wells": {"D1": {"level": 1}}}])
    item = next(i for i in en.compute(st2)["review"] if i["id"] == "std-order:D1")
    assert not item["resolved"] and item.get("reopened")

    def tiny(w, d, c):
        if w == "A5":
            d[65:, 2] = 0
    en, s = build(tmp_path / "count", change=tiny)
    s = en.apply(s, [{"type": "set_signal", "min_beads": 80}])
    st = en.apply(s, [{"type": "resolve_item", "item": "count:A5", "resolution": "keep"}, {"type": "set_signal", "min_beads": 200}])
    item = next(i for i in en.compute(st)["review"] if i["id"] == "count:A5")
    assert not item["resolved"] and item.get("reopened")


def test_each_pending_well_reports_its_own_effect(tmp_path):
    def two(w, d, c):
        if w == "C1":
            d[:, 3] *= 4.5
        if w == "F1":
            d[:, 3] *= 0.25
    en, s = build(tmp_path, reps=2, change=two, examples={"A5": 3000, "B5": 600})
    a = en.compute(s)
    pend = [i for i in a["review"] if i["id"].startswith("std-order:")]
    assert len(pend) >= 2
    for it in pend:
        eff = it["effect"]["largest_change"]
        z = en.compute(en.apply(s, [it["actions"][0]["edit"]]))
        if eff:
            new = read(z, eff["well"])[1]
            assert new == pytest.approx(eff["without"], rel=0.02)


def test_a_turned_plate_is_found_without_pending_items(tmp_path):
    en, s = build(tmp_path)
    z = en.compute(en.apply(s, [{"type": "set_wells", "wells": {w + "1": {"level": 7 - i} for i, w in enumerate("ABCDEFGH")}}]))
    item = next(i for i in z["review"] if i["id"] == "plate:orientation")
    assert "reverse" in item["detail"]
    assert "rise level by level;" not in z["guidance"]["signals"]["plain"]


def test_single_bead_filter_without_heights_is_reported(tmp_path):
    en, s = build(tmp_path)
    assert "plate:singlets" in ids(en.compute(en.apply(s, [{"type": "set_gating", "singlets": True}])))


def test_standards_are_counted_by_distinct_levels(tmp_path):
    en, s = build(tmp_path)
    five = en.compute(en.apply(s, [{"type": "set_wells", "wells": {"A1": None, "F1": None, "G1": None}}]))["curves"]["B3"]
    assert five["model"] == "4PL" and five["quality"] in ("good", "check")
    six = en.compute(en.apply(s, [{"type": "set_wells", "wells": {"A1": None, "H1": None}}, {"type": "set_curve", "bead": "B3", "model": "5PL"}]))
    assert six["curves"]["B3"]["model"] == "5PL"


def test_weights_settle_or_are_flagged_and_residuals_are_measured_minus_fitted():
    x = np.array([0., 1, 4, 16, 64, 256, 1024, 4096])
    y = response(x)
    y[4] *= 3
    fit = curves.fit_many([{"x": x, "y": y}], 4, "1/y2")[0]
    w_final = curves._weights(curves.curve(x, fit["params"]), "1/y2")
    assert (np.max(np.abs(w_final / fit["weights"] - 1)) < 1e-4) == fit["weights_stable"]
    assert fit["converged"] == fit["weights_stable"] or not fit["weights_stable"]
    p = fit["params"]
    assert np.allclose(curves.residuals_of(x, y, p, "relative"), np.log10(y) - np.log10(curves.curve(x, p)))


def test_every_analyte_settings_replace_overrides_and_blank_sd_uses_the_blanks(tmp_path):
    en, s = build(tmp_path, reps=2)
    a = en.compute(en.apply(s, [{"type": "set_curve", "bead": "B3", "model": "4PL", "blank": False},
                                {"type": "set_limits", "method": "blank_sd"}, {"type": "set_curve", "bead": "all", "model": "5PL"}]))
    assert a["curves"]["B3"]["model"] == "5PL" and "blank wells" in a["curves"]["B3"]["limits"]["basis"]


def test_saturation_is_reported_per_analyte(tmp_path):
    def clip(w, d, c):
        if w == "A5":
            d[:40, 3] = 262143
            d[400:490, 3] = 262143
    en, s = build(tmp_path, ("B3", "B5"), examples={"A5": [5000, 7000]}, change=clip)
    det = next(i for i in en.compute(s)["review"] if i["id"] == "saturation:A5")["detail"]
    assert "B3 10%" in det and "B5 2" in det


# --------------------------------------------------------------------------------------------------
# Simulated plates
# --------------------------------------------------------------------------------------------------
def test_displaced_beads_are_found_and_the_refit_recovers_them(tmp_path):
    defects = [{"kind": "moved", "well": "C5", "fsc": 1.0, "ssc": 1.45, "stray": 5},
               {"kind": "moved", "well": "E8", "fsc": 1.0, "ssc": 1.4, "split": True}]
    _f, truth = simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 6, defects, folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    a = en.compute(st)
    for w in ("C5", "E8"):
        item = next(i for i in a["review"] if i["id"] == f"gate:{w}:displaced")
        # a cluster that moved as a whole lies outside its oval; one that moved during the acquisition is described as such
        assert ("outside its oval" in item["detail"]) if w == "C5" else ("moved during the acquisition" in item["detail"])
        assert f"count:{w}" not in ids(a)
        z = en.compute(en.apply(st, [item["actions"][0]["edit"]]))
        sig = table(z, "signals", "well", "bead")
        ratio = np.median([sig[(w, t["bead"])]["n"] / t["n_true"] for t in truth["beads"] if t["well"] == w])
        zw = next(x for x in z["wells"] if x["well"] == w)
        assert all(g["placement"] == "fitted" for g in zw["gates"].values())
        assert not gating.overlaps(*(gating.Ellipse.from_dict(zw["gates"][c]) for c in ("A", "B")))
        if w == "C5":
            assert ratio > 0.75 and not ids(z, w)
        else:
            # beads at two positions: one compact oval per size class, around the position with most beads
            assert 0.3 < ratio < 0.7


def test_an_elongated_cluster_is_outlined_along_its_axis(tmp_path):
    _f, truth = simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 4, [], folder=tmp_path, shapes={"A": {"aspect": 5, "gradient": 1.5}})
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    a = en.compute(st)
    sig = table(a, "signals", "well", "bead")
    ratio = np.median([sig[(t["well"], t["bead"])]["n"] / t["n_true"] for t in truth["beads"] if t["bead"].startswith("A")])
    assert ratio > 0.78 and a["plate"]["capture"]["A"] > 0.75 and "gate:capture" not in ids(a)
    tight = en.compute(en.apply(st, [{"type": "set_gating", "tightness": 0.8}]))
    assert tight["plate"]["capture"]["A"] < 0.7 and "gate:capture" in ids(tight)


def test_a_dilution_effect_across_the_plate_is_one_item(tmp_path):
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 5, [{"kind": "matrix", "well": "A3"}], folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    a = en.compute(st)
    assert "dil:plate" in ids(a)
    assert not [i for i in ids(a) if i.startswith(("dil:Donor", "dil-order:"))]
    assert all(d["combined"] is None for d in a["dilutions"])
    item = next(i for i in a["review"] if i["id"] == "dil:plate")
    assert "higher adjusted concentrations" in item["detail"] and "times per sample" in item["detail"] and "matrix" in item["detail"]


def test_pending_standard_names_the_analytes_it_changes(demo):
    state, eng, an, truth = demo
    item = next(i for i in an["review"] if i["id"] == "std-order:D2")
    assert item["effect"]["changed"] and "changes the curve or the range of" in item["detail"]


def test_a_standard_pipetted_with_the_wrong_volume_is_raised(tmp_path):
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 6, [{"kind": "std_volume", "well": "E1", "factor": 1.7}], folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    a = analysis.Engine(pr, n_boot=0, strict=True).compute(st)
    assert "E1" in {w for i in a["review"] if i["severity"] in ("decide", "look") for w in i["wells"]}


def test_carry_over_abrupt_change_and_single_bead_filter(tmp_path):
    defects = [{"kind": "carryover", "well": "A2"}, {"kind": "step", "well": "A9"}, {"kind": "aggregates", "well": "D6"}]
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 6, defects, folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    a = en.compute(st)
    assert "carryover:A2" in [i["id"] for i in a["review"]]
    assert any(i["id"].startswith("order:") and "A9" in i["wells"] for i in a["review"])
    sig = table(a, "signals", "well", "bead")
    assert sig[("D6", "A8")]["aggregates"] > 0.1
    f = en.compute(en.apply(st, [{"type": "set_gating", "singlets": True}]))
    assert table(f, "signals", "well", "bead")[("D6", "A8")]["n"] < 0.92 * sig[("D6", "A8")]["n"]


def test_texts_agree_in_number_and_with_the_items(tmp_path):
    en, s = build(tmp_path)
    a = en.compute(s)
    assert "All 1 curves" not in a["guidance"]["curves"]["plain"]
    assert "The curve is well determined" in a["guidance"]["curves"]["plain"]


def test_remarks_in_file_names_are_quoted(tmp_path):
    en, s = build(tmp_path, names={"C1": "C1 BAD.fcs"})
    item = next(i for i in en.compute(s)["review"] if i["id"] == "plate:remarks")
    assert "'BAD'" in item["detail"] and "C1" in item["detail"]


# --------------------------------------------------------------------------------------------------
# 3. Opening a plate
# --------------------------------------------------------------------------------------------------
def test_layout_columns_are_recognised_or_refused(tmp_path):
    good = tmp_path / "good.csv"
    good.write_text("Position,Role,Sample ID,Condition,Factor\nA1,standard,,,\nA3,sample,D1,LPS,2\nA4,sample,D1,LPS,2\nA5,sample,,,\nA6,sample,,,\n",
                    encoding="utf-8")
    good.write_text(good.read_text().replace("A1,standard,,,", "A1,standard,,,"), encoding="utf-8")
    with pytest.raises(ValueError):
        plate.read_layout(good)  # a standard without its level is refused with a message
    good.write_text("Position,Role,Standard,Sample ID,Condition,Factor\nA1,standard,0,,,\nA3,sample,,D1,LPS,2\nA4,sample,,D1,LPS,2\n"
                    "A5,sample,,,,\nA6,sample,,,,\n", encoding="utf-8")
    lay = plate.read_layout(good)
    assert lay.columns["position"] == "well" and lay.columns["sample id"] == "name" and lay.columns["factor"] == "dilution"
    assert lay["A3"]["replicate"] == 1 and lay["A4"]["replicate"] == 2
    assert lay["A5"]["replicate"] == 1 and lay["A6"]["replicate"] == 1, "unnamed wells are not replicates of one another"
    bad = tmp_path / "bad.csv"
    bad.write_text("Position,Foo,Bar\nA1,x,y\n", encoding="utf-8")
    with pytest.raises(ValueError, match="type, name or label"):
        plate.read_layout(bad)
    mapped = plate.read_layout(bad, mapping={"foo": "name", "bar": "group"})
    assert mapped["A1"]["name"] == "x"


def test_standard_labels_in_file_names_are_not_wells(tmp_path):
    stems = [f"Plate_STD_C{lv}.{r}" for lv in range(8) for r in (1, 2)]
    assert fcs.standard_tokens_in(stems)
    assert fcs.well_from_filename("Plate_STD_C3.1", True)[0] is None
    assert fcs.well_from_filename("A01_C3", True)[0] == "A1"


@pytest.mark.parametrize("label", ["C3(2)", "C3_2", "C3.2", "C3-2", "C3d", "C3 dup", "Std C3 rep2", "C3b"])
def test_replicate_suffixes_of_standards(label):
    entry, conf = plate.parse_label(label)
    assert entry["type"] == "standard" and entry["level"] == 3 and conf == "high"


def test_area_and_height_of_one_detector_are_not_an_uncertain_choice(tmp_path):
    rng = np.random.default_rng(0)
    lv = np.hstack([rng.normal(m, 0.02, 600) for m in (3.2, 3.5, 3.8, 4.1)])
    n = len(lv)
    data = np.column_stack([rng.normal(5e4, 2e3, n), rng.normal(2e4, 8e2, n), 10 ** lv, 10 ** lv / 1.2, rng.lognormal(6, 1, n),
                            np.arange(n)])
    chans = [{"name": k, "range": 262144} for k in ("FSC-A", "SSC-A", "RL1-A", "RL1-H", "YL1-A", "Time")]
    for i in range(4):
        fcs.write_fcs(tmp_path / f"W{i}.fcs", data * [1, 1, 1, 1, 10 ** i, 1], chans, {"$WELLID": f"A{i + 1}"})
    det = channels.detect([fcs.read_fcs(tmp_path / f"W{i}.fcs") for i in range(4)])
    assert det["choice"]["classification"] == "RL1-A" and det["confident"]


# --------------------------------------------------------------------------------------------------
# 4. Speed
# --------------------------------------------------------------------------------------------------
def test_intervals_follow_in_a_second_step(demo):
    state, eng, an, truth = demo
    st = eng.apply(state, [{"type": "exclude_standard", "well": "D2", "bead": "all"}])
    quick = eng.compute(st)
    assert quick["intervals_pending"] and quick["curves"]["A8"]["grid"]["lo"] is None
    full = eng.compute(st, intervals="full")
    assert not full["intervals_pending"] and full["curves"]["A8"]["grid"]["lo"] is not None
    q, f = table(quick, "concentrations", "well", "bead"), table(full, "concentrations", "well", "bead")
    assert all(q[k]["status"] == f[k]["status"] for k in f)
    assert all((q[k]["in_well"] is None) == (f[k]["in_well"] is None) and
               (q[k]["in_well"] is None or abs(q[k]["in_well"] / f[k]["in_well"] - 1) < 1e-6) for k in f)


# --------------------------------------------------------------------------------------------------
# Invariants of the gates: one compact cluster per size class, no event counted twice
# --------------------------------------------------------------------------------------------------
def test_a_refit_fits_one_cluster_per_class_and_no_event_is_counted_twice(demo):
    state, eng, an, truth = demo
    before = next(x for x in an["wells"] if x["well"] == "F7")
    assert "96 of 96" not in an["guidance"]["gates"]["plain"], "a well whose ovals miss its beads is not on its clusters"
    item = next(i for i in an["review"] if i["id"] == "gate:F7:displaced")
    st = eng.apply(state, [item["actions"][0]["edit"]])
    a = eng.compute(st)
    w = next(x for x in a["wells"] if x["well"] == "F7")
    assert all(g["placement"] == "fitted" for g in w["gates"].values())
    ea, eb = (gating.Ellipse.from_dict(w["gates"][c]) for c in ("A", "B"))
    assert not gating.overlaps(ea, eb)
    assert sum(g["n"] for g in w["gates"].values()) == w["n_in_gates"] <= w["n_events"]
    lab = eng.labels(st, "F7")
    assert not np.any(ea.contains(lab["fsc"], lab["ssc"]) & eb.contains(lab["fsc"], lab["ssc"]) & (lab["size"] >= 0))
    assert before["gates"]["A"]["placement"] != "fitted"


def test_events_in_two_ovals_belong_to_neither_and_a_hand_drawn_overlap_is_a_decision(demo):
    state, eng, an, truth = demo
    w = next(x for x in an["wells"] if x["well"] == "C4")
    a_gate = w["gates"]["A"]
    big = {"cx": a_gate["cx"], "cy": a_gate["cy"], "rx": a_gate["rx"] * 1.5, "ry": a_gate["ry"] * 1.5, "angle": a_gate["angle"]}
    st = eng.apply(state, [{"type": "set_gate", "scope": "C4", "size": "B", "ellipse": big}])
    a = eng.compute(st)
    item = next(i for i in a["review"] if i["id"] == "gate:overlap")
    assert item["severity"] == "decide" and "C4" in item["wells"]
    lab = eng.labels(st, "C4")
    both = gating.Ellipse.from_dict(a_gate).contains(lab["fsc"], lab["ssc"]) & gating.Ellipse.from_dict(big).contains(lab["fsc"], lab["ssc"])
    assert both.any() and np.all(lab["size"][both] == -1)
    # an automatic fit never overlaps another oval of the well: it is refused, or it avoids the other oval
    try:
        st2 = eng.apply(st, [{"type": "refit_gate", "scope": "C4", "size": "A"}])
    except EditError as exc:
        assert "overlap" in str(exc) or "holds the cluster that belongs to size class A" in str(exc)
    else:
        a2 = eng.compute(st2)
        w2 = next(x for x in a2["wells"] if x["well"] == "C4")
        assert not gating.overlaps(gating.Ellipse.from_dict(w2["gates"]["A"]), gating.Ellipse.from_dict(big))


def test_replicate_means_name_the_wells_they_rest_on(demo):
    state, eng, an, truth = demo
    cols = an["summary"]["columns"]
    rows = [dict(zip(cols, r)) for r in an["summary"]["rows"]]
    assert all(r["n_wells"] == 2 and r["n_used"] == len(r["wells"]) for r in rows)
    st = eng.apply(state, [{"type": "set_signal", "min_beads": 1000}])
    a = eng.compute(st)
    rows = [dict(zip(a["summary"]["columns"], r)) for r in a["summary"]["rows"]]
    assert all(r["n_used"] == 0 and r["wells"] == [] for r in rows)


def test_effects_of_an_edit_on_other_wells_are_listed(demo):
    state, eng, an, truth = demo
    edits = [{"type": "exclude_standard", "well": "D2", "bead": "all"}]
    pv = eng.preview(state, edits)
    eff = pv["effects"]["rows"]
    assert eff and all(e["well"] != "D2" for e in eff)
    assert all({"well", "bead", "analyte", "status_before", "status_after"} <= set(e) for e in eff)
    assert pv["effects"] == eng.effects(state, eng.apply(state, edits), edits)


def test_the_share_of_a_split_well_is_one_number(demo):
    state, eng, an, truth = demo
    item = next(i for i in an["review"] if i["id"] == "split:G4")
    row = table(an, "signals", "well", "bead")[("G4", item["beads"][0])]
    assert f"holds {100 * row['minority']:.0f}% of the beads" in item["detail"]


def test_the_results_breakdown_adds_up(demo):
    import re

    state, eng, an, truth = demo
    text = an["guidance"]["results"]["plain"]
    for total, body in re.findall(r"Of (\d+) [a-z ]+?, ([^.]+)\.", text):
        assert sum(int(n) for n in re.findall(r"(\d+) [a-z]", body)) == int(total), text
