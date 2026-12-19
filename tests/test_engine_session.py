"""The session: edits, their validation, the decision log, undo and redo, saving and loading."""
from __future__ import annotations

import pytest

from legendplex_analyzer.engine import panels, plate, session
from legendplex_analyzer.engine.session import EditError, History, apply


def _state():
    st = session.new_state("Test plate", {"channel_names": ["FSC-A", "SSC-A", "APC-A", "PE-A", "Time"]})
    st = apply(st, {"type": "set_channels", "fsc": "FSC-A", "ssc": "SSC-A", "classification": "APC-A", "reporter": "PE-A", "time": "Time"})
    st = apply(st, {"type": "set_panel", "panel": panels.demo_panel()})
    return apply(st, {"type": "set_wells", "wells": plate.preset_wells("cols12-side-blank-top")}, by="me", reason="preset")


def test_edits_are_logged_with_before_and_after():
    st = _state()
    assert st["rev"] == 3 and len(st["log"]) == 3
    last = st["log"][-1]
    assert last["by"] == "me" and last["reason"] == "preset" and "wells" in last["after"] and last["summary"]
    st2 = apply(st, {"type": "set_wells", "wells": {"C3": {"type": "sample", "name": "S1", "dilution": 2}}})
    assert st2["session"]["wells"]["C3"]["dilution"] == 2.0 and "C3" not in st["session"]["wells"], "apply does not change its input"


@pytest.mark.parametrize("edit,words", [
    ({"type": "nonsense"}, "not a known kind"),
    ({"type": "set_wells", "wells": {"Z9": {"type": "sample"}}}, "not a well"),
    ({"type": "set_wells", "wells": {"C3": {"type": "standard"}}}, "level"),
    ({"type": "set_gating", "tightness": 0.95}, "tightness"),
    ({"type": "exclude_standard", "well": "C5", "bead": "all"}, "not a standard"),
    ({"type": "set_curve", "bead": "A4", "model": "6PL"}, "model"),
    ({"type": "auto_gate"}, "engine"),
    ({"type": "set_channels", "fsc": "Nope"}, "no channel"),
])
def test_invalid_edits_are_refused_in_plain_words(edit, words):
    with pytest.raises(EditError, match=words):
        apply(_state(), edit)


def test_bands_of_neighbouring_beads_never_overlap():
    st = _state()
    st = apply(st, {"type": "auto_gate", "gates": {"A": {"cx": 1, "cy": 1, "rx": 1, "ry": 1, "angle": 0}},
                    "bands": {"A4": {"lo": 100, "hi": 200}, "A5": {"lo": 250, "hi": 400}}})
    with pytest.raises(EditError, match="overlap"):
        apply(st, {"type": "set_band", "scope": "plate", "bead": "A4", "lo": 120, "hi": 300})
    st2 = apply(st, {"type": "set_band", "scope": "C4", "bead": "A4", "lo": 110, "hi": 240})
    assert st2["session"]["bands"]["wells"]["C4"]["A4"]["provenance"] == "operator"
    with pytest.raises(EditError, match="overlap"):
        apply(st2, {"type": "set_band", "scope": "C4", "bead": "A5", "lo": 230, "hi": 400})


def test_changing_the_panel_or_channels_clears_gates_that_no_longer_apply():
    st = _state()
    st = apply(st, {"type": "auto_gate", "gates": {"A": {"cx": 1, "cy": 1, "rx": 1, "ry": 1, "angle": 0},
                                                   "B": {"cx": 5, "cy": 5, "rx": 1, "ry": 1, "angle": 0}},
                    "bands": {"A4": {"lo": 100, "hi": 200}, "B2": {"lo": 100, "hi": 200}}})
    p = panels.demo_panel()
    p["beads"] = [b for b in p["beads"] if b["size"] == "B"]
    st2 = apply(st, {"type": "set_panel", "panel": p})
    assert "A" not in st2["session"]["gates"]["plate"] and "B" in st2["session"]["gates"]["plate"]
    assert "cleared" in st2["log"][-1]["summary"]
    st3 = apply(st, {"type": "set_channels", "fsc": "SSC-A", "ssc": "FSC-A"})
    assert st3["session"]["gates"]["plate"] == {} and "cleared" in st3["log"][-1]["summary"]


def test_one_gate_for_several_wells_and_population_choice():
    st = _state()
    st = apply(st, {"type": "set_gate", "scope": ["C4", "C5"], "size": "A", "ellipse": {"cx": 10, "cy": 5, "rx": 2, "ry": 1, "angle": 10}})
    assert st["session"]["gates"]["wells"]["C5"]["A"]["provenance"] == "operator"
    st = apply(st, {"type": "choose_population", "well": "C4", "bead": "A4", "which": "lower"})
    assert st["session"]["populations"]["C4"]["A4"] == "lower"
    st = apply(st, {"type": "choose_population", "well": "C4", "bead": "A4", "which": "main"})
    assert "C4" not in st["session"]["populations"]


def test_exclusions_per_analyte_and_for_all():
    st = apply(_state(), {"type": "exclude_standard", "well": "D1", "bead": "all"}, reason="wrong level")
    assert st["session"]["exclusions"]["D1"]["all"]["reason"] == "wrong level"
    st = apply(st, {"type": "include_standard", "well": "D1", "bead": "A4"})
    ex = st["session"]["exclusions"]["D1"]
    assert "all" not in ex and "A4" not in ex and len(ex) == 12


def test_limits_presets():
    st = apply(_state(), {"type": "set_limits", "preset": "stricter"})
    lim = st["session"]["limits"]
    assert lim["recovery"] == [80.0, 120.0] and lim["recovery_ends"] == [75.0, 125.0] and lim["min_levels"] == 6


def test_history_undo_redo_and_save_load(tmp_path):
    st = _state()
    h = History(st)
    h.push(apply(h.state, {"type": "set_meta", "name": "Renamed"}))
    h.push(apply(h.state, {"type": "set_gating", "follow": False}))
    assert h.can_undo and not h.can_redo
    a = h.undo()
    assert a["session"]["gating"]["follow"] is True and h.can_redo
    b = h.redo()
    assert b["session"]["gating"]["follow"] is False and b["rev"] > a["rev"]
    session.save(h, tmp_path)
    h2 = session.load(tmp_path)
    assert h2.state["session"] == h.state["session"] and h2.can_undo
    assert [j["action"] for j in h2.journal] == ["edit", "edit", "undo", "redo"]
