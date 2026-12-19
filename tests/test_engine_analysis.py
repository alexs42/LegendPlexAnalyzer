"""The engine end to end: the demonstration plate, edits, previews, frames, determinism and robustness."""
from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from conftest import table
from legendplex_analyzer.engine import analysis, frames, importer, session, simulate
from legendplex_analyzer.engine.session import EditError


def _open(an):
    return [i for i in an["review"] if not i.get("resolved") and i["severity"] != "note"]


def test_demo_plate_lists_every_defect_once(demo):
    state, eng, an, truth = demo
    ids = {i["id"] for i in _open(an)}
    assert {"gate:F7:displaced", "std-order:D2", "count:B10", "split:G4"} <= ids
    assert len(_open(an)) <= 6, [i["id"] for i in _open(an)]
    json.dumps(an, allow_nan=False)


def test_analysis_has_the_agreed_shape(demo):
    state, eng, an, truth = demo
    for key in ("rev", "axes", "beads", "wells", "signals", "curves", "concentrations", "samples", "summary", "dilutions", "review",
                "guidance", "sets", "plate"):
        assert key in an
    assert len(an["wells"]) == 96 and an["sets"] == ["1"]
    w = next(x for x in an["wells"] if x["well"] == "C4")
    assert w["order"] and w["start_time"] and w["gates"]["A"]["placement"] == "cluster"
    c = an["curves"]["A8"]
    assert c["bead"] == "A8" and c["set"] == "1" and c["objective"].startswith("minimises")
    assert {"signal_cv", "cv"} <= set(an["summary"]["columns"])
    for g in an["guidance"].values():
        assert isinstance(g["pieces"], list) and g["plain"]
        assert all(isinstance(p, str) or set(p) & {"well", "bead", "stage"} for p in g["pieces"])


def test_pending_standard_carries_the_alternative_and_its_effect(demo):
    state, eng, an, truth = demo
    item = next(i for i in an["review"] if i["id"] == "std-order:D2")
    assert item["severity"] == "decide" and item["actions"][0]["edit"]["type"] == "exclude_standard"
    c = an["curves"]["A8"]
    assert c["waits_for"] == ["D2"] and c["without_pending"]["quality"] == "good"
    assert any(p["pending"] for p in c["points"] if p["well"] == "D2")
    assert "D2" in an["guidance"]["curves"]["plain"]
    st2 = eng.apply(state, [item["actions"][0]["edit"]], by="test")
    an2 = eng.compute(st2)
    assert all(cv["quality"] == "good" for cv in an2["curves"].values())
    assert "std-order:D2" not in {i["id"] for i in an2["review"]}
    assert an2["curves"]["A8"]["with_all_points"] is not None


def test_counts_signals_and_concentrations_against_the_truth(demo):
    state, eng, an, truth = demo
    st2 = eng.apply(state, [{"type": "exclude_standard", "well": "D2", "bead": "all"}])
    an2 = eng.compute(st2)
    conc = table(an2, "concentrations", "well", "bead")
    defect = {d["well"] for d in truth["defects"]}
    err = []
    for t in truth["beads"]:
        c = conc.get((t["well"], t["bead"]))
        if t["well"] in defect or t["type"] != "sample" or not c or c["status"] != "quantifiable":
            continue
        err.append(abs(c["in_well"] / t["conc"] - 1))
    err = np.array(err)
    assert len(err) > 300
    assert np.median(err) <= 0.05 and np.mean(err <= 0.15) >= 0.9


def test_refitting_a_displaced_well_recovers_its_beads(demo):
    state, eng, an, truth = demo
    item = next(i for i in an["review"] if i["id"] == "gate:F7:displaced")
    st2 = eng.apply(state, [item["actions"][0]["edit"]])
    an2 = eng.compute(st2)
    w = next(x for x in an2["wells"] if x["well"] == "F7")
    assert all(g["placement"] == "fitted" for g in w["gates"].values())
    sig = table(an2, "signals", "well", "bead")
    n_true = {t["bead"]: t["n_true"] for t in truth["beads"] if t["well"] == "F7"}
    for b, n in n_true.items():
        assert sig[("F7", b)]["n"] >= 0.7 * n
    assert "gate:F7:displaced" not in {i["id"] for i in an2["review"]}


def test_two_populations_can_be_chosen(demo):
    state, eng, an, truth = demo
    item = next(i for i in an["review"] if i["id"] == "split:G4")
    upper = next(a for a in item["actions"] if a["edit"].get("which") == "upper")
    an2 = eng.compute(eng.apply(state, [upper["edit"]]))
    s1, s2 = table(an, "signals", "well", "bead"), table(an2, "signals", "well", "bead")
    assert s2[("G4", "A8")]["signal"] > 2 * s1[("G4", "A8")]["signal"] and s2[("G4", "A8")]["choice"] == "upper"


def test_preview_reports_changes_without_keeping_them(demo):
    state, eng, an, truth = demo
    pv = eng.preview(state, [{"type": "exclude_standard", "well": "D2", "bead": "all"}])
    assert pv["changes"] and all({"bead", "before", "after", "pct"} <= set(c) for c in pv["changes"])
    assert eng.compute(state)["rev"] == an["rev"]


def test_resolved_items_reopen_when_the_evidence_changes(demo):
    state, eng, an, truth = demo
    st = eng.apply(state, [{"type": "resolve_item", "item": "count:B10", "resolution": "accepted", "note": "known"}])
    assert next(i for i in eng.compute(st)["review"] if i["id"] == "count:B10")["resolved"]
    st2 = eng.apply(st, [{"type": "set_signal", "min_beads": 20}])
    item = next(i for i in eng.compute(st2)["review"] if i["id"] == "count:B10")
    assert item["resolved"] is False and item["reopened"] is True


def test_frames_for_events_and_ridges(demo):
    state, eng, an, truth = demo
    h, blocks = eng.events(state, ["C4"], 100)
    data = frames.encode(h, blocks)
    head, body = frames.decode(data)
    n = head["wells"][0]["n"]
    assert n == head["wells"][0]["n_total"], "a single well is sent with all its events"
    assert len(body) == 4 * n * len(head["fields"]) and (4 + len(data) - len(body)) % 4 == 0
    fsc = np.frombuffer(body[:4 * n], dtype="<f4")
    assert np.allclose(fsc, eng.labels(state, "C4")["fsc"])
    r = eng.ridges(state, "A8")
    assert len(r["wells"]) == 96 and r["order"][0] in ("A1", "A2")


def test_tightness_counts_and_stages(demo):
    state, eng, an, truth = demo
    gc = eng.gate_counts(state, 0.4)
    assert set(gc["gates"]) == {"A", "B"} and gc["counts"]["C4"]["A"] < gc["current"]["C4"]["A"]
    st = eng.stages(state)
    assert st["gates"] == "attention" and st["curves"] == "attention"


def test_the_same_session_gives_the_same_numbers(demo, tmp_path):
    state, eng, an, truth = demo
    h = session.History(state)
    session.save(h, tmp_path)
    state2 = session.load(tmp_path).state
    eng2 = analysis.Engine(eng.provider)
    an2 = eng2.compute(state2)
    assert an2["concentrations"] == an["concentrations"] and an2["curves"]["B5"]["params"] == an["curves"]["B5"]["params"]


def test_compute_never_raises_for_incomplete_sessions(demo):
    state, eng, an, truth = demo
    st = copy.deepcopy(state)
    st["session"]["panel"] = None
    an2 = eng.compute(st)
    assert any(i["id"] == "plate:no-panel" for i in an2["review"])
    st = copy.deepcopy(state)
    st["session"]["wells"] = {}
    an3 = eng.compute(st)
    assert any(i["id"] == "plate:no-standards" for i in an3["review"]) and an3["concentrations"]["rows"] == []
    with pytest.raises(EditError):
        eng.apply(state, [{"type": "set_wells", "wells": {"A1": None}}, {"type": "exclude_standard", "well": "A1", "bead": "all"}])


def test_progress_is_reported(demo_folder):
    folder, _truth = demo_folder
    seen = []
    state, prov = importer.open_folder(folder, progress=lambda phase, done, total: seen.append(phase))
    analysis.Engine(prov, n_boot=50).compute(state, progress=lambda phase, done, total: seen.append(phase))
    assert {"files read", "gates placed", "curves fitted", "concentrations computed"} <= set(seen)


def test_clean_plates_raise_no_false_decisions(plate_factory):
    for seed in (5, 6):
        state, eng, an, truth = plate_factory("lin20", seed, (), 200)
        assert [i["id"] for i in _open(an) if i["severity"] == "decide"] == []


def test_every_kind_of_injected_defect_is_listed(plate_factory):
    defects = ({"kind": "displaced", "well": "F7"}, {"kind": "std_order", "well": "D2"}, {"kind": "few_beads", "well": "B10"},
               {"kind": "second_population", "well": "G4"}, {"kind": "drift", "well": "C9"}, {"kind": "class_shift", "well": "E5"},
               {"kind": "saturation", "well": "A7"}, {"kind": "swap", "well": "B1", "with": "G1"})
    state, eng, an, truth = plate_factory("lin24", 7, defects, 200)
    expected = {"displaced": ["gate:F7:displaced"], "std_order": ["std-order:D2"], "few_beads": ["count:B10"],
                "second_population": ["split:G4"], "drift": ["drift:C9"], "class_shift": ["class-shift:E5", "identity:E5"],
                "saturation": ["saturation:A7"], "swap": ["std-order:B1", "std-order:G1", "plate:orientation"]}
    found = {i["id"] for i in an["review"]}
    detail = next(i["detail"] for i in an["review"] if i["id"] == "count:B10")
    assert "signals remain visible" in detail and "concentrations are not reported" in detail
    for d in defects:
        assert found & set(expected[d["kind"]]), (d, sorted(found))


def test_two_calibration_sets_are_read_from_their_own_curves(tmp_path):
    design = copy.deepcopy(simulate.DEMO_DESIGN)
    files, truth = simulate.make_plate(design, "lin20", 3, [], folder=tmp_path)
    state, prov = importer.open_folder(tmp_path)
    eng = analysis.Engine(prov, n_boot=100)
    # declare the second standard column and the samples of row A as a second calibration set
    wells = {w: {"set": "2"} for w in ("A2", "B2", "C2", "D2", "E2", "F2", "G2", "H2", "A3", "A4")}
    st = eng.apply(state, [{"type": "set_wells", "wells": wells}])
    an = eng.compute(st)
    assert an["sets"] == ["1", "2"] and "A8@2" in an["curves"] and an["curves"]["A8@2"]["set"] == "2"
    conc = table(an, "concentrations", "well", "bead")
    assert conc[("A3", "A8")]["status"] in ("quantifiable", "detected, below LLOQ", "below LOD", "above ULOQ", "limits unavailable")


def test_instrument_settings_that_differ_between_wells_are_flagged(demo):
    state, eng, an, truth = demo
    st = copy.deepcopy(state)
    rec = next(f for f in st["session"]["source"]["files"] if f.get("well") == "E8")
    ch = st["session"]["channels"]["reporter"]
    rec["settings"] = dict(rec["settings"], **{ch: {"gain": "2", "voltage": "", "decades": 0.0}})
    an2 = eng.compute(st)
    item = next(i for i in an2["review"] if i["id"] == "plate:settings")
    assert item["severity"] == "decide" and "E8" in item["wells"]
