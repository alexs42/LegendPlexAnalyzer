"""Every route of the server on the simulated demonstration plate, with the real analysis engine."""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import time
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from legendplex_analyzer.server import events as frames
from legendplex_analyzer.server.app import create_app

TOKEN = "route-test-token"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
KEY = {"x-lpa-token": TOKEN}
STEPS = ("plate", "gates", "signals", "curves", "results")


def _client(app):
    return TestClient(app, base_url=BASE, headers=KEY)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("sessions")
    app = create_app(root, token=TOKEN, port=PORT)
    c = _client(app)
    t0 = time.perf_counter()
    r = c.post("/api/sessions?wait=true", json={"source": "demo"})
    assert r.status_code == 201, r.text
    body = r.json()
    return SimpleNamespace(app=app, c=c, id=body["id"], root=root, seconds=time.perf_counter() - t0)


def _state(d):
    return d.c.get(f"/api/sessions/{d.id}/state").json()


def _analysis(d):
    return d.c.get(f"/api/sessions/{d.id}/analysis").json()


def _rows(block):
    return [dict(zip(block["columns"], r)) if isinstance(r, list) else r for r in block["rows"]]


def _standard_point(analysis):
    """A standard well and bead that are used in a curve."""
    for key, c in analysis["curves"].items():
        for p in c.get("points") or []:
            if p.get("used") and (p.get("nominal") or 0) > 0:
                return p["well"], c.get("bead", key.split("@")[0])
    pytest.fail("The demonstration plate has no usable standard.")


# ---------------------------------------------------------------------------------------------------------------
def test_general_routes(demo):
    h = demo.c.get("/api/health").json()
    assert h["ok"] is True
    assert demo.c.get("/api/panels").status_code == 200
    assert demo.c.get("/api/plate/presets").status_code == 200
    listing = demo.c.get("/api/sessions").json()["sessions"]
    assert any(s["id"] == demo.id and s["status"] == "ready" for s in listing)


def test_folder_browser_counts_fcs_files(demo):
    r = demo.c.get("/api/fs", params={"path": str(demo.root / demo.id)}).json()
    raw = next(f for f in r["folders"] if f["name"] == "raw")
    assert raw["n_fcs"] == 96 and raw["counted"] is True
    assert demo.c.get("/api/fs", params={"path": str(demo.root / demo.id / "raw")}).json()["n_fcs"] == 96


def test_state_and_analysis_follow_the_contract(demo):
    st = _state(demo)
    for k in ("rev", "can_undo", "can_redo", "session", "stages"):
        assert k in st
    assert set(st["stages"]) == set(STEPS) and set(st["stages"].values()) <= {"todo", "ready", "attention"}
    a = _analysis(demo)
    for k in ("rev", "axes", "beads", "wells", "signals", "curves", "concentrations", "samples", "summary",
              "dilutions", "review", "guidance"):
        assert k in a, k
    assert a["rev"] == st["rev"]
    assert len(a["wells"]) == 96 and len(a["beads"]) >= 1
    assert all("matrix" in well for well in a["wells"])


def test_preview_does_not_change_the_session(demo):
    before_state, before = _state(demo), _analysis(demo)
    well, bead = _standard_point(before)
    r = demo.c.post(f"/api/sessions/{demo.id}/preview",
                    json={"edits": [{"type": "exclude_standard", "well": well, "bead": bead}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "analysis" in body and isinstance(body["changes"], list)
    assert "effects" in body and (body["effects"] is None or isinstance(body["effects"], (list, dict)))
    after_state, after = _state(demo), _analysis(demo)
    assert after_state["rev"] == before_state["rev"]
    assert json.dumps(after, sort_keys=True) == json.dumps(before, sort_keys=True)
    assert after_state["log"] == before_state["log"]


def test_edit_undo_redo(demo):
    a0 = _analysis(demo)
    rev0 = a0["rev"]
    well, bead = _standard_point(a0)

    def used(analysis):
        for key, c in analysis["curves"].items():
            if c.get("bead", key) == bead and c.get("set", "1") == "1":
                return next(p["used"] for p in c["points"] if p["well"] == well)

    t = time.perf_counter()
    r = demo.c.post(f"/api/sessions/{demo.id}/edits", json={
        "edits": [{"type": "exclude_standard", "well": well, "bead": bead}], "reason": "test of the route",
        "base_rev": rev0})
    assert r.status_code == 200, r.text
    edit_seconds = time.perf_counter() - t
    body = r.json()
    assert body["state"]["rev"] > rev0 and body["analysis"]["rev"] == body["state"]["rev"]
    assert used(body["analysis"]) is False
    assert body["state"]["can_undo"] is True
    assert body["state"]["log"][-1]["reason"] == "test of the route"
    r = demo.c.post(f"/api/sessions/{demo.id}/undo", json={})
    assert r.status_code == 200
    assert used(r.json()["analysis"]) is True and r.json()["state"]["can_redo"] is True
    r = demo.c.post(f"/api/sessions/{demo.id}/redo", json={})
    assert used(r.json()["analysis"]) is False
    r = demo.c.post(f"/api/sessions/{demo.id}/undo", json={})
    assert used(r.json()["analysis"]) is True
    assert edit_seconds < 10


def test_stale_revision_and_repeated_request(demo):
    rev = _state(demo)["rev"]
    r = demo.c.post(f"/api/sessions/{demo.id}/edits", json={"edits": [{"type": "set_meta", "notes": "x"}],
                                                           "base_rev": rev - 1})
    assert r.status_code == 409 and r.json()["state"]["rev"] == rev
    body = {"edits": [{"type": "set_meta", "notes": "repeated"}], "base_rev": rev, "request_id": "same-request"}
    r1 = demo.c.post(f"/api/sessions/{demo.id}/edits", json=body)
    r2 = demo.c.post(f"/api/sessions/{demo.id}/edits", json=body)
    assert r1.status_code == r2.status_code == 200
    assert r1.json()["state"]["rev"] == r2.json()["state"]["rev"] == _state(demo)["rev"]
    assert sum(1 for e in _state(demo)["log"] if (e.get("edit") or {}).get("notes") == "repeated") == 1
    r = demo.c.post(f"/api/sessions/{demo.id}/undo", json={"base_rev": rev})
    assert r.status_code == 409


def test_bad_edit_is_rejected_and_changes_nothing(demo):
    rev = _state(demo)["rev"]
    r = demo.c.post(f"/api/sessions/{demo.id}/edits", json={"edits": [{"type": "no_such_change"}]})
    assert r.status_code == 422 and "not applied" in r.json()["detail"]
    assert demo.c.post(f"/api/sessions/{demo.id}/edits", json={"edits": []}).status_code == 400
    assert _state(demo)["rev"] == rev


def test_event_frames_decode_to_the_engine_arrays(demo):
    handle = demo.app.state.sessions.get(demo.id)
    r = demo.c.get(f"/api/sessions/{demo.id}/events", params={"wells": "C4"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
    header, data = frames.decode_events(r.content)
    assert [w["well"] for w in header["wells"]] == ["C4"]
    expected = handle.backend.events(handle.engine, handle._state, ["C4"], 50000)
    if isinstance(expected, (bytes, bytearray)):
        _, expected = frames.decode_events(expected)
    elif isinstance(expected, tuple) and isinstance(expected[0], dict) and "fields" in expected[0]:
        head, planes = expected                                  # the engine's form: header and planes in order
        expected = {"C4": {f: planes[k] for k, f in enumerate(head["fields"])}}
    elif isinstance(expected, tuple):
        expected = expected[0]
    for f in header["fields"]:
        np.testing.assert_array_equal(data["C4"][f], np.asarray(expected["C4"][f], dtype="f4"))
    rec = next(f for f in handle.files if f.get("well") == "C4")
    raw = handle.provider.arrays(rec["file"])                     # the recorded events of the file
    for f in ("fsc", "ssc", "cls", "rep"):
        np.testing.assert_array_equal(data["C4"][f], np.asarray(raw[f], dtype="f4"))
    n_file = next(f["n_events"] for f in handle.files if f.get("well") == "C4")
    assert header["wells"][0]["n"] == min(n_file, 50000)            # one well: all of its events
    r = demo.c.get(f"/api/sessions/{demo.id}/events", params={"wells": "*", "max": 500})
    header, data = frames.decode_events(r.content)
    assert len(header["wells"]) >= 90 and all(w["n"] <= 500 for w in header["wells"])
    assert demo.c.get(f"/api/sessions/{demo.id}/events", params={"wells": "../x"}).status_code == 400


def test_ridges_and_retired_thumbnail_route(demo):
    assert demo.c.get(f"/api/sessions/{demo.id}/thumbs").status_code == 404
    bead = _analysis(demo)["beads"][0]["id"]
    r = demo.c.get(f"/api/sessions/{demo.id}/ridges", params={"bead": bead})
    assert r.status_code == 200 and r.json()


def test_figures(demo):
    a = _analysis(demo)
    bead = a["beads"][0]["id"]
    magic = {"png": b"\x89PNG", "svg": b"<", "pdf": b"%PDF"}
    for name, params in (("gates.png", {"well": "C4"}), ("gates.svg", {}), ("contact_sheet.png", {}),
                         ("curve.svg", {"bead": bead}), ("curves.pdf", {}), ("results.png", {})):
        r = demo.c.get(f"/api/sessions/{demo.id}/figure/{name}", params=params)
        assert r.status_code == 200, (name, r.text[:200])
        fmt = name.rsplit(".", 1)[1]
        assert r.content.lstrip()[:4].startswith(magic[fmt]), name
    assert demo.c.get(f"/api/sessions/{demo.id}/figure/other.png").status_code == 404


def test_workbook_equals_the_analysis(demo):
    a = _analysis(demo)
    r = demo.c.get(f"/api/sessions/{demo.id}/export/results.xlsx")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Read me", "Results (adjusted for dilution)", "Results (in the well)", "Every well",
                             "Standard curves", "Standards", "Quality", "Decisions", "Settings"]
    ws = wb["Every well"]
    head = [c.value for c in ws[1]]
    col = {h: i for i, h in enumerate(head)}
    sheet = {(row[col["Well"]].value, row[col["Bead"]].value): row for row in ws.iter_rows(min_row=2)}
    conc = _rows(a["concentrations"])
    assert len(sheet) == len(conc)
    checked = 0
    for c in conc:
        row = sheet[(c["well"], c["bead"])]
        assert row[col["Status"]].value == (c["status"] or None)
        if c["status"] in ("quantifiable", "detected, below LLOQ") and c["in_well"] is not None:
            assert row[col["In the well (number)"]].value == pytest.approx(c["in_well"], rel=1e-12)
            assert row[col["In the well"]].value == float(f"{c['in_well']:.3g}")   # the display: 3 digits
            if c.get("adjusted") is not None:
                assert row[col["Adjusted (number)"]].value == pytest.approx(c["adjusted"], rel=1e-12)
            checked += 1
        if c["status"] == "below LOD":
            assert str(row[col["In the well"]].value).startswith("<")
        if c["status"] == "above ULOQ":
            assert str(row[col["In the well"]].value).startswith(">")
    assert checked > 50
    summary = {(s["key"], s["bead"]): s for s in _rows(a["summary"])}
    ws = wb["Results (in the well)"]
    found = 0
    beads = [b["id"] for b in a["beads"]]
    header_row = next(r for r in ws.iter_rows() if r[0].value == "Sample")
    r0 = header_row[0].row + 2
    fixed = {"Sample", "Group", "Matrix", "Type", "Dilution", "Wells", "Calibration set"}
    first = sum(1 for c in header_row if isinstance(c.value, str) and c.value in fixed)
    for i, sample in enumerate([s for s in a["samples"] if s["type"] not in ("standard", "empty")]):
        cells = ws[r0 + i]
        assert cells[0].value == (sample["name"] or sample["key"])
        for j, b in enumerate(beads):
            s = summary.get((sample["key"], b))
            v = cells[first + j].value
            if s and s["status"] == "quantifiable" and s["in_well"] is not None:
                if isinstance(v, str):                          # replicate wells of a value and a bound
                    assert " / " in v
                    continue
                assert v == pytest.approx(s["in_well"], rel=1e-12)
                found += 1
    assert found > 10


def test_csv_exports(demo):
    a = _analysis(demo)
    r = demo.c.get(f"/api/sessions/{demo.id}/export/results.csv")
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8"))))
    assert len(rows) == len(a["concentrations"]["rows"])
    for row in rows:
        if row["censoring"]:
            assert row["in_well"] == "" and row["in_well_bound"] != ""
    r = demo.c.get(f"/api/sessions/{demo.id}/export/results_wide.csv")
    assert r.status_code == 200 and r.content.decode("utf-8").startswith("Basis,Sample,Type,Group,Matrix,Dilution")
    assert "adjusted for dilution" in r.headers["content-disposition"].replace("%20", " ").replace("%2C", ",")
    r = demo.c.get(f"/api/sessions/{demo.id}/export/results_wide_in_well.csv")
    assert r.status_code == 200 and r.content.decode("utf-8").splitlines()[1].startswith("in the well,")


def test_report_has_no_external_reference(demo):
    r = demo.c.get(f"/api/sessions/{demo.id}/export/report.html")
    assert r.status_code == 200
    html = r.content.decode("utf-8")
    refs = re.findall(r"""(?:src|href)\s*=\s*["']([^"']*)["']""", html, re.I)
    refs += re.findall(r"""url\(\s*["']?([^"')]*)""", html, re.I)
    assert [x for x in refs if not x.startswith(("data:", "#"))] == []
    assert "<script" not in html.lower()
    assert not re.search(r"https?://(?!www\.w3\.org/)", html)
    assert "default-src 'none'" in r.headers["content-security-policy"]


def test_session_file_and_bundle(demo, tmp_path):
    r = demo.c.get(f"/api/sessions/{demo.id}/export/session.json")
    doc = r.json()
    assert doc["state"]["rev"] == _state(demo)["rev"]
    from legendplex_analyzer.engine import session as engine_session
    (tmp_path / "session.json").write_bytes(r.content)
    hist = engine_session.load(tmp_path)
    assert hist.state["rev"] == doc["state"]["rev"]
    r = demo.c.get(f"/api/sessions/{demo.id}/export/bundle.zip")
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    for n in ("README.txt", "report.html", "results.xlsx", "results.csv", "session.json", "layout.csv", "panel.yaml",
              "results for graphing, adjusted for dilution.csv", "results for graphing, in the well.csv"):
        assert n in names
    assert any(n.startswith("figures/") for n in names)


def test_reopen_saved_session_and_moved_files(demo, tmp_path):
    handle = demo.app.state.sessions.get(demo.id)
    assert handle._saver.flush()
    a_before = _analysis(demo)
    app2 = create_app(demo.root, token=TOKEN, port=PORT)       # a new launch of the application
    c2 = _client(app2)
    listing = c2.get("/api/sessions").json()["sessions"]
    assert any(s["id"] == demo.id and s["status"] == "saved" for s in listing)
    raw = demo.root / demo.id / "raw"
    moved = tmp_path / "moved"
    shutil.copytree(raw, moved)
    shutil.move(str(raw), str(tmp_path / "gone"))
    try:
        r = c2.post("/api/sessions?wait=true", json={"source": "saved", "id": demo.id})
        assert r.status_code == 409 and r.json()["need"] == "folder"
        broken = tmp_path / "broken"
        shutil.copytree(moved, broken)
        victim = sorted(broken.glob("*.fcs"))[5]
        victim.write_bytes(victim.read_bytes()[:-8] + b"\0" * 8)
        r = c2.post("/api/sessions?wait=true", json={"source": "saved", "id": demo.id, "path": str(broken)})
        assert r.status_code == 409 and victim.name in r.json()["different"]
        assert r.json()["choices"] == ["choose_folder", "new_session"]
        assert r.json()["new_session"] == {"source": "folder", "path": str(broken)}
        r = c2.post("/api/sessions?wait=true", json={"source": "saved", "id": demo.id, "path": str(moved)})
        assert r.status_code == 201, r.text
        assert not (demo.root / demo.id / "verified").exists()      # no copies of raw data are kept
        a_after = c2.get(f"/api/sessions/{demo.id}/analysis").json()
        assert a_after["concentrations"] == a_before["concentrations"]
        assert a_after["rev"] == a_before["rev"]
    finally:
        shutil.move(str(tmp_path / "gone"), str(raw))


def test_upload_and_delete(demo, tmp_path):
    raw = demo.root / demo.id / "raw"
    files = [("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in sorted(raw.iterdir())
             if p.is_file()]
    r = demo.c.post("/api/sessions/upload?wait=true", files=files, data={"name": "Uploaded copy"})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["state"]["name"] == "Uploaded copy"
    a = demo.c.get(f"/api/sessions/{sid}/analysis").json()
    assert a["concentrations"] == _analysis(demo)["concentrations"] or len(a["wells"]) == 96
    assert demo.c.delete(f"/api/sessions/{sid}").status_code == 200
    assert demo.c.get(f"/api/sessions/{sid}/state").status_code == 404
    assert not (demo.root / sid).exists()


def test_progress_route_while_loading(demo):
    r = demo.c.post("/api/sessions", json={"source": "demo", "name": "Second demonstration"})
    assert r.status_code in (200, 202)
    sid = r.json()["id"]
    seen = set()
    for _ in range(600):
        p = demo.c.get(f"/api/sessions/{sid}/progress").json()
        seen.add(p["status"])
        if p["status"] in ("ready", "error"):
            break
        st = demo.c.get(f"/api/sessions/{sid}/state")
        assert st.status_code in (200, 409)
        time.sleep(0.1)
    assert p["status"] == "ready", p
    assert demo.c.get(f"/api/sessions/{sid}/state").json()["name"] == "Second demonstration"
    demo.c.delete(f"/api/sessions/{sid}")


def test_gate_counts_change_nothing_and_newer_requests_win(demo):
    import threading
    before = _state(demo)
    r = demo.c.get(f"/api/sessions/{demo.id}/gate_counts", params={"tightness": 0.15})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["ovals"]) >= {"A"} and set(body["ovals"]["A"]) == {"cx", "cy", "rx", "ry", "angle"}
    assert len(body["wells"]) >= 90 and all(isinstance(n, int) for w in body["wells"].values() for n in w.values())
    after = _state(demo)
    assert after["rev"] == before["rev"] and after["session"]["gating"] == before["session"]["gating"]
    assert demo.c.get(f"/api/sessions/{demo.id}/gate_counts", params={"tightness": 2}).status_code == 400
    handle = demo.app.state.sessions.get(demo.id)
    answers = {}

    def ask(name, t):
        answers[name] = demo.c.get(f"/api/sessions/{demo.id}/gate_counts", params={"tightness": t})

    with handle._counts_lock:                                  # hold the computation so that both requests queue
        first = threading.Thread(target=ask, args=("older", 0.10))
        first.start()
        time.sleep(0.5)
        second = threading.Thread(target=ask, args=("newer", 0.30))
        second.start()
        time.sleep(0.5)
    first.join(60)
    second.join(60)
    assert answers["older"].status_code == 409 and answers["older"].json()["superseded"] is True
    assert answers["newer"].status_code == 200 and answers["newer"].json()["tightness"] == 0.30


def test_tab_icon(demo):
    c = TestClient(demo.app, base_url=BASE)                    # no access key needed
    r = c.get("/favicon.ico")
    assert r.status_code == 200 and r.content[:4] in (b"\x00\x00\x01\x00", b"<svg")
    r = c.get("/favicon.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"circle" in r.content



def test_edit_effects_and_resolution_through_the_proposed_action(demo):
    a = _analysis(demo)
    item = next((i for i in a["review"] if not i.get("resolved") and any(
        (x.get("edit") or {}).get("type") == "exclude_standard" for x in i.get("actions") or [])), None)
    if item is None:
        pytest.skip("The demonstration plate raised no item that proposes leaving out a standard.")
    action = next(x for x in item["actions"] if (x.get("edit") or {}).get("type") == "exclude_standard")
    edit = {k: v for k, v in action["edit"].items() if k != "reason"}   # the same decision, made by hand
    r = demo.c.post(f"/api/sessions/{demo.id}/edits", json={"edits": [edit], "reason": "pipetting suspected"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "effects" in body
    after = next((i for i in body["analysis"]["review"] if i["id"] == item["id"]), None)
    assert after is None or after["resolved"] is True
    def resolved_in(log):
        return any(x.get("type") == "resolve_item" and x.get("item") == item["id"]
                   for e in log for x in (e.get("edits") or [e.get("edit") or {}]))
    assert resolved_in(body["state"]["log"][-1:])                      # in the same entry as the edit
    r = demo.c.post(f"/api/sessions/{demo.id}/undo", json={})
    assert not resolved_in(r.json()["state"]["log"])


def test_folder_browser_answers_within_its_time_limit(demo, tmp_path):
    from legendplex_analyzer.server import app as server_app
    for i in range(30):
        (tmp_path / f"folder{i:02d}").mkdir()
    listing = server_app.list_folder(str(tmp_path), seconds=0.0)       # no time at all: nothing is counted
    assert len(listing["folders"]) == 30
    assert all(f["n_fcs"] is None or isinstance(f["n_fcs"], int) for f in listing["folders"])
    assert all(f["counted"] == (f["n_fcs"] is not None) for f in listing["folders"])
    listing = server_app.list_folder(str(tmp_path))
    assert all(f["counted"] and f["n_fcs"] == 0 for f in listing["folders"])


def test_intervals_are_completed_after_an_edit_of_all_curves(demo):
    r = demo.c.post(f"/api/sessions/{demo.id}/edits",
                    json={"edits": [{"type": "set_curve", "bead": "all", "weighting": "1/y"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    rev = body["analysis"]["rev"]
    assert body["state"]["intervals_pending"] == bool(body["analysis"].get("intervals_pending"))
    done = demo.c.get(f"/api/sessions/{demo.id}/analysis", params={"complete": "true", "timeout": 300}).json()
    assert done["rev"] == rev and not done.get("intervals_pending")
    assert _state(demo)["intervals_pending"] is False
    handle = demo.app.state.sessions.get(demo.id)
    assert not handle.analysis().get("intervals_pending")           # what the Assistant and the exports read
    demo.c.post(f"/api/sessions/{demo.id}/undo", json={})


def test_session_of_another_format_is_refused(demo, tmp_path):
    doc = demo.c.get(f"/api/sessions/{demo.id}/export/session.json").json()
    doc["format"] = "legendplex-analyzer-session/0"
    p = tmp_path / "old.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    r = demo.c.post("/api/sessions", json={"source": "session_file", "path": str(p)})
    assert r.status_code == 422 and "another version" in r.json()["detail"]


def test_layout_reading_reports_columns_and_accepts_corrections(demo):
    layout = (demo.root / demo.id / "raw" / "layout.csv").read_bytes()
    r = demo.c.post("/api/plate/layout", files={"file": ("layout.csv", layout, "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["wells"]) == 96 and isinstance(body["columns"], dict) and "dilution" in body["fields"]
    headings = layout.decode("utf-8-sig").splitlines()[0].split(",")
    assert [p["column"] for p in body["plan"]] == headings             # exact headings, in the order of the file
    entry = next(p for p in body["plan"] if p["field"] not in (None, "well", "type", "name", "label", "level"))
    r = demo.c.post("/api/plate/layout", files={"file": ("layout.csv", layout, "text/csv")},
                    data={"mapping": json.dumps({entry["column"]: None})})
    assert r.status_code == 200, r.text
    assert next(p for p in r.json()["plan"] if p["index"] == entry["index"])["field"] is None
    r = demo.c.post("/api/plate/layout", files={"file": ("layout.csv", layout, "text/csv")},
                    data={"mapping": "{not json"})
    assert r.status_code == 422


def _check_windows_access(path):
    """Inspect the file's discretionary access list, since stat reports synthetic mode bits."""
    import ctypes as ct
    import re

    security = ct.WinDLL("advapi32", use_last_error=True)
    descriptor = ct.c_void_p()
    description = ct.c_wchar_p()
    # SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, SDDL_REVISION_1.
    result = security.GetNamedSecurityInfoW(str(path), 1, 4, None, None, None, None, ct.byref(descriptor))
    if result:
        raise ct.WinError(result)
    try:
        if not security.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, 1, 4, ct.byref(description), None):
            raise ct.WinError(ct.get_last_error())
        # Reject grants to Everyone, Authenticated Users, Users, Guests or Anonymous.
        grants = re.findall(r"\(A;[^)]*;([^;)]+)\)", description.value)
        assert grants and set(grants).isdisjoint({"WD", "AU", "BU", "BG", "AN"})
    finally:
        ct.windll.kernel32.LocalFree(description)
        ct.windll.kernel32.LocalFree(descriptor)


def test_private_permissions_and_upload_limits(demo, tmp_path):
    import os
    import stat
    d = demo.root / demo.id
    if os.name == "nt":
        _check_windows_access(d)
        _check_windows_access(d / "session.json")
    else:
        assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
        assert stat.S_IMODE(os.stat(d / "session.json").st_mode) == 0o600
    limits = demo.app.state.security.limits
    saved = limits.upload_file
    limits.upload_file = 1000                                   # the configured limit of one file
    try:
        r = demo.c.post("/api/panels/import", files={"file": ("panel.yaml", b"x" * 1100, "text/plain")})
        assert r.status_code == 413
        r = demo.c.post("/api/plate/layout", files={"file": ("layout.csv", b"x" * 1100, "text/csv")})
        assert r.status_code == 413
    finally:
        limits.upload_file = saved


def test_session_is_named_after_a_meaningful_folder(tmp_path):
    from legendplex_analyzer.server.app import session_name
    assert session_name(tmp_path / "Plate 12" / "Raw FCS files") == "Plate 12"
    assert session_name(tmp_path / "Assay 3" / "Export") == "Assay 3"
    assert session_name(tmp_path / "Plate 4") == "Plate 4"


def test_saved_sessions_pass_the_engine_validation(demo, tmp_path):
    doc = demo.c.get(f"/api/sessions/{demo.id}/export/session.json").json()
    folder = str(demo.root / demo.id / "raw")

    def post(d, name):
        p = tmp_path / f"{name}.json"
        p.write_text(json.dumps(d), encoding="utf-8")
        return demo.c.post("/api/sessions?wait=true", json={"source": "session_file", "path": str(p),
                                                            "folder": folder})

    bad = json.loads(json.dumps(doc))
    bad["undo"] = [{"rev": 1, "session": {"wells": "not a plate"}, "log": []}]    # a broken step of the history
    r = post(bad, "bad_history")
    assert r.status_code == 422 and "undo" in r.json()["detail"]
    nosum = json.loads(json.dumps(doc))
    for f in nosum["state"]["session"]["source"]["files"]:
        f.pop("sha256", None)
    r = post(nosum, "no_checksums")
    assert r.status_code == 422 and "checksums" in r.json()["detail"]
    r = post(doc, "good")
    assert r.status_code == 201, r.text
    demo.c.delete(f"/api/sessions/{r.json()['id']}")


def test_reopening_an_open_session_checks_its_files_again(demo, tmp_path):
    raw = demo.root / demo.id / "raw"
    victim = sorted(raw.glob("*.fcs"))[3]
    original = victim.read_bytes()
    try:
        victim.write_bytes(original[:-8] + b"\0" * 8)
        r = demo.c.post("/api/sessions?wait=true", json={"source": "saved", "id": demo.id})
        assert r.status_code == 409 and victim.name in r.json()["different"]
        assert r.json()["new_session"] == {"source": "folder", "path": str(raw)}
    finally:
        victim.write_bytes(original)
    r = demo.c.post("/api/sessions?wait=true", json={"source": "saved", "id": demo.id})
    assert r.status_code in (200, 201) and r.json()["id"] == demo.id


def test_first_analysis_of_a_session_is_complete(demo):
    assert _state(demo)["intervals_pending"] is False
    r = demo.c.post("/api/sessions?wait=true", json={"source": "demo", "name": "Complete at once"})
    assert r.status_code == 201
    sid = r.json()["id"]
    assert r.json()["state"]["intervals_pending"] is False
    assert not demo.c.get(f"/api/sessions/{sid}/analysis").json().get("intervals_pending")
    demo.c.delete(f"/api/sessions/{sid}")


def test_complete_analysis_after_an_edit_and_after_a_newer_edit(demo):
    import threading
    r = demo.c.post(f"/api/sessions/{demo.id}/edits",
                    json={"edits": [{"type": "set_curve", "bead": "all", "weighting": "1/y"}]})
    assert r.status_code == 200
    t0 = time.perf_counter()
    done = demo.c.get(f"/api/sessions/{demo.id}/analysis", params={"complete": "true"}).json()
    assert time.perf_counter() - t0 < 15 and not done.get("intervals_pending")
    assert done["rev"] == r.json()["state"]["rev"]
    answers = {}

    def wait():
        answers["a"] = demo.c.get(f"/api/sessions/{demo.id}/analysis", params={"complete": "true", "timeout": 120})
    r = demo.c.post(f"/api/sessions/{demo.id}/edits",
                    json={"edits": [{"type": "set_curve", "bead": "all", "weighting": "none"}]})
    waiter = threading.Thread(target=wait)
    waiter.start()
    newest = demo.c.post(f"/api/sessions/{demo.id}/edits",
                         json={"edits": [{"type": "set_curve", "bead": "all", "weighting": "relative"}]}).json()
    waiter.join(60)
    assert not waiter.is_alive()                                  # never waits for a replaced revision
    a = answers["a"].json()
    assert a["rev"] in (r.json()["state"]["rev"], newest["state"]["rev"]) and not a.get("intervals_pending")
    final = demo.c.get(f"/api/sessions/{demo.id}/analysis", params={"complete": "true"}).json()
    assert final["rev"] == newest["state"]["rev"] and not final.get("intervals_pending")
    for _ in range(3):
        demo.c.post(f"/api/sessions/{demo.id}/undo", json={})


def test_numbers_are_read_by_the_engine(demo):
    r = demo.c.post("/api/numbers", json={"texts": ["1,000", "10", "1,00", "1:10", "", "0,5"]})
    assert r.status_code == 200
    body = r.json()
    assert body["values"][:2] == [1000, 10] and body["errors"][:2] == [None, None]
    assert body["values"][2] is None and "more than one way" in body["errors"][2]
    assert body["values"][5] == 0.5
    assert all((v is None) == (e is not None) for v, e in zip(body["values"], body["errors"]))
    assert demo.c.post("/api/numbers", json={"texts": ["1"] * 201}).status_code == 413
    assert demo.c.post("/api/numbers", json={"texts": "1"}).status_code == 400


def test_typed_numbers_reach_the_engine_as_text(demo):
    rev = _state(demo)["rev"]
    edit = {"type": "set_wells", "wells": {"H12": {"type": "sample", "name": "Typed", "dilution": "1,000"}}}
    r = demo.c.post(f"/api/sessions/{demo.id}/edits", json={"edits": [edit]})
    assert r.status_code == 200, r.text
    assert r.json()["state"]["session"]["wells"]["H12"]["dilution"] == 1000
    bad = {"type": "set_wells", "wells": {"H12": {"type": "sample", "name": "Typed", "dilution": "1,00"}}}
    r = demo.c.post(f"/api/sessions/{demo.id}/edits", json={"edits": [bad]})
    assert r.status_code == 422 and "more than one way" in r.json()["detail"]
    demo.c.post(f"/api/sessions/{demo.id}/undo", json={})
    assert _state(demo)["rev"] != rev


def test_certificate_text_is_read_by_the_engine(demo):
    panel = _state(demo)["session"]["panel"]
    bead = next(b for b in panel["beads"] if b["analyte"] == "IL-6")
    text = "IL-6\t10 ng/mL\nNot an analyte\t5 pg/mL\n"
    r = demo.c.post("/api/panels/certificate", json={"text": text, "panel": panel})
    assert r.status_code == 200, r.text
    body = r.json()
    match = next(m for m in body["matches"] if m["bead"] == bead["id"])
    assert match["value"] == 10000 and "10" in (match.get("note") or "")
    assert _state(demo)["session"]["panel"] == panel                      # nothing is changed
    assert demo.c.post("/api/panels/certificate", json={"text": "x" * (100 * 1024 + 1), "panel": panel}).status_code == 413
    assert demo.c.post("/api/panels/certificate", json={"text": text}).status_code == 400


def test_assistant_conversation_entries(demo):
    handle = demo.app.state.sessions.get(demo.id)
    saved = list(handle.assistant_log)
    try:
        handle.assistant_log.clear()
        for i in range(8):
            handle.append_assistant({"task": "chat", "question": f"q{i}"})
        assert [e["question"] for e in handle.document()["assistant"]] == [f"q{i}" for i in range(8)]
        handle.append_assistant({"new_conversation": True})
        handle.append_assistant({"task": "chat", "question": "fresh"})
        journal = handle.document()["assistant"]
        assert len(journal) == 10 and journal[-2]["new_conversation"]
        assert journal[-1]["question"] == "fresh"
    finally:
        handle.assistant_log[:] = saved


def test_a_batch_of_edits_is_one_revision_and_one_log_entry(demo):
    before = _state(demo)
    edits = [{"type": "set_meta", "notes": "batch"},
             {"type": "set_wells", "wells": {"H12": {"type": "sample", "name": "Batch", "dilution": "2"}}},
             {"type": "set_gating", "tightness": 0.21}]
    r = demo.c.post(f"/api/sessions/{demo.id}/edits", json={"edits": edits, "reason": "one decision",
                                                           "base_rev": before["rev"]})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["rev"] == before["rev"] + 1 and len(st["log"]) == len(before["log"]) + 1
    entry = st["log"][-1]
    assert entry["rev"] == st["rev"] and entry["reason"] == "one decision" and len(entry["edits"]) == 3
    assert [e["type"] for e in entry["edits"]] == ["set_meta", "set_wells", "set_gating"]
    u = demo.c.post(f"/api/sessions/{demo.id}/undo", json={}).json()["state"]
    assert u["log"] == before["log"] and u["session"] == before["session"]


def test_spreadsheet_downloads(demo):
    for filename in ("results.csv", "results_wide.csv", "results_wide_in_well.csv", "layout.csv"):
        path = f"/api/sessions/{demo.id}/export/{filename}"
        data = demo.c.get(path + "?download=1").content
        assert data.startswith(b"\xef\xbb\xbf")
        assert data.endswith(b"\r\n") and b"\r\r" not in data
        original = demo.c.get(path).content.decode("utf-8")
        assert list(csv.reader(io.StringIO(data.decode("utf-8-sig")))) == list(csv.reader(io.StringIO(original)))
