"""A saved Assistant exchange must give the same disclosure in every export."""
import io
import json
import zipfile

import pytest
from openpyxl import load_workbook

from legendplex_analyzer.assistant import tasks
from legendplex_analyzer.engine import session
from legendplex_analyzer.export import report, workbook
from legendplex_analyzer.server.app import SessionStore, build_export
from test_assistant_tasks import ScriptedProvider, answer
from test_export_report import fake_figure
from test_export_workbook import small_analysis


@pytest.fixture
def plate(tmp_path, monkeypatch):
    handle = SessionStore(tmp_path).create("Plate", "demo", None)
    handle.history = session.History(session.new_state("Plate"))
    handle._analysis = dict(small_analysis(), rev=0)
    handle.progress.status = "ready"
    monkeypatch.setattr(handle, "figure", fake_figure)
    monkeypatch.setattr(handle, "autosave", lambda: None)
    return handle


def ask(plate, location, replies=None, provider="openai_compatible"):
    model = ScriptedProvider(replies or [answer()], location=location)
    model.name = provider
    record = tasks.run(plate, "dilutions", {}, model, {"names": "plain"})
    assert record["valid"] and record["coded"] == (location == "outside")
    assert plate.assistant_log[-1]["location"] == location
    return len(model.sent)


@pytest.mark.parametrize("location", ["outside", "network", None])
@pytest.mark.parametrize("export", ["report.html", "results.xlsx", "session.json"])
def test_request_locations_in_each_export(plate, location, export):
    n = 0
    if location:
        n = ask(plate, location)
        if location == "network":
            n += ask(plate, location)
    data = build_export(plate, export)[0]
    if export == "report.html":
        text = data.decode().split('<section id="assistant">')[1].split("</section>")[0]
    elif export == "results.xlsx":
        sheet = load_workbook(io.BytesIO(data))["Read me"]
        text = dict(sheet.values)["Assistant"]
    else:
        doc = json.loads(data)
        assert len(doc["assistant"]) == n
        summary = doc["assistant_summary"]
        assert summary == plate.state_view()["assistant_summary"]
        assert summary["requests"] == n
        assert summary["network"] == (n if location == "network" else 0)
        assert summary["outside"] == (n if location == "outside" else 0)
        assert summary["outside_providers"] == ({"openai_compatible": 1} if location == "outside" else {})
        text = summary["text"]
    if location == "outside":
        assert "1 request" in text and "outside your own network" in text
        assert "OpenAI-compatible" in text and "names were replaced by codes" in text
        assert "All requests stayed" not in text
    elif location == "network":
        assert "All requests stayed on this computer or your own network." in text
        assert "outside" not in text and "replaced by codes" not in text
    else:
        assert "was not used" in text and "outside" not in text and "stayed" not in text


def test_mixed_archive_counts_requests_per_provider_and_keeps_edit_sources(plate):
    assert ask(plate, "outside", ["bad answer", answer()], "openrouter") == 2
    assert ask(plate, "network") == ask(plate, "outside") == 1
    plate.history.push(session.apply(plate.history.state, {"type": "set_meta", "notes": "Reviewed"},
                                     source="assistant"))
    plate._analysis["rev"] = plate.rev
    with zipfile.ZipFile(io.BytesIO(build_export(plate, "bundle.zip")[0])) as archive:
        doc = json.loads(archive.read("session.json"))
        book = load_workbook(io.BytesIO(archive.read("results.xlsx")))
        html = archive.read("report.html").decode()
    summary = doc["assistant_summary"]
    assert summary["requests"] == 4 and summary["outside"] == 3
    assert summary["outside_providers"] == {"openrouter": 2, "openai_compatible": 1}
    text = summary["text"]
    assert text in html and text == dict(book["Read me"].values)["Assistant"]
    assert "3 requests" in text and "OpenRouter (2)" in text and "OpenAI-compatible server (1)" in text
    assert "All requests stayed" not in html
    assert doc["state"]["log"][-1]["source"] == "assistant"
    assert list(book["Decisions"].values)[-1][2] == "assistant" and ">assistant</td>" in html


def test_saved_plate_parts_and_direct_readings(plate):
    plate.append_assistant({"provider": "spreadsheet", "task": "documents", "location": "network"})
    direct = plate.document()["assistant_summary"]
    assert direct["requests"] == 0 and "without a model" in direct["text"]
    plate.append_assistant({"provider": "codex_cli", "task": "gates_plate", "location": "outside",
                            "parts": {"sheet": {"replies": ["one", "two"]}, "A1": {"replies": ["three"]},
                                      "B1": {"error": {"kind": "cancelled"}}}})
    doc = plate.document()
    summary = doc["assistant_summary"]
    assert summary["requests"] == summary["outside"] == 3
    assert summary["outside_providers"] == {"codex_cli": 3}
    assert summary["text"] in report.build(doc, small_analysis())
    data = workbook.build(doc, small_analysis())
    assert summary["text"] == dict(load_workbook(io.BytesIO(data))["Read me"].values)["Assistant"]


def test_unrecorded_location_cannot_justify_a_local_claim(plate):
    ask(plate, "network")
    plate.append_assistant({"task": "chat", "provider": "unknown", "location": "unclassified"})
    html = build_export(plate, "report.html")[0].decode()
    assert "All requests stayed" not in html
    assert "destination" in html and "conversation" in html


def test_export_while_waiting_for_a_reply_counts_each_send_once(plate):
    snapshots = []

    class WaitingProvider(ScriptedProvider):
        def _complete(self, messages, schema, options):
            options.on_request(self.location())
            snapshots.append(plate.document())
            return super()._complete(messages, schema, options)

    model = WaitingProvider(["bad answer", answer()], location="outside")
    tasks.run(plate, "dilutions", {}, model, {})
    snapshots.append(plate.document())
    assert [s["assistant_summary"]["outside"] for s in snapshots] == [1, 2, 2]
    assert [len(s["assistant"]) for s in snapshots] == [1, 1, 1]
    assert [s["assistant"][0]["valid"] for s in snapshots] == [False, False, True]
    assert "1 request to a provider outside" in report.build(snapshots[0], small_analysis())


def test_no_model_consultation_when_no_request_was_sent(plate):
    plate.append_assistant({"task": "gates_plate", "provider": "openrouter", "location": "outside",
                            "request_locations": [], "parts": {"sheet": {"error": {"kind": "cancelled"}}}})
    html = build_export(plate, "report.html")[0].decode()
    assert "No model requests were recorded" in html
    assert "was consulted" not in html and "All requests stayed" not in html


def test_report_vocabulary_matches_record_writers():
    from legendplex_analyzer.assistant.providers import PROVIDERS
    from legendplex_analyzer.assistant.usage import PROVIDER_NAMES
    from legendplex_analyzer.engine import quant, review

    assert set(report.TASK_WORDS) == set(tasks.TASKS)
    assert set(PROVIDER_NAMES) == {p.name for p in PROVIDERS.values()} == set(PROVIDERS)
    assert set(workbook.STATUS) == set(quant.STATUSES)
    assert set(workbook.NUMERIC_STATUSES) == set(quant.NUMERIC)
    assert set(workbook.SEVERITY) == set(report.SEV) == set(review.SEV_ORDER)
