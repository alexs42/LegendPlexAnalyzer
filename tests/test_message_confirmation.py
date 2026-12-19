"""Only the operator's latest readings or a matching Keep may reach the engine."""
from copy import deepcopy
import random
import string

import pytest

from legendplex_analyzer.assistant import tasks
from test_assistant_chat import Plate, Scripted, _ask, _reply, _wells_entry, _panel_entry


def pending(h):
    return tasks.bundle_of(tasks.conversation(h.id), h.state()["session"], handle=h)


def saved(h):
    return tasks.CH.proposed_values([ed for call in h.applied for ed in call["edits"]])


def decide(h, b, **choice):
    return tasks.apply_bundle(h, tasks.conversation(h.id), b["id"], **choice)


def keep_earlier(h):
    b = pending(h)
    assert b["keep_question"]
    return decide(h, b, keep=[item["id"] for item in b["earlier"]])


def mixed():
    h = Plate()
    p = Scripted([_reply("OK", [_wells_entry(["A3", "A4"], dilution=8)]),
                  _reply("OK", [_wells_entry(["A5"], matrix="serum")])])
    _ask(h, p, "A3 and A4 are diluted 1:8.", new=True)
    b = _ask(h, p, "A5 is serum.")["bundle"]
    return h, b


def test_keep_is_bound_to_the_question_values_and_revision():
    h, b = mixed()
    assert [x["source_message"] for x in b["earlier"]] == [1, 1]
    ids = [x["id"] for x in b["earlier"]]
    with pytest.raises(ValueError):
        decide(h, b, keep=ids)
    decide(h, b)
    assert saved(h) == {"well:A5:matrix": "serum"}
    q = pending(h)
    assert q["keep_question"]
    for kwargs in ({}, {"keep": ["absent"]}, {"keep": ids, "corrections": {"F1": {"dilution": 42}}}):
        with pytest.raises(ValueError):
            decide(h, q, **kwargs)
    decide(h, q, remove=ids[:1])
    with pytest.raises(ValueError):
        decide(h, q, keep=ids)
    stale = dict(message="yes", shown_bundle=q["id"], shown_rev=h.state()["rev"])
    tasks.run(h, "chat", stale, Scripted([_reply("OK", apply_pending=True)]), {})
    assert saved(h) == {"well:A5:matrix": "serum"}
    fresh = pending(h)
    assert len(fresh["earlier"]) == 1 and not fresh["keep_question"]
    tasks.run(h, "chat", dict(message="yes", shown_bundle=fresh["id"], shown_rev=h.state()["rev"]),
              Scripted([_reply("OK", apply_pending=True)]), {})
    assert saved(h) == {"well:A5:matrix": "serum"}
    fresh = pending(h)
    h._s["rev"] += 1
    with pytest.raises(ValueError):
        decide(h, fresh, keep=ids[1:])


def test_typed_keep_requires_an_uninterrupted_question():
    for intervening in (None, "no", "Check the channels."):
        h, b = mixed()
        decide(h, b)
        q = pending(h)
        if intervening:
            _ask(h, Scripted([_reply("OK")]), intervening)
        tasks.run(h, "chat", dict(message="yes", shown_bundle=q["id"], shown_rev=h.state()["rev"]),
                  Scripted([_reply("Keep these 2 values?", [_wells_entry(["A3"], dilution=99)], True)]), {})
        assert ("well:A3:dilution" in saved(h)) == (not intervening)
        if not intervening:
            assert saved(h)["well:A3:dilution"] == saved(h)["well:A4:dilution"] == 8
            assert "confirmed by the operator after a later message" in h.applied[-1]["reason"]


def test_an_older_top_cannot_travel_inside_a_renamed_panel():
    h = Plate()
    h._s["session"]["panel"] = dict(name="Kit", unit="pg/mL", standards=dict(levels=8, step=4),
                                    beads=[dict(id="B4", size="B", analyte="IL-6", top=200)])
    entry = _panel_entry([("B4", "IL-6", "8600")])
    p = Scripted([_reply("OK", [entry]), _reply("OK", [_panel_entry([], [("name", "Pine")])])])
    _ask(h, p, "IL-6 on B4 top 8600 pg/mL.", new=True)
    b = _ask(h, p, "Rename the panel Pine.")["bundle"]
    decide(h, b)
    assert saved(h)["bead:B4:top"] == 200 and saved(h)["panel:name"] == "Pine"
    keep_earlier(h)
    assert saved(h)["bead:B4:top"] == 8600


def test_removing_the_bead_code_preserves_the_decisions_and_sources_of_the_other_fields():
    h = Plate()
    panel = _panel_entry([("B4", "IL-6", "8600")])
    p = Scripted([_reply("OK", [panel]), _reply("OK", [_wells_entry(["A3"], dilution=4)])])
    _ask(h, p, "IL-6 on B4 top 8600 pg/mL.", new=True)
    b = _ask(h, p, "A3 diluted 1:4.")["bundle"]
    decide(h, b)
    q = pending(h)
    ids = {row["key"]: row["id"] for row in q["earlier"]}
    decide(h, q, keep=[ids["bead:B4:top"]])
    assert saved(h) == {"well:A3:dilution": 4}
    decide(h, pending(h), remove=[ids["bead:B4:id"]])
    rows = pending(h)["earlier"]
    assert {row["source_message"] for row in rows} == {1}
    assert {row["key"] for row in rows} == {"panel:unit", "panel:name", "panel:levels", "panel:step",
                                             "bead:IL-6:analyte"}
    keep_earlier(h)
    assert saved(h)["bead:IL-6:top"] == 8600
    assert "bead:B4:id" not in saved(h)


def test_form_corrections_do_not_promote_values_and_matrix_quotes_are_delimiters():
    h, b = mixed()
    updates = {e["id"]: ({"matrix": '"filtered fluid"'} if "matrix" in e["values"]
                          else {"by_well": {"A3": {"dilution": 12}}}) for e in b["entries"]}
    decide(h, b, corrections=updates)
    assert saved(h) == {"well:A5:matrix": "filtered fluid"}
    q = pending(h)
    assert [(x["well"], x["value"], x["source_message"]) for x in q["earlier"]] == [
        ("A3", 12, 1), ("A4", 8, 1)]
    decide(h, q, keep=[q["earlier"][0]["id"]])
    assert saved(h)["well:A3:dilution"] == 12
    assert "well:A4:dilution" not in saved(h)


def test_repeated_value_needs_an_independent_reading_for_that_well():
    h = Plate()
    proposal = _wells_entry(["A3", "A4"], dilution=8)
    p = Scripted([_reply("OK", [proposal]), _reply("OK", [proposal])])
    _ask(h, p, "A3 and A4 are diluted 1:8.", new=True)
    b = _ask(h, p, "A3 is diluted 1:8.")["bundle"]
    assert [(x["well"], x["source_message"]) for x in b["earlier"]] == [("A4", 1)]
    decide(h, b)
    assert saved(h) == {"well:A3:dilution": 8}


@pytest.mark.parametrize("word", "column alone field log both that it too other same".split())
def test_non_values_and_quoted_matrices(word):
    for field in ("name", "group", "matrix"):
        row = _wells_entry(["A3"], **{field: word})
        h = Plate()
        a = _ask(h, Scripted([_reply("OK", [row])]), f"A3 {field} is {word}.", new=True)
        assert not a["bundle"]
    for quoted in (True, False):
        row = _wells_entry(["A3"], matrix="filtered fluid")
        literal = '"filtered fluid"' if quoted else 'filtered fluid'
        a = _ask(Plate(), Scripted([_reply("OK", [row])]), f"A3 matrix is {literal}.", new=True)
        assert bool(a["bundle"]) == quoted


@pytest.mark.parametrize("length", range(2, 7))
def test_generated_conversations(length):
    """5,000 histories. Compute the oracle from the generated input, independently of source badges."""
    rng = random.Random(13579 + length)
    wells = ["A3", "A4", "A5", "B3"]
    alphabet = string.ascii_letters + string.punctuation + " \t\nΩ💡漢"
    checked = 0
    for case in range(1000):
        h = Plate()
        h._s["session"]["source"]["files"] = [dict(well=w) for w in wells]
        assignments = []
        messages = []
        proposals = []
        for i in range(length):
            def noise():
                return "".join(rng.choices(alphabet, k=rng.randrange(1, 70)))
            w = wells[i % len(wells)]
            v = rng.randrange(10000, 99999) * 10 + i
            spoken = _wells_entry([w], dilution=v)
            if not i or rng.randrange(3) == 0:
                message = f"{w} diluted 1:{v}."
                assignments.append((f"well:{w}:dilution", v, i))
                proposals.append(spoken)
            else:
                message = rng.choice([noise(), "Check the channels. " + noise(), "The other plasma wells too.",
                                      "One quarter strength, not one eighth.", "Group " + noise(), "A5 " + noise()])
            messages.append(message)
            replay = rng.choice(proposals)
            fake = _wells_entry(rng.sample(wells, rng.randint(1, 4)), dilution=rng.choice([noise(), v]))
            fill = rng.choice([[], [replay], [fake], [spoken], [replay, fake], proposals[:]])
            if not i:
                fill = [spoken]
            reply = _reply("Review " + noise(), fill, bool(rng.getrandbits(1)))
            if i and rng.randrange(5) == 0:
                reply = rng.choice([{}, noise(), {"fill": 7, "apply_pending": True},
                                    {"answer": noise(), "sources": {w: i + 1}, "keep": True}])
            tasks.run(h, "chat", dict(message=message, new_conversation=not i, view={"step": "plate"}),
                      Scripted([reply, {}]), {})
            assert not h.applied
        b = pending(h)
        if not b:
            continue
        original = deepcopy(tasks.conversation(h.id))
        # Evaluate both acceptance paths from exactly the same history.
        for words in (True, False):
            candidate = deepcopy(h)
            conv = tasks.CONVERSATIONS[h.id] = deepcopy(original)
            if words:
                tasks.remember(conv, "chat", dict(message="Apply them all.", shown_bundle=b["id"], shown_rev=1),
                               {"answer": {"text": "", "fill": [], "apply_pending": True}}, candidate)
            else:
                decide(candidate, b)
            actual = saved(candidate)
            for k, value, turn in assignments:
                if turn < length - 1:
                    assert actual.get(k) != value, (messages, k, value, actual)
            q = pending(candidate)
            if not q:
                continue
            assert q["keep_question"]
            chosen = rng.choice(q["earlier"])
            checked += 1
            decide(candidate, q, keep=[chosen["id"]])
            assert saved(candidate) == {**actual, chosen["key"]: chosen["value"]}
            assert "confirmed by the operator after a later message" in candidate.applied[-1]["reason"]
    assert checked >= 100
