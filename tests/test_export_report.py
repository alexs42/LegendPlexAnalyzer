"""The report is one self-contained HTML document with every required section."""
from __future__ import annotations

import re

from legendplex_analyzer import __version__
from legendplex_analyzer.export import report, workbook
from test_export_workbook import small_analysis, small_info

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>'


def fake_figure(kind, fmt="png", **args):
    return SVG if fmt == "svg" else PNG


def external_references(html: str) -> list[str]:
    """Every reference in the document that would load something from outside it."""
    refs = re.findall(r"""(?:src|href|xlink:href|action|poster|data)\s*=\s*["']([^"']*)["']""", html, re.I)
    refs += re.findall(r"""url\(\s*["']?([^"')]*)""", html, re.I)
    refs += re.findall(r"""@import\s+["']?([^"';]+)""", html, re.I)
    return [r for r in refs if not r.startswith(("data:", "#")) and r.strip()]


def test_report_is_self_contained():
    html = report.build({}, small_analysis(), small_info(), fake_figure)
    assert html.startswith("<!DOCTYPE html>")
    assert external_references(html) == []
    assert "<script" not in html.lower()
    assert "<link" not in html.lower()
    # the namespace of an inline SVG is an identifier, not a request; no other address may appear
    assert not re.search(r"https?://(?!www\.w3\.org/2000/svg)", html)


def test_report_footer_identifies_the_application_and_lab():
    html = report.build({}, small_analysis(), small_info())
    assert f"<footer>LegendPlex Analyzer v{__version__} · StanicLab internal-use software</footer>" in html


def test_report_sections_and_content():
    html = report.build({}, small_analysis(), small_info(), fake_figure)
    for heading in ("Summary", "Review items", "Concentrations", "Standard curves and limits", "Gates",
                    "Decision log", "Methods", "Use of the Assistant", "Software and raw files"):
        assert f"<h2>{heading}</h2>" in html
    assert "Adjusted for dilution" in html and "In the well" in html
    assert "&lt; 4.88" in html and "&gt; 20,000" in html           # censored results as bounds on each scale
    assert "&lt; 2.44" in html and "&gt; 2,000" in html
    assert "Standard well B1 left out of the curve of bead A4." in html
    assert "0" * 64 in html
    assert "was not used" in html
    assert "@page" in html and "@media print" in html
    assert html.count("data:image/") >= 3


def test_report_states_use_of_the_assistant():
    info = small_info()
    info["assistant"] = [{"provider": "local server", "model": "example-model", "thinking": "low",
                          "prompt_version": "3", "task": "review the gates of one well"}]
    info["log"] = info["log"] + [{"when": "2026-01-02T04:00:00", "by": "Operator", "source": "assistant",
                                  "what": "Gate of size class A fitted again to the cluster (well C3)."}]
    html = report.build({}, small_analysis(), info, fake_figure)
    assert "consulted 1 time" in html and "example-model" in html and "applied 1 of its proposals" in html


def test_report_without_figures_and_with_a_failing_figure():
    assert "Summary" in report.build({}, small_analysis(), small_info(), None)

    def broken(kind, fmt="png", **args):
        raise RuntimeError("no events")
    html = report.build({}, small_analysis(), small_info(), broken)
    assert "could not be drawn" in html


def test_methods_follow_the_settings():
    info = small_info()
    info["settings"] = {"gating": {"tightness": 0.3}, "signal": {"minimum_beads": 50},
                        "curves": {"model": "5PL", "weighting": "1/y2"}, "limits": {"recovery": [80, 120]},
                        "quant": {"combine": "arithmetic"}}
    text = report.methods_text(small_analysis(), info)
    assert "falls to 0.30 of its central value" in text and "fewer than 50 beads" in text
    assert "five-parameter logistic" in text and "1/f²" in text and "80 to 120%" in text
    assert "arithmetic mean" in text


def test_workbook_and_report_agree_on_bounds():
    an = small_analysis()
    html = report.build({}, an, small_info(), None)
    rows = workbook.well_rows(an)
    d3 = next(r for r in rows if r["well"] == "D3" and r["bead"] == "A4")
    assert workbook.group_number(d3["adjusted_bound"]) in html


def test_tables_name_basis_and_unit_in_every_printed_head():
    html = report.build({}, small_analysis(), small_info(), None)
    heads = re.findall(r"<thead><tr class='basis'><th[^>]*>([^<]*)", html)
    assert heads == ["Adjusted for dilution · pg/mL", "In the well · pg/mL"]
    assert ".restable + .restable{break-before:page}" in html     # the two tables never share a printed page
    assert html.count("<h3>Concentrations") == 2


def test_open_items_counts_and_replicates():
    info = small_info()
    info["operator"] = ""
    html = report.build({}, small_analysis(), info, None)
    assert "1 item was open when this report was written" in html   # B1 was resolved by leaving it out
    assert "Few beads in well F3" in html.split("<h2>Review items</h2>")[0]
    assert "1 review item was resolved by the operator" in html
    assert "not stated" in html
    assert "6,000" in html                                          # event counts are exact integers
    assert "1/2" in html and "H3 not reportable" in html             # a mean that lost a well is marked
    assert "80.0 /<br>&gt; 4,000" in html                            # mixed replicates written as such


def test_resolutions_of_items_no_longer_raised_are_counted():
    info = small_info()
    info["resolved"] = {"std-order:D9": {"resolution": "Leave D9 out of every curve", "note": "pipetting error",
                                         "by": "Operator", "at": "2026-01-02T03:06:00"}}
    html = report.build({}, small_analysis(), info, None)
    assert "2 review items were resolved by the operator" in html
    assert "Resolved items that the analysis no longer raises" in html and "Leave D9 out of every curve" in html
