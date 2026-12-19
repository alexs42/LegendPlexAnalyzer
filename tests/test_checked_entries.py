"""An invented value or an unasked-for edit must not get into a proposal."""
from copy import deepcopy
import json
import random

import pytest

from legendplex_analyzer.assistant import tasks
from legendplex_analyzer.engine import panels
from test_assistant_chat import keep_earlier
from test_assistant_chat import (Plate, Scripted, _ask, _reply, _origin_case, _panel_entry,
                                _wells_entry)


def test_spoken_and_localised_measures():
    cases = {"two point five": 2.5, "zero point one two five": .125, "a hundred and nine": 109,
             "five thousand six hundred and thirty-two": 5632, "12 thousand": 12000, "two point five thousand": 2500}
    rng = random.Random(52411)
    for _ in range(20):
        n = rng.randrange(1000, 10**7) + rng.randrange(10, 99)/100.
        for sep, dec in [(",", "."), (".", ","), (" ", ","), ("'", "."), ("\u202f", ".")]:
            cases[f"{n:,.2f}".translate(str.maketrans({",": sep, ".": dec}))] = n
    for token, n in cases.items():
        for u, factor in (("ng/mL", 1000.), ("pg/mL", 1.)):
            msg = f"Set IL-4 on bead A5 top to {token} {u}. I verified this on the lot certificate."
            es, qs = _origin_case(msg, _panel_entry([("A5", "IL-4", str(n))]))
            assert es and not qs, (msg, qs)
            panel = es[0]["edits"][0]["panel"]
            assert panel["beads"][0]["top"] == pytest.approx(n*factor), msg
            assert panel["top_confirmed"], msg


@pytest.mark.parametrize("sep", [",", "."])
def test_separators_are_read_by_rule_and_marked_for_checking(sep):
    """A comma after a single zero is a decimal comma, groups of three digits after a non-zero part are thousands;
    a point alone is a decimal point. The reading is prepared for checking, never applied or taken as confirmed."""
    for left, right in [(0, 125), (1, 0), (53, 14), (305, 900)]:
        token = f"{left}{sep}{right:03}"
        decimal = left + right/1000
        expected = decimal if (sep == "." or left == 0) else left*1000 + right
        h = Plate()
        h.id = "read" + token
        msg = f"IL-4 on bead A5 top {token} ng/mL. I verified the lot certificate."
        raw = _panel_entry([("A5", "IL-4", str(expected))])
        a = _ask(h, Scripted([_reply("OK", [raw])]), msg, new=True)
        assert a["bundle"] and not h.applied, token
        panel = a["bundle"]["entries"][0]["edits"][0]["panel"]
        assert panel["beads"][0]["top"] == pytest.approx(1000*expected), token


@pytest.mark.parametrize("extra", ["I verified a different value for the lot.", "I checked the matrix on the lot certificate.",
                                    "The old top of 23 ng/mL was confirmed for that lot.", "I still need to confirm the lot."])
def test_verification_cannot_be_borrowed(extra):
    msg = "Bead A5 IL-4 top 2,5 ng/mL. " + extra
    es, _ = _origin_case(msg, _panel_entry([("A5", "IL-4", "2500")]))
    assert not es[0]["edits"][0]["panel"]["top_confirmed"]


@pytest.mark.parametrize("step", [2, 3, 5, 7])
def test_renaming_is_a_patch_on_the_complete_panel(step):
    h = Plate()
    h.id = "import" + str(step)
    original = panels.validate(dict(name="Imported", source="Run", top_confirmed=True,
        standards=dict(levels=7, step=None), unit="pg/mL", notes="Internal",
        beads=[dict(id="B4", size="B", analyte="IL-6", note="kit", concentrations=[1500/step**i for i in reversed(range(6))])]))
    h.state()["session"]["panel"] = deepcopy(original)
    raw = _panel_entry([], [("name", "Meadow"), ("levels", "8"), ("step", "4")])
    a = _ask(h, Scripted([_reply("OK", [raw])]), "Rename the panel Meadow.", new=True)
    entry, = a["bundle"]["entries"]
    assert entry["edits"][0]["panel"] == dict(original, name="Meadow")
    assert entry["replaces"] == [dict(form="panel", field="name", old="Imported", new="Meadow")]
    tasks.apply_bundle(h, tasks.conversation(h.id), a["bundle"]["id"])
    assert h.state()["session"]["panel"] == dict(original, name="Meadow")


def test_default_fields_and_corrections_use_the_same_change_list():
    h = Plate()
    h.id = "defaults"
    raw = _panel_entry([("B4", "IL-6", "5000")])
    a = _ask(h, Scripted([_reply("OK", [raw])]), "Bead B4 IL-6 top 5000 pg/mL.", new=True)
    e, = a["bundle"]["entries"]
    assert {"unit", "step", "levels", "id", "analyte", "top", "size", "name", "top_confirmed"} <= {r["field"] for r in e["replaces"]}
    assert all("new" in r and "old" in r for r in e["replaces"])
    corrected = tasks.corrected_entry(e, {"beads": [dict(id="B4", analyte="IL-6", top=2450)]})
    assert not corrected["values"]["top_confirmed"]
    assert corrected["edits"][0]["panel"]["beads"][0]["top"] == 2450


@pytest.mark.parametrize("explicit", [True, False])
def test_answers_are_scoped_to_the_question(explicit):
    for matrix in ("serum", "plasma", "urine"):
        h = Plate()
        h.id = "answer-" + matrix
        text = f"Was the matrix {matrix}?"
        ask = _reply(text, [_wells_entry(["A3"], dilution=25)])
        if explicit:
            ask["questions"] = [dict(text=text, options=["Yes", "No"])]
        p = Scripted([ask, _reply("OK", [_wells_entry(["A3"], matrix=matrix, dilution=25)], True)])
        first = _ask(h, p, "A3 is diluted 1:25.", new=True)
        answer = _ask(h, p, "Yes")
        assert answer["applied"] is None and not h.applied
        assert not answer["fill"] and answer["bundle"] == first["bundle"]
        for response in (first, answer):
            assert "value" in response["text"] and "wells" in response["text"]


def test_sample_names_cannot_supply_other_fields():
    for token in ["Flint", "Cobalt", "Plasma", "West-101"]:
        for role in ["sample", "donor", "subject", "specimen"]:
            msg = f"A3 is from {role} {token} in group Slate."
            e, _ = _origin_case(msg, _wells_entry(["A3"], matrix=token, group=token, name="Slate"))
            assert not e, (msg, e)
            e, _ = _origin_case(msg, _panel_entry([("A5", token, "")]))
            assert not e, (msg, e)


@pytest.mark.parametrize("mode", ["network", "outside"])
def test_dictated_private_fields_and_identifiers_never_reappear(mode):
    class Provider(Scripted):
        def location(self):
            return mode
    rng = random.Random(482170)
    messages = ["For the notes, add: CobaltFence and AlpineDay.", "Enter SunsetSlope as the operator.",
                "I am the operator today, Dr. LindenFrost.", "Name this session DeltaGarden.",
                "Put AzureLake in the session notes.", "Use the files in C:\\BirchMoon\\secret set\\plate.fcs"]
    secrets = ["CobaltFence", "AlpineDay", "SunsetSlope", "LindenFrost", "DeltaGarden", "AzureLake", "BirchMoon"]
    if mode == "outside":
        for role in ("donor", "subject", "record", "sample", "site", "tube", "case", "sera from"):
            id_ = f"0{rng.randint(10000, 99999)}"
            messages.append(f"A3 from {role} {id_} and A4 is diluted 1:20.")
            secrets.append(id_)
        messages.extend(["A3 = 363100 and A4 = 364202.", "A3 is sample #0123.", "Subjects 083 and 095."])
        secrets += ["363100", "364202", "0123", "083 and 095"]
    messages.append("Summarize.")
    h = Plate()
    h.id = "privacy-" + mode
    p = Provider([_reply("OK") for _ in messages])
    for i, msg in enumerate(messages):
        _ask(h, p, msg, new=i == 0)
        payload = json.dumps(p.sent[-1])
        assert not any(x in payload for x in secrets), msg
    assert len(p.sent[-1]) > 2


@pytest.mark.parametrize("form", ["labels", "standards", "wells"])
def test_per_well_corrections_remain_scoped_to_their_source(form):
    for field, old, new in [("dilution", 50, 8), ("matrix", "plasma", "serum"), ("level", 3, 2)]:
        rows = {"A3": {field: old}, "A4": {field: old}}
        entry = dict(form=form, values={"wells": list(rows), field: old}, origins={}, against={},
                     edits=[dict(type="set_wells", wells=rows)])
        corrected = tasks.corrected_entry(entry, {"by_well": {"A3": {field: new}}})
        assert corrected["edits"][0]["wells"] == {"A3": {field: new}, "A4": {field: old}}
        assert entry["edits"][0]["wells"]["A3"][field] == old
        with pytest.raises(ValueError):
            tasks.corrected_entry(entry, {"by_well": {"A7": {field: new}}})


def test_replayed_suggestions_cannot_undo_a_typed_correction():
    for value in (7, 8, 25):
        h = Plate()
        h.id = "typed" + str(value)
        first = _wells_entry(["A3"], dilution=50)
        p = Scripted([_reply("OK", [first]), _reply("OK", [first, _wells_entry(["A4"], dilution=15)])])
        b = _ask(h, p, "Set A3 dilution to 1:50.", new=True)["bundle"]
        key = b["entries"][0]["id"]
        args = {"message": "Also set A4 to dilution 1:15.", "shown_bundle": b["id"], "shown_rev": h.state()["rev"],
                "corrections": {key: {"by_well": {"A3": {"dilution": value}}}}}
        b = tasks.run(h, "chat", args, p, {})["answer"]["bundle"]
        tasks.apply_bundle(h, tasks.conversation(h.id), b["id"])
        assert h.state()["session"]["wells"] == {"A4": {"dilution": 15}}
        keep_earlier(h)
        assert [h.state()["session"]["wells"][w]["dilution"] for w in ("A3", "A4")] == [value, 15]


def test_typed_top_remains_numeric_and_unconfirmed_across_a_rename():
    h = Plate()
    h.id = "typed-top"
    first = _panel_entry([("A5", "IL-4", "5000")])
    p = Scripted([_reply("OK", [first]), _reply("OK", [_panel_entry([("A5", "IL-4", "5000")], [("name", "Pine")])])])
    b = _ask(h, p, "A5 IL-4 top 5000 pg/mL. I checked the lot certificate.", new=True)["bundle"]
    key = b["entries"][0]["id"]
    args = dict(message="Rename the panel Pine.", shown_bundle=b["id"], shown_rev=1,
                corrections={key: dict(beads=[dict(id="A5", analyte="IL-4", top="2,5")])})
    b = tasks.run(h, "chat", args, p, {})["answer"]["bundle"]
    tasks.apply_bundle(h, tasks.conversation(h.id), b["id"])
    assert not h.state()["session"]["panel"]
    keep_earlier(h)
    panel = h.state()["session"]["panel"]
    assert panel["name"] == "Pine" and panel["beads"][0]["top"] == 2.5 and not panel["top_confirmed"]


def test_one_explicit_top_does_not_depend_on_the_models_arithmetic():
    for words, guess, expected in [("two point five", "5", 2500), ("2,5", "25", 2500),
                                   ("1,254.50", "1.2545", 1254500), ("1.254,50", "50", 1254500)]:
        msg = f"Set IL-4 on bead A5 top to {words} ng/mL. I verified the certificate for the lot."
        entries, questions = _origin_case(msg, _panel_entry([("A5", "IL-4", guess)]))
        assert not questions
        panel = entries[0]["edits"][0]["panel"]
        assert panel["beads"][0]["top"] == expected and panel["top_confirmed"]


def test_coded_short_assignments_and_unpunctuated_private_fields():
    from legendplex_analyzer.assistant.redact import Redactor

    for mode in ("plain", "codes"):
        r = Redactor({}, names=mode)
        for message in ("Session RavenTest. Notes CrimsonCircle and a second line.",
                        "RavenTest is the operator.", "Session name RavenTest, notes CrimsonCircle."):
            sent = r.message(message)
            assert "RavenTest" not in sent and "CrimsonCircle" not in sent
    for role in ("record number ", "sample ID ", "subject ", "donor #", "A3="):
        r = Redactor({})
        for value in ("078", "003492", "045-081"):
            msg = r.message(role + value)
            code = r.code("sample", value)
            assert code != value and code in msg and value not in msg
            assert code in r.message("Repeat " + value)
