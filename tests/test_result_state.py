"""The same generated controls and identity decisions through history and downloads."""
from copy import deepcopy
import csv
import io

import openpyxl
import pytest

from conftest import table
from legendplex_analyzer.engine import analysis, importer, plate, session, simulate
from legendplex_analyzer.export import workbook
from test_engine_release import _item, _shifted_plate


def _well(an, w, b):
    return table(an, "concentrations", "well", "bead")[w, b]


def _excel(state, an, well, bead):
    book = openpyxl.load_workbook(io.BytesIO(workbook.build(state, an)), read_only=True, data_only=True)
    try:
        rows = iter(book["Every well"].values)
        header = next(rows)
        return next(dict(zip(header, r)) for r in rows if r[0] == well and bead in r)
    finally:
        book.close()


def test_undo_of_identity_decision_rebuilds_the_result_and_its_mean(tmp_path):
    st, engine, _ = _shifted_plate(tmp_path/"raw", 1.16)
    st = engine.apply(st, [dict(type="set_wells", wells={"A3": dict(name="Solo")})])
    hist = session.History(st)
    an = engine.compute(st)
    keep = _item(an, "identity:A3")["actions"][1]["edit"]
    hist.push(engine.apply(st, [keep]))
    engine.compute(hist.state)
    hist = session.load(session.save(hist, tmp_path/"save"))
    for move, held in [(None, False), (hist.undo, True), (hist.redo, False), (hist.undo, True)]:
        if move:
            move()
        an = engine.compute(hist.state)
        key = next(s["key"] for s in an["samples"] if s["name"] == "Solo")
        means = table(an, "summary", "key", "bead")
        long = list(csv.DictReader(io.StringIO(workbook.results_csv(hist.state, an).lstrip("\ufeff"))))
        for b in ["B8", "B9"]:
            row, mean = _well(an, "A3", b), means[key, b]
            exported = next(r for r in long if r["well"] == "A3" and r["bead"] == b)
            assert (row["status"] == "identity uncertain") == held
            assert row["status"] == mean["status"] == exported["status"]
            if held:
                assert not mean["wells"] and not mean["n_numeric"]
                for field in ["in_well", "adjusted", "lo", "hi", "adjusted_lo", "adjusted_hi", "bound", "adjusted_bound"]:
                    assert row[field] is None and mean[field] is None
                assert not exported["in_well"] and not exported["adjusted"]
            else:
                assert row["adjusted"] and mean["adjusted"] == pytest.approx(row["adjusted"])


def test_control_targets_survive_layout_unit_edits_and_undo(tmp_path):
    design = dict(simulate.SINGLE_DESIGN, concentrations={"IL-6": {"LPS": 420}}, donor_sd_log10=.06,
                  donors=["Orchard"], groups=["LPS"], dilutions=[2])
    simulate.make_plate(design, "lin22", 27031861, [], folder=tmp_path/"raw")
    st, pr = importer.open_folder(tmp_path/"raw")
    en = analysis.Engine(pr, n_boot=0, strict=True)
    st = en.apply(st, [dict(type="set_wells", wells={"A3": dict(type="control", name="Known",
                       expected={"IL-6": 450}, tolerance=20)})])
    hist = session.History(st)
    before = _well(en.compute(st), "A3", "B4")
    assert before["status"] == "quantifiable" and before["recovery"] > 0
    for unit, factor in [("ng/mL", .001), ("µg/mL", 1.e-6), ("pg/mL", 1.)]:
        p = deepcopy(st["session"]["panel"])
        p["unit"] = unit
        p["beads"][0]["top"] *= factor
        hist.push(en.apply(hist.state, [dict(type="set_panel", panel=p)]))
        an = en.compute(hist.state)
        well = hist.state["session"]["wells"]["A3"]
        r = _well(an, "A3", "B4")
        assert well["expected_unit"] == r["expected_unit"] == unit
        assert well["expected"]["IL-6"] == r["expected"] == pytest.approx(450*factor)
        assert r["recovery"] == before["recovery"]
        row = _excel(hist.state, an, "A3", "B4")
        assert row["Expected concentration"] == pytest.approx(450*factor)
        assert row["Recovery of the expected concentration (%)"] == r["recovery"]
        for ext in ["csv", "xlsx"]:
            path = tmp_path/("map."+ext)
            plate.write_layout(hist.state, path)
            loaded = plate.read_layout(path)["A3"]
            assert loaded["expected_unit"] == unit and loaded["expected"] == well["expected"]
    assert hist.undo()["session"]["wells"]["A3"]["expected_unit"] == "µg/mL"
    assert hist.redo()["session"]["wells"]["A3"]["expected_unit"] == "pg/mL"


def test_held_controls_and_censored_controls_cannot_have_a_recovery(tmp_path):
    st, engine, _ = _shifted_plate(tmp_path, 1.16)
    st = engine.apply(st, [dict(type="set_wells", wells={w: dict(type="control", name=w,
                      expected={"B8": 800., "B9": 270.}) for w in ("A3", "A4")})])
    an = engine.compute(st)
    for b in ("B8", "B9"):
        held = _well(an, "A3", b)
        assert held["status"] == "identity uncertain" and held["recovery"] is None
        row = _excel(st, an, "A3", b)
        assert row["Expected concentration"] == held["expected"]
        assert row["Recovery of the expected concentration (%)"] is None
    for well in ("A3", "A4"):
        low = engine.apply(st, [dict(type="set_signal", min_beads=1000)])
        for b in ("B8", "B9"):
            r = _well(engine.compute(low), well, b)
            assert r["status"] != "quantifiable" and r["recovery"] is None


def test_loss_from_a_smaller_oval_is_checked_even_above_the_minimum(tmp_path):
    st, engine, _ = _shifted_plate(tmp_path, 1.0, codes=("A10", "B8", "B9"))
    before = engine.compute(st)
    oval = next(w["gates"]["B"] for w in before["wells"] if w["well"] == "A3")
    for scale in (.52, .34, .09):
        ellipse = dict(oval, rx=scale*oval["rx"], ry=scale*oval["ry"])
        fitted = engine.apply(st, [{"type": "set_gate", "scope": "A3", "size": "B", "ellipse": ellipse}])
        after = engine.compute(fitted)
        assert _well(after, "A3", "A10") == _well(before, "A3", "A10")
        for b in ("B8", "B9"):
            signal = table(after, "signals", "well", "bead")["A3", b]
            old = table(before, "signals", "well", "bead")["A3", b]
            assert signal["n_used"] < .8 * old["n_used"]
            assert (signal["n_used"] < st["session"]["signal"]["min_beads"]) == (scale == .09)
            r = _well(after, "A3", b)
            assert r["status"] == "not reportable" and r["adjusted"] is None
            assert b in _item(after, "gate:A3:band-loss")["beads"]
