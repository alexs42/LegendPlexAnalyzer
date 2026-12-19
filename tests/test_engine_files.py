"""Event files, plate maps and panels."""
from __future__ import annotations

import numpy as np
import pytest

from legendplex_analyzer.engine import channels, fcs, importer, panels, plate, simulate


def test_fcs_round_trip_float_and_logarithmic(tmp_path):
    rng = np.random.default_rng(0)
    data = rng.uniform(1, 2 ** 18, (500, 3))
    fcs.write_fcs(tmp_path / "a.fcs", data, [{"name": "FSC-A", "range": 262144}, {"name": "PE-A", "stain": "PE", "range": 262144},
                                             {"name": "Time", "range": 262144}], {"$WELLID": "C07", "TUBE NAME": "Donor 1 LPS 1:10"})
    ev = fcs.read_fcs(tmp_path / "a.fcs")
    np.testing.assert_allclose(ev.data, data.astype(np.float32))
    assert fcs.well_from_keywords(ev.keywords) == ("C7", "keyword $WELLID")
    assert fcs.label_from_keywords(ev.keywords, "a") == "Donor 1 LPS 1:10"
    ch = np.array([[0, 256, 512, 768, 1023]], dtype=float).T
    fcs.write_fcs(tmp_path / "b.fcs", ch, [{"name": "FL2-H", "range": 1024, "decades": 4, "log_zero": 1}], datatype="I")
    ev = fcs.read_fcs(tmp_path / "b.fcs")
    np.testing.assert_allclose(ev.data[:, 0], 10 ** (4 * ch[:, 0] / 1024), rtol=1e-6)
    assert ev.channels[0].range == pytest.approx(1e4)


def test_fcs_problems_are_reported_in_words(tmp_path):
    (tmp_path / "x.fcs").write_bytes(b"FCS3.2    " + b" " * 100)
    with pytest.raises(ValueError, match="3.2"):
        fcs.read_fcs(tmp_path / "x.fcs")
    data = np.ones((10, 2))
    fcs.write_fcs(tmp_path / "d.fcs", data, [{"name": "PE-A"}, {"name": "PE-A"}])
    ev = fcs.read_fcs(tmp_path / "d.fcs")
    assert ev.channel_names() == ["PE-A", "PE-A (2)"] and "Two channels" in ev.notes[0]


@pytest.mark.parametrize("name,well", [("Plate_C07.fcs", "C7"), ("A1 Std C0.fcs", "A1"), ("Specimen_001_C3_C03_013", "C3"),
                                       ("Donor 2 LPS", None)])
def test_well_from_file_name(name, well):
    assert fcs.well_from_filename(name)[0] == well


@pytest.mark.parametrize("label,expected", [
    ("Std C3", {"type": "standard", "level": 3}), ("C0", {"type": "standard", "level": 0}), ("Standard 7", {"type": "standard", "level": 7}),
    ("Blank", {"type": "blank"}), ("Donor 2 LPS 1:10", {"type": "sample", "name": "Donor 2", "group": "LPS", "dilution": 10.0}),
    ("D4_unstim_x20_2", {"type": "sample", "name": "D4", "group": "unstim", "dilution": 20.0}), ("QC low", {"type": "control"}),
])
def test_labels_suggest_well_content(label, expected):
    entry, _conf = plate.parse_label(label)
    for k, v in expected.items():
        assert entry[k] == v, (label, k, entry)


def test_layout_round_trip_and_replicates(tmp_path):
    wells = plate.preset_wells("cols12-side-blank-top")
    wells.update({"A3": plate.normalise_entry({"type": "sample", "name": "S1", "group": "G", "dilution": 2}),
                  "A4": plate.normalise_entry({"type": "sample", "name": "S1", "group": "G", "dilution": 2})})
    wells = plate.number_replicates(wells)
    assert (wells["A3"]["replicate"], wells["A4"]["replicate"]) == (1, 2)
    assert (wells["A1"]["level"], wells["H2"]["level"]) == (0, 7)
    plate.write_layout({"session": {"wells": wells}}, tmp_path / "layout.csv")
    back = plate.read_layout(tmp_path / "layout.csv")
    assert {w: (e["type"], e["level"], e["name"], e["dilution"]) for w, e in back.items()} == \
        {w: (e["type"], e["level"], e["name"], e["dilution"]) for w, e in wells.items()}
    grid = tmp_path / "grid.csv"
    grid.write_text(",1,2,3\nA,C0,C0,Donor 1 LPS 1:2\nB,C1,C1,\n", encoding="utf-8")
    g = plate.read_layout(grid)
    assert g["A3"]["name"] == "Donor 1" and g["B2"]["level"] == 1


def test_remapping_a_turned_plate():
    wells = plate.preset_wells("cols12-side-blank-top")
    turned = plate.remap(wells, "rotate180")
    assert turned["H12"]["level"] == 0 and turned["A11"]["level"] == 7


def test_panels_with_missing_tops_and_explicit_series(tmp_path):
    p = panels.validate({"name": "P", "standards": {"levels": 8, "step": 3}, "beads": [
        {"id": "B5", "size": "B", "analyte": "X"}, {"id": "B2", "size": "B", "analyte": "Y", "top": 5000, "note": "kept"}]})
    assert [b["id"] for b in p["beads"]] == ["B2", "B5"], "beads are put in ascending bead number"
    assert panels.missing_tops(p) == ["B5"] and p["beads"][0]["note"] == "kept"
    assert np.isnan(panels.nominal(p, "B5", 3)) and panels.nominal(p, "B2", 6) == pytest.approx(5000 / 3)
    q = panels.validate({"name": "Q", "standards": {"levels": 4, "step": None},
                         "beads": [{"id": "A4", "size": "A", "analyte": "Z", "concentrations": [10, 100, 1000]}]})
    assert panels.nominal(q, "A4", 2) == 100 and q["beads"][0]["top"] == 1000
    with pytest.raises(panels.PanelError):
        panels.validate({"name": "R", "beads": [{"id": "C1", "size": "C", "top": 1}]})
    panels.write_panel(p, tmp_path / "p.yaml")
    assert panels.read_panel(tmp_path / "p.yaml")["beads"][1]["id"] == "B5"
    assert any(x["name"].startswith("Demonstration") for x in panels.load_library())


@pytest.mark.parametrize("instrument", list(simulate.INSTRUMENTS))
def test_channels_are_recognised_on_every_profile(tmp_path, instrument):
    files, _truth = simulate.make_plate(simulate.DEMO_DESIGN, instrument, 1, [], folder=tmp_path)
    evs = [fcs.read_fcs(f) for f in files[:12]]
    det = channels.detect(evs)
    roles = simulate.INSTRUMENTS[instrument]["roles"]
    assert det["choice"]["fsc"] == roles["fsc"] and det["choice"]["ssc"] == roles["ssc"]
    assert det["choice"]["classification"] == roles["cls"] and det["choice"]["reporter"] == roles["rep"]


def test_files_that_are_not_wells_and_repeats_are_set_aside(tmp_path):
    files, _ = simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, [], folder=tmp_path)
    data = fcs.read_fcs(files[0])
    fcs.write_fcs(tmp_path / "Setup beads.fcs", data.data, [c.to_dict() for c in data.channels], {"TUBE NAME": "Setup beads"})
    fcs.write_fcs(tmp_path / "Plate_A01_again.fcs", data.data, [c.to_dict() for c in data.channels],
                  {"$WELLID": "A1", "$DATE": "16-DEC-2026", "$BTIM": "18:00:00"})
    state, _prov = importer.open_folder(tmp_path)
    recs = {r["file"]: r for r in state["session"]["source"]["files"]}
    assert recs["Setup beads.fcs"]["set_aside"] and recs["Setup beads.fcs"]["well"] is None
    assert recs["Plate_A01_again.fcs"]["well"] == "A1" and "another acquisition" in recs["Plate_A01.fcs"]["set_aside"]
