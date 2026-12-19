"""The workbook and the CSV tables copy the analysis faithfully and show censored results as bounds."""
from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook

from legendplex_analyzer.export import workbook

SHEETS = ["Read me", "Results (adjusted for dilution)", "Results (in the well)", "Every well", "Standard curves", "Standards",
          "Quality", "Decisions", "Settings"]


def small_analysis():
    """A hand-made analysis object of two analytes, eight standards and six samples."""
    beads = [{"id": "A4", "size": "A", "analyte": "IL-6", "rank": 0, "of": 1, "top": 10000, "unit": "pg/mL"},
             {"id": "B3", "size": "B", "analyte": "IL-10", "rank": 0, "of": 1, "top": 10000, "unit": "pg/mL"}]
    wells, points = [], []
    for i, row in enumerate("ABCDEFGH"):
        level = 7 - i
        wells.append({"well": f"{row}1", "type": "standard" if level else "blank", "label": f"Standard C{level}",
                      "name": "", "group": "", "dilution": None, "level": level, "replicate": 1, "set": "1"})
        points.append({"well": f"{row}1", "level": level, "nominal": 10000 / 4 ** (7 - level) if level else 0.0,
                       "signal": 100.0 * (level + 1), "used": row != "B", "fitted": 99.0 * (level + 1),
                       "back": 9900 / 4 ** (7 - level) if level else None, "recovery": 99.0 if level else None,
                       "residual": 0.004, "influence_pct": 2.5, "reason": "" if row != "B" else "Pipetting error."})
    samples = [("A3", "Sample 1", "Treated", 2, "quantifiable", 123.456),
               ("B3", "Sample 1", "Treated", 2, "quantifiable", 130.0),
               ("C3", "Sample 2", "Treated", 2, "detected, below LLOQ", 1.234),
               ("D3", "Sample 3", "Control", 2, "below LOD", None),
               ("E3", "Sample 4", "Control", 10, "above ULOQ", None),
               ("F3", "Sample 5", "Control", 2, "not reportable", None),
               ("G3", "Sample 6", "Treated", 2, "quantifiable", 50.0),
               ("H3", "Sample 6", "Treated", 2, "not reportable", None),
               ("A4", "Sample 7", "Treated", 2, "quantifiable", 40.0),
               ("B4", "Sample 7", "Treated", 2, "above ULOQ", None)]
    sig, conc, samp, summ = [], [], [], []
    for well, name, group, dil, status, value in samples:
        wells.append({"well": well, "type": "sample", "label": f"{name} 1:{dil}", "name": name, "group": group,
                      "dilution": dil, "level": None, "replicate": 2 if well in ("B3", "H3", "B4") else 1,
                      "set": "1"})
        for b in beads:
            sig.append([well, b["id"], 250 if status != "not reportable" else 12, 1000.0, 950.0, 1050.0,
                        "main_median", 12.0, 0.02, 1.0])
            conc.append([well, b["id"], value, value * 0.9 if value else None, value * 1.1 if value else None,
                         value * dil if value else None, value * dil * 0.9 if value else None,
                         value * dil * 1.1 if value else None, status])
    for key, name, group, dil, wells_, status, value in [
            ("Sample 1|Treated|2", "Sample 1", "Treated", 2, ["A3", "B3"], "quantifiable", 126.7),
            ("Sample 2|Treated|2", "Sample 2", "Treated", 2, ["C3"], "detected, below LLOQ", 1.234),
            ("Sample 3|Control|2", "Sample 3", "Control", 2, ["D3"], "below LOD", None),
            ("Sample 4|Control|10", "Sample 4", "Control", 10, ["E3"], "above ULOQ", None),
            ("Sample 5|Control|2", "Sample 5", "Control", 2, ["F3"], "not reportable", None),
            ("Sample 6|Treated|2", "Sample 6", "Treated", 2, ["G3", "H3"], "quantifiable", 50.0),
            ("Sample 7|Treated|2", "Sample 7", "Treated", 2, ["A4", "B4"], "not reportable", None)]:
        samp.append({"key": key, "name": name, "group": group, "type": "sample", "dilution": dil, "wells": wells_,
                     "set": "1"})
        used = {"Sample 6|Treated|2": ["G3"], "Sample 7|Treated|2": []}.get(key, wells_ if value or status in (
            "below LOD", "above ULOQ") else [])
        for b in beads:
            summ.append([key, b["id"], len(wells_), value, value * dil if value else None, 3.3 if value else None,
                         2.1 if value else None, status, len(used), len(wells_), used])
    curves = {b["id"]: {"bead": b["id"], "set": "1", "model": "4PL", "reason": "The fifth parameter did not "
                        "improve the fit.", "params": {"a": 50, "d": 30000, "c": 900, "b": 1.1, "g": 1},
                        "points": points, "grid": {"x": [1, 10], "y": [60, 600], "lo": [55, 550], "hi": [65, 650]},
                        "limits": {"blank_signal": 50, "lob_signal": 55, "lod_signal": 60, "lod": 2.44,
                                   "lloq": 9.77, "uloq": 2000},
                        "levels": [{"level": 1, "nominal": 2.44, "recovery": [104.0, 91.0], "cv": 11.0,
                                    "passes": True}],
                        "models": {"4PL": {"sse": 0.01, "aicc": -40}, "5PL": {"sse": 0.009, "aicc": -37}, "p": 0.4},
                        "quality": "good", "message": ""} for b in beads}
    return {"rev": 4, "beads": beads, "wells": wells, "sets": ["1"],
            "signals": {"columns": ["well", "bead", "n", "signal", "lo", "hi", "basis", "cv", "minority",
                                    "drift_pct"], "rows": sig},
            "curves": curves,
            "concentrations": {"columns": ["well", "bead", "in_well", "lo", "hi", "adjusted", "adjusted_lo",
                                           "adjusted_hi", "status"], "rows": conc},
            "samples": samp,
            "summary": {"columns": ["key", "bead", "n", "in_well", "adjusted", "cv", "signal_cv", "status", "n_used",
                                    "n_wells", "wells"], "rows": summ},
            "review": [{"id": "x", "severity": "decide", "stage": "gates", "title": "Few beads in well F3",
                        "detail": "Twelve beads were gated.", "wells": ["F3"], "beads": ["A4"], "actions": [],
                        "resolved": None},
                       {"id": "std-order:B1", "severity": "decide", "stage": "curves",
                        "title": "Standard well B1 reads out of order", "detail": "B1 reads like C5.",
                        "wells": ["B1"], "beads": ["A4"], "resolved": False,
                        "actions": [{"label": "Leave B1 out of every curve",
                                     "edit": {"type": "exclude_standard", "well": "B1", "bead": "all",
                                              "reason": "reads out of order"}}]}]}


def small_info():
    return workbook.collect_info({}, name="Test plate", operator="Operator", version="0",
                                 log=[{"when": "2026-01-02T03:04:05", "by": "Operator", "source": "operator",
                                       "edits": [{"type": "exclude_standard", "well": "B1", "bead": "all"}],
                                       "what": "Standard well B1 left out of the curve of bead A4.",
                                       "reason": "Pipetting error."},
                                      {"at": "2026-01-02T03:05:00", "by": "Operator", "source": "operator",
                                       "edit": {"type": "set_meta", "notes": "x"},
                                       "summary": "Session details changed.",
                                       "reason": "Session details changed"}],
                                 files=[{"well": "A1", "file": "a1.fcs", "sha256": "0" * 64, "events": 6000}])


@pytest.fixture(scope="module")
def book():
    data = workbook.build({}, small_analysis(), small_info())
    return load_workbook(io.BytesIO(data))


def _find(ws, text):
    for row in ws.iter_rows():
        for c in row:
            if c.value == text:
                return c
    raise AssertionError(f"{text!r} not found on {ws.title}")


def _sample_row(ws, name):
    return [c for c in ws[_find(ws, name).row]]


def test_sheet_names_and_order(book):
    assert book.sheetnames == SHEETS


def test_results_are_numbers_equal_to_the_analysis(book):
    an = small_analysis()
    summary = {(r[0], r[1]): r for r in an["summary"]["rows"]}
    for sheet, col in (("Results (adjusted for dilution)", 4), ("Results (in the well)", 3)):
        ws = book[sheet]
        row = _sample_row(ws, "Sample 1")
        values = [c.value for c in row[5:7]]
        assert values == [summary[("Sample 1|Treated|2", "A4")][col], summary[("Sample 1|Treated|2", "B3")][col]]
        assert all(isinstance(v, float) for v in values)
        assert row[5].number_format in ("0.0", "0")                # three significant digits
        assert ws.freeze_panes is not None


def test_censored_results_are_bounds_and_never_blank(book):
    ws = book["Results (adjusted for dilution)"]
    assert _sample_row(ws, "Sample 3")[5].value == "< 4.88"         # LOD 2.44 x dilution 2
    assert _sample_row(ws, "Sample 4")[5].value == "> 20,000"       # ULOQ 2000 x dilution 10
    assert _sample_row(ws, "Sample 5")[5].value == "not reportable"
    low = _sample_row(ws, "Sample 2")[5]
    assert isinstance(low.value, float) and "(<LLOQ)" in low.number_format
    ws = book["Results (in the well)"]
    assert _sample_row(ws, "Sample 3")[5].value == "< 2.44"
    assert _sample_row(ws, "Sample 4")[5].value == "> 2,000"


def test_every_well_has_display_number_and_status_columns(book):
    ws = book["Every well"]
    head = [c.value for c in ws[1]]
    for label in ("In the well", "In the well (number)", "Adjusted for dilution", "Adjusted (number)", "Status",
                  "Beads counted", "Signal (median fluorescence)"):
        assert label in head
    rows = {(r[0].value, r[head.index("Bead")].value): r for r in ws.iter_rows(min_row=2)}
    d3 = rows[("D3", "A4")]
    assert d3[head.index("In the well")].value == "< 2.44"
    assert d3[head.index("In the well (number)")].value is None
    assert d3[head.index("Status")].value == "below LOD"
    a3 = rows[("A3", "A4")]
    assert a3[head.index("In the well (number)")].value == pytest.approx(123.456)
    assert a3[head.index("Adjusted (number)")].value == pytest.approx(246.912)
    assert ws.auto_filter.ref and ws.freeze_panes == "B2"


def test_curves_standards_quality_decisions_settings(book):
    ws = book["Standard curves"]
    assert _find(ws, "A4") and _find(ws, "4PL")
    ws = book["Standards"]
    assert _find(ws, "Pipetting error.")
    ws = book["Quality"]
    assert _find(ws, "Few beads in well F3")
    ws = book["Decisions"]
    assert _find(ws, "Standard well B1 left out of the curve of bead A4.")
    ws = book["Settings"]
    assert _find(ws, "0" * 64)


def test_tidy_csv():
    text = workbook.results_csv({}, small_analysis())
    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(rows[0]) == workbook.CSV_COLUMNS
    by = {(r["well"], r["bead"]): r for r in rows}
    assert len(rows) == 10 * 2
    assert float(by[("A3", "A4")]["in_well"]) == 123.456 and float(by[("A3", "A4")]["adjusted"]) == 246.912
    d3 = by[("D3", "A4")]
    assert d3["in_well"] == "" and d3["censoring"] == "<" and float(d3["in_well_bound"]) == 2.44
    assert float(d3["adjusted_bound"]) == pytest.approx(4.88)
    e3 = by[("E3", "B3")]
    assert e3["censoring"] == ">" and float(e3["adjusted_bound"]) == pytest.approx(20000)
    assert by[("F3", "A4")]["status"] == "not reportable" and by[("F3", "A4")]["in_well"] == ""


def test_wide_csv_holds_only_numbers():
    rows = list(csv.reader(io.StringIO(workbook.wide_csv({}, small_analysis()))))
    head, body = rows[0], rows[1:]
    assert head[:6] == ["Basis", "Sample", "Type", "Group", "Matrix", "Dilution"]
    for r in body:
        assert r[0] == "adjusted for dilution"
        for v in r[6:]:
            assert v == "" or float(v) >= 0
    s1 = next(r for r in body if r[1] == "Sample 1")
    assert float(s1[6]) == pytest.approx(246.912) and float(s1[7]) == pytest.approx(260.0)
    inwell = list(csv.reader(io.StringIO(workbook.wide_csv({}, small_analysis(), "in_well"))))
    assert inwell[1][0] == "in the well" and float(inwell[1][6]) == pytest.approx(123.456)


def test_three_significant_digits_formats():
    assert workbook.sig_format(1234.5) == "#,##0"
    assert workbook.sig_format(123.4) == "0"
    assert workbook.sig_format(12.34) == "0.0"
    assert workbook.sig_format(1.234) == "0.00"
    assert workbook.sig_format(0.1234) == "0.000"
    assert workbook.sig_format(99.96) == "0"                      # rounds to 100
    assert workbook.group_number(10000) == "10,000" and workbook.group_number(2.1) == "2.10"


def test_read_me_explains_basis_marks_and_colours(book):
    ws = book["Read me"]
    text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value)
    for word in ("Basis", "Marks", "Means", "Colours", "dilution factor", "(<LLOQ)", "(1 of 2)"):
        assert word in text


def test_mean_that_lost_a_well_and_mixed_replicates(book):
    ws = book["Results (adjusted for dilution)"]
    six = _sample_row(ws, "Sample 6")
    assert six[5].value == pytest.approx(100.0) and "1 of 2" in six[5].number_format
    notes = [c.value for c in six if isinstance(c.value, str) and "value from" in c.value]
    assert notes and "H3 not reportable" in notes[0]
    seven = _sample_row(ws, "Sample 7")
    assert seven[5].value == "80.0 / > 4,000"                   # one value and one bound, written as such


def test_resolution_through_an_edit_and_reasons(book):
    ws = book["Quality"]
    row = [c.value for c in ws[_find(ws, "Standard well B1 reads out of order").row]]
    assert "yes" in row and "Leave B1 out of every curve" in row
    ws = book["Decisions"]
    row = [c.value for c in ws[_find(ws, "Session details changed.").row]]
    assert "Session details changed" not in row[6:]               # a reason that repeats the action is not shown
    assert _find(ws, "Pipetting error.")


def test_text_never_becomes_a_formula_and_display_is_rounded():
    an = small_analysis()
    for w in an["wells"]:
        if w["well"] in ("A3", "B3"):
            w["name"] = "=1+2"
    for smp in an["samples"]:
        if smp["key"].startswith("Sample 1"):
            smp["name"] = "=1+2"
    wb = load_workbook(io.BytesIO(workbook.build({}, an, small_info())))
    cells = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value == "=1+2"]
    assert cells and all(c.data_type == "s" for c in cells)
    rows = list(csv.DictReader(io.StringIO(workbook.results_csv({}, an))))
    a3 = next(r for r in rows if r["well"] == "A3" and r["bead"] == "A4")
    assert a3["sample"] == "'=1+2" and float(a3["in_well"]) == 123.456
    assert workbook.protect_csv("a,b\n-1.5,-x\n@SUM(1),3\n") == "a,b\n-1.5,'-x\n'@SUM(1),3\n"
    ws = wb["Every well"]
    head = [c.value for c in ws[1]]
    row = next(r for r in ws.iter_rows(min_row=2) if r[0].value == "A3" and r[head.index("Bead")].value == "A4")
    assert row[head.index("In the well")].value == 123.0                    # three significant digits, as shown
    assert row[head.index("In the well (number)")].value == pytest.approx(123.456)


def test_lowest_and_highest_recovery_of_a_level(book):
    ws = book["Standards"]
    head = next(r for r in ws.iter_rows() if r[0].value == "Analyte" and any(c.value == "Lowest recovery (%)" for c in r))
    cols = {c.value: i for i, c in enumerate(head)}
    row = ws[head[0].row + 1]
    assert row[cols["Lowest recovery (%)"]].value == 91.0 and row[cols["Highest recovery (%)"]].value == 104.0


def test_samples_differing_in_matrix_or_type_never_merge():
    an = small_analysis()
    for w in an["wells"]:
        if w["well"] in ("A3", "B3"):
            w["replicate"] = 1
        if w["well"] == "C3":
            w.update({"type": "control", "name": "Sample 1"})
    samples = [smp for smp in an["samples"] if not smp["key"].startswith(("Sample 1", "Sample 2"))]
    samples += [{"key": "Sample 1|Treated|2|serum", "name": "Sample 1", "group": "Treated", "matrix": "serum",
                 "type": "sample", "dilution": 2, "wells": ["A3"], "set": "1"},
                {"key": "Sample 1|Treated|2|plasma", "name": "Sample 1", "group": "Treated", "matrix": "plasma",
                 "type": "sample", "dilution": 2, "wells": ["B3"], "set": "1"},
                {"key": "Sample 1|Treated|2|control", "name": "Sample 1", "group": "Treated", "matrix": "",
                 "type": "control", "dilution": 2, "wells": ["C3"], "set": "1"}]
    an["samples"] = samples
    rows = list(csv.reader(io.StringIO(workbook.wide_csv({}, an))))
    ones = [r for r in rows[1:] if r[1] == "Sample 1"]
    assert sorted((r[2], r[4]) for r in ones) == [("control", ""), ("sample", "plasma"), ("sample", "serum")]
    assert all(r[7] == "" for r in ones)                                   # one well each: no second replicate
    long = list(csv.DictReader(io.StringIO(workbook.results_csv({}, an))))
    assert {r["well"]: r["matrix"] for r in long if r["bead"] == "A4"}["B3"] == "plasma"
