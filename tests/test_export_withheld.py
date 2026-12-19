"""Results withheld because the bead identity in a well is uncertain: never a number, never "not reportable"."""
from __future__ import annotations

import csv
import io
import re

import pytest
from openpyxl import load_workbook

from legendplex_analyzer.engine import analysis, importer, panels, simulate
from legendplex_analyzer.export import report, workbook


@pytest.fixture(scope="module")
def shifted(tmp_path_factory):
    """A plate of two analytes in which the classification signal of well A3 is shifted (one replicate of two)."""
    folder = tmp_path_factory.mktemp("shifted")
    panel = panels.validate({"name": "Pair", "top_confirmed": True, "standards": {"levels": 8, "step": 4},
                             "beads": [{"id": c, "analyte": f"X{i}", "top": 10000} for i, c in enumerate(("B8", "B9"))]})
    design = dict(simulate.DEMO_DESIGN, panel=panel, donors=["S1", "S2"], groups=["Stim"], dilutions=[2], replicates=2,
                  concentrations={"X0": {"Stim": 800}, "X1": {"Stim": 270}}, donor_sd_log10=0.0,
                  bead_weights={"B8": 1.35}, beads_per_analyte=(370, 485))
    simulate.make_plate(design, "lin20", 7, [{"kind": "class_shift", "well": "A3", "factor": 1.16}], folder=folder)
    st, provider = importer.open_folder(folder)
    an = analysis.Engine(provider, n_boot=0).compute(st)
    conc = {(r[0], r[1]): dict(zip(an["concentrations"]["columns"], r)) for r in an["concentrations"]["rows"]}
    assert conc[("A3", "B8")]["status"] == "identity uncertain"
    return st, an, conc


def _sample_of(an, well):
    return next(s for s in an["samples"] if well in (s.get("wells") or []))


def test_engine_combines_the_valid_replicate_only(shifted):
    st, an, conc = shifted
    smp = _sample_of(an, "A3")
    assert len(smp["wells"]) == 2
    summ = {(r[0], r[1]): dict(zip(an["summary"]["columns"], r)) for r in an["summary"]["rows"]}
    row = summ[(smp["key"], "B8")]
    assert row["n_used"] == 1 and row["n_wells"] == 2 and "A3" not in row["wells"] and row["in_well"] is not None


def test_csv_and_workbook(shifted):
    st, an, conc = shifted
    rows = list(csv.DictReader(io.StringIO(workbook.results_csv(st, an))))
    a3 = next(r for r in rows if r["well"] == "A3" and r["bead"] == "B8")
    assert a3["status"] == "identity uncertain" and a3["in_well"] == "" and a3["adjusted"] == ""
    wb = load_workbook(io.BytesIO(workbook.build(st, an)))
    ws = wb["Every well"]
    head = [c.value for c in ws[1]]
    row = next(r for r in ws.iter_rows(min_row=2) if r[0].value == "A3" and r[head.index("Bead")].value == "B8")
    cell = row[head.index("In the well")]
    assert cell.value == "withheld" and "bead identity uncertain in this well" in cell.comment.text.lower()
    assert row[head.index("In the well (number)")].value is None
    ws = wb["Results (adjusted for dilution)"]
    smp = _sample_of(an, "A3")
    srow = next(r for r in ws.iter_rows() if r[0].value == smp["name"] and r[4].value and "A3" in str(r[4].value))
    value_cell = next(c for c in srow if isinstance(c.value, float))
    assert "1 of 2" in value_cell.number_format
    note = next(c.value for c in srow if isinstance(c.value, str) and "withheld" in c.value)
    assert "A3 withheld (bead identity uncertain in this well)" in note
    legend = " ".join(str(c.value) for r in ws.iter_rows(max_row=14) for c in r if c.value)
    assert "withheld: bead identity uncertain in this well" in legend
    texts = [c.value for w in wb.worksheets for r in w.iter_rows() for c in r if isinstance(c.value, str)]
    assert not any(t == "not reportable" for t in texts if t)  # no well of this plate is merely not reportable


def test_report(shifted):
    st, an, conc = shifted
    html = report.build(st, an, None, None)
    assert "withheld" in html and "bead identity uncertain in this well" in html
    assert re.search(r"\(A3\) (is|are) withheld, because the bead identity in that well is uncertain", html)
    methods = report.methods_text(an, workbook.collect_info(st))
    assert "withheld" in methods
    assert "1/2" in html
