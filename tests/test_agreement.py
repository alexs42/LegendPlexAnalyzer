"""A model question cannot authorize an edit. Check the writes, independently of the badges."""
from copy import deepcopy
from itertools import product

import pytest

from legendplex_analyzer.assistant import tasks
from legendplex_analyzer.engine import session
from test_assistant_chat import Scripted, _panel_entry, _reply, _wells_entry
from test_interaction_paths import Empty, HistoryPlate
from test_message_confirmation import decide, pending


def turn(h, message, reply, **args):
    shown = dict(shown_bundle=(pending(h) or {}).get("id"), shown_rev=h.state()["rev"])
    model = Empty([]) if reply is None else Scripted([reply])
    return tasks.run(h, "chat", dict(shown, message=message, **args), model, {})["answer"]


FIELDS = {
    "dilution": ("were diluted 1:12", 12),
    "matrix": ("matrix is plasma", "plasma"),
    "name": ("are from donor Willow", "Willow"),
    "type": ("are controls", "control"),
    "level": ("are level 3", 3),
    "group": ("are in group Spring", "Spring"),
    "replicate": ("are replicate 2", 2),
    "set": ("calibration set is Blue", "Blue"),
}
WORDS = ["Yes", "OK!", "Correct.", "that's right", "That’s right", "Sure", "Looks good.", "I agree", "Apply them all."]
MODES = ["correct", "stale", "contradictory", "no edits", "empty"]


def model_reply(mode, field, value):
    if mode == "empty":
        return None
    if field in FIELDS:
        correct = _wells_entry(["A4", "A5"], **{field: value})
    elif field in tasks.CH.CHANNEL_FIELDS:
        correct = dict(_wells_entry([], **{field: "FL1"}), form="channels")
    elif field in ("operator", "session name", "session notes"):
        correct = dict(_wells_entry([], **{field.split()[-1]: "Elm"}), form="session")
    elif field == "standard layout":
        correct = dict(_wells_entry([]), form="standards", preset="cols12-side-blank-top")
    elif field == "file labels":
        correct = dict(_wells_entry(["A4", "A5"]), form="labels")
    else:
        correct = _panel_entry([("B4", "IL-6", "5200")], [("name", "Elm"), ("unit", "pg/mL"),
                                                          ("levels", "8"), ("step", "4")])
    rows = {"correct": [correct],
            "stale": [_wells_entry(["A3"], dilution=12, matrix="serum")],
            "contradictory": [_wells_entry(["A3", "A4", "A5"], dilution=641, matrix="urine")],
            "no edits": []}
    return _reply("Please review.", rows[mode], True)


@pytest.mark.parametrize("mode", MODES)
def test_free_questions_never_promote_waiting_values(mode):
    prompts = dict(dilution="Were the controls%s diluted 1:12?", matrix="Was the matrix%s serum?",
                   name="Shall I call the samples%s Willow?", type="Should I mark controls%s?",
                   level="Is level 3 right%s?", group="Does group Spring fit%s?",
                   replicate="Would replicate 2 work%s?", set="Use calibration set Blue%s?")
    others = ["top 5200 pg/mL", "unit pg/mL", "8 levels", "step 4", "bead B4", "analyte IL-6",
              "panel name Elm", "lot confirmed", "standard layout", "file labels", "session name",
              "session notes", "operator", *tasks.CH.CHANNEL_FIELDS]
    prompts.update({k: f"Can you confirm the {k}%s?" for k in others})
    for i, ((field, pattern), named, inline) in enumerate(product(prompts.items(), (True, False), (True, False))):
        h = HistoryPlate()
        turn(h, "A3 diluted 1:12. A3 matrix is serum.", _reply("Review.", [
            _wells_entry(["A3"], dilution=12, matrix="serum")]))
        prompt = pattern % (" for A4 and A5" if named else "")
        model = _reply(prompt if inline else "Check this.")
        if not inline:
            model["questions"] = [dict(text=prompt, options=["Yes", "No"])]
        first = turn(h, "Check the reporter channel.", model)
        before = deepcopy(pending(h))
        assert len(before["earlier"]) == 2
        shown = {} if inline else {"shown_question": first["questions"][0]["id"]}
        if not inline and i % 3 == 0:
            shown["answering"] = shown["shown_question"]
        word = WORDS[(i + MODES.index(mode)) % len(WORDS)]
        reply = model_reply(mode, field, FIELDS[field][1] if field in FIELDS else "checked")
        answer = turn(h, word, reply, **shown)
        assert not h.applied and pending(h) == before, (prompt, word)
        assert answer and not answer["fill"] and not answer["applied"]
        for a in (first, answer):
            assert "value" in a["text"] and "wells" in a["text"]
        if i % 3:
            decide(h, pending(h))
        else:
            turn(h, "Yes.", _reply("OK", apply_pending=True))
        assert not h.applied, (prompt, word)


@pytest.mark.parametrize("question", ["Should I set dilution to 1:12 for wells A4, A5?",
                                      "Set dilution 1:12 for wells A4, A5?", "Was the sample set to 1:12?"])
def test_inline_question_cannot_be_filtered_into_accept_all(question):
    h = HistoryPlate()
    a = turn(h, "A3 diluted 1:12.", _reply(question, [_wells_entry(["A3"], dilution=12)]))
    assert question in a["text"] and "value" in a["text"]
    assert a["fill"][0]["values"] == {"wells": ["A3"], "dilution": 12} and not a["bundle"]["earlier"]
    b = turn(h, "Yes", _reply("OK", apply_pending=True))
    assert not h.applied and not b["fill"] and a["bundle"] == b["bundle"]


@pytest.mark.parametrize("value", ["1:5", "plasma"])
def test_reply_to_unscoped_question_cannot_borrow_the_waiting_wells(value):
    h = HistoryPlate()
    turn(h, "A3 diluted 1:12. A3 matrix is serum.", _reply("Review.", [
        _wells_entry(["A3"], dilution=12, matrix="serum")]))
    turn(h, "Check the channels.", _reply("Were the controls diluted 1:12?"))
    turn(h, "Yes.", None)
    a = turn(h, value, _reply("OK.", [_wells_entry(["A3"], matrix="plasma", dilution=5)]))
    assert not a["fill"] and "wells" in a["text"]
    decide(h, pending(h))
    assert not h.applied
    b = turn(h, "A4 diluted 1:5.", _reply("Review.", [_wells_entry(["A4"], dilution=5)]))
    decide(h, b["bundle"])
    assert h.applied[0]["edits"] == [dict(type="set_wells", wells={"A4": {"dilution": 5}})]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("field", FIELDS)
def test_only_the_displayed_target_is_prepared_and_cited(field, mode):
    h = HistoryPlate()
    turn(h, "A3 diluted 1:12.", _reply("Review.", [_wells_entry(["A3"], dilution=12)]))
    phrase, value = FIELDS[field]
    q = dict(text="Shall we use that reading?", options=[], field=field, wells=["A4", "A5"], value=str(value))
    ask = turn(h, f"A4 and A5 {phrase}.", dict(_reply("Check this."), questions=[q]))
    prompt, = ask["questions"]
    label = {"name": "sample name", "set": "calibration set"}.get(field, field)
    shown = "1:12" if field == "dilution" else str(value)
    assert prompt["text"] == f"Set {label} {shown} for wells A4, A5?"
    assert not ask["fill"] and not h.applied
    answer = turn(h, WORDS[MODES.index(mode)], model_reply(mode, field, value), shown_question=prompt["id"])
    assert not h.applied
    entry, = answer["fill"]
    assert entry["values"] == {"wells": ["A4", "A5"], field: value}
    assert tasks.conversation(h.id)["messages"][entry["source_message"]] == prompt["text"]
    assert [r["well"] for r in pending(h)["earlier"]] == ["A3"]
    if mode in ("empty", "correct"):
        turn(h, "Yes", _reply("OK"))
    else:
        decide(h, pending(h))
    call, = h.applied
    assert call["edits"] == [dict(type="set_wells", wells={w: {field: value} for w in ("A4", "A5")})]
    assert pending(h)["keep_question"]


@pytest.mark.parametrize("change", [dict(field=""), dict(value=""), dict(value="13"), dict(wells=[]),
                                    dict(wells=["A4", "H12"]), dict(wells=["A4", "A5"]), dict(field="group")])
def test_invalid_or_partly_supported_target_stays_plain(change):
    h = HistoryPlate()
    q = dict(text="Set dilution 1:12 for wells A4?", options=["Yes"], field="dilution", wells=["A4"], value="12")
    a = turn(h, "A4 diluted 1:12.", dict(_reply("Check."), questions=[q | change]))
    assert "value" in a["text"] and "wells" in a["text"]
    prompt, = a["questions"]
    assert "value" not in prompt and not prompt["options"]
    turn(h, "Yes", None, shown_question=prompt["id"])
    assert not pending(h) and not h.applied


def test_confirmation_expires_and_the_keep_list_shows_the_full_source():
    h = HistoryPlate()
    q = dict(text="Is that right?", options=[], field="dilution", wells=["A4", "A5"], value="12")
    model = dict(_reply("Check."), questions=[q])
    first, = turn(h, "A4 and A5 diluted 1:12.", model)["questions"]
    second, = turn(h, "A4 and A5 diluted 1:12.", model)["questions"]
    turn(h, "Yes", None, shown_question=first["id"])
    assert not pending(h)
    turn(h, "Yes", None, answering=second["id"])
    turn(h, "Check the channels.", _reply("OK"))
    decide(h, pending(h))
    b = pending(h)
    assert not h.applied and b["keep_question"] and len(b["earlier"]) == 2
    assert set(b["messages"].values()) == {second["text"]}


@pytest.mark.parametrize("change", ["plate", "bundle", "missing id"])
def test_confirmation_requires_the_unchanged_display(change):
    h = HistoryPlate()
    q = dict(text="Is this right?", options=[], field="dilution", wells=["A4"], value="12")
    turn(h, "A3 diluted 1:5.", _reply("Review.", [_wells_entry(["A3"], dilution=5)]))
    prompt, = turn(h, "A4 diluted 1:12.", dict(_reply("Check."), questions=[q]))["questions"]
    if change == "plate":
        h.history.push(session.apply(h.state(), dict(type="set_meta", name="After")))
    elif change == "bundle":
        tasks.dismiss(tasks.conversation(h.id))
    before = deepcopy(pending(h))
    answer = turn(h, "Yes.", None, shown_question=None if change == "missing id" else prompt["id"])
    assert not answer["fill"] and not h.applied and before == pending(h)


@pytest.mark.parametrize("extra", ["notes", "operator", "name", "classification_height", "fsc_height"])
def test_save_gate_rejects_an_extra_field(extra):
    h = HistoryPlate()
    turn(h, "Session notes: Rerun batch Juniper.", _reply("OK"))
    if extra.endswith("_height"):
        h.state()["session"]["source"]["channel_names"] = ["FL1", "FL2"]
        turn(h, "Use FL1 for classification.", _reply("OK"))
    else:
        turn(h, "Operator Cedar." if extra == "name" else "Set the session name to Solstice.", _reply("OK"))
    conv = tasks.conversation(h.id)
    entry, = conv["pending"].values()
    entry["edits"][0][extra] = "FL2" if extra.endswith("_height") else "Rerun batch Juniper"
    with pytest.raises(ValueError):
        tasks._apply_bundle(h, conv, tasks.bundle_id_of(conv))
    assert not h.applied


@pytest.mark.parametrize("sample_first", [True, False])
@pytest.mark.parametrize("rename", ["Set the session name to Solstice.", "Set the name of the session to Solstice.",
                                     "Change this session's name to Solstice."])
def test_session_and_sample_names_have_distinct_targets(sample_first, rename):
    h = HistoryPlate()
    turns = [("A3 is from donor Amber.", _reply("OK", [_wells_entry(["A3"], name="Amber")])),
             (rename, _reply("OK", [_wells_entry(["A3"], name="Solstice")]))]
    if not sample_first:
        turns.reverse()
    for msg, model in turns:
        turn(h, msg, model)
    decide(h, pending(h))
    assert h.applied[0]["edits"] == ([dict(type="set_meta", name="Solstice")] if sample_first else
                                     [dict(type="set_wells", wells={"A3": {"name": "Amber"}})])
    assert pending(h)["keep_question"]


def test_two_renames_in_one_message_stay_separate():
    h = HistoryPlate()
    turn(h, "A3 is from donor Amber.", _reply("OK", [_wells_entry(["A3"], name="Amber")]))
    a = turn(h, "Rename the session to Fir. For sample A3, rename to Maple.", _reply("OK"))
    decide(h, a["bundle"])
    assert h.state()["session"]["name"] == "Fir"
    assert h.state()["session"]["wells"]["A3"]["name"] == "Maple"
