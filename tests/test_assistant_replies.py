"""Short replies can supply a value. Agreement alone cannot supply one from prose."""
import pytest

from test_assistant_chat import keep_earlier
from test_assistant_chat import Plate, Scripted, _ask, _panel_entry, _reply, _wells_entry


@pytest.mark.parametrize("structured", [True, False])
@pytest.mark.parametrize("text,reply,value", [
    ("Was the sample matrix serum for wells A3 and B3?", "yes", {"matrix": "serum"}),
    ("Was the sample matrix serum for A3:B3?", "plasma", {"matrix": "plasma"}),
    ("What was the matrix for A3 and B3?", "urine", {"matrix": "urine"}),
    ("Were A3 and B3 diluted 1:20?", "yes", {"dilution": 20}),
    ("How were A3 and B3 diluted?", "1:50", {"dilution": 50}),
])
def test_reply_is_prepared_for_named_wells_before_later_acceptance(structured, text, reply, value):
    h = Plate()
    first = _reply(text, [_wells_entry(["A3", "B3", "C4"], type="sample")])
    if structured:
        first["questions"] = [{"text": text, "options": []}]
    repeated = _reply(text, [_wells_entry(["C4"], matrix="serum", dilution="1:20")], True)
    repeated["questions"] = [{"text": text, "options": ["yes", "no"]}]
    p = Scripted([first, repeated, _reply("OK")])
    a = _ask(h, p, "A3, B3 and C4 are samples.", new=True)
    assert a["bundle"] and not h.applied
    b = _ask(h, p, reply)
    assert b["applied"] is None and not h.applied and h.state()["rev"] == 1
    if reply == "yes":
        assert not b["fill"] and b["bundle"] == a["bundle"]
        assert "value" in b["text"] and "wells" in b["text"]
        return
    assert not b["questions"] and "?" not in b["text"]
    e, = b["fill"]
    assert e["values"] == dict(wells=["A3", "B3"], **value)
    assert e["origins"] == dict.fromkeys(value, "you said")
    assert len(b["bundle"]["entries"]) == 2
    _ask(h, p, "yes")
    assert len(h.applied) == 1 and h.state()["rev"] == 2
    assert h.state()["session"]["wells"] == {w: value for w in ("A3", "B3")}
    keep_earlier(h)
    assert h.state()["session"]["wells"] == {w: dict(type="sample", **(value if w != "C4" else {}))
                                             for w in ("A3", "B3", "C4")}


def test_general_matrix_question_cannot_infer_wells_from_sample_labels():
    h = Plate(suggested={"A1": {"type": "standard"}, "A3": {"type": "sample"}, "H12": {"type": "sample"}})
    first = _reply("Please check the kit.", [_panel_entry([("A5", "IL-4", "5000")])])
    first["questions"] = [{"text": "Was the sample matrix serum?", "options": ["Yes", "No"]}]
    p = Scripted([first, _reply("Was it serum?", [], True), _reply("OK")])
    a = _ask(h, p, "Prepare IL-4 on A5 at 5000 pg/mL. Ask me 'Was the sample matrix serum?'.", new=True)
    assert [e["form"] for e in a["bundle"]["entries"]] == ["panel"]
    b = _ask(h, p, "yes")
    assert not h.applied and not b["questions"]
    assert not b["fill"] and b["bundle"] == a["bundle"]
    _ask(h, p, "yes")
    assert not h.applied and not h.state()["session"]["wells"]


def test_yes_cannot_choose_one_of_two_matrices_or_widen_a_question():
    h = Plate()
    first = _reply("Was the matrix serum or plasma for A3?", [_wells_entry(["A3"], dilution=2)])
    p = Scripted([first, _reply("OK", [_wells_entry(["A3"], matrix="serum")], True)])
    _ask(h, p, "A3 diluted 1:2.", new=True)
    b = _ask(h, p, "yes")
    assert not b["fill"] and not h.applied


def test_requesting_a_question_does_not_authorize_its_value():
    h = Plate()
    text = "Was the sample matrix serum for A3 and B3?"
    first = _reply("Was the sample serum?", [_wells_entry(["A3", "B3"], type="sample", dilution=5, matrix="serum")])
    first["questions"] = [{"text": "Was the sample serum?", "options": ["Yes", "No"]}]
    p = Scripted([first, _reply("Was the sample serum?", [], True)])
    a = _ask(h, p, f"Prepare samples in A3 and B3 diluted 1:5. Please ask me '{text}' before I accept.", new=True)
    assert len(a["questions"]) == 1 and a["questions"][0]["text"] == text
    assert a["fill"][0]["values"] == {"wells": ["A3", "B3"], "type": "sample", "dilution": 5}
    b = _ask(h, p, "yes")
    assert not b["questions"] and not h.applied
    assert not b["fill"] and b["bundle"] == a["bundle"]


@pytest.mark.parametrize("text,reply,expected", [
    ("What is the top concentration of IL-6?", "0,125 ng/mL", 125),
    ("What is the top standard?", "1,5 ng/mL", 1500),
    ("Was the IL-6 top 5,000 pg/mL?", "yes", None),
])
def test_short_top_answer_updates_only_the_waiting_bead(text, reply, expected):
    h = Plate()
    first = _reply("Check the panel.", [_panel_entry([("B4", "IL-6", "")])])
    first["questions"] = [{"text": text, "options": []}]
    p = Scripted([first, _reply(text, [], True)])
    _ask(h, p, "Set up a panel for IL-6 on B4.", new=True)
    b = _ask(h, p, reply)
    assert not h.applied and not b["questions"] and text not in b["text"]
    e, = b["bundle"]["entries"]
    assert e["values"]["beads"] == [dict(id="B4", analyte="IL-6", top=expected)]
    if reply == "yes":
        assert not b["fill"] and "value" in b["text"] and "wells" in b["text"]
        return
    assert e["check"] == "please check" and not e["values"]["top_confirmed"]
