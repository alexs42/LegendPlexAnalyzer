"""Server-rendered figures: every kind in both themes and for a vision model, deterministic, with previews."""
import copy

import numpy as np
import pytest

from legendplex_analyzer.assistant import check as K
from legendplex_analyzer.export import figures as F

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(scope="module")
def cases():
    return {c.id: c for c in K.build_cases() if c.id in ("G01", "C03", "S01")}


@pytest.fixture(scope="module")
def plate(cases):
    """One analysis with gates, a curve and a small results table."""
    g, c = cases["G01"], cases["C03"]
    a = copy.deepcopy(g.analysis)
    a["curves"] = copy.deepcopy(c.analysis["curves"])
    a["samples"] = [{"key": "Sample one|Group|2", "name": "Sample one", "group": "Group", "type": "sample",
                     "dilution": 2, "wells": ["C5"]}]
    rows = []
    for i, b in enumerate(a["beads"]):
        status = ["quantifiable", "below LOD", "above ULOQ", "detected, below LLOQ", "limits unavailable"][i % 5]
        rows.append(["Sample one|Group|2", b["id"], 1, 12.0 * (i + 1), 24.0 * (i + 1), 5.0, 3.0, None, None, status,
                     None, None])
    a["summary"] = {"columns": ["key", "bead", "n", "in_well", "adjusted", "cv", "signal_cv", "lo", "hi", "status",
                                "bound", "adjusted_bound"], "rows": rows}
    return a, g.events, g.state


@pytest.mark.parametrize("kind", F.KINDS)
@pytest.mark.parametrize("theme,for_model", [("light", False), ("dark", False), ("light", True)])
def test_every_kind_renders(kind, theme, for_model, plate, cases):
    a, events, state = plate
    if kind == "contact_sheet":
        s = cases["S01"]
        a, events, state = s.analysis, s.events, s.state
    png = F.render(kind, state, a, events, theme=theme, for_model=for_model, well="C5", bead="A6")
    assert png.startswith(PNG_MAGIC) and len(png) > 5000


def test_svg_and_pdf(plate):
    a, events, state = plate
    svg = F.render("curve", state, a, events, fmt="svg", bead="A6")
    assert svg.lstrip().startswith(b"<?xml") and b"<svg" in svg
    pdf = F.render("gates", state, a, events, fmt="pdf", well="C5")
    assert pdf.startswith(b"%PDF")


def test_rendering_is_deterministic(plate):
    a, events, state = plate
    for kind in ("gates", "curve", "results"):
        one = F.render(kind, state, a, events, well="C5", bead="A6")
        two = F.render(kind, state, a, events, well="C5", bead="A6")
        assert one == two
    assert F.render("curve", state, a, events, fmt="svg", bead="A6") == F.render("curve", state, a, events, fmt="svg",
                                                                                  bead="A6")


def test_preview_draws_the_proposal(plate):
    a, events, state = plate
    prev = copy.deepcopy(a)
    prev["wells"][0]["gates"]["A"]["cx"] *= 1.1
    prev["curves"]["A6"]["params"]["d"] *= 0.7
    for kind in ("gates", "curve"):
        plain = F.render(kind, state, a, events, well="C5", bead="A6")
        shown = F.render(kind, state, a, events, well="C5", bead="A6", preview=prev, preview_by="assistant")
        assert plain != shown
    calls = []
    F.render("curve", state, a, events, bead="A6", preview_edits=[{"type": "set_curve"}],
             preview_fn=lambda e: calls.append(e) or {"analysis": prev})
    assert calls == [[{"type": "set_curve"}]]


def test_gate_parts_for_a_vision_model(plate):
    a, events, state = plate
    full = F.render("gates", state, a, events, well="C5", for_model=True)
    scatter = F.render("gates", state, a, events, well="C5", for_model=True, part="scatter")
    identity = F.render("gates", state, a, events, well="C5", for_model=True, part="identity")
    assert len({full, scatter, identity}) == 3


def test_engine_labels_decide_what_is_inside(plate):
    a, events, state = plate
    ev = dict(events["C5"])
    n = len(ev["fsc"])
    ev.update(size=np.full(n, -1), classes=["A", "B"], bead=np.full(n, -1), beads=[b["id"] for b in a["beads"]])
    got = F._events_for({"C5": ev}, "C5")
    assert not F._in_class(got, "A", a["wells"][0]["gates"]["A"]).any()
    plain = F._events_for({"C5": events["C5"]}, "C5")
    assert F._in_class(plain, "A", a["wells"][0]["gates"]["A"]).sum() > 100


def test_names_stay_out_of_figures_for_models(plate):
    a, events, state = plate
    a = copy.deepcopy(a)
    a["wells"][0]["name"] = "Private name"
    assert "Private name" not in F._well_heading(a["wells"][0], "C5", None, True)
    assert F._well_heading(a["wells"][0], "C5", {"Private name": "Sample_01"}, True).endswith("Sample_01")
    assert "Private name" in F._well_heading(a["wells"][0], "C5", None, False)


def test_messages_instead_of_errors():
    empty = {"beads": [], "wells": [], "curves": {}}
    for kind in F.KINDS:
        assert F.render(kind, {}, empty, None, well="A1", bead="A4").startswith(PNG_MAGIC)
    with pytest.raises(ValueError):
        F.render("nothing", {}, empty)
    with pytest.raises(ValueError):
        F.render("curve", {}, empty, fmt="gif")


def test_numbers_and_colours():
    assert F.fmt_num(12345.6) == "12,300" and F.fmt_num(2.4414) == "2.44" and F.fmt_num(None) == "–"
    assert F.fmt_num(0.012345) == "0.0123"
    light = [F.identity_color(t) for t in (0.0, 0.5, 1.0)]
    lum = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in light]
    assert lum[0] > lum[1] > lum[2]            # light rose, through red, to dark plum
    assert F.bead_color({"rank": 0, "of": 6}) == F.identity_color(0.0)
