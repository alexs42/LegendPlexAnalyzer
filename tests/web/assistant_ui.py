"""Exercise the Assistant through its actual HTTP provider with a local, scripted endpoint."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect


def settings(w, host, variations=False):
    w.click("button.switch")
    w.click(".assist-setup button", timeout=30000)
    w.select(".assist-settings select >> nth=0", "openai_compatible")
    w.fill(".assist-settings input[type=password]", "unsaved-test-value")
    w.fill(".assist-settings input[type=password]", "")
    field = ".assist-settings input.mono"
    values = [host + "/v1"]
    if variations:
        values = [prefix + host + suffix for prefix in ("", "http://") for suffix in ("", "/", "/v1/", "/v1")]
    for value in values:
        w.fill(field, value)
        with w.p.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/assistant/config"),
                                 timeout=30000) as update:
            w.button("Save and switch on")
        data = update.value.json()
        normalized = "http://" + value.removeprefix("http://").rstrip("/")
        assert data["settings"]["openai_compatible"]["url"] == normalized, data
        expect(w.loc(field)).to_have_value(normalized)
        expect(w.p.get_by_text("http:// was added", exact=True)).to_have_count(int("://" not in value))
        expect(w.loc(".as-status")).to_contain_text("offers", timeout=20000)
        print("saved", value, w.loc(".as-status").inner_text())
    models = w.loc(".assist-settings select").last
    expect(models.locator("option").nth(1)).to_be_attached(timeout=20000)
    w.select(".assist-settings select >> nth=1", models.locator("option").nth(1).get_attribute("value"))
    for row in (0, 1):
        for i in (1, 2, 3, 0):
            w.click(w.loc(".assist-settings .seg").nth(row).locator("button").nth(i))
    w.step("settings")


@contextmanager
def mock_provider(env, *, outside=True, replies=(), chat=True):
    requests = []
    script = iter(replies)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, data, kind="application/json"):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            assert self.path == "/v1/models"
            requests.append("models")
            self.send(b'{"data":[{"id":"mock"}]}')

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            data = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append(data.decode())
            payload = {"answer": "Inspect the gates.", "findings": [], "proposals": [], "requests": [],
                       "fill": [], "questions": [], "apply_pending": False,
                       "go_to": {"step": "", "tab": "", "well": "", "bead": ""}}
            if not chat:
                payload = {k: payload[k] for k in ("answer", "findings", "proposals", "requests")}
            payload.update(next(script, {}))
            streamed = json.loads(data).get("stream")
            choice = {"delta" if streamed else "message": {"content": json.dumps(payload)}, "finish_reason": "stop"}
            body = json.dumps({"model": "mock", "choices": [choice]}).encode()
            if streamed:
                self.send(b"data: " + body + b"\n\ndata: [DONE]\n\n", "text/event-stream")
            else:
                self.send(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            if outside:
                cfg = Path(env["LEGENDPLEX_ANALYZER_CONFIG"]) / "config.yaml"
                cfg.parent.mkdir(exist_ok=True, parents=True)
                cfg.write_text(json.dumps({"assistant": {"enabled": True, "provider": "openai_compatible",
                                            "openai_compatible": {"url": url, "model": "mock",
                                                                  "location": "outside"}}}),
                               encoding="utf-8")
            yield requests, server.server_port
        finally:
            server.shutdown()
            thread.join()


def answered(w, index):
    exchange = w.loc(".exchange").nth(index)
    exchange.locator(".meta-line, .error-text").first.wait_for(timeout=240000)
    assert not exchange.locator(".error-text").count(), exchange.inner_text()
    print("Assistant", index + 1, exchange.inner_text()[:280], flush=True)
    w.check()
    return exchange


def ask(w, message):
    index = w.loc(".exchange").count()
    w.fill("textarea.ask-field", message)
    w.key("Enter")
    return answered(w, index)


def review_outside(w, env):
    with mock_provider(env) as (requests, _):
        w.click("button.switch")
        w.loc(".assist-empty").wait_for()
        w.button("Settings of the Assistant")
        w.button("Load models")
        expect(w.loc(".send-preview pre").first).to_contain_text("GET http://127.0.0.1:")
        assert requests == []
        w.button("Send this")
        w.loc(".send-preview").wait_for(state="hidden")
        assert requests == ["models"]
        w.button("Back to the answers")
        message = "Please explain the gates of A3."
        w.fill("textarea.ask-field", message)
        w.button("Ask")
        w.loc(".send-preview").wait_for()
        w.step("review-before-send")
        assert requests == ["models"]
        w.button("Edit")
        expect(w.loc("textarea.ask-field")).to_have_value(message)
        w.key("Enter")
        w.loc(".send-preview").wait_for()
        for jump in w.loc(".request-nav button").all():
            w.click(jump)
        reviewed = w.loc(".request-body").text_content()
        assert requests == ["models"] and json.loads(reviewed)["model"] == "mock"
        w.button("Send this")
        answered(w, 0)
        assert requests[1:] == [reviewed]
        w.button("What was sent")
        w.click(".sent-whole summary >> nth=0")
        w.step("approved")
        w.button("Hide what was sent")
        with w.change("reset"):
            w.button("New conversation")
        expect(w.loc(".exchange")).to_have_count(0)
        w.button("Switch the Assistant off")


def read_plate(w):
    return w.p.evaluate("async () => (await import('/js/store.js')).state.value.session")


def accept(w, name="Accept all", scope=".fill-bar"):
    with w.p.expect_response(lambda r: r.url.endswith("/bundle/accept"), timeout=150000) as update:
        w.button(name, scope, timeout=60000)
    assert update.value.ok, update.value.text()[:400]
    data = update.value.json()
    revision = data["applied"]["rev"]
    assert revision, data
    w.p.wait_for_function("async rev => (await import('/js/store.js')).state.value.rev === rev",
                          arg=revision, timeout=60000)
    w.check()


def setup_and_check(w, *, include_extra=False):
    assert not (read_plate(w).get("panel") or {}).get("beads")
    ask(w, "Single-analyte kit. IL-6 on bead B4, top 10 ng/mL. Record the panel in pg/mL. "
           "I verified the lot certificate.")
    expect(w.loc(".fill-bar")).to_contain_text("B4")
    w.button("Change", ".fill-bar")
    w.step("top-conversion")
    accept(w)
    panel = read_plate(w)["panel"]
    bead, = panel["beads"]
    assert (bead["id"], bead["analyte"], float(bead["top"]), panel["unit"]) == ("B4", "IL-6", 10000, "pg/mL"), panel
    ask(w, "Standards in columns 1 and 2, duplicates side by side, blank in row A, highest in row H.")
    accept(w)
    wells = read_plate(w)["wells"]
    assert [wells[r + c]["level"] for c in "12" for r in "ABCDEFGH"] == list(range(8)) * 2
    ask(w, "Columns 3 through 12 are samples diluted 1:2.")
    accept(w)
    assert read_plate(w)["wells"]["H12"]["dilution"] == 2
    ask(w, "A3 was diluted 1:20." + (" A5 was diluted 1:8." if include_extra else ""))
    expect(w.loc(".fill-bar")).to_contain_text("1:20")
    ask(w, "A4 was diluted 1:10.")
    w.step("earlier")
    accept(w)
    expect(w.loc(".fb-earlier")).to_contain_text("A3")
    w.step("keep")
    # The model can also repeat earlier entries from the file labels. Decide by field,
    # never by button position, so Undo reverses only the requested dilution.
    reading = ".fb-reading:has-text('A3 dilution')"
    target = f".fb-value:has({reading})"
    expect(w.loc(target)).to_have_count(1)
    other = w.loc(f".fb-value:not(:has({reading}))")
    if include_extra:
        expect(other).to_have_count(1)
    for n in range(other.count(), 0, -1):
        with w.change("accept"):
            w.click(other.first.get_by_role("button", name="Remove", exact=True))
        expect(other).to_have_count(n - 1)
    accept(w, "Keep", target)
    wells = read_plate(w)["wells"]
    assert [wells[k]["dilution"] for k in ("A3", "A4")] == [20, 10]
    with w.change("undo"):
        w.button("Undo", ".fill-bar")
    wells = read_plate(w)["wells"]
    assert [wells[k]["dilution"] for k in ("A3", "A4")] == [2, 10]
    w.history(redo=True)
    w.navigate("Gates")
    w.button("Plate", ".toolbar")
    w.click(".cell[aria-label^='A3,']")
    index = w.loc(".exchange").count()
    w.button("Check the gates of A3")
    answer = answered(w, index)
    w.click(answer.get_by_role("button", name="What was sent"))
    plots = answer.locator(".sent img")
    expect(plots.first).to_be_attached()
    images = plots.evaluate_all("""async imgs => Promise.all(imgs.map(async i => {
        await i.decode(); return [i.src.startsWith('data:image/png;base64,'), i.naturalWidth, i.naturalHeight]
    }))""")
    assert len(images) >= 2 and all(ok and x > 100 and y > 100 for ok, x, y in images), images
    w.step("check-the-gates")
    w.click(answer.get_by_role("button", name="Hide what was sent"))
    with w.change("reset"):
        w.button("New conversation")
    expect(w.loc(".exchange")).to_have_count(0)
    return {"panel": panel, "plots": images, "dilutions": [20, 10], "turns": index + 1}


def scripted_setup(w, env):
    def entry(form="wells", wells=(), dilution=None, preset="", beads=()):
        return {"fill": [{"form": form, "preset": preset, "why": "", "wells": list(wells),
                          "values": [{"field": "dilution", "value": str(dilution)}] if dilution else [],
                          "beads": list(beads)}]}

    replies = [
        {},  # setup suggestion
        entry("panel", beads=[dict(id="B4", analyte="IL-6", top="10 ng/mL")]),
        entry("standards", preset="cols12-side-blank-top"),
        entry(wells=[r + str(c) for r in "ABCDEFGH" for c in range(3, 13)], dilution=2),
        {"fill": [*entry(wells=["A3"], dilution=20)["fill"], *entry(wells=["A5"], dilution=8)["fill"]]},
        entry(wells=["A4"], dilution=10),
        {},  # gate check
        entry(wells=["A5"], dilution=3),
    ]
    with mock_provider(env, outside=False, replies=replies) as (requests, port):
        settings(w, f"127.0.0.1:{port}", True)
        w.button("Back to the answers")
        w.loc("textarea.ask-field").wait_for()
        w.button("Set up this plate with me")
        answered(w, 0)
        with w.change("reset"):
            w.button("New conversation")
        setup_and_check(w, include_extra=True)
        ask(w, "A5 was diluted 1:3.")
        with w.change("dismiss"):
            w.button("Dismiss all", ".fill-bar")
        expect(w.loc(".fill-bar")).to_have_count(0)
        assert read_plate(w)["wells"]["A5"]["dilution"] == 2
        assert any("data:image/png;base64," in req for req in requests)


def suggestions(w, env):
    """Reach the context-specific chips, gate proposal controls and a cancellable plate review."""
    proposal = dict(action="refit_gate", well="F7", size="A", bead="", model="", direction="", why="Inspect F7.")
    replies = [{"proposals": [proposal, dict(proposal, size="B")]}]
    with mock_provider(env, outside=False, chat=False, replies=replies) as (requests, port):
        settings(w, f"127.0.0.1:{port}")
        w.button("Back to the answers")
        w.navigate("Gates")
        w.button("Plate", ".toolbar")
        w.click(".cell[aria-label^='F7,']")

        def suggest(start):
            index = w.loc(".exchange").count()
            w.click(w.loc(".sugg-btn").filter(has_text=start).first)
            return answered(w, index)

        suggest("Check the gates of F7")
        w.click(".proposal .quiet >> nth=1")
        w.click(".proposal .actions button >> nth=0")
        w.loc(".proposal.previewing").wait_for(timeout=90000)
        w.write(".proposal .primary")
        w.history()
        suggest("Look over the contact sheet")
        w.navigate("Curves")
        suggest("Explain the curve")
        w.navigate("Results")
        for title in ("Summarise the results", "Suggest dilutions", "Explain:"):
            suggest(title)
        w.navigate("Gates")
        w.button("Check the gates of every well")
        expect(w.loc(".status-line")).to_contain_text(" / ", timeout=60000)
        with w.change("cancel"):
            w.button("Stop")
        w.loc(".status-line").wait_for(state="hidden", timeout=90000)
        w.step("stopped")
        with w.change("reset"):
            w.button("New conversation")
        assert any("data:image/png;base64," in r for r in requests)
