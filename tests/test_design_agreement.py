"""A questionable reading must be absent from the saved state, including after reload."""
import math

import pytest
from docx import Document
from openpyxl import Workbook

from legendplex_analyzer.assistant import documents
from legendplex_analyzer.engine import panels, session
from test_assistant_documents import _doc, _run, _save, _values, _well, _word
from test_design_evidence import _csv, _kit, _page, _table
from test_design_property import TestPlateHandle, inventory
from test_interaction_paths import HistoryPlate


@pytest.mark.parametrize("tag", ["D1P1", "D1P2", "", "D1P1 picture 1 | A3 diluted 1:8"])
def test_one_dissent_blocks_the_field_even_with_a_bad_citation(tmp_path, tag):
    h = HistoryPlate()
    page = _word(tmp_path, "Sample Blue in A3, diluted 1:12.")
    a, _ = _run(h, [page], [_well("D1P1", dilution=12), _well(tag, dilution=8)])
    assert _values(a) == {"well:A3:name": "Blue", "well:A3:type": "sample"}
    question, = a["questions"]
    assert all(x in question["text"] for x in ("A3", "12", "8", "Design.docx", "model"))
    _save(h, a)
    assert h.state()["session"]["wells"]["A3"]["dilution"] == 3


@pytest.mark.parametrize("dissent", ["A3 diluted 1:17. A3 diluted 1:17.", "A3 is at 1:17."])
def test_a_model_explanation_can_only_withhold(tmp_path, dissent):
    a, _ = _run(HistoryPlate(), [_word(tmp_path, "A3 diluted 1:4.")], answer=dissent)
    assert not a["bundle"]
    question, = a["questions"]
    assert all(x in question["text"] for x in ("A3", "4", "17", "model explanation"))
    a, _ = _run(HistoryPlate(), [_word(tmp_path, "Preparation.")], answer=dissent)
    assert not a["bundle"]


def test_repeated_field_within_an_entry(tmp_path):
    item = _well("D1P1", dilution=4)
    item["values"].append(dict(field="dilution", value="10"))
    a, _ = _run(HistoryPlate(), [_word(tmp_path, "A3 diluted 1:4.")], [item])
    assert not a["bundle"]
    question, = a["questions"]
    assert question["targets"] == ["well:A3:dilution"]


def test_an_unresolved_rereading_retires_the_old_proposal(tmp_path):
    h = HistoryPlate()
    page = _word(tmp_path, "A3 diluted 1:4.")
    old, _ = _run(h, [page])
    assert old["bundle"]
    new, _ = _run(h, [page], [_well("D1P1", dilution=10)])
    assert not new["bundle"] and new["questions"]
    assert not h.applied


@pytest.mark.parametrize("labels,legend", [
    (["S0", "S7"], "Standards S0 (blank) to S7 (top)."),
    (["Std 1", "Std 8"], "Standards Std 1 to Std 8."),
    (["Cal A", "Cal H"], "Cal A to Cal H."),
    (["Qy-r7", "Qy-r0"], "Standards Qy-r7 (blank) to Qy-r0 (top)."),
    (["X0", "X7"], "X means standards."),
    (["L0", "L7"], "L0 = blank, L7 = top standard."),
    (["C0", "C7"], "C0 to C7 are standards."),
])
def test_legend_gives_roles_and_direction(tmp_path, labels, legend):
    a, _ = _run(HistoryPlate(), [_page(tmp_path, [["", "1", "2"], ["B", *labels]], legend)])
    assert _values(a) == {"well:B1:type": "standard", "well:B1:level": 0,
                          "well:B2:type": "standard", "well:B2:level": 7}


def test_model_disputes_the_meaning_of_a_legend(tmp_path):
    page = _page(tmp_path, [["", "1", "2"], ["B", "S3", "S4"]], "Standards S0 (blank) to S7 (top).")
    a, _ = _run(HistoryPlate(), [page], answer="Samples S0 to S7.")
    assert not a["bundle"] and len(a["questions"]) == 2
    assert all("standard" in q["text"] and "sample" in q["text"] for q in a["questions"])


@pytest.mark.parametrize("label", ["S3", "Q2", "C1", "top", "33", "M0"])
def test_bare_levels_do_not_establish_sample_roles(tmp_path, label):
    page = _page(tmp_path, [["", "1"], ["B", label]])
    a, _ = _run(HistoryPlate(), [page], [_well("D1P1", "B1", type="sample", name=label)])
    assert not a["bundle"]
    q, = a["questions"]
    assert label in q["text"] and q["wells"] == ["B1"] and q["cause"] == "role"


def test_concentrations_in_a_labelled_series(tmp_path):
    a, _ = _run(HistoryPlate(), [_page(tmp_path, [["", "1", "2", "3"],
                                                  ["A", "500 pg/mL", "0 pg/mL", "25 pg/mL"]], "Standards")])
    assert [_values(a)[f"well:A{i}:level"] for i in (1, 2, 3)] == [2, 0, 1]


@pytest.mark.parametrize("bad", ["Mouse 10 1:10 Mouse 11 1:2", "Mouse 10 Mouse 11", "Mouse 1 Mouse 1",
                                 "Fennel Mint", "FennelMint"])
def test_damaged_grid_does_not_borrow_from_its_neighbour(tmp_path, bad):
    doc = _page(tmp_path, [["", "1", "2"], ["A", bad, "Mint"], ["B", "Mouse 3", "Mouse 4"]])
    a, _ = _run(HistoryPlate(), [doc], [_well("D1P1", "A1", name="Mouse 10")])
    assert not any(k.startswith("well:A1:") for k in _values(a))
    assert _values(a)["well:A2:name"] == "Mint"
    assert a["questions"][0]["cause"] == "damage"


def test_merged_workbook_cell_after_an_empty_row(tmp_path):
    b = Workbook()
    b.active.append(["", "1", "2", "3"])
    b.active.append([])
    b.active.append(["A", "Mint", None, "Red"])
    b.active.merge_cells("B3:C3")
    path = tmp_path / "Layout.xlsx"
    b.save(path)
    a, provider = _run(HistoryPlate(), [_doc(path)])
    assert not provider.sent
    assert _values(a) == {"well:A3:type":"sample", "well:A3:name":"Red"}
    assert {q["wells"][0] for q in a["questions"]} == {"A1", "A2"}


def test_matching_is_transitive_and_leaves_the_independent_bead(tmp_path):
    d = Document()
    _table(d, [["Bead", "Target", "Top (pg/mL)"], ["A5", "IL-6", "40"], ["B7", "IL-8", "20"],
               ["B6", "IL-10", "60"], ["A1", "IL-4", "30"]])
    d.add_paragraph("Correction for this lot: IL-6 is on bead B7 and IL-8 is on bead B6.")
    path = tmp_path / "Kit.docx"
    d.save(path)
    h = TestPlateHandle(tmp_path)
    page = _doc(path)
    documents.attach(h, page)
    a, _ = _run(h, [page])
    q, = a["questions"]
    assert all(v in q["text"] for v in ("table", "statement", "A5", "B7", "B6", "IL-6", "IL-8", "IL-10"))
    _save(h, a)
    assert inventory(h.state()) == {"panel:unit":"pg/mL", "bead:A1:id":"A1",
                                    "bead:A1:analyte":"IL-4", "bead:A1:top":30}


def test_matching_spreads_from_an_uncited_model_reading(tmp_path):
    doc = _page(tmp_path, [["Bead", "Target"], ["A5", "IL-6"], ["A6", "IL-8"]])
    a, _ = _run(HistoryPlate(), [doc], [_kit(("A6", "IL-6", ""), tag="no page")])
    assert not a["bundle"]
    q, = a["questions"]
    assert all(x in q["text"] for x in ("A5", "A6", "IL-6", "IL-8", "model"))


def test_a_correction_in_the_model_explanation_can_only_withhold(tmp_path):
    page = _page(tmp_path, [["Bead", "Target"], ["A5", "IL-6"], ["A6", "IL-8"]])
    a, _ = _run(HistoryPlate(), [page], answer="Correction. IL-6 is on bead A6 and IL-8 is on bead A5.")
    assert not a["bundle"]
    q, = a["questions"]
    assert q["cause"] == "matching" and "model explanation" in q["text"]


def test_duplicate_top_is_not_overridden_by_another_table():
    header = ["Region", "Target", "Top (pg/mL)"]
    page = _csv([header, ["A5", "IL-6", "40"], ["A5", "IL-6", "60"]])
    a, _ = _run(HistoryPlate(), [page, _csv([header, ["A5", "IL-6", "40"]])])
    assert _values(a)["bead:A5:id"] == "A5" and "bead:A5:top" not in _values(a)
    q, = a["questions"]
    assert "40" in q["text"] and "60" in q["text"] and "IL-6" in q["text"]


def test_unpaired_names_are_in_the_question(tmp_path):
    doc = _word(tmp_path, "Beads in the mix: A5, A6.", "Analytes measured: IL-6, IL-8.")
    a, _ = _run(HistoryPlate(), [doc], [_kit(("A5", "", ""))])
    q, = a["questions"]
    assert all(v in q["text"] for v in ("IL-6", "IL-8")) and not a["bundle"]


def test_incomplete_series_survives_accept_reload_and_undo(tmp_path):
    h = TestPlateHandle(tmp_path)
    page = _csv([["Bead", "Target", "Top (pg/mL)"], ["A5", "IL-6", "42"]])
    documents.attach(h, page)
    a, _ = _run(h, [page])
    _save(h, a)
    session.save(h.history, tmp_path)
    history = session.load(tmp_path)
    p = history.state["session"]["panel"]
    assert not p["top_confirmed"] and p["name"] == ""
    assert p["standards"] == dict(levels=None, step=None)
    assert panels.needs_series(p) and math.isnan(panels.nominal(p, "A5", 2))
    history.undo()
    assert not history.state["session"]["panel"]


def test_nonexistent_picture_cannot_create_a_field_or_hide_a_conflict(tmp_path):
    doc = _word(tmp_path, "A3 diluted 1:4.")
    claims = [_well("D1P1 picture 1 | A3 A4 A5 dilution 1:5", w, dilution=5) for w in ("A3", "A4", "A5")]
    a, _ = _run(HistoryPlate(), [doc], claims)
    assert not a["bundle"]
    conflict, absent = a["questions"]
    assert conflict["wells"] == ["A3"] and conflict["cause"] == "disagreement"
    assert absent["wells"] == ["A4", "A5"] and absent["cause"] == "citation"


def test_replicate_count_requires_a_complete_matching_group(tmp_path):
    from test_assistant_chat import _wells_entry
    doc = _page(tmp_path, [["", "1", "2", "3"], ["A", "Oak", "Oak", "Oak"]])
    for group in (["A1", "A2", "A3"], ["A1", "A2"]):
        claim = dict(_wells_entry(group, replicate=len(group)), why="D1P1")
        a, _ = _run(HistoryPlate(), [doc], [claim])
        assert bool(a["questions"]) == (len(group) == 2)
        assert not any(k.endswith(":replicate") for k in _values(a))
