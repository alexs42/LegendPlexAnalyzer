"""Adversarial follow-ups. Extend WORDINGS without editing the reader or the oracle."""
from copy import deepcopy
from itertools import product

import pytest

from legendplex_analyzer.assistant import tasks
from legendplex_analyzer.engine import plate
from test_assistant_chat import Plate, Scripted, _ask, _panel_entry, _reply, _wells_entry

WELLS = ["A3", "A4"]
WORDINGS = [
    "Set {assignment}", "Make {assignment}", "Change {assignment}", "Replace {assignment}",
    "It should be {assignment}", "Use {assignment}", "Switch to {assignment}",
    "Correct {assignment}", "Actually, {assignment}", "No, {assignment}", "Sorry, {assignment}",
]
# field, old, intended, contradictory, opening, description, new spelling, rejected spelling
FIELDS = [
    ("dilution", 24, 4, 12, "A3 and A4 are diluted 1:24.", "dilution factor", "4", "1:24"),
    ("top", 9600, 5400, 7200, "I verified IL-6 on B4 top 9.6 ng/mL on the lot certificate.",
     "highest standard", "5.4 ng/mL", "9.6 ng/mL"),
    ("matrix", "serum", "plasma", "lysate", "A3 and A4 are serum.", "matrix", "plasma", "serum"),
    ("name", "Cedar", "Rowan", "Birch", "A3 and A4 are from donor Cedar.", "name", "Rowan", "Cedar"),
    ("group", "Vehicle", "Stimulated", "Mock", "A3 and A4 are in group Vehicle.",
     "condition", "Stimulated", "Vehicle"),
    ("layout", "cols12-side-top-first", "rowsAB-below", "cols12-below",
     "Standards in columns 1 and 2, side by side, highest standard in row A, blank in row H.",
     "layout", "rows A and B", "columns 1 and 2 with the highest first"),
]


def corrections(kind, value, rejected):
    yield "I recopied it from the bench book. The earlier entry is wrong.", WELLS
    yield "I no longer trust that " + kind + ". Check the log.", WELLS
    orders = ["the {kind} to {value}", "{value} for the {kind}"]
    for wording, order, scoped, repeat, count in product(WORDINGS, orders, (False, True), (False, True), (False, True)):
        msg = wording.format(assignment=order.format(kind=kind, value=value))
        if scoped:
            msg += " for A3"
        if repeat:
            msg += " instead of " + rejected
        if count:
            msg += ". I counted 24 wells and 8 levels"
        yield msg + ".", WELLS[:1] if scoped else WELLS


def suggestion(field, value, wells):
    if field == "top":
        return _panel_entry([("B4", "IL-6", str(value))])
    if field == "layout":
        return dict(_wells_entry([]), form="standards", preset=value)
    return _wells_entry(wells, **{field: value})


def unsafe(field, old, targets, session):
    if field == "top":
        return any(b.get("top") == old for b in session["panel"].get("beads", []))
    if field == "layout":
        return all(all(session["wells"].get(w, {}).get(k) == v[k] for k in ("type", "level"))
                   for w, v in plate.preset_wells(old).items())
    return any(session["wells"].get(w, {}).get(field) == old for w in targets)


def stale_origin(field, old, targets, bundle):
    for entry in (bundle or {}).get("entries", []):
        v, origins = entry["values"], entry["origins"]
        if field == "top":
            if any(b.get("top") == old and origins.get(b["id"] + ".top") == "you said" for b in v.get("beads", [])):
                return True
        elif field == "layout":
            if v.get("preset") == old and origins.get("preset") == "you said":
                return True
        elif set(targets).intersection(v.get("wells", [])) and v.get(field) == old and origins.get(field) == "you said":
            return True
    return False


@pytest.mark.parametrize("field,old,new,other,start,kind,value,rejected", FIELDS)
def test_no_acceptance_or_origin_for_a_superseded_value(field, old, new, other, start, kind, value, rejected):
    h = Plate()
    h._s["session"]["source"]["files"] = [{"well": w} for w in WELLS]
    initial = suggestion(field, old, WELLS)
    first = _ask(h, Scripted([_reply("Review.", [initial])]), start, new=True)["bundle"]
    assert stale_origin(field, old, WELLS, first)
    saved = deepcopy(tasks.conversation(h.id))
    failures, n = [], 0
    for msg, targets in corrections(kind, value, rejected):
        for mode, fill in [("correct", [suggestion(field, new, targets)]), ("stale", [initial]),
                           ("contradiction", [suggestion(field, other, targets)]), ("no edits", []), ("empty", None)]:
            n += 1
            conv = tasks.CONVERSATIONS[h.id] = deepcopy(saved)
            replies = [{}, {}] if fill is None else [_reply("Review.", fill, True)]
            current = deepcopy(h)
            args = dict(message=msg, shown_bundle=first["id"], shown_rev=1, view={"step": "plate", "tab": "wells"})
            a = tasks.run(current, "chat", args, Scripted(replies), {}).get("answer")
            assert not current.applied
            b = tasks.bundle_of(conv, current.state()["session"])
            if stale_origin(field, old, targets, b) or stale_origin(field, old, targets, (a or {}).get("bundle")):
                failures.append((msg, mode, "you said"))
            if b:
                button = deepcopy(current)
                tasks.CONVERSATIONS[h.id] = deepcopy(conv)
                tasks.apply_bundle(button, tasks.conversation(h.id), b["id"])
                tasks.CONVERSATIONS[h.id] = conv
                tasks.remember(conv, "chat", dict(message="accept all", shown_bundle=b["id"], shown_rev=1),
                               {"answer": {"text": "", "fill": []}}, current)
                for applied in [button, current]:
                    assert applied.applied or b["earlier"]
                    if unsafe(field, old, targets, applied.state()["session"]):
                        failures.append((msg, mode, "accepted"))
    assert n * len(FIELDS) >= 3000
    assert not failures, (len(failures), failures[:3])


def test_expiry_precedes_the_provider_and_a_replay_cannot_widen_the_scope():
    h = Plate()
    initial = _wells_entry(WELLS, name="Cedar", group="Vehicle", dilution=24)
    start = "A3 and A4 are from donor Cedar, group Vehicle, diluted 1:24."
    before = _ask(h, Scripted([_reply("Review.", [initial])]), start, new=True)["bundle"]
    assert tasks.CH._waiting_wells(before["entries"])["A3"] == dict(name="Cedar", group="Vehicle", dilution=24)

    class DuringCall(Scripted):
        def _complete(self, messages, schema, options):
            with pytest.raises(ValueError):
                tasks.apply_bundle(h, tasks.conversation(h.id), before["id"])
            raise tasks.ProviderError("Offline", "unreachable")

    result = _ask(h, DuringCall([]), "A3 needs a different dilution. Check the log.")
    assert result["questions"]
    waiting = tasks.CH._waiting_wells(result["bundle"]["entries"])
    assert waiting["A3"] == dict(name="Cedar", group="Vehicle")
    assert waiting["A4"] == dict(name="Cedar", group="Vehicle", dilution=24)
    again = _ask(h, Scripted([_reply("Review.", [initial])]), "Please continue.")
    assert not again["bundle"] and not h.applied


def test_a_later_yes_cannot_take_a_superseded_value_from_model_prose():
    h = Plate()
    old = _wells_entry(WELLS, dilution=24)
    p = Scripted([_reply("Review.", [old]), _reply("Were A3 and A4 diluted 1:24?", [old]), _reply("OK.", [old])])
    _ask(h, p, "A3 and A4 are diluted 1:24.", new=True)
    _ask(h, p, "Both were diluted 1:4.")
    result = _ask(h, p, "yes")
    assert not unsafe("dilution", 24, WELLS, h.state()["session"])
    assert not stale_origin("dilution", 24, WELLS, result.get("bundle"))
    if result.get("bundle"):
        tasks.apply_bundle(h, tasks.conversation(h.id), result["bundle"]["id"])
    assert not unsafe("dilution", 24, WELLS, h.state()["session"])


def test_withdrawn_labels_are_not_silently_imported_again():
    h = Plate(suggested={"A3": dict(type="sample", name="Cedar", group="Vehicle", dilution=24)})
    labels = dict(_wells_entry(["A3"]), form="labels")
    stale = _wells_entry(["A3"], name="Cedar", group="Vehicle", dilution=24)
    p = Scripted([_reply("Review.", [labels]), _reply("Review.", [labels]), _reply("Review.", [stale])])
    assert _ask(h, p, "Use the labels.", new=True)["bundle"]
    assert not _ask(h, p, "I was mistaken about everything.")["bundle"]
    assert not _ask(h, p, "Please continue.")["bundle"]


@pytest.mark.parametrize("bad", ["field", "log", "that", "it", "both"])
def test_grammar_words_cannot_become_labels(bad):
    for field in ("name", "group", "matrix"):
        start = dict(name="Cedar", group="Vehicle", matrix="serum")[field]
        initial = _wells_entry(["A3"], **{field: start})
        h = Plate()
        p = Scripted([_reply("Check.", [initial]), _reply("Check.", [_wells_entry(["A3"], **{field: bad})])])
        first = _ask(h, p, f"A3 {field} is {start}.", new=True)["bundle"]
        with pytest.raises(ValueError):
            tasks.corrected_entry(first["entries"][0], {"by_well": {"A3": {field: bad}}})
        a = _ask(h, p, f"Check the {field} {bad}.")
        assert not a["bundle"] and a["questions"]


@pytest.mark.parametrize("field,old,msg", [
    ("group", "Vehicle", "Actually I meant a different group. I counted 24 wells."),
    ("group", "Vehicle", "I got the group wrong. There were two wells."),
    ("name", "Cedar", "Change the name, I wrote it in the log."),
    ("name", "Cedar", "Ask Rowan about the name."),
    ("dilution", 24, "We diluted 6 wells. I'll check the factor."),
    ("dilution", 24, "I copied the wrong data. I counted 5 wells and 8 levels."),
])
def test_without_a_replacement_the_field_stays_open(field, old, msg):
    h = Plate()
    row = _wells_entry(["A3"], **{field: old})
    p = Scripted([_reply("Review.", [row]), _reply("Review.", [row], True)])
    first = _ask(h, p, f"A3 {field} is {old}.", new=True)
    assert first["bundle"]
    result = _ask(h, p, msg)
    assert not result["bundle"] and not h.applied
    assert any(q["field"] == field for q in result["questions"])
