"""Exercise real chat, decisions and engine writes. The oracle uses the input, never the source badges."""
import csv
import io
import json
import random
import string
from copy import deepcopy
from types import SimpleNamespace

import pytest

from legendplex_analyzer.assistant import tasks
from legendplex_analyzer.assistant.providers.base import Reply
from legendplex_analyzer.engine import session
from test_assistant_chat import Plate, Scripted, _panel_entry, _reply, _wells_entry
from test_message_confirmation import decide, keep_earlier, pending, saved


class HistoryPlate(Plate):
    def __init__(self, state=None):
        super().__init__()
        if state is None:
            state = session.new_state("Test", dict(files=[dict(well=w) for w in ("A3", "A4", "A5")]))
            state = session.apply(state, dict(type="set_wells", wells={
                w: dict(type="sample", name=w, dilution=3) for w in ("A3", "A4", "A5")}))
        self.history = session.History(state)
        tasks.conversation(self.id, reset=True)

    def state(self):
        return self.history.state

    def apply(self, edits, **args):
        state = self.state()
        for edit in edits:
            state = session.apply(state, edit, **args)
        self.applied.append(dict(edits=edits, **args))
        return {"state": self.history.push(state)}


def say(h, message, *fill, **kwargs):
    shown = dict(shown_bundle=(pending(h) or {}).get("id"), shown_rev=h.state()["rev"])
    return tasks.run(h, "chat", dict(shown, message=message, **kwargs), Scripted([_reply("Review.", fill)]), {})["answer"]


class Empty(Scripted):
    def _complete(self, messages, schema, options):
        return Reply(json=None, text="", usage={}, seconds=0, model="empty", thinking="off")


COUNT = " I counted 1,000 events. Volumes were 0,5 mL and 0.5 mL."


@pytest.mark.parametrize("agreement", [False, True])
def test_old_option_is_void_even_when_the_reply_repeats_the_old_value(agreement):
    h = HistoryPlate()
    stale = _wells_entry(["A3", "A4"], dilution=10)
    q, = say(h, "A3 and A4 diluted 1:10." + COUNT, stale)["questions"]
    say(h, "Correction. A3 and A4 diluted 1:5.", _wells_entry(["A3", "A4"], dilution=5))
    before = deepcopy(pending(h))
    say(h, "1000", stale, answering=q["text"])
    assert pending(h) == before and not h.applied
    if agreement:
        say(h, "Yes.")
    else:
        decide(h, pending(h))
    assert saved(h) == {"well:A3:dilution": 5, "well:A4:dilution": 5}


def test_answer_to_a_current_count_question_does_not_reissue_a_dilution():
    h = HistoryPlate()
    row = _wells_entry(["A3"], dilution=10)
    q, = say(h, "A3 diluted 1:10." + COUNT, row)["questions"]
    a = say(h, "1000", row, answering=q["text"])
    assert not a["fill"]
    assert [(x["key"], x["source_message"]) for x in pending(h)["earlier"]] == [("well:A3:dilution", 1)]
    decide(h, pending(h))
    assert not h.applied
    keep_earlier(h)
    assert saved(h) == {"well:A3:dilution": 10}


def test_repeated_question_text_does_not_reactivate_a_click_or_a_typed_reply_from_an_old_tab():
    h = HistoryPlate()
    q1, = say(h, "A3 diluted 1:10." + COUNT, _wells_entry(["A3"], dilution=10))["questions"]
    q2, = say(h, "A4 diluted 1:5." + COUNT, _wells_entry(["A4"], dilution=5))["questions"]
    assert q1["text"] == q2["text"] and q1.get("id") != q2.get("id")
    before = deepcopy(pending(h))
    for extra in (dict(answering=q1["id"]), dict(shown_question=q1["id"]), dict(answering=q1["text"])):
        say(h, "1000", **extra)
        assert pending(h) == before
    say(h, "1000", answering=q2["id"])
    assert len(pending(h)["earlier"]) == 2


def test_reloading_offers_only_the_last_questions():
    from legendplex_analyzer.assistant import routes

    h = HistoryPlate()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(sessions={h.id: h})))
    say(h, "A3 diluted 1:10." + COUNT, _wells_entry(["A3"], dilution=10))
    assert routes.get_conversation(h.id, request)["exchanges"][-1]["questions"]
    say(h, "A3 diluted 1:2.", _wells_entry(["A3"], dilution=2))
    first, last = routes.get_conversation(h.id, request)["exchanges"]
    assert not first["questions"] and not last["questions"]


def test_answer_changes_only_the_asked_well_even_with_other_waiting_dilutions():
    h = HistoryPlate()
    first = _reply("Review.", [_wells_entry(["A3", "A4"], dilution=10)])
    first["questions"] = [dict(text="How was A3 diluted?", options=["1:5", "1:10"])]
    q, = tasks.run(h, "chat", dict(message="A3 and A4 diluted 1:10."), Scripted([first]), {})["answer"]["questions"]
    say(h, "1:5", _wells_entry(["A4"], dilution=5), answering=q["text"])
    b = pending(h)
    assert [(x["well"], x["value"], x["source_message"]) for x in b["earlier"]] == [("A4", 10, 1)]
    assert [(x["well"], x["value"], x["source_message"]) for x in b["latest"]] == [("A3", 5, 2)]
    decide(h, b)
    assert saved(h) == {"well:A3:dilution": 5}


def test_typed_dilution_answers_only_the_dilution_question_alongside_a_count():
    h = HistoryPlate()
    reply = _reply("Review.", [_wells_entry(["A3"], dilution=10)])
    reply["questions"] = [dict(text="How was A5 diluted?", options=["1:2", "1:8"])]
    a = tasks.run(h, "chat", dict(message="A3 diluted 1:10." + COUNT), Scripted([reply]), {})["answer"]
    assert len(a["questions"]) == 2
    b = say(h, "1:5", _wells_entry(["A3"], dilution=5))["bundle"]
    assert [(x["well"], x["value"], x["source_message"]) for x in b["earlier"]] == [("A3", 10, 1)]
    decide(h, b)
    assert saved(h) == {"well:A5:dilution": 5}


def test_current_option_has_its_own_source_even_without_a_model_answer_or_waiting_entries():
    h = HistoryPlate()
    reply = _reply("Review.")
    reply["questions"] = [dict(text="How was A5 diluted?", options=["1:2", "1:8"])]
    a = tasks.run(h, "chat", dict(message="Check this plate."), Scripted([reply]), {})["answer"]
    q, = a["questions"]
    assert not pending(h)
    tasks.run(h, "chat", dict(message="1:8", answering=q.get("id", q["text"])), Empty([]), {})
    b = pending(h)
    entry, = b["entries"]
    assert entry["sources"] == {"well:A5:dilution": 2} and not h.applied
    decide(h, b)
    assert saved(h) == {"well:A5:dilution": 8}


def test_mentioning_a_ratio_in_a_correction_does_not_renew_the_other_well():
    h = HistoryPlate()
    say(h, "I have the dilution for A3 and A4 as 1:8.", _wells_entry(["A3", "A4"], dilution=8))
    say(h, "That 1:8 refers to a different plate. Use 1 in 4 for A3 only.", _wells_entry(["A3"], dilution=4))
    decide(h, pending(h))
    assert "well:A4:dilution" not in saved(h)
    assert [(x["well"], x["source_message"]) for x in pending(h)["earlier"]] == [("A4", 1)]


def test_rereading_a_displaced_value_uses_its_last_real_source_even_after_removal():
    h = HistoryPlate()
    row = _wells_entry(["A3"], dilution=8)
    say(h, "A3 diluted 1:8.", row)
    repeat = say(h, "A3 diluted 1:8.", row)["bundle"]["entries"][0]
    old = deepcopy(repeat)
    say(h, "A3 diluted 1:5.", _wells_entry(["A3"], dilution=5))
    say(h, "Check the channels.")
    conv = tasks.conversation(h.id)
    tasks.dismiss(conv)
    # Reintroduce a checked row as a retry would, with no copy among the waiting entries.
    tasks.remember(conv, "chat", dict(message="Check the channels.", pending=[]),
                   {"answer": dict(text="", fill=[old])}, h)
    assert [(x["value"], x["source_message"]) for x in pending(h)["earlier"]] == [(8, 2)]
    decide(h, pending(h))
    assert not h.applied


@pytest.mark.parametrize("forgery", ["current", "missing", "different value", "different well", "later message", "undo"])
def test_direct_commit_refuses_forged_sources_and_keep(forgery):
    h = HistoryPlate()
    say(h, "A3 and A4 diluted 1:10.", _wells_entry(["A3", "A4"], dilution=10))
    say(h, "Check the reporter channel.")
    conv = tasks.conversation(h.id)
    decide(h, pending(h))
    b = pending(h)
    assert b["keep_question"] and not h.applied
    first, second = b["earlier"]
    entry = conv["pending"][first["entry"]]
    kw = {"keep": [first["id"]]}
    if forgery in ("current", "missing", "different well"):
        # The old selection logic trusts the deferred panel flag even on a well.
        if forgery == "current":
            entry["sources"][first["key"]] = entry["source_message"] = conv["current"]
        else:
            entry["decided"] = [first["key"]]
        conv.pop("keep_question")
        kw = {}
        if forgery == "different well":
            entry["sources"][second["key"]] = conv["current"]
    elif forgery == "different value":
        entry["edits"][0]["wells"][first["well"]]["dilution"] = 50
        conv["keep_question"]["items"][0]["value"] = 50
    elif forgery == "later message":
        question = deepcopy(conv["keep_question"])
        say(h, "Check the classification channel.")
        question["bundle"] = tasks.bundle_id_of(conv)
        conv["keep_question"] = question
    else:
        h.history.push(session.apply(h.state(), dict(type="set_meta", name="Edited")))
        h.history.undo()
    with pytest.raises(ValueError):
        tasks._apply_bundle(h, conv, tasks.bundle_id_of(conv), **kw)
    assert not h.applied


def test_deferred_panel_flags_cannot_substitute_for_a_keep_at_commit():
    h = HistoryPlate()
    say(h, "IL-6 on B4 top 7800 pg/mL.", _panel_entry([("B4", "IL-6", "7800")]))
    say(h, "Check the channels.")
    conv = tasks.conversation(h.id)
    panel, = conv["pending"].values()
    panel["decided"] = list(panel["sources"])
    with pytest.raises(ValueError):
        tasks._apply_bundle(h, conv, tasks.bundle_id_of(conv))
    assert not h.applied


def test_layout_cannot_replace_a_confirmed_top_even_with_a_matching_model_guess():
    h = HistoryPlate()
    say(h, "IL-6 on B4 top 7800 pg/mL verified against the lot certificate.", _panel_entry([("B4", "IL-6", "7800")]))
    say(h, "Standards in columns 1 and 2 side by side. Top standard in row A and blank in row H.",
        _panel_entry([("B4", "IL-6", "2")]))
    b = pending(h)
    assert [(r["value"], r["source_message"]) for r in b["earlier"] if r["field"] == "top"] == [(7800, 1)]
    decide(h, b)
    keep_earlier(h)
    panel = h.state()["session"]["panel"]
    assert panel["beads"][0]["top"] == 7800 and panel["top_confirmed"]


def test_only_a_direct_top_answer_can_omit_the_unit():
    h = HistoryPlate()
    a = say(h, "IL-6 on B4 top 2500", _panel_entry([("B4", "IL-6", "2500")]))
    assert a["fill"][0]["values"]["beads"][0]["top"] is None
    assert a["questions"][0]["field"] == "top"
    b = say(h, "2500")["bundle"]
    assert [(r["key"], r["value"], r["source_message"]) for r in b["latest"]] == [("bead:B4:top", 2500, 2)]


def test_dilution_before_sample_assignment_is_visible_and_exported_for_that_well(tmp_path):
    from legendplex_analyzer.engine import analysis, importer, plate, simulate
    from legendplex_analyzer.export.workbook import results_csv

    design = dict(simulate.SINGLE_DESIGN, donors=["Oak"], groups=["Rest"], dilutions=[5],
                  concentrations={"IL-6": {"Rest": 1200}}, donor_sd_log10=.04)
    simulate.make_plate(design, "lin22", 83613, [], folder=tmp_path)
    initial, provider = importer.open_folder(tmp_path)
    engine = analysis.Engine(provider, n_boot=100, strict=True)
    h = HistoryPlate(session.apply(initial, dict(type="set_wells", wells={"A3": None, "A4": None})))
    say(h, "A3 and A4 are samples.", _wells_entry(["A3", "A4"], type="sample"))
    say(h, "A3 diluted 1:5.", _wells_entry(["A3"], dilution=5))
    decide(h, pending(h))
    wells = h.state()["session"]["wells"]
    assert wells.get("A3", {}).get("dilution") == 5 and wells["A3"]["type"] == "empty"
    keep_earlier(h)
    wells = h.state()["session"]["wells"]
    assert "1:5" in plate.well_label(wells["A3"]) and not wells["A4"]["dilution"]
    result = engine.compute(h.state())
    rows = {r["well"]: r for r in csv.DictReader(io.StringIO(results_csv(h.state(), result)))}
    for w, factor in [("A3", 5), ("A4", 1)]:
        assert float(rows[w]["dilution"] or 1) == factor
        assert float(rows[w]["adjusted"]) == pytest.approx(factor * float(rows[w]["in_well"]))


@pytest.mark.parametrize("length", range(2, 8))
def test_generated_histories(length):
    """5,400 seeded histories. Check the actual edits at every save, including intermediate saves."""
    rng = random.Random(642104 + length)
    # Include directed prefixes for rare paths, then choose freely among the actions available.
    paths = [
        ("correct", "click", "accept"), ("correct", "typed answer", "yes"),
        ("unrelated", "accept", "keep"), ("matrix", "accept", "remove"),
        ("tab", "correct", "tab", "click", "yes"), ("correct", "reload", "click", "accept"),
        ("matrix", "accept", "undo", "redo", "keep"), ("matrix", "accept", "yes"),
        ("repeat", "accept"), ("click", "yes"), ("correct", "tab", "typed answer", "accept"),
        ("unrelated", "yes", "keep"), ("random", "accept"), ("matrix", "yes", "remove"),
    ]
    modes = ["correct", "stale", "contradictory", "no edits", "empty"]
    exercised = set()
    writes = 0
    for case in range(900):
        h = HistoryPlate()
        initial = rng.randrange(30, 99000)
        stale = _wells_entry(["A3"], dilution=initial)
        choices = []
        current_questions = []
        latest = {}
        trace = []
        tab = 0

        def snapshot():
            # Two independent page copies, including the revision and exact Keep list.
            return json.loads(json.dumps([pending(h), h.state()["rev"], current_questions]))

        pages = [snapshot(), snapshot()]
        prefix = paths[case % len(paths)] if case % 3 else ()
        for step in range(length):
            before = len(h.applied)
            b, rev, shown = pages[tab]
            active, now, questions = snapshot()
            available = ["correct", "repeat", "unrelated", "random", "matrix", "reload", "tab", "yes"]
            if choices:
                available.extend(["click", "typed answer"])
            if b:
                available.extend(["keep", "remove"] if b["keep_question"] else ["accept", "accept"])
            if h.history.can_undo:
                available.append("undo")
            if h.history.can_redo:
                available.append("redo")
            preferred = prefix[step - 1] if 0 < step <= len(prefix) else None
            action = "start" if not step else preferred if preferred in available else rng.choice(available)
            exercised.add(action)
            trace.append(action)
            allowed = {}
            fresh = b and active and b["id"] == active["id"] and rev == now
            if action == "tab":
                tab = 1 - tab
                if not pages[tab][0]:
                    pages[tab] = snapshot()
            elif action == "reload":
                pages[tab] = snapshot()
            elif action in ("undo", "redo"):
                getattr(h.history, action)()
                pages[tab] = snapshot()
            elif action in ("accept", "keep", "remove"):
                args = {}
                if action != "accept":
                    rows = rng.sample(b["earlier"], rng.randint(1, len(b["earlier"])))
                    args[action] = [r["id"] for r in rows]
                    if action == "keep" and fresh and active["keep_question"]:
                        allowed = {r["key"]: r["value"] for r in rows}
                try:
                    decide(h, b, **args)
                except ValueError:
                    assert not fresh, trace
                pages[tab] = snapshot()
            else:
                mode = rng.choice(modes) if step else "correct"
                exercised.add(mode)
                args = dict(shown_bundle=(b or {}).get("id"), shown_rev=rev)
                # Construct the expected field/value bindings from the generated input alone.
                facts, correct, expired = {}, [], False
                if action == "start":
                    message = f"A3 diluted 1:{initial}." + COUNT
                    facts = {"well:A3:dilution": initial}
                    correct = [stale]
                elif action in ("correct", "repeat"):
                    d = initial if action == "repeat" else rng.randrange(2, 25)
                    message = f"Correction. A3 was diluted 1:{d}."
                    facts = {"well:A3:dilution": d}
                    correct = [_wells_entry(["A3"], dilution=d)]
                elif action == "matrix":
                    matrix = rng.choice(["serum", "plasma", "lysate"])
                    message = f"A4 matrix is {matrix}."
                    facts = {"well:A4:matrix": matrix}
                    correct = [_wells_entry(["A4"], matrix=matrix)]
                elif action in ("click", "typed answer"):
                    issued, q = rng.choice(choices)
                    expired = issued not in [x[0] for x in questions]
                    exercised.add((action, expired))
                    message = rng.choice(q["options"])
                    token = q.get("id", q["text"])
                    args["answering" if action == "click" else "shown_question"] = token
                    if q["field"] == "dilution":
                        wells = q["wells"]
                        if q["text"] == "How was A5 diluted?":
                            assert wells == ["A5"]
                        factor = 1 if message == "1 (undiluted)" else int(message.split(":")[1])
                        facts = {f"well:{w}:dilution": factor for w in wells}
                        correct = [_wells_entry(wells, dilution=factor)]
                elif action == "yes":
                    message = rng.choice(["Yes.", "Apply them all."])
                    if fresh and active["keep_question"] and message == "Yes.":
                        allowed = {r["key"]: r["value"] for r in b["earlier"]}
                elif action == "random":
                    message = "".join(rng.choices(string.ascii_letters + string.digits + string.punctuation +
                                                  " \nΩ漢💡", k=rng.randint(10, 65)))
                    # Noise can contain a real token such as "9X". Read just the
                    # generated text before any reply, with the prior targets.
                    src = tasks.CH.Sources([message], {}, h.state(), pending=(active or {}).get("entries", ()))
                    facts = {f"well:{w}:dilution": fact[0] for w, fact in src.dilutions.items() if w and fact[0]}
                else:
                    message = rng.choice(["Check the reporter channel.", "Which channel is the reporter?"])
                trace[-1] = action, message, mode
                if action != "yes" and not expired:
                    latest = facts
                fill = {"correct": correct, "stale": [stale],
                        "contradictory": [_wells_entry(["A3", "A5"], dilution=99999)]}.get(mode, [])
                reply = _reply("Review.", fill, bool(rng.randrange(2)))
                if action == "start" and rng.randrange(2):
                    reply["questions"] = [dict(text="How was A5 diluted?", options=["1:2", "1:8"])]
                provider = Empty([]) if mode == "empty" else Scripted([reply])
                answer = tasks.run(h, "chat", dict(args, message=message), provider, {})["answer"] or {}
                if not expired:
                    current_questions = [(step, q) for q in answer.get("questions", []) if q["options"]]
                    choices.extend(current_questions)
                pages[tab] = snapshot()
            for call in h.applied[before:]:
                writes += 1
                assert action in ("accept", "yes", "keep"), trace
                for edit in call["edits"]:
                    assert edit["type"] == "set_wells", trace
                    for w, row in edit["wells"].items():
                        for field, value in row.items():
                            key = f"well:{w}:{field}"
                            assert latest.get(key) == value or allowed.get(key) == value, (trace, key, value, latest, allowed)
                            if latest.get(key) != value:
                                assert "confirmed by the operator after a later message" in call["reason"]
                                exercised.add("saved with Keep")
    assert writes > 20
    if length == 7:
        assert set(modes + ["correct", "repeat", "random", "matrix", "unrelated", "tab", "reload", "undo",
                            "redo", "accept", "yes", "remove", "saved with Keep", ("click", True),
                            ("click", False), ("typed answer", True), ("typed answer", False)]) <= exercised
