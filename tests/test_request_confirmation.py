"""Capture bytes on an actual socket. No requests go to a hosted provider."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from queue import Queue
import random
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from legendplex_analyzer.assistant import routes, settings
from test_assistant_chat import Plate, _reply, _wells_entry


@pytest.fixture
def outside(tmp_path, monkeypatch):
    seen = []
    replies = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append(("GET", self.path))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"mock"}]}')

        def do_POST(self):
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(payload)
            reply = replies.pop(0) if replies else _reply("Reviewed.")
            if reply == "reject schema":
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"unsupported json_schema")
                return
            self.send_response(200)
            self.end_headers()
            text = json.dumps(reply)
            if json.loads(payload).get("stream"):
                data = json.dumps({"choices": [{"delta": {"content": text}}]})
                self.wfile.write(f"data: {data}\n\ndata: [DONE]\n\n".encode())
            else:
                self.wfile.write(json.dumps({"choices": [{"message": {"content": text}}]}).encode())

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        thread = threading.Thread(target=server.serve_forever, args=(.01,))
        thread.start()
        try:
            monkeypatch.setenv("LEGENDPLEX_ANALYZER_CONFIG", str(tmp_path))
            conf = {"url": f"http://127.0.0.1:{server.server_port}/v1", "model": "mock", "location": "outside"}
            settings.save(settings.apply_update(settings.DEFAULTS, {"enabled": True, "openai_compatible": conf}))
            app = FastAPI()
            app.include_router(routes.router, prefix="/api")
            h = Plate()
            h.id = tmp_path.name
            h._s["session"]["source"]["files"][0].update(file="Green_A3_867.fcs", label="Green")
            app.state.sessions = {h.id: h}
            with TestClient(app) as client:
                def ask(**args):
                    return client.post(f"/api/sessions/{h.id}/assistant/ask",
                                       json={"task": "chat", "view": {"step": "plate"}, **args})
                yield client, ask, seen, replies
        finally:
            server.shutdown()
            thread.join()


def test_unconfirmed_changed_and_reused_requests_never_arrive(outside):
    client, ask, seen, replies = outside
    message = "Which donor 867 wells should I repeat?"
    preview = ask(message=message, preview=True).json()
    assert ask(message=message).status_code == 409 and not seen
    token = preview["approval"]["token"]
    assert ask(message="different", approval=token).status_code == 409
    assert not seen
    token = ask(message=message, preview=True).json()["approval"]["token"]
    client.post("/api/assistant/confirm", json={"token": token, "send": False})
    assert ask(message=message, approval=token).status_code == 409 and not seen


def test_automatic_model_discovery_is_also_a_separate_decision(outside):
    from legendplex_analyzer.assistant.providers.openai_compatible import OpenAICompatibleProvider

    client, ask, seen, replies = outside
    conf = settings.load()
    conf["openai_compatible"]["model"] = "auto"
    settings.save(conf)
    url = conf["openai_compatible"]["url"]
    OpenAICompatibleProvider._models_cache.pop(url, None)
    provider = "openai_compatible"
    assert client.get("/api/assistant/models", params={"provider": provider, "refresh": True}).is_success
    assert OpenAICompatibleProvider(conf["openai_compatible"]).status()["ready"]
    p = ask(message="Check A3", preview=True).json()
    assert p["request"] == {"method": "GET", "endpoint": url + "/models", "body": ""}
    assert not seen
    reply = {"provider": provider, "approval": p["approval"]["token"]}
    assert client.post("/api/assistant/models", json=reply).is_success
    assert client.post("/api/assistant/models", json=reply).status_code == 409
    q = ask(message="Check A3", preview=True).json()
    assert seen == [("GET", "/v1/models")]
    assert ask(message="Check A3", approval=q["approval"]["token"]).is_success
    assert seen == [("GET", "/v1/models"), q["request"]["body"].encode()]


def test_mark_every_occurrence_even_next_to_json_escapes_or_astral_characters():
    from legendplex_analyzer.assistant import review

    body = json.dumps({"role": "user", "text": "🥣 Green\nA3\t867\nGreen A3_867"}, ensure_ascii=False)
    words = review.source_words({"exchanges": [], "pending": {}}, {"message": "867"},
                                {"source": {"files": [{"file": "Green_A3.fcs"}]}})
    data = body.encode("utf-16-le")
    assert [data[2*i:2*j].decode("utf-16-le") for i, j in review.marks(body, words)] == [
        "Green", "A3", "867", "Green", "A3", "867"]


def test_preview_bytes_are_the_only_bytes_that_arrive(outside):
    client, ask, seen, replies = outside
    rng = random.Random(1701)
    replies.append(_reply("Review.", [_wells_entry(["A3"], dilution=8)]))
    messages = ["A3 diluted 1:8.", "Which of the donor 867 wells need a repeat?"]
    messages.extend("".join(rng.choices('abc A3  867\t\n<>💧/µ猫"\\', k=42)) for _ in range(18))
    approved = []
    for i, message in enumerate(messages):
        p = ask(message=message, preview=True).json()
        token = p["approval"]["token"]
        assert seen == approved
        body = p["request"]["body"]
        if i == 1:
            assert "Still waiting" in body and "867" in body
            u = body.encode("utf-16-le")
            marked = [u[a*2:b*2].decode("utf-16-le") for a, b in p["marks"]]
            assert "867" in marked and "A3" in marked
        approved.append(body.encode())
        assert ask(message=message, approval=token).status_code == 200
        assert seen == approved
        assert ask(message=message, approval=token).status_code == 409
        assert seen == approved


def test_transport_fallback_and_repair_pause_for_fresh_decisions(outside, monkeypatch):
    from legendplex_analyzer.assistant import review
    from legendplex_analyzer.assistant.usage import assistant_summary

    client, ask, seen, replies = outside
    entries = []
    monkeypatch.setattr(Plate, "append_assistant", lambda self, entry: entries.append(entry))
    replies.extend(["reject schema", {}, _reply("Reviewed.")])
    args = dict(message="Which of the donor 867 wells need a repeat?")
    p = ask(**args, preview=True).json()
    previews = Queue()
    display = review.display

    def capture(*args):
        preview = display(*args)
        previews.put(preview)
        return preview

    monkeypatch.setattr(review, "display", capture)
    approved = [p["request"]["body"].encode()]
    with ThreadPoolExecutor(1) as pool:
        call = pool.submit(ask, **args, approval=p["approval"]["token"])
        for send in (True, False):
            next_preview = previews.get(timeout=10)
            assert seen == approved
            token = next_preview["approval"]["token"]
            if send:
                approved.append(next_preview["request"]["body"].encode())
            assert client.post("/api/assistant/confirm", json={"token": token, "send": send}).status_code == 200
            assert client.post("/api/assistant/confirm", json={"token": token, "send": True}).status_code == 409
        stream = call.result(timeout=10).text
    assert stream.count("event: confirm") == 2 and seen == approved
    # The refused third request never left. Both earlier POSTs count even without a final answer.
    assert len(entries) == 1 and entries[0]["valid"] is False
    assert assistant_summary(entries)["outside"] == len(seen) == 2
