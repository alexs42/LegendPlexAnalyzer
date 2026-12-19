"""Regression tests from the release check: layout columns, sparse identities, saved histories, results that depend on
the curve model, grouping and reopening, file bounds and checksums, refits that move ovals and bands, the share the ovals
hold, labels, messages, limits that move with an edit, and text that a spreadsheet would read as a formula."""
from __future__ import annotations

import hashlib
import inspect
import json

import numpy as np
import pytest

from conftest import table
from legendplex_analyzer.engine import analysis, curves, fcs, gating, importer, plate, quant, review, session, simulate
from legendplex_analyzer.engine.session import EditError
from test_engine_warnings import build, ids, response


def _item(an, iid):
    return next((i for i in an["review"] if i["id"] == iid), None)


# --------------------------------------------------------------------------------------------------
# F1 and F5: one understanding of layout columns
# --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["DF", "D.F.", "dil", "dil. factor", "fold", "factor", "dilution_factor", "Dilution-Factor"])
def test_every_name_of_the_dilution_column_is_understood(tmp_path, name):
    p = tmp_path / "layout.csv"
    p.write_text(f"Well,Sample,{name}\nA3,D01,10\nA4,D01,1:10\nA5,D02,10x\nA6,D02,1/10\n")
    lay = plate.read_layout(p)
    assert {w: e["dilution"] for w, e in lay.items()} == {"A3": 10, "A4": 10, "A5": 10, "A6": 10}
    assert plate.understand_columns(["Well", name])[name] == "dilution"


def test_unused_columns_disagreeing_dilutions_and_fractions_are_reported(tmp_path):
    p = tmp_path / "layout.csv"
    p.write_text("Well,Sample,DF,DF2\nA3,D01,10,5\nA4,D02,0.1,7\n")
    lay = plate.read_layout(p)
    assert lay.unused == ["DF2"] and lay.questions == ["A4"] and lay["A4"]["dilution"] == 10
    assert "The column 'DF2' of the layout was not used." in lay.notes
    p.write_text("Well,Sample,Factor,Dilution\nA3,D01,2,10\nA4,D02,10,10\n")
    with pytest.raises(ValueError, match="disagree in well A3"):
        plate.read_layout(p)
    with pytest.raises(ValueError, match="Did you mean 1:10"):
        plate.normalise_entry({"type": "sample", "name": "X", "dilution": 0.1})
    assert plate.normalise_entry({"type": "sample", "name": "X", "dilution": "1:10"})["dilution"] == 10


def test_a_folder_layout_reports_its_unused_columns_and_keeps_the_matrix(tmp_path):
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, [], folder=tmp_path)
    lay = (tmp_path / "layout.csv").read_text().splitlines()
    head = lay[0].split(",")
    i = head.index("dilution")
    head[i] = "DF"
    rows = [r.split(",") for r in lay[1:]]
    (tmp_path / "layout.csv").write_text("\n".join([",".join(head + ["DF2", "Matrix"])] +
                                                   [",".join(r + ["7", "plasma" if k % 2 else "serum"]) for k, r in enumerate(rows)]) + "\n")
    st, pr = importer.open_folder(tmp_path)
    s = st["session"]
    diluted = [e for e in s["wells"].values() if e["type"] == "sample"]
    assert diluted and all(e["dilution"] and e["dilution"] > 1 for e in diluted), "DF is the dilution"
    an = analysis.Engine(pr, n_boot=0).compute(st)
    it = _item(an, "plate:layout-columns")
    assert it and it["kind"] == "column_not_used" and it["columns"] == ["DF2"] and it["severity"] == "look"
    # a blank group column keeps the matrix: plasma and serum wells are never replicates
    assert {e["matrix"] for e in diluted} == {"plasma", "serum"}
    keys = {(e["name"], e["group"], e["matrix"], e["dilution"]) for e in diluted}
    assert len(keys) > len({(n, g, d) for n, g, _m, d in keys}), "plasma and serum wells of one sample are kept apart"


def test_a_disagreement_that_grows_reopens_a_resolved_plate_wide_dilution_item():
    def eff(r):
        return {"direction": "higher", "n": 8, "of": 8, "range_sample": [r, r], "range_analyte": [r, r], "exceptions": [], "not_judged": []}
    assert review._dilution_plate_item(eff(2.0), ["A1"])["evidence"] != review._dilution_plate_item(eff(10.0), ["A1"])["evidence"]
    assert review._dilution_plate_item(eff(2.0), ["A1"])["evidence"] == review._dilution_plate_item(eff(2.1), ["A1"])["evidence"]


# --------------------------------------------------------------------------------------------------
# F2: identities that rest on few peaks
# --------------------------------------------------------------------------------------------------
def test_a_sparse_class_with_an_unusual_spacing_gets_a_quiet_note(tmp_path):
    exp = dict(zip(["B3", "B4", "B5", "B6"], gating.expected_positions(["B3", "B4", "B5", "B6"], "B")))
    # the panel expects B3 to B5; the kit holds B3, B5 and B6 at a compressed spacing that alone fits B3 to B5 at 1.17
    pos = [3.0 + 0.77 * exp[b] for b in ("B3", "B5", "B6")]
    en, s = build(tmp_path, ("B3", "B4", "B5"), positions=pos, examples={"A5": [1000, 2000, 3000]})
    an = en.compute(s)
    it = _item(an, "band:B:few")
    assert it and it["severity"] == "note" and it["kind"] == "sparse_identities" and "bead codes" in it["detail"]
    assert "times the usual ones" in it["detail"]
    assert "band:B:few" not in [i["id"] for i in an["review"] if i["severity"] != "note"]


# --------------------------------------------------------------------------------------------------
# F3 and F8: saved histories
# --------------------------------------------------------------------------------------------------
def test_every_state_of_a_saved_history_is_validated(tmp_path, demo):
    state = demo[0]
    bad = json.loads(json.dumps(state))
    bad["session"]["wells"]["A1"] = {"type": "standard", "level": None}
    session.save(session.History(state, [state], [bad]), tmp_path)
    with pytest.raises(ValueError, match="redo history cannot be used"):
        session.load(tmp_path)
    session.save(session.History(state, [state]), tmp_path)
    assert session.load(tmp_path).can_undo
    assert "none was ever in use" not in inspect.getsource(session)


# --------------------------------------------------------------------------------------------------
# F4: results that depend on the curve model
# --------------------------------------------------------------------------------------------------
def test_results_that_depend_on_the_curve_model_are_named(tmp_path):
    p5 = np.array([100.0, 50000.0, 300.0, 2.0, 0.3])

    def y5(x):
        return float(curves.curve(np.array([x]), p5)[0])
    std = {r: (4 ** (i - 1) if i else 0) for i, r in enumerate("ABCDEFGH")}

    def change(w, d, c):
        if w[1:] == "1":
            d[:, 3] *= y5(std[w[0]]) / response(std[w[0]])
    en, s = build(tmp_path, ("B3",), change=change, examples={"A5": [y5(3000)], "B5": [y5(40)]})
    an = en.compute(s)
    assert an["curves"]["B3"]["model"] == "5PL"
    it = next((i for i in an["review"] if i["kind"] == "model_dependent"), None)
    assert it and it["kind"] == "model_dependent" and it["severity"] == "look" and "higher dilution" in it["detail"]
    smp = it["samples"]
    assert [x["wells"] for x in smp] == [["A5"]] and smp[0]["model"] == "5PL" and smp[0]["other_model"] == "4PL"
    assert smp[0]["other_value"] is None or max(smp[0]["other_value"] / smp[0]["value"], smp[0]["value"] / smp[0]["other_value"]) > 1.5


# --------------------------------------------------------------------------------------------------
# F6 and F22: file bounds, one reading, checksums of the analysed bytes
# --------------------------------------------------------------------------------------------------
def _fcs_with(text: str, data: bytes = b"") -> bytes:
    t = b"/" + text.encode() + b"/"
    t0 = 58
    t1 = t0 + len(t) - 1
    d0 = t1 + 1
    d1 = d0 + max(len(data), 1) - 1
    head = b"FCS3.1    " + b"".join(f"{v:>8}".encode() for v in (t0, t1, d0, d1, 0, 0))
    return head + t + (data or b"\0")


def test_bounds_of_an_fcs_file_are_checked_before_decoding(tmp_path):
    cases = {"channels": ("$PAR/100000/$TOT/10/$DATATYPE/F/$MODE/L/$BYTEORD/1,2,3,4", "at most 200"),
             "events": ("$PAR/2/$TOT/30000000/$DATATYPE/F/$MODE/L/$BYTEORD/1,2,3,4/$P1B/32/$P2B/32", "at most 20,000,000"),
             "segment": ("$PAR/2/$TOT/1000/$DATATYPE/F/$MODE/L/$BYTEORD/1,2,3,4/$P1B/32/$P2B/32", "does not fit")}
    for name, (text, msg) in cases.items():
        p = tmp_path / f"{name}.fcs"
        p.write_bytes(_fcs_with(text, b"\0" * 16))
        with pytest.raises(ValueError, match=msg):
            fcs.read_fcs(p)


def test_checksums_belong_to_the_analysed_bytes_and_a_reopened_session_lists_differences(tmp_path):
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 2, [], folder=tmp_path / "a")
    st, pr = importer.open_folder(tmp_path / "a")
    rec = st["session"]["source"]["files"][0]
    assert pr.sha256(rec["file"]) == hashlib.sha256((tmp_path / "a" / rec["file"]).read_bytes()).hexdigest() == rec["sha256"]
    import shutil
    shutil.copytree(tmp_path / "a", tmp_path / "b")
    (tmp_path / "b" / "Plate_A05.fcs").write_bytes((tmp_path / "a" / "Plate_B05.fcs").read_bytes())
    (tmp_path / "b" / "Plate_A06.fcs").unlink()
    prov, diff = importer.open_session(st, tmp_path / "b")
    assert sorted((d["file"], d["problem"]) for d in diff) == [("Plate_A05.fcs", "changed"), ("Plate_A06.fcs", "missing")]
    assert "Plate_A05.fcs" not in prov.paths
    evil = json.loads(json.dumps(st))
    evil["session"]["source"]["files"][0]["file"] = "../a/" + rec["file"]
    _p, diff = importer.open_session(evil, tmp_path / "b")
    assert ("../a/" + rec["file"], "outside") in [(d["file"], d["problem"]) for d in diff]
    # a file that changes on disk after it was opened is not read again silently
    prov, diff = importer.open_session(st, tmp_path / "a")
    assert not diff
    name = rec["file"]
    prov._files[name].data = None
    (tmp_path / "a" / name).write_bytes((tmp_path / "a" / "Plate_H12.fcs").read_bytes())
    with pytest.raises(ValueError, match="changed on disk"):
        prov.read_all() or prov.sha256(name) and prov._store(name, prov._read(name))


def test_text_that_a_spreadsheet_reads_as_a_formula_is_protected(tmp_path):
    assert plate.csv_cell("=1+2") == "'=1+2" and plate.csv_cell("-x") == "'-x" and plate.csv_cell(-5.0) == -5.0
    st = {"session": {"wells": {"A5": {"type": "sample", "name": "=1+2", "group": "@x", "dilution": 2.0}}}}
    plate.write_layout(st, tmp_path / "l.csv")
    assert "'=1+2" in (tmp_path / "l.csv").read_text()
    plate.write_layout(st, tmp_path / "l.xlsx")
    from openpyxl import load_workbook
    ws = load_workbook(tmp_path / "l.xlsx").active
    cell = ws.cell(row=2, column=4)
    assert cell.value == "=1+2" and cell.data_type == "s"


# --------------------------------------------------------------------------------------------------
# F7: refits, the share the ovals hold, labels and messages
# --------------------------------------------------------------------------------------------------
def test_the_refit_of_a_shifted_well_moves_its_oval_and_its_bands_in_one_edit(tmp_path):
    defects = [{"kind": "moved", "well": "E5", "fsc": 0.80, "ssc": 0.85}, {"kind": "class_shift", "well": "E5", "factor": 0.8}]
    _f, truth = simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 6, defects, folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    it = _item(en.compute(st), "gate:E5:displaced")
    edit = it["actions"][0]["edit"]
    assert edit == {"type": "refit_gate", "scope": "E5", "size": "all", "bands": True}
    resolved = en.resolve(st, edit)
    assert resolved["ellipses_by_size"] and resolved["bands_by_well"]["E5"]
    st2 = en.apply(st, [edit])
    z = en.compute(st2)
    assert all(src == "well" for src in next(w for w in z["wells"] if w["well"] == "E5")["band_source"].values())
    sig = table(z, "signals", "well", "bead")
    rows = [t for t in truth["beads"] if t["well"] == "E5"]
    assert max(abs(sig[("E5", t["bead"])]["signal"] / t["signal"] - 1) for t in rows) < 0.05
    assert np.median([sig[("E5", t["bead"])]["n"] / t["n_true"] for t in rows]) > 0.75


def test_a_wide_fringe_of_scattered_events_does_not_call_the_ovals_too_small(tmp_path):
    rng = np.random.default_rng(4)

    def fringe(w, d, c):
        # a third of the events spread widely around the clusters with in-band classification and a low reporter
        k = len(d) // 3
        d[:k, 0] *= rng.lognormal(0, 0.25, k)
        d[:k, 1] *= rng.lognormal(0, 0.25, k)
        d[:k, 3] *= 0.2
    en, s = build(tmp_path, ("B3", "B5"), change=fringe, examples={"A5": [1000, 3000]})
    an = en.compute(s)
    assert "gate:capture" not in ids(an) and an["plate"]["capture"]["B"] > 0.9
    tight = en.compute(en.apply(s, [{"type": "set_gating", "tightness": 0.8}]))
    assert "gate:capture" in ids(tight)


def test_labels_items_and_guidance_read_right(tmp_path, demo):
    sug = plate.suggest({"A5": "S01", "A6": "S01d", "B5": "Fluid"})["wells"]
    assert sug["A6"]["name"] == "S01" and sug["A6"]["replicate"] == 2 and sug["B5"]["name"] == "Fluid"
    state, eng, an, truth = demo
    # a pending standard lists exactly the analytes its text counts
    it = next(i for i in an["review"] if i["id"].startswith("std-order:"))
    n = int(it["detail"].split(" for ", 1)[1].split(" analyte")[0])
    assert n == len(it["beads"])
    # the action of the signals guidance opens the well its sentence names first
    g = an["guidance"]["signals"]
    first_well = next(p["well"] for p in g["pieces"] if isinstance(p, dict) and "well" in p)
    assert g["action"]["view"]["well"] == first_well
    # a dilution is written 1:2 in titles
    assert review._sample_label({"name": "Donor 07", "group": "LPS", "dilution": 2.0}) == "Donor 07 (LPS, 1:2)"
    # a standard relabelled to another level: the plate guidance says so instead of calling the map complete
    h1 = dict(state["session"]["wells"]["H1"], level=6)
    st2 = eng.apply(state, [{"type": "set_wells", "wells": {"H1": h1}}])
    a2 = eng.compute(st2)
    assert _item(a2, "plate:levels-count") and "complete" not in a2["guidance"]["plate"]["plain"]
    assert "C6" in a2["guidance"]["plate"]["plain"] or "C6" in _item(a2, "plate:levels-count")["detail"]


def test_unreadable_files_are_named_and_the_guidance_speaks_of_files(tmp_path):
    (tmp_path / "broken.fcs").write_bytes(b"FCS3.1    garbage")
    st, pr = importer.open_folder(tmp_path)
    an = analysis.Engine(pr, n_boot=0).compute(st)
    assert any(i["title"] == "The file broken.fcs could not be read" for i in an["review"])
    assert "broken.fcs" in an["guidance"]["plate"]["plain"] and "panel" not in an["guidance"]["plate"]["plain"]


# --------------------------------------------------------------------------------------------------
# F21: limits that move with an edit, and a steadier estimate of the variability between replicates
# --------------------------------------------------------------------------------------------------
def test_effects_name_the_limits_that_moved(demo):
    state, eng, an, truth = demo
    edit = next(i for i in an["review"] if i["id"] == "gate:F7:displaced")["actions"][0]["edit"]
    eff = eng.preview(state, [edit])["effects"]
    assert set(eff) == {"rows", "limits"}
    for lim in eff["limits"]:
        assert lim["limit"] in ("lod", "lloq", "uloq") and quant.fmt(lim["before"]) != quant.fmt(lim["after"])
        crossing = {"lod": {"below LOD", "detected, below LLOQ"}, "lloq": {"detected, below LLOQ", "quantifiable"},
                    "uloq": {"quantifiable", "above ULOQ"}}[lim["limit"]]
        assert lim["n"] == sum(1 for r in eff["rows"] if r["bead"] == lim["bead"] and {r["status_before"], r["status_after"]} == crossing)


def test_the_variability_between_replicates_does_not_jump_when_one_pair_changes():
    rng = np.random.default_rng(7)
    jumps, est = [], []
    for _ in range(400):
        pairs = [rng.normal(0, 0.03, 2) for _ in range(40)]
        a = curves.replicate_sd(pairs)[0]
        pairs[int(rng.integers(40))] = rng.normal(0, 0.03, 2)
        jumps.append(abs(curves.replicate_sd(pairs)[0] / a - 1))
        est.append(a)
    assert abs(np.mean(est) / 0.03 - 1) < 0.03
    assert np.percentile(jumps, 95) < 0.08


# --------------------------------------------------------------------------------------------------
# Last points: rounding of the criteria, left-out standards, the partner of a "d" label, undiluted samples
# --------------------------------------------------------------------------------------------------
def test_criteria_are_met_after_rounding_to_whole_percent(demo):
    p = np.array([100.0, 50000.0, 1000.0, 1.0, 1.0])
    slope = float(curves.loglog_slope(np.array([1000.0]), p)[0])
    s_for = lambda cv: cv / 100 * slope / curves.LN10
    for cv, ok in ((20.2, True), (20.49, True), (20.5, False)):
        lv = curves.level_table([1], {1: 1000.0}, {1: [100.0]}, p, s_for(cv), [75, 125], [75, 125], 20.0)[0]
        assert lv["passes"] is ok, cv
    for rec, ok in ((125.4, True), (74.6, True), (125.5, False), (74.4, False)):
        assert curves.level_table([1], {1: 1000.0}, {1: [rec]}, p, s_for(5), [75, 125], [75, 125], 20.0)[0]["passes"] is ok, rec
    state, eng, an, truth = demo
    c = next(iter(an["curves"].values()))
    assert c["criteria"]["rounding"] == "whole percent" and "whole percent" in c["criteria"]["text"]
    st = eng.apply(state, [{"type": "set_limits", "max_cv": 20}])
    assert "rounding to whole percent" in st["log"][-1]["summary"]


def test_a_standard_left_out_by_the_operator_is_not_raised_again(demo):
    state, eng, an, truth = demo
    it = next(i for i in an["review"] if i["id"].startswith("std-order:"))
    w = it["wells"][0]
    st = eng.apply(state, [{"type": "exclude_standard", "well": w, "bead": "all", "reason": "pipetting"}])
    assert not [i for i in eng.compute(st)["review"] if w in i["wells"]]


def test_a_label_with_d_is_a_duplicate_only_when_its_partner_exists():
    sug = plate.suggest({"A5": "S7serum", "A6": "S7serumd", "B5": "12", "B6": "12d", "C5": "Grind", "D5": "S9serumd"})["wells"]
    assert (sug["A6"]["name"], sug["A6"]["replicate"]) == ("S7serum", 2)
    assert (sug["B6"]["name"], sug["B6"]["replicate"]) == ("12", 2)
    assert sug["C5"]["name"] == "Grind" and sug["D5"]["name"] == "S9serumd"


def test_without_a_dilution_column_the_item_says_samples_count_as_undiluted(tmp_path):
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, [], folder=tmp_path)
    lines = (tmp_path / "layout.csv").read_text().splitlines()
    lines[0] = lines[0].replace("dilution", "Verdunnung")
    (tmp_path / "layout.csv").write_text("\n".join(lines) + "\n")
    st, pr = importer.open_folder(tmp_path)
    it = _item(analysis.Engine(pr, n_boot=0).compute(st), "plate:layout-columns")
    assert it and "No dilution factors were read; all samples are treated as undiluted." in it["detail"]


# --------------------------------------------------------------------------------------------------
# L1 to L4: columns by position, repeatable refits, model dependence per well, one rounding
# --------------------------------------------------------------------------------------------------
def test_layout_columns_are_handled_by_position(tmp_path):
    p = tmp_path / "layout.csv"
    p.write_text("Well,Sample,DF,DF\nA3,D01,10,1\nA4,D02,10,10\n")
    with pytest.raises(ValueError, match="disagree in well A3"):
        plate.read_layout(p)
    p.write_text("Well,Sample,DF,D.F.\nA3,D01,10,1\nA4,D02,10,5\n")
    lay = plate.read_layout(p, mapping={"D.F.": None})
    assert lay["A3"]["dilution"] == 10 and lay.unused == ["D.F."] and "The column 'D.F.' of the layout was not used." in lay.notes
    lay = plate.read_layout(p, mapping={3: None})
    assert lay["A4"]["dilution"] == 10 and lay.unused == ["D.F."]


def test_the_matrix_is_a_field_of_its_own(tmp_path):
    assert "matrix" in plate.FIELDS and plate.blank_well()["matrix"] == ""
    p = tmp_path / "layout.csv"
    p.write_text("Well,Sample,Sample type,Condition,Matrix\nA3,D01,serum,Plasma,\nA4,D01,serum,,Plasma\nA5,D02,sample,,\n")
    lay = plate.read_layout(p)
    # "sample type" holds materials here, so it is read as a matrix together with the column "Matrix"
    assert lay.columns["sample type"] == "matrix"
    assert lay["A3"]["matrix"] != lay["A4"]["matrix"] or lay["A3"]["group"] != lay["A4"]["group"]
    assert lay["A4"]["replicate"] == 1, "Plasma as condition and Plasma as matrix are different wells"
    assert plate.understand_columns(["Fluid", "Specimen"]) == {"Fluid": "matrix", "Specimen": "matrix"}


def test_repeating_a_refit_changes_nothing_and_an_oval_refit_leaves_the_bands(tmp_path):
    defects = [{"kind": "moved", "well": "E5", "fsc": 0.80, "ssc": 0.85}, {"kind": "class_shift", "well": "E5", "factor": 0.8}]
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 6, defects, folder=tmp_path)
    st, pr = importer.open_folder(tmp_path)
    en = analysis.Engine(pr, n_boot=0, strict=True)
    edit = {"type": "refit_gate", "scope": "E5", "size": "all", "bands": True}
    s1 = en.apply(st, [edit])
    s2 = en.apply(s1, [edit])
    s3 = en.apply(s2, [edit])
    g = [x["session"]["gates"]["wells"]["E5"] for x in (s1, s2, s3)]
    b = [x["session"]["bands"]["wells"]["E5"] for x in (s1, s2, s3)]
    assert g[0] == g[1] == g[2] and b[0] == b[1] == b[2]
    # an oval refit alone never moves bands, whoever set them
    band = dict(b[0][next(iter(b[0]))])
    bead = next(iter(b[0]))
    s4 = en.apply(s3, [{"type": "set_band", "bead": bead, "scope": "E5", "lo": band["lo"], "hi": band["hi"]}])
    s5 = en.apply(s4, [{"type": "refit_gate", "scope": "E5", "size": "all"}])
    assert s5["session"]["bands"]["wells"]["E5"] == s4["session"]["bands"]["wells"]["E5"]


def test_model_dependence_is_judged_per_well(tmp_path):
    p5 = np.array([100.0, 50000.0, 300.0, 2.0, 0.3])

    def y5(x):
        return float(curves.curve(np.array([x]), p5)[0])
    std = {r: (4 ** (i - 1) if i else 0) for i, r in enumerate("ABCDEFGH")}

    def change(w, d, c):
        if w[1:] in ("1", "2"):
            d[:, 3] *= y5(std[w[0]]) / response(std[w[0]])
    en, s = build(tmp_path, ("B3",), reps=2, change=change, examples={"A5": [y5(3000)], "B5": [y5(30000)]})
    s = en.apply(s, [{"type": "set_wells", "wells": {"A5": {"name": "X"}, "B5": {"name": "X"}}}])
    an = en.compute(s)
    conc = table(an, "concentrations", "well", "bead")
    assert conc[("B5", "B3")]["status"] == "above ULOQ" and conc[("A5", "B3")]["status"] == "quantifiable"
    it = next((i for i in an["review"] if i["kind"] == "model_dependent"), None)
    assert it and [x["wells"] for x in it["samples"]] == [["A5"]] and "well A5" in it["detail"]


def test_cv_and_recoveries_are_shown_as_they_are_compared():
    p = np.array([100.0, 50000.0, 1000.0, 1.0, 1.0])
    slope = float(curves.loglog_slope(np.array([1000.0]), p)[0])
    s_for = lambda cv: cv / 100 * slope / curves.LN10
    for cv in (20.49, 20.5):
        lv = curves.level_table([1], {1: 1000.0}, {1: [125.49]}, p, s_for(cv), [75, 125], [75, 125], 20.0)[0]
        assert lv["cv"] == curves.whole_percent(cv) and lv["recovery"] == [125.0]
        assert lv["passes"] is (lv["cv"] <= 20)
    assert curves.whole_percent(20.5) == 21 and curves.whole_percent(124.5) == 125 and curves.whole_percent(20.49) == 20


# --------------------------------------------------------------------------------------------------
# C1 to C5: headings as written, the batch command, model items per wells, rounded replicate CV, checked histories
# --------------------------------------------------------------------------------------------------
def test_leaving_out_one_heading_keeps_the_column_with_another(tmp_path):
    p = tmp_path / "layout.csv"
    p.write_text("Well,Sample,DF,D.F.\nA3,D01,10,10\nA4,D02,5,5\n")
    for key in ("D.F.", "d.f."):
        lay = plate.read_layout(p, mapping={key: None})
        assert lay["A3"]["dilution"] == 10 and lay.unused == ["D.F."], key
    lay = plate.read_layout(p, mapping={"DF": None, "D.F.": None})
    assert lay["A3"]["dilution"] is None and "No dilution factors were read; all samples are treated as undiluted." in lay.notes


def test_the_batch_command_completes_intervals_and_writes_the_review(tmp_path):
    from legendplex_analyzer.__main__ import main
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, None, folder=tmp_path / "p")
    edits = tmp_path / "edits.jsonl"
    edits.write_text(json.dumps({"type": "set_meta", "notes": "batch run"}))
    assert main(["run", str(tmp_path / "p"), "--out", str(tmp_path / "out"), "--bootstrap", "50",
                 "--panel", str(tmp_path / "p" / "panel.yaml"), "--edits", str(edits)]) == 0
    log = json.loads((tmp_path / "out" / "session.json").read_text())["state"]["log"]
    assert [e["source"] for e in log if e["by"] == "batch"] == ["batch", "batch"]
    an = json.loads((tmp_path / "out" / "analysis.json").read_text())
    assert not an.get("intervals_pending")
    numeric = [r for r in table(an, "concentrations", "well", "bead").values() if r["status"] in quant.NUMERIC]
    assert numeric and all(r["lo"] is not None for r in numeric)
    review_ids = [i["id"] for i in json.loads((tmp_path / "out" / "review.json").read_text())]
    assert review_ids == [i["id"] for i in an["review"]] and "gate:F7:displaced" in review_ids


def test_a_resolved_model_item_does_not_cover_other_wells(tmp_path):
    p5 = np.array([100.0, 50000.0, 300.0, 2.0, 0.3])

    def y5(x):
        return float(curves.curve(np.array([x]), p5)[0])
    std = {r: (4 ** (i - 1) if i else 0) for i, r in enumerate("ABCDEFGH")}

    def change(w, d, c):
        if w[1:] == "1":
            d[:, 3] *= y5(std[w[0]]) / response(std[w[0]])
    en, s = build(tmp_path, ("B3",), change=change, examples={"A5": [y5(3000)], "B5": [y5(40)]})
    it = next(i for i in en.compute(s)["review"] if i["kind"] == "model_dependent")
    st = en.apply(s, [{"type": "resolve_item", "item": it["id"], "resolution": "accepted"}])
    # the same reading appears in another well: a new item, not covered by the decision on A5
    files = {r["well"]: r["file"] for r in st["session"]["source"]["files"] if r.get("well")}
    st2 = en.apply(st, [{"type": "assign_file", "file": files["A5"], "well": "B5"}, {"type": "assign_file", "file": files["B5"], "well": "A5"}])
    it2 = next(i for i in en.compute(st2)["review"] if i["kind"] == "model_dependent")
    assert it2["id"] != it["id"] and not it2["resolved"] and it2["wells"] == ["B5"]


def test_the_replicate_cv_is_compared_after_rounding(tmp_path):
    from legendplex_analyzer.engine import review as rv
    for cv, raised in ((30.4, False), (30.5, True)):
        ctx = {"gating": {}, "dilutions": [], "curves": {}, "conc": {}, "samples": [{"key": "X||1", "name": "X", "group": "", "matrix": "",
               "dilution": 1.0, "wells": ["A5", "B5"], "type": "sample", "set": "1"}],
               "summary": {("X||1", "B3"): {"signal_cv": cv, "status": "quantifiable", "n": 2}}}
        s = {"panel": {"beads": [{"id": "B3", "analyte": "B3", "size": "B"}], "unit": ""}, "quant": {"replicate_cv": 30.0, "dilution_fold": 1.5,
             "control_tolerance": 30.0}, "wells": {}}
        items = rv._result_items(s, ctx, {})
        assert any(i["id"] == "rep:X||1" for i in items) is raised, cv


def test_every_state_of_a_history_names_the_same_files_and_checksums(tmp_path, demo):
    state = demo[0]
    other = json.loads(json.dumps(state))
    other["session"]["source"]["files"][0]["sha256"] = "0" * 64
    session.save(session.History(state, [other]), tmp_path)
    with pytest.raises(ValueError, match="other files or checksums"):
        session.load(tmp_path)
    bare = json.loads(json.dumps(state))
    for f in bare["session"]["source"]["files"]:
        f["sha256"] = ""
    session.save(session.History(bare), tmp_path)
    with pytest.raises(ValueError, match="no checksums"):
        session.load(tmp_path)


# --------------------------------------------------------------------------------------------------
# Dilutions read without silent errors: numbers, workbook formulas, the batch layout, unused columns, the guidance
# --------------------------------------------------------------------------------------------------
def test_one_reader_for_every_number(tmp_path):
    from legendplex_analyzer.engine.numbers import read_number
    for text, value in (("1,000", 1000), ("10,000.5", 10000.5), ("1 000", 1000), ("1'000", 1000), ("1,5", 1.5), ("0,5", 0.5)):
        assert read_number(text) == value
    for text in ("1,00", "1.000,5"):
        with pytest.raises(ValueError, match="without separators"):
            read_number(text, "The dilution", "well A5")
    assert plate.normalise_entry({"type": "sample", "name": "X", "dilution": "1,000"})["dilution"] == 1000
    assert plate.parse_dilution("1:1,000") == (1000.0, False)
    p = tmp_path / "layout.csv"
    p.write_text('Well,Sample,Dilution\nA5,D01,"1,000"\nA6,D02,"1,00"\n')
    with pytest.raises(ValueError, match="well A6.*without separators"):
        plate.read_layout(p)
    from legendplex_analyzer.engine import panels
    pan = panels.demo_panel()
    pan["beads"][0]["top"] = "10,000"
    assert panels.validate(pan)["beads"][0]["top"] == 10000


def test_workbook_formulas_without_stored_results_are_refused(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Well", "Sample", "Dilution"])
    ws.append(["A5", "D01", "=100/10"])
    wb.save(tmp_path / "layout.xlsx")
    with pytest.raises(ValueError, match="cell C2 holds the formula =100/10 but no stored result"):
        plate.read_layout(tmp_path / "layout.xlsx")


def test_the_batch_layout_gives_the_same_items_as_the_import(tmp_path):
    from legendplex_analyzer.__main__ import main
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, [], folder=tmp_path / "p")
    lines = (tmp_path / "p" / "layout.csv").read_text().splitlines()
    (tmp_path / "p" / "layout.csv").unlink()
    lines[0] = lines[0].replace("dilution", "Sample Dilution")
    (tmp_path / "plate.csv").write_text("\n".join(lines) + "\n")
    assert plate.understand_columns(["Sample Dilution", "Final dilution", "total dilution", "dilution of sample"]) == {
        "Sample Dilution": "dilution", "Final dilution": "dilution", "total dilution": "dilution", "dilution of sample": "dilution"}
    lines[0] = lines[0].replace("Sample Dilution", "Dil. used")
    (tmp_path / "odd.csv").write_text("\n".join(lines) + "\n")
    assert main(["run", str(tmp_path / "p"), "--out", str(tmp_path / "out"), "--bootstrap", "0", "--layout", str(tmp_path / "odd.csv")]) == 0
    review_items = json.loads((tmp_path / "out" / "review.json").read_text())
    it = next(i for i in review_items if i["id"] == "plate:layout-columns")
    assert it["severity"] == "decide" and "No dilution factors were read; all samples are treated as undiluted." in it["detail"]
    head = (tmp_path / "out" / "results.csv").read_text().splitlines()[0].split(",")
    assert {"type", "matrix"} <= set(head) and any("set" in h for h in head)


def test_the_plate_guidance_states_the_dilutions_in_use(demo):
    state, eng, an, truth = demo
    plain = an["guidance"]["plate"]["plain"]
    assert "Dilution factors in use: 1:2 in" in plain and "1:20 in" in plain
    wells = {w: dict(e, dilution=None) for w, e in state["session"]["wells"].items() if e["type"] in ("sample", "control")}
    a2 = eng.compute(eng.apply(state, [{"type": "set_wells", "wells": wells}]))
    assert f"All {len(wells)} sample wells are undiluted (factor 1)." in a2["guidance"]["plate"]["plain"]


def test_leaving_out_every_dilution_column_keeps_the_notice(demo):
    state, eng, an, truth = demo
    # the plate map of the accepted layout carries no dilution for any sample or control well
    undiluted = {w: dict(e, dilution=None) for w, e in state["session"]["wells"].items() if e["type"] in ("sample", "control")}
    layout = {"file": "layout.csv", "columns": {"well": "well", "sample": "name", "df": None}, "unused": ["DF"], "questions": [], "notes": []}
    a2 = eng.compute(eng.apply(state, [{"type": "set_wells", "wells": undiluted, "layout": layout}]))
    it = _item(a2, "plate:layout-columns")
    assert it and it["severity"] == "decide" and "all samples are treated as undiluted" in it["detail"]
    layout2 = dict(layout, columns={"well": "well", "sample": "name"}, unused=[])
    a3 = eng.compute(eng.apply(state, [{"type": "set_wells", "wells": undiluted, "layout": layout2}]))
    assert _item(a3, "plate:no-dilution")
    # dilutions that came from elsewhere (the labels) are in use, so the notice would be wrong
    a4 = eng.compute(eng.apply(state, [{"type": "set_wells", "wells": {}, "layout": layout2}]))
    assert not _item(a4, "plate:no-dilution")


# --------------------------------------------------------------------------------------------------
# I1 to I6: every number and unit through one checked reader
# --------------------------------------------------------------------------------------------------
def test_panel_steps_are_read_as_text_and_checked(tmp_path, demo):
    from legendplex_analyzer.engine import panels
    import yaml
    base = panels.demo_panel()
    for step, expect in (("1:10", 10.0), ("1:4", 4.0), ("4x", 4.0), ("4-fold", 4.0), ("4", 4.0)):
        p = tmp_path / "panel.yaml"
        text = yaml.safe_dump(dict(base, standards={"levels": 8, "step": 4}), allow_unicode=True).replace("step: 4", f"step: {step}")
        p.write_text(text, encoding="utf-8")
        assert panels.read_panel(p)["standards"]["step"] == expect, step
    for bad in ("1:30", "70", "four"):
        p.write_text(yaml.safe_dump(dict(base, standards={"levels": 8, "step": 4})).replace("step: 4", f"step: {bad}"), encoding="utf-8")
        with pytest.raises(panels.PanelError, match="1:4, 4x or 4-fold"):
            panels.read_panel(p)
    state, eng, an, truth = demo
    assert "Standards: 8 levels, 1:4." in an["guidance"]["plate"]["plain"]


def test_certificates_are_read_with_units(demo):
    from legendplex_analyzer.engine import panels
    p = panels.demo_panel()
    r = panels.read_certificate("IL-5\t10 ng/mL\nIL-13; 10,000 pg/mL\nIL-2  1'000\nIL-6  1:10\nIFN-g  12 nmol/L\nIL-4  1,00 pg/mL\n"
                                "CCL2  2 ug/ml\nunknown thing  5", p)
    by = {m["bead"]: m for m in r["matches"]}
    a6 = next(b["id"] for b in p["beads"] if b["analyte"] == "IL-5")
    assert by[a6]["value"] == 10000 and by[a6]["note"] == "10 ng/mL = 10,000 pg/mL"
    a4 = next(b["id"] for b in p["beads"] if b["analyte"] == "IL-2")
    assert by[a4]["value"] == 1000 and "no unit given" in by[a4]["note"]
    msgs = {e["text"].split()[0]: e["message"] for e in r["errors"]}
    assert "ratio" in msgs["IL-6"] and "not known" in msgs["IFN-g"] and "without separators" in msgs["IL-4"]
    assert r["unmatched"] == ["unknown thing  5"] and set(r["missing"]) and r["unit"] == "pg/mL"


def test_expected_concentrations_of_controls_are_numbers(demo):
    state, eng, an, truth = demo
    w = next(w for w, e in state["session"]["wells"].items() if e["type"] == "sample")
    bead = state["session"]["panel"]["beads"][0]["id"]
    st = eng.apply(state, [{"type": "set_wells", "wells": {w: {"type": "control", "name": "QC", "expected": {bead: "1,000"}}}}])
    assert st["session"]["wells"][w]["expected"] == {bead: 1000.0}
    eng.compute(st)
    with pytest.raises(EditError, match="without separators"):
        eng.apply(state, [{"type": "set_wells", "wells": {w: {"type": "control", "name": "QC", "expected": {bead: "1,00"}}}}])


def test_grouped_dilutions_in_labels():
    for label in ("Donor 1 1:1,000", "Donor 1 1:1000", "Donor 1 x1,000", "Donor 1 1:1 000", "Donor 1 1:1'000"):
        assert plate.parse_label(label)[0]["dilution"] == 1000, label
    assert plate.parse_label("Donor 1 1:1,5")[0]["dilution"] == 1.5


def test_a_layout_whose_labels_give_the_dilutions_is_not_called_undiluted(tmp_path):
    p = tmp_path / "layout.csv"
    p.write_text('Well,Label\nA3,"S1 1:1,000"\nA4,S2 1:10\n', encoding="utf-8")
    lay = plate.read_layout(p)
    assert [lay[w]["dilution"] for w in ("A3", "A4")] == [1000, 10]
    assert not any("undiluted" in n for n in lay.notes)


def test_a_panel_file_in_the_folder_that_is_refused_is_named(tmp_path):
    from legendplex_analyzer.engine import panels
    import yaml
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, [], folder=tmp_path)
    text = yaml.safe_dump(dict(panels.demo_panel(), standards={"levels": 8, "step": 4}), allow_unicode=True)
    (tmp_path / "panel.yaml").write_text(text.replace("step: 4", "step: 70"), encoding="utf-8")
    st, pr = importer.open_folder(tmp_path)
    an = analysis.Engine(pr, n_boot=0).compute(st)
    errors = [i for i in an["review"] if i["id"].startswith("plate:error")]
    assert any("panel.yaml" in i["detail"] and "70 is outside this range" in i["detail"] for i in errors)
    assert "The panel file panel.yaml could not be used" in an["guidance"]["plate"]["plain"]
    (tmp_path / "panel.csv").write_text("bead,size,analyte,top\nB3,B,B3,10,000\n", encoding="utf-8")
    with pytest.raises(panels.PanelError, match="row 2: the row has more cells"):
        panels.read_panel(tmp_path / "panel.csv")


def test_the_notice_stays_when_no_sample_has_a_dilution_after_a_layout(demo):
    state, eng, an, truth = demo
    lay = {"file": "layout.csv", "columns": {"well": "well", "name": "name", "dilution": "dilution"}, "unused": [], "questions": [], "notes": []}
    wells = {w: dict(e, dilution=None) for w, e in state["session"]["wells"].items() if e["type"] in ("sample", "control")}
    st = eng.apply(state, [{"type": "set_wells", "wells": {}, "layout": lay}, {"type": "set_wells", "wells": wells}])
    assert _item(eng.compute(st), "plate:no-dilution")


def test_the_notice_stays_when_a_plate_map_is_accepted_on_a_plate_without_a_layout_file(tmp_path):
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, [], folder=tmp_path)
    edit = importer.layout_edit(tmp_path / "layout.csv")
    (tmp_path / "layout.csv").unlink()
    st, pr = importer.open_folder(tmp_path)
    assert not st["session"]["source"].get("layout")
    eng = analysis.Engine(pr, n_boot=0)
    # the plate map as the interface sends it after a preview: every well, no description of the layout file
    undiluted = {w: (dict(e, dilution=None) if e and e.get("type") in ("sample", "control") else e) for w, e in edit["wells"].items()}
    assert _item(eng.compute(eng.apply(st, [{"type": "set_wells", "wells": undiluted}])), "plate:no-dilution")
    assert not _item(eng.compute(eng.apply(st, [{"type": "set_wells", "wells": edit["wells"]}])), "plate:no-dilution")


def test_unknown_fields_of_a_panel_are_refused_with_their_line(tmp_path):
    from legendplex_analyzer.engine import panels
    head = "name: Test\nunit: pg/mL\nstandards: {levels: 8, step: 4}\nbeads:\n"
    for name, text, line in (("inline.yaml", head + "  - {id: B3, size: B, analyte: TNF, top: 10,000}\n", 5),
                             ("series.yaml", head.replace("levels: 8, step: 4", "levels: 8, step: 1,000") + "  - {id: B3, top: 100}\n", 3),
                             ("panel.yaml", head.replace("unit:", "units:") + "  - {id: B3, top: 100}\n", 2)):
        (tmp_path / name).write_text(text, encoding="utf-8")
        with pytest.raises(panels.PanelError, match=f"{name}, line {line}: ") as err:
            panels.read_panel(tmp_path / name)
        assert ("write 10000 or \"10,000\"" in str(err.value)) == (name != "panel.yaml")
    (tmp_path / "quoted.yaml").write_text(head + '  - {id: B3, size: B, analyte: TNF, top: "10,000"}\n', encoding="utf-8")
    assert panels.read_panel(tmp_path / "quoted.yaml")["beads"][0]["top"] == 10000
    with pytest.raises(panels.PanelError, match="'tops' that is not known"):
        panels.validate(dict(panels.demo_panel(), beads=[{"id": "B3", "tops": 100}]))
    for step in ("1:4", "4x", "4-fold", "4"):
        (tmp_path / "panel.csv").write_text(f"bead,size,analyte,top,step\nB3,B,TNF,10000,{step}\n", encoding="utf-8")
        assert panels.read_panel(tmp_path / "panel.csv")["standards"]["step"] == 4.0, step
    (tmp_path / "panel.csv").write_text("bead,size,analyte,tops\nB3,B,TNF,10000\n", encoding="utf-8")
    with pytest.raises(panels.PanelError, match="the column 'tops' is not known"):
        panels.read_panel(tmp_path / "panel.csv")
    assert all(p["beads"] for p in panels.load_library())


def test_the_batch_command_stops_when_a_named_file_cannot_be_applied(tmp_path, capsys):
    from legendplex_analyzer.__main__ import main
    simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, [], folder=tmp_path / "p")
    (tmp_path / "bad.csv").write_text("Well,Sample,Dilution\nA5,D01,\"1,00\"\n")
    assert main(["run", str(tmp_path / "p"), "--out", str(tmp_path / "out"), "--bootstrap", "0", "--layout", str(tmp_path / "bad.csv")]) == 2
    assert "could not be applied" in capsys.readouterr().err and not (tmp_path / "out").exists()
    (tmp_path / "bad.yaml").write_text("name: x\nstandards: {levels: 8, step: 1:30}\nbeads: [{id: A4, top: 100}]\n")
    assert main(["run", str(tmp_path / "p"), "--out", str(tmp_path / "out"), "--bootstrap", "0", "--panel", str(tmp_path / "bad.yaml")]) == 2
    (tmp_path / "bad.jsonl").write_text('{"type": "set_wells", "wells": {"Z99": {}}}\n')
    assert main(["run", str(tmp_path / "p"), "--out", str(tmp_path / "out"), "--bootstrap", "0", "--edits", str(tmp_path / "bad.jsonl")]) == 2


# --------------------------------------------------------------------------------------------------
# Gates of a saved session that an earlier version of the automatic gating placed
# --------------------------------------------------------------------------------------------------
def test_gates_placed_by_an_earlier_version_are_named_and_placed_again(tmp_path, demo):
    from legendplex_analyzer.engine import GATING_ALGORITHM

    state, eng, an, truth = demo
    assert GATING_ALGORITHM == "gating 3" and not _item(an, "gate:algorithm")
    # the operator draws the plate oval of size class B; the automatic parts are then marked as placed by version 2
    b_oval = {k: state["session"]["gates"]["plate"]["B"][k] for k in ("cx", "cy", "rx", "ry", "angle")}
    st = eng.apply(state, [{"type": "set_gate", "size": "B", "scope": "plate", "ellipse": b_oval}])
    old = json.loads(json.dumps(st))
    for g in old["session"]["gates"]["plate"].values():
        if g.get("provenance") == "automatic":
            g["algorithm"] = "gating 2"
    for v in old["session"]["bands"]["plate"].values():
        v["algorithm"] = "gating 2"
    # saved and opened again, the session keeps the earlier gates and says so
    session.save(session.History(old, [old]), tmp_path)
    reopened = session.load(tmp_path).state
    an2 = eng.compute(reopened)
    it = _item(an2, "gate:algorithm")
    assert it["severity"] == "decide" and it["title"] == "The gates of this plate were placed by an earlier version of the program"
    assert "were placed by gating 2; this version places them with gating 3" in it["detail"]
    assert "the plate oval of size class B drawn by the operator" in it["detail"]
    assert an2["guidance"]["gates"]["plain"].startswith(it["title"])
    assert an2["guidance"]["gates"]["action"]["edit"] == it["actions"][0]["edit"] == {"type": "auto_gate", "keep_operator": True}
    # placed again: the automatic parts carry the current version, the operator's oval stays where it was
    st3 = eng.apply(reopened, [it["actions"][0]["edit"]])
    plate = st3["session"]["gates"]["plate"]
    assert plate["A"]["provenance"] == "automatic" and plate["A"]["algorithm"] == "gating 3"
    assert plate["B"]["provenance"] == "operator" and all(abs(plate["B"][k] - b_oval[k]) < 1e-9 for k in b_oval)
    assert all(v["algorithm"] == "gating 3" for v in st3["session"]["bands"]["plate"].values())
    assert not _item(eng.compute(st3), "gate:algorithm")
    # keeping the earlier gates is a decision that the item records
    st4 = eng.apply(reopened, [it["actions"][1]["edit"]])
    assert _item(eng.compute(st4), "gate:algorithm")["resolved"]


# --------------------------------------------------------------------------------------------------
# G1 and G2: a dye shift in one well, exchanged channels, a reversed standard series
# --------------------------------------------------------------------------------------------------
def _shifted_plate(folder, factor, codes=("B8", "B9"), instrument="lin20"):
    from legendplex_analyzer.engine import panels
    panel = panels.validate({"name": "Pair", "top_confirmed": True, "standards": {"levels": 8, "step": 4},
                             "beads": [{"id": c, "analyte": f"X{i}", "top": 10000} for i, c in enumerate(codes)]})
    design = dict(simulate.DEMO_DESIGN, panel=panel, donors=["S1", "S2"], groups=["Stim"], dilutions=[2], replicates=1,
                  concentrations={"X0": {"Stim": 800}, "X1": {"Stim": 270}}, donor_sd_log10=0.0, bead_weights={codes[0]: 1.35},
                  beads_per_analyte=(370, 485))
    _f, truth = simulate.make_plate(design, instrument, 7, [{"kind": "class_shift", "well": "A3", "factor": factor}], folder=folder)
    st, pr = importer.open_folder(folder)
    return st, analysis.Engine(pr, n_boot=0, strict=True), truth


def test_a_dye_shift_in_one_well_withholds_its_results_until_the_bands_are_fitted(tmp_path):
    st, eng, truth = _shifted_plate(tmp_path, 1.16)
    an = eng.compute(st)
    it = _item(an, "identity:A3")
    assert it and it["severity"] == "decide" and it["wells"] == ["A3"] and "classification signal shifted +1" in it["title"]
    assert "B8 beads" in it["detail"] and "withheld (identity uncertain)" in it["detail"]
    conc = table(an, "concentrations", "well", "bead")
    assert {conc[("A3", b)]["status"] for b in ("B8", "B9")} == {"identity uncertain"} and conc[("A3", "B8")]["in_well"] is None
    assert conc[("A4", "B8")]["status"] != "identity uncertain"
    assert not [i for i in an["review"] if i["id"].startswith("identity:") and i["wells"] != ["A3"]]
    # the files show one plate pattern; the shifted well is named and aligned, not counted as further analytes
    assert an["files"]["shifted"] == [{"well": "A3", "pct": pytest.approx(16, abs=2)}] and len(an["files"]["clusters"][0]["peaks"]) == 2
    # fitting ovals and bands to the well centres them on its own peaks: right counts and signals, results reported
    st2 = eng.apply(st, [it["actions"][0]["edit"]])
    an2 = eng.compute(st2)
    assert not _item(an2, "identity:A3")
    sig = table(an2, "signals", "well", "bead")
    for t in truth["beads"]:
        if t["well"] == "A3":
            assert abs(sig[("A3", t["bead"])]["n"] / t["n_core"] - 1) < 0.05 and abs(sig[("A3", t["bead"])]["signal"] / t["signal"] - 1) < 0.05
    assert table(an2, "concentrations", "well", "bead")[("A3", "B8")]["status"] != "identity uncertain"
    # keeping the plate bands is a decision: the results are then reported
    an3 = eng.compute(eng.apply(st, [it["actions"][1]["edit"]]))
    assert table(an3, "concentrations", "well", "bead")[("A3", "B8")]["status"] != "identity uncertain"


def test_a_lone_bead_shifted_out_of_its_band_is_reported(tmp_path):
    st, eng, truth = _shifted_plate(tmp_path, 1 / 1.30, codes=("B4",))
    an = eng.compute(st)
    assert not _item(an, "identity:A3")
    assert table(an, "concentrations", "well", "bead")["A3", "B4"]["status"] != "identity uncertain"
    it = _item(an, "gate:A3:band-loss")
    assert it and it["severity"] == "look" and "fall outside its band" in it["detail"]


def test_a_lone_class_stays_out_of_a_mixed_wells_identity_item(tmp_path):
    state, engine, _ = _shifted_plate(tmp_path, 1.32, codes=("A10", "B8", "B9"))
    an = engine.compute(state)
    assert "A10" not in _item(an, "identity:A3")["beads"]
    assert "A10" in _item(an, "gate:A3:band-loss")["beads"]
    rows = table(an, "concentrations", "well", "bead")
    assert rows["A3", "A10"]["status"] != "identity uncertain"
    assert rows["A3", "B9"]["status"] == "identity uncertain"


def test_exchanged_channels_and_a_reversed_standard_series_are_named(demo):
    state, eng, an, truth = demo
    assert not _item(an, "plate:channels-swapped") and not _item(an, "plate:standards-reversed")
    ch = state["session"]["channels"]
    swapped = eng.apply(state, [{"type": "set_channels", "classification": ch["reporter"], "reporter": ch["classification"],
                                 "classification_height": None}], source="assistant")
    it = _item(eng.compute(swapped), "plate:channels-swapped")
    assert it and it["severity"] == "decide"
    assert it["actions"][0]["edit"]["classification"] == ch["classification"] and it["actions"][0]["edit"]["reporter"] == ch["reporter"]
    top = state["session"]["panel"]["standards"]["levels"] - 1
    flip = {w: {"level": top + 1 - int(e["level"])} for w, e in state["session"]["wells"].items()
            if e.get("type") == "standard" and int(e.get("level") or 0) >= 1}
    rev = eng.apply(state, [{"type": "set_wells", "wells": flip}], source="assistant")
    it = _item(eng.compute(rev), "plate:standards-reversed")
    original = {w: {"level": int(state["session"]["wells"][w]["level"])} for w in flip}
    assert it and it["severity"] == "decide" and it["actions"][0]["edit"] == {"type": "set_wells", "wells": original}
    assert not _item(eng.compute(eng.apply(rev, [it["actions"][0]["edit"]])), "plate:standards-reversed")


@pytest.mark.parametrize("move", [.02, .04, .07])
def test_one_operator_band_does_not_resolve_its_neighbour(tmp_path, move):
    state, engine, _ = _shifted_plate(tmp_path, 1.16)
    band = state["session"]["bands"]["plate"]["B8"]
    changed = engine.apply(state, [dict(type="set_band", scope="A3", bead="B8", lo=band["lo"] * (1 + move), hi=band["hi"])])
    an = engine.compute(changed)
    assert _item(an, "identity:A3")["beads"] == ["B8", "B9"]
    rows = table(an, "concentrations", "well", "bead")
    assert rows["A3", "B9"]["status"] == "identity uncertain" and rows["A3", "B9"]["adjusted"] is None
    assert rows["A3", "B8"]["status"] == "identity uncertain"


def test_stretched_ladder_and_unmatched_peak():
    rng = np.random.default_rng(4412)
    centers = np.array([3., 3.53, 3.94, 4.49, 5.11])
    ids = ["B2", "B3", "B4", "B6", "B9"]
    bands = {bead: (10 ** (x - .12), 10 ** (x + .12)) for bead, x in zip(ids, centers)}

    def check(peaks):
        logc = np.concatenate([rng.normal(x, .022, 500) for x in peaks])
        # An ordinary acquisition interleaves the bead populations.
        rng.shuffle(logc)
        return gating.well_dye_shift(logc, bands)

    assert not check(centers)["affected"]
    stretched = check(centers + .06 * (centers - 4.78))
    assert stretched["stretch"] == pytest.approx(1.06, abs=.01) and "B2" in stretched["affected"]
    # The outermost peak moves away from its neighbour. It loses beads
    # but no other peak reaches its band. An extra peak in a gap is harmless.
    farther = check(centers + .08 * (centers - 4.78))
    assert "B2" in farther["affected"] and "B2" not in farther["uncertain"]
    assert not check([*centers, 4.8])["uncertain"]


def test_a_missing_peak_and_doubled_gap_alone_do_not_establish_foreign_events():
    rng = np.random.default_rng(2179)
    centers = [5.10, 5.38, 5.55, 5.70, 5.81]
    bands = {b: (10**(x - .05), 10**(x + .05)) for b, x in zip(["A6", "A7", "A8", "A9", "A10"], centers)}
    logc = np.concatenate([rng.normal(x, .022, 300) for x in centers[:-1]])
    check = gating.well_dye_shift(logc, bands)
    assert check["foreign"]["A8"] < .01 and not check["uncertain"]


def test_upper_boundary_includes_equality_and_the_measured_plateau():
    p = np.array([100., 60000., 900., 1.1, 1.])
    def result(y, **kwargs):
        return quant.status(y, 200, 30, True, p, 120., 1., 10., 5000., **kwargs)
    top = float(curves.curve(5000., p))
    assert result(top) == ("above ULOQ", None, 5000.)
    assert result(top - 10, top_signal=top - 20) == ("above ULOQ", None, 5000.)
    assert result(top - 50, top_signal=top - 20, signal_hi=top - 15) == ("above ULOQ", None, 5000.)
    assert result(top - 50, top_signal=top - 20, signal_hi=top - 30)[0] == "quantifiable"


def test_one_bead_wide_peaks_and_a_displacement_on_a_72_well_plate(tmp_path):
    from legendplex_analyzer.engine import panels

    panel = panels.validate(dict(name="Single", top_confirmed=True, standards=dict(levels=8, step=4),
                                 beads=[dict(id="A10", size="A", analyte="IL-6", top=10000)]))
    design = dict(simulate.SINGLE_DESIGN, panel=panel, donors=[f"D{i}" for i in range(7)],
                  classification_sd_spread=.10, classification_scale={w: 1.8 for w in ("A3", "A4", "A5", "A6")})
    defects = [dict(kind="moved", well="A7", fsc=.80, ssc=.85), dict(kind="class_shift", well="A7", factor=.76)]
    _, truth = simulate.make_plate(design, "lin20", 16001, defects, folder=tmp_path)
    st, provider = importer.open_folder(tmp_path)
    engine = analysis.Engine(provider, strict=True, n_boot=0)
    an = engine.compute(st)
    rows = table(an, "concentrations", "well", "bead")
    assert len(rows) == len(truth["beads"]) == 72
    assert not any(r["status"] == "identity uncertain" for r in rows.values())
    assert not any(it["id"].startswith("identity:") for it in an["review"])
    assert all(engine._context(st)["gating"][w]["dye"]["A"]["broad"] for w in ("A3", "A4", "A5", "A6"))
    item = _item(an, "gate:A7:displaced")
    assert item and item["actions"][0]["edit"]["bands"]
    assert not _item(an, "gate:A7:band-loss")


def test_identity_limits_recompute_for_the_same_edges_and_an_older_session(tmp_path):
    state, engine, _ = _shifted_plate(tmp_path, 1.12)
    for key in ("identity_foreign", "identity_median"):
        assert state["session"]["gating"].pop(key) == .10
        for invalid in (0, 1.1, float("nan")):
            with pytest.raises(EditError):
                engine.apply(state, [dict(type="set_gating", **{key: invalid})])
    before = engine.compute(state)
    assert _item(before, "identity:A3")["severity"] == "decide"
    rows = table(before, "concentrations", "well", "bead")
    assert rows["A3", "B9"]["status"] == "identity uncertain"
    assert rows["A3", "B8"]["status"] != "identity uncertain"
    relaxed = engine.apply(state, [dict(type="set_gating", identity_foreign=.9, identity_median=.9)])
    assert relaxed["session"]["bands"] == state["session"]["bands"]
    after = engine.compute(relaxed)
    assert _item(after, "identity:A3")["severity"] == "look"
    assert "uncertain" not in _item(after, "identity:A3")["title"]
    assert table(after, "concentrations", "well", "bead")["A3", "B9"]["status"] != "identity uncertain"
