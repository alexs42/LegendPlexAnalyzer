"""What the files show before a panel is chosen, the guidance built on it, and panels with analytes whose bead code is
not known yet. The plates are simulated: a single-analyte kit, a custom mix of four beads, and the demonstration plate."""
from __future__ import annotations

import numpy as np
import pytest

from conftest import table
from legendplex_analyzer.engine import analysis, importer, panels, simulate


@pytest.fixture(scope="module")
def plates(tmp_path_factory):
    """Simulate, open and analyse a plate of a design, with or without its panel file: plates(design, with_panel)."""
    cache = {}

    def make(design: str, with_panel: bool = True, instrument: str = "lin20", seed: int = 3):
        key = (design, with_panel, instrument, seed)
        if key not in cache:
            folder = tmp_path_factory.mktemp(f"{design}_{instrument}")
            _files, truth = simulate.make_plate(simulate.DESIGNS[design], instrument, seed, [], folder=folder)
            if not with_panel:
                (folder / "panel.yaml").unlink()
            state, provider = importer.open_folder(folder)
            eng = analysis.Engine(provider, n_boot=0, strict=True)
            cache[key] = (state, eng, eng.compute(state), truth)
        return cache[key]

    return make


def _best(cluster):
    return [p["candidates"][0]["bead"] if p["candidates"] else None for p in cluster["peaks"]]


def test_the_designs_of_the_simulator_are_listed():
    assert {"demo", "single", "mix4"} <= set(simulate.DESIGNS)
    assert [b["id"] for b in simulate.DESIGNS["single"]["panel"]["beads"]] == ["B4"]
    assert [b["id"] for b in simulate.DESIGNS["mix4"]["panel"]["beads"]] == ["A5", "B3", "B4", "B7"]


@pytest.mark.parametrize("instrument", ["lin20", "log4"])
def test_the_files_of_a_single_analyte_kit_are_described_before_a_panel_is_chosen(plates, instrument):
    state, eng, an, truth = plates("single", with_panel=False, instrument=instrument)
    f = an["files"]
    assert len(f["clusters"]) == 1 and f["clusters"][0]["size"] is None
    assert len(f["clusters"][0]["peaks"]) == 1 and f["clusters"][0]["peaks"][0]["candidates"] == []
    assert f["panel_fits"] is None
    assert f["text"] == ("The files show one bead size with a single classification peak. This fits a single-analyte kit; the bead "
                         "code cannot be told from one peak.")
    # the single-analyte panels of the library fit, the multiplex panels do not
    assert f["panels"] and all("1-plex" in name for name in f["panels"])
    plain = an["guidance"]["plate"]["plain"]
    assert f["text"].rstrip(".") in plain and "Enter the analyte, its bead code and the top standard concentration" in plain


def test_a_custom_mix_of_four_shows_its_sizes_and_the_codes_that_fit(plates):
    state, eng, an, truth = plates("mix4", with_panel=False)
    f = an["files"]
    assert [c["size"] for c in f["clusters"]] == ["A", "B"]
    a, b = f["clusters"]
    assert len(a["peaks"]) == 1 and a["peaks"][0]["candidates"] == []
    assert _best(b) == ["B3", "B4", "B7"]
    assert abs(a["share"] - 0.25) < 0.05 and all(0 < p["level"] for p in b["peaks"])
    assert "4 analytes in all" in f["text"] and "B3, B4 and B7 fit the B peaks best" in f["text"]
    assert "code of the single A peak cannot be told" in f["text"]
    assert f["panels"] == [] and "No panel of the library fits" in an["guidance"]["plate"]["plain"]


def test_the_demonstration_plate_fits_its_panel_and_the_13_plex_panels_of_the_library(demo):
    state, eng, an, truth = demo
    f = an["files"]
    a, b = f["clusters"]
    assert _best(a) == ["A4", "A5", "A6", "A7", "A8", "A10"] and _best(b) == ["B2", "B3", "B4", "B5", "B6", "B7", "B9"]
    assert f["panel_fits"] is True and f["text"].endswith("The chosen panel fits these files.")
    assert f["panels"] and all("13-plex" in name or "simulated" in name for name in f["panels"])


def test_a_chosen_panel_that_does_not_fit_the_files_is_named(plates):
    state, eng, an, truth = plates("single", with_panel=False)
    st2 = eng.apply(state, [{"type": "set_panel", "panel": panels.demo_panel()}])
    f = eng.compute(st2)["files"]
    assert f["panel_fits"] is False and "does not fit what the files show" in f["text"]


@pytest.mark.parametrize("design", ["single", "mix4"])
def test_the_new_designs_are_quantified_like_the_demonstration_plate(plates, design):
    state, eng, an, truth = plates(design)
    assert an["files"]["panel_fits"] is True
    assert not [i["id"] for i in an["review"] if i["severity"] in ("decide", "look")]
    conc = table(an, "concentrations", "well", "bead")
    err = []
    for t in truth["beads"]:
        c = conc.get((t["well"], t["bead"]))
        if t["type"] == "sample" and c and c["status"] == "quantifiable":
            err.append(abs(c["in_well"] / t["conc"] - 1))
    # one or four curves only: their fitting errors do not average out as over the 13 curves of the demonstration plate,
    # so the bounds are wider; a wrong bead identity or unit would be off by far more
    assert len(err) >= 30 and np.median(err) <= 0.10 and np.mean(np.array(err) <= 0.25) >= 0.9, (np.median(err), np.mean(np.array(err) <= 0.25))


def test_analytes_without_bead_code_are_kept_and_named(plates, tmp_path):
    p = panels.validate({"name": "Kit", "standards": {"levels": "8", "step": "1:4"},
                         "beads": [{"analyte": "IL-6", "top": "10,000"}, {"id": "B3", "analyte": ""}]})
    assert p["pending"] == [{"analyte": "IL-6", "top": 10000.0, "size": None}] and p["beads"][0]["analyte"] == "B3"
    only = panels.validate({"name": "Kit", "beads": [], "pending": [{"analyte": "IL-6"}]})
    assert not panels.usable(only) and panels.pending_names(only) == ["IL-6"]
    # a code entered later takes the analyte out of the pending list
    coded = panels.validate({"name": "Kit", "beads": [{"id": "B4", "analyte": "il-6", "top": 100}], "pending": [{"analyte": "IL-6"}]})
    assert "pending" not in coded
    with pytest.raises(panels.PanelError, match="'code' that is not known"):
        panels.validate({"name": "Kit", "pending": [{"analyte": "IL-6", "code": "B4"}]})
    panels.write_panel(p, tmp_path / "panel.csv")
    assert panels.read_panel(tmp_path / "panel.csv")["pending"] == p["pending"]

    state, eng, an, truth = plates("single", with_panel=False)
    st2 = eng.apply(state, [{"type": "set_panel", "panel": {"name": "Single analyte", "unit": "pg/mL",
                                                            "standards": {"levels": "8", "step": "4"}, "beads": [{"analyte": "IL-6"}]}}])
    assert not st2["session"]["gates"]["plate"]
    an2 = eng.compute(st2)
    item = next(i for i in an2["review"] if i["id"] == "plate:pending")
    assert item["severity"] == "decide" and item["title"] == "The bead code of IL-6 is missing"
    assert not any(i["id"] == "plate:no-panel" for i in an2["review"])
    plain = an2["guidance"]["plate"]["plain"]
    assert "Enter the bead code of IL-6 and the top standard concentration" in plain and "cannot tell the code of a single bead" in plain
    assert an2["files"]["panel_fits"] is True
    # with the code the gates are derived and the analysis runs
    st3 = eng.apply(st2, [{"type": "set_panel", "panel": {"name": "Single analyte", "standards": {"levels": 8, "step": 4},
                                                          "beads": [{"id": "B4", "analyte": "IL-6", "top": 10000}]}}])
    an3 = eng.compute(st3)
    assert st3["session"]["gates"]["plate"] and [b["id"] for b in an3["beads"]] == ["B4"]
    assert not any(i["id"] == "plate:pending" for i in an3["review"])


def test_an_analyte_without_code_beside_coded_beads_is_named_in_the_guidance(plates):
    state, eng, an, truth = plates("mix4")
    p = dict(state["session"]["panel"])
    p["beads"] = [b for b in p["beads"] if b["id"] != "B7"] + [{"analyte": "IL-12p70", "top": 5000}]
    an2 = eng.compute(eng.apply(state, [{"type": "set_panel", "panel": p}]))
    assert [b["id"] for b in an2["beads"]] == ["A5", "B3", "B4"]
    assert any(i["id"] == "plate:pending" for i in an2["review"])
    assert "IL-12p70" in an2["guidance"]["plate"]["plain"]
