"""File limits, access and one-shot approval at the actual Assistant routes."""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from legendplex_analyzer.assistant import documents as D
from legendplex_analyzer.server.app import create_app
from test_assistant_documents import _image, _word
from test_request_confirmation import outside  # noqa: F401
from test_server_routes import BASE, KEY, PORT, TOKEN

CSV = b"Well,Sample,Dilution\nA3,Simulated,1:4"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGENDPLEX_ANALYZER_CONFIG", str(tmp_path / "settings"))
    app = create_app(tmp_path / "sessions", token=TOKEN, port=PORT)
    sessions = app.state.sessions
    h = sessions.create("Test", "demo", None)
    other = sessions.create("Other", "demo", None)
    with TestClient(app, base_url=BASE, headers=KEY) as client:
        yield client, f"/api/sessions/{h.id}/assistant/documents", other.id, h


def test_listing_removal_and_session_boundary(site):
    c, path, other, h = site
    assert c.get(path).json() == {"documents": []}
    response = c.post(path, files={"file": ("Table.csv", CSV)})
    assert response.status_code == 200
    doc, = response.json()["documents"]
    assert doc["direct"] and "pages" not in doc
    assert doc["name"] == "Table.csv" and doc["count"] == 1
    url = path + "/" + doc["id"]
    assert "Simulated" in c.get(url).text
    assert c.get(url.replace(h.id, other)).status_code == 404
    assert c.delete(url.replace(h.id, other)).status_code == 404
    assert c.get(path.replace(h.id, "missing")).status_code == 404
    assert c.post(path, files={"file": ("Table.csv", CSV)}).status_code == 400
    assert c.get(path).json()["documents"] == [doc]
    assert not (h.dir / "Table.csv").exists()
    assert c.delete(url).json() == {"documents": []}
    assert c.delete(url).status_code == 404 and c.get(url).status_code == 404


@pytest.mark.parametrize("name,data", [("../Unsafe.csv", CSV), ("CON.csv", CSV), ("csv.exe", CSV),
                                        ("Map.ppt", CSV), ("Map.docx", CSV), ("Map.pdf", CSV),
                                        ("Map.jpeg", CSV), ("Map.csv", b""), ("Map.csv", b"single")])
def test_file_rejected(site, name, data):
    c, path, _, _ = site
    r = c.post(path, files={"file": (name, data)})
    assert r.status_code == 400 and r.json()["detail"]
    report = c.post(path + "?report=true", files={"file": (name, data)})
    assert report.status_code == 200 and report.json() == {"rejected": r.json()["detail"]}
    assert not c.get(path).json()["documents"]


def test_limits(site, monkeypatch):
    c, path, _, _ = site
    monkeypatch.setattr(D, "MAX_BYTES", 64)
    assert c.post(path, files={"file": ("Long.csv", CSV * 3)}).status_code == 400
    for i in range(D.MAX_FILES):
        assert c.post(path, files={"file": (f"File{i}.csv", CSV)}).status_code == 200
    assert c.post(path, files={"file": ("OneMore.csv", CSV)}).status_code == 400
    c.app.state.security.limits.body = 80
    assert c.post(path, files={"file": ("Table.csv", CSV)}).status_code == 413


@pytest.mark.parametrize("headers,code", [({"host": "elsewhere.test"}, 403), ({"origin": "https://elsewhere.test"}, 403),
                                           ({"x-lpa-token": "wrong"}, 401)])
def test_access(site, headers, code):
    c, path, _, _ = site
    assert c.get(path, headers=headers).status_code == code
    assert c.post(path, headers=headers, files={"file": ("Map.csv", CSV)}).status_code == code
    assert c.delete(path + "/" + "a"*32, headers=headers).status_code == code


def test_preview_covers_text_and_images(outside, tmp_path):
    c, ask, seen, _ = outside
    h = next(iter(c.app.state.sessions.values()))
    h.dir, h.lock = tmp_path / "plate", threading.RLock()
    doc = _word(tmp_path, "A3 diluted 1:12.", "Operator: Amberleaf", "/private/secret.xlsx",
                "Documents include Named copy.docx", filename="Named copy.docx")
    pic = _image(tmp_path)
    photo = D.extract(pic.name, pic.read_bytes())
    for d in (doc, photo):
        D.attach(h, d)
    args = dict(task="documents", documents=[doc["id"], photo["id"]])
    assert ask(**args).status_code == 409
    preview = ask(**args, preview=True).json()
    body = preview["request"]["body"]
    assert "1:12" in body and preview["sent"]["images"][0]["data_url"] in body
    assert all(s not in body for s in ("Named copy.docx", "Sketch.png", "secret.xlsx", "/private", "Amberleaf"))
    assert not seen
    assert ask(task="documents", documents=[doc["id"]], approval=preview["approval"]["token"]).status_code == 409
    assert not seen
    token = ask(**args, preview=True).json()["approval"]["token"]
    assert "event: answer" in ask(**args, approval=token).text
    assert seen == [body.encode()]
    assert ask(**args, approval=token).status_code == 409
    assert seen == [body.encode()]
    D.remove(h, photo["id"])
    assert ask(**args).status_code == 400


def test_sheet_never_sent_to_configured_outside_model(outside, tmp_path):
    c, ask, seen, _ = outside
    h = next(iter(c.app.state.sessions.values()))
    h.dir, h.lock = tmp_path / "plate", threading.RLock()
    doc = D.extract("Local.csv", CSV)
    D.attach(h, doc)
    args = dict(task="documents", documents=[doc["id"]])
    assert ask(**args, preview=True).json()["local_only"]
    r = ask(**args)
    assert "Simulated" in r.text and "event: answer" in r.text and not seen
