"""Protection of the local server: access key, Host and Origin checks, headers, size limits and paths."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from legendplex_analyzer.server.app import create_app
from legendplex_analyzer.server.security import (APP_CSP, Limits, SecurityConfig, safe_filename, safe_join,
                                                 split_host)

TOKEN = "test-token-1234567890"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
KEY = {"x-lpa-token": TOKEN}


@pytest.fixture()
def app(tmp_path):
    return create_app(tmp_path / "sessions", token=TOKEN, port=PORT)


@pytest.fixture()
def client(app):
    return TestClient(app, base_url=BASE)


def test_api_requires_the_access_key(client):
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"x-lpa-token": "wrong"}).status_code == 401
    assert client.get("/api/sessions").status_code == 401
    assert client.get("/api/health", headers=KEY).status_code == 200


def test_one_use_code_is_exchanged_for_the_token(app, client):
    code = app.state.security.new_code()
    r = client.post("/api/access", json={"code": code})
    assert r.status_code == 200 and r.json() == {"token": TOKEN}
    assert "set-cookie" not in {k.lower() for k in r.headers}           # no cookie is ever set
    assert client.post("/api/access", json={"code": code}).status_code == 403   # each code works once
    assert client.post("/api/access", json={"code": "guess"}).status_code == 403
    assert client.post("/api/access", json={}).status_code == 403
    assert client.get("/api/health").status_code == 401                 # the token travels only in the header


def test_page_is_public_and_carries_no_secret(client):
    r = client.get("/")
    assert r.status_code == 200
    assert TOKEN not in r.text and "set-cookie" not in {k.lower() for k in r.headers}


@pytest.mark.parametrize("host", ["evil.example:8765", "127.0.0.1:9999", "192.168.1.5:8765", "localhost.evil.com:8765",
                                  "127.0.0.2:8765", "127.1:8765", "0.0.0.0:8765", "127.0.0.1",
                                  "[127.0.0.1]:8765", "127.0.0.1:08765", "::1:8765", " localhost:8765x"])
def test_foreign_host_headers_are_refused(app, host):
    c = TestClient(app, base_url=BASE)
    r = c.get("/api/health", headers={**KEY, "host": host})
    assert r.status_code == 403


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "[::1]:8765"])
def test_loopback_host_headers_are_accepted(app, host):
    c = TestClient(app, base_url=BASE)
    assert c.get("/api/health", headers={**KEY, "host": host}).status_code == 200


def test_requests_from_other_origins_are_refused(client):
    body = {"source": "nothing"}
    for origin in ("https://evil.example", "null", "https://127.0.0.1:8765", "http://127.0.0.1:8766",
                   "http://127.0.0.1", "http://127.0.0.2:8765"):
        assert client.post("/api/sessions", json=body, headers={**KEY, "origin": origin}).status_code == 403
        assert client.get("/api/health", headers={**KEY, "origin": origin}).status_code == 403
    r = client.post("/api/sessions", json=body, headers={**KEY, "origin": BASE})
    assert r.status_code == 400                                  # reaches the route, which rejects the source


def test_no_cors_and_preflight_refused(client):
    r = client.options("/api/health", headers={**KEY, "origin": "https://evil.example",
                                               "access-control-request-method": "POST"})
    assert r.status_code in (403, 405)
    r = client.get("/api/health", headers={**KEY, "origin": BASE})
    assert not any(k.lower().startswith("access-control-") for k in r.headers)


def test_security_headers(client):
    r = client.get("/api/health", headers=KEY)
    csp = r.headers["content-security-policy"]
    assert csp == APP_CSP
    assert "default-src 'self'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "http:" not in csp and "https:" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"
    assert "server" not in {k.lower() for k in r.headers}


def test_body_limits(tmp_path):
    app = create_app(tmp_path / "s", token=TOKEN, port=PORT)
    app.state.security.limits = Limits(upload_total=1000, upload_file=500, body=200)
    c = TestClient(app, base_url=BASE)
    r = c.post("/api/sessions", content=b"x" * 500, headers={**KEY, "content-type": "application/json"})
    assert r.status_code == 413
    files = [("files", ("a.fcs", b"x" * 2000, "application/octet-stream"))]
    assert c.post("/api/sessions/upload", files=files, headers=KEY).status_code == 413


def test_safe_filename():
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("C:\\Users\\x\\plate A1.fcs") == "plate A1.fcs"
    assert safe_filename("a<b>c:d.fcs") == "a_b_c_d.fcs"
    assert safe_filename("CON.fcs").startswith("file_")
    assert safe_filename("...") == "file"
    assert safe_filename("x" * 300 + ".fcs").endswith(".fcs") and len(safe_filename("x" * 300 + ".fcs")) <= 180


def test_safe_join_stays_inside(tmp_path):
    import os

    assert safe_join(tmp_path, "a", "b.fcs") == (tmp_path / "a" / "b.fcs").resolve()
    with pytest.raises(PermissionError):
        safe_join(tmp_path, "..", "outside.fcs")
    with pytest.raises(PermissionError):
        safe_join(tmp_path, "/etc/passwd")
    # A sibling is outside the protected directory but still in the test tree.
    protected = tmp_path / "inside"
    protected.mkdir()
    sibling = tmp_path / "outside"
    sibling.mkdir()
    link = protected / "link"
    if os.name == "nt":
        # Directory junctions exercise the same escape without symlink privileges.
        import _winapi
        _winapi.CreateJunction(str(sibling), str(link))
    else:
        link.symlink_to(sibling, target_is_directory=True)
    assert link.samefile(sibling)
    with pytest.raises(PermissionError):
        safe_join(protected, "link", "etc")


def test_host_parsing():
    assert split_host("127.0.0.1:8765") == ("127.0.0.1", 8765)
    assert split_host("[::1]:8765") == ("::1", 8765)
    assert split_host("localhost") == ("localhost", None)
    assert split_host("a:b:c") == (None, None)
    cfg = SecurityConfig(token="t", port=8765)
    assert cfg.host_allowed("127.0.0.1:8765") and not cfg.host_allowed("127.0.0.1")
    assert not cfg.origin_allowed("http://127.0.0.1:8766") and cfg.origin_allowed(None)
    assert not cfg.host_allowed("127.0.0.2:8765") and cfg.host_allowed("[::1]:8765")


def test_session_identifiers_cannot_reach_other_folders(client):
    for bad in ("..", "..%2F..%2Fetc", "a.b", "x" * 80):
        r = client.get(f"/api/sessions/{bad}/state", headers=KEY)
        assert r.status_code == 404
        r = client.delete(f"/api/sessions/{bad}", headers=KEY)
        assert r.status_code in (404, 405)


def test_streamed_events_reach_the_browser_as_they_are_sent(tmp_path):
    """Server-sent events (the Assistant's ``delta`` events) pass the protection layer without being collected."""
    import asyncio
    import socket
    import threading

    import httpx
    import uvicorn
    from fastapi.responses import StreamingResponse

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    api = create_app(tmp_path / "s", token=TOKEN, port=port)

    # Each complete event must reach the reader before the producer can
    # send the next one. The timeout only breaks a deadlock on failure.
    sock.listen()
    received = [threading.Event() for _ in range(3)]
    acknowledged = []

    async def stream():
        for i in range(3):
            yield f"event: delta\ndata: {{\"text\": \"part {i}\"}}\n\n"
            acknowledged.append(await asyncio.to_thread(received[i].wait, 60))
            if not acknowledged[-1]:
                return

    api.router.routes.insert(0, __import__("fastapi").routing.APIRoute(
        "/api/stream-test", lambda: StreamingResponse(stream(), media_type="text/event-stream"), methods=["GET"]))
    server = uvicorn.Server(uvicorn.Config(api, log_level="error", lifespan="off", http="h11", ws="none"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"x-lpa-token": TOKEN},
                          trust_env=False, timeout=90) as c:
            with c.stream("GET", "/api/stream-test") as r:
                assert r.status_code == 200
                data = (line for line in r.iter_lines() if line.startswith("data:"))
                for i, event in enumerate(received):
                    assert next(data) == f'data: {{"text": "part {i}"}}'
                    event.set()
                assert list(data) == []
        assert acknowledged == [True] * len(received)
    finally:
        for event in received:
            event.set()
        server.should_exit = True
        thread.join()
        sock.close()


def test_generic_folder_names(tmp_path):
    from legendplex_analyzer.server.app import generic_folder_name, session_name
    for name in ("Raw FCS files - Attune NxT", "Raw FCS files – CytoFLEX S", "FCS", "Export 2", "Raw data",
                 "2026-12-16", "16 Dec 2026", "20261216", "Attune NxT", "Exported 2026-12-16", "Data"):
        assert generic_folder_name(name), name
    for name in ("Plate 12", "IL-6 kit plate 3", "Donor study", "My plate - Attune"):
        assert not generic_folder_name(name), name
    assert session_name(tmp_path / "IL-6 single plate" / "Raw FCS files - Attune NxT") == "IL-6 single plate"
    assert session_name(tmp_path / "Plate 7" / "2026-12-16" / "Export 2") == "Plate 7"
