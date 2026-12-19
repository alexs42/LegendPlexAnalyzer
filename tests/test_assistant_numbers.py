"""The operator's message determines the numbers, units and destinations in the waiting bundle."""
import random
from decimal import Decimal

import pytest

from legendplex_analyzer.assistant import chat as CH
from legendplex_analyzer.assistant import ground
from test_assistant_chat import Plate, Scripted, _analysis, _ask, _origin_case, _panel_entry, _reply, _state, _wells_entry


def quantities():
    rng = random.Random(11602)
    values = [Decimal(s) for s in ("0.001", "0.125", "1.5", "12.25", "1.2345", "5000", "1250000", "10000000")]
    for power in range(-3, 7):
        values.append(Decimal(rng.randrange(10000, 100000)).scaleb(power - 4))
    for n in values:
        for european in (False, True):
            raw = format(n, ",f")
            if european:
                raw = raw.translate(str.maketrans(",.", ".,"))
            # A second quantity establishes the convention even for precisely three decimal places.
            hint = "0,5" if european else "0.5"
            for unit, factor in (("pg/mL", 1), ("ng/mL", 1000), ("µg/mL", 1000000)):
                for space in ("", " "):
                    yield f"B4 IL-6 top {raw}{space}{unit}. A5 IL-4 top {hint} pg/mL.", raw, unit, float(n * factor)


def test_generated_concentrations():
    for message, raw, unit, expected in quantities():
        proposed = _panel_entry([("A5", "IL-4", "0.5"), ("B4", "IL-6", raw)])
        entries, questions = _origin_case(message, proposed)
        assert entries and not questions, (message, questions)
        panel = entries[0]
        assert [b["top"] for b in panel["edits"][0]["panel"]["beads"]] == pytest.approx([.5, expected]), message
        assert panel["check"] == "please check"
        if "," in raw or "." in raw:
            assert any(f"{raw} {unit} read as " in item for item in panel["check_items"]), message


@pytest.mark.parametrize("raw, expected, reading", [
    ("5,000", 5000, "5,000"), ("1,250,000", 1250000, "1,250,000"), ("0,125", .125, "0.125"),
    ("1,5", 1.5, "1.5"), ("12,25", 12.25, "12.25"), ("1,2345", 1.2345, "1.2345"),
    ("1.000", 1, "1"), ("1.250.000", 1250000, "1,250,000"), ("0.125", .125, "0.125"),
    ("1.234,50", 1234.5, "1,234.5"), ("1,234.50", 1234.5, "1,234.5")])
def test_single_reading_in_bar_even_if_model_guesses_wrong(raw, expected, reading):
    msg = f"IL-6 on B4 top {raw}ng/mL"
    entries, questions = _origin_case(msg, _panel_entry([("B4", "IL-6", "99999")]))
    assert entries and not questions
    panel, = entries
    assert panel["values"]["beads"][0]["top"] == pytest.approx(expected * 1000)
    assert panel["check"] == "please check"
    assert f"{raw} ng/mL read as {reading} ng/mL = " in panel["check_items"][0]
    assert CH.said_numbers(msg) == [(expected, "ng/ml")]


@pytest.mark.parametrize("tops", ["5,000 / 10,000 / 10,000 / 2,500 pg/mL", "5,000/10,000/10,000/2,500pg/mL"])
def test_ordered_tops_with_a_shared_unit(tops):
    msg = f"Custom panel A5 IL-4, B3 TNF, B4 IL-1beta, B7 IL-12p70. Tops {tops} respectively."
    entry = _panel_entry([("B7", "IL-12p70", "2.5"), ("B3", "TNF", "10"), ("A5", "IL-4", "5"), ("B4", "IL-1β", "10")])
    entries, questions = _origin_case(msg, entry)
    assert entries and not questions
    assert {b["id"]: b["top"] for b in entries[0]["values"]["beads"]} == dict(A5=5000, B3=10000, B4=10000, B7=2500)
    assert len(entries[0]["check_items"]) == 4


@pytest.mark.parametrize("open_value", ["1,000", "1.000", "1,23,45"])
def test_bad_or_mixed_number_leaves_only_its_bead_open(open_value):
    msg = f"A5 IL-4 top 0,5 ng/mL, B3 TNF top {open_value} pg/mL, B4 IL-6 top 2.5 ng/mL. A3 diluted 1:20."
    panel = _panel_entry([("A5", "IL-4", ".5"), ("B3", "TNF", "500"), ("B4", "IL-6", "2.5")])
    entries, questions = CH.check_entries([panel, _wells_entry(["A3"], dilution=20)], CH.Sources(msg, _analysis(), _state()))
    assert [e["form"] for e in entries] == ["panel", "wells"]
    assert [b["top"] for b in entries[0]["values"]["beads"]] == [500, None, 2500]
    q, = questions
    assert open_value in q["text"] and q["analyte"] == "TNF"


def test_decimal_context_is_per_message_and_covers_steps_dilutions_and_answer_marks():
    assert CH.said_numbers("0,5 and 1.000 and 1,125") == [(.5, None), (1000, None), (1.125, None)]
    assert CH.said_numbers("0.5 and 1,000 and 1.125") == [(.5, None), (1000, None), (1.125, None)]
    assert CH.E.Words(["0,5", "1.000 ng/mL"]).concentrations()[0]["value"] == 1
    entries, qs = CH.check_entries([_panel_entry([("A5", "IL-4", "0.5")], [("step", "2,25")]),
                                    _wells_entry(["A3"], dilution="1:1.000")],
                                   CH.Sources("A5 IL-4 top 0,5 ng/mL. Step 2,25. A3 diluted 1:1.000.", _analysis(), _state()))
    assert not qs and entries[0]["values"]["step"] == 2.25 and entries[1]["values"]["dilution"] == 1000
    assert all(e["check"] == "please check" for e in entries)
    assert "1.000 read as 1,000" in entries[1]["check_items"][0]
    assert not ground.check_numbers("0,125 ng/mL and 1.000 pg/mL", {"a": .125, "b": 1000})
    marks = ground.check_numbers("0,125 ng/mL", {"a": 125})
    assert [m["text"] for m in marks] == ["0,125"]


def test_choosing_one_mixed_reading_keeps_all_other_values_and_does_not_confirm():
    h = Plate()
    msg = "IL-4 on A5 top 1,5 ng/mL, TNF on B3 top 1.000 ng/mL, IL-6 on B4 top 0.5 ng/mL. I verified the lot."
    panel = _panel_entry([("A5", "IL-4", "1.5"), ("B3", "TNF", "1"), ("B4", "IL-6", "0.5")])
    p = Scripted([_reply("OK", [panel]), _reply("OK", [], True)])
    a = _ask(h, p, msg, new=True)
    q, = a["questions"]
    b = _ask(h, p, q["options"][0])
    assert b["bundle"] and not b["questions"] and not h.applied
    panel = b["bundle"]["entries"][0]["values"]
    assert [r["top"] for r in panel["beads"]] == [1500, 1000, 500]
    assert not panel["top_confirmed"]


def test_repeated_numbers_keep_their_own_roles_and_wells():
    msg = "A5 IL-4 top 1,000 pg/mL. A3 diluted 1:1.000. A4 diluted 1:1 000. Step 2,25."
    src = CH.Sources(msg, _analysis(), _state())
    entries, qs = CH.check_entries([_panel_entry([("A5", "IL-4", "1")], [("step", "2,25")]),
                                    _wells_entry(["A3"], dilution=1000), _wells_entry(["A4"], dilution=1000)], src)
    assert not qs
    assert "step 2,25 read as 2.25" in entries[0]["check_items"]
    assert entries[1]["check_items"] == ["A3: dilution 1.000 read as 1,000"]
    assert entries[2]["check_items"] == ["A4: dilution 1 000 read as 1,000"]


def test_unreadable_dilution_does_not_repeat_or_block_a_different_assignment():
    src = CH.Sources("A3 is a sample at 1:1,23,45. A4 is a sample at 1:20.", _analysis(), _state())
    entries, qs = CH.check_entries([_wells_entry(["A3"], type="sample", dilution=45),
                                    _wells_entry(["A4"], type="sample", dilution=20)], src)
    assert entries[0]["values"] == dict(wells=["A3"], type="sample")
    assert entries[1]["values"] == dict(wells=["A4"], type="sample", dilution=20)
    q, = qs
    assert q["field"] == "dilution" and q["wells"] == ["A3"] and "1,23,45" in q["text"]


def test_a_model_echo_of_the_measurement_unit_does_not_change_the_panel_unit():
    entries, qs = _origin_case("B4 IL-6 top 0,125ng/mL", _panel_entry([("B4", "IL-6", "125")], [("unit", "ng/mL")]))
    assert not qs
    assert entries[0]["values"]["unit"] == "pg/mL" and entries[0]["values"]["beads"][0]["top"] == 125


def test_ordered_tops_do_not_become_dilution_evidence():
    assert not CH.E.Words(["Tops 1 / 2 / 3 / 4 ng/mL"]).dilutions()


def test_model_cannot_reopen_or_contradict_a_checked_reading():
    h = Plate()
    candidate = _panel_entry([("B4", "IL-6", "1")])
    candidate["why"] = "0.001 µg/mL is 1 pg/mL."
    first = _reply("The top 0.001 µg/mL is 1 pg/mL. Is that the top from the certificate?", [candidate])
    first["questions"] = [{"text": "Is the top 0.001 µg/mL really 1 pg/mL?", "options": []},
                          {"text": "Was the sample matrix serum?", "options": []}]
    answer = _ask(h, Scripted([first]), "Set IL-6 on B4 with top 0,001µg/mL.", new=True)
    assert [q["text"] for q in answer["questions"]] == ["Was the sample matrix serum?"]
    assert "1 pg/mL" not in answer["text"] + answer["fill"][0]["why"]
    assert "0,001 µg/mL read as 0.001 µg/mL = 1,000 pg/mL" in answer["text"]


def test_entering_an_unadorned_answer_uses_the_asked_unit_and_keeps_other_readings():
    h = Plate()
    msg = "IL-4 on A5 top 1,5 ng/mL, TNF on B3 top 1.000 ng/mL, IL-6 on B4 top 0.5 ng/mL."
    panel = _panel_entry([("A5", "IL-4", "1.5"), ("B3", "TNF", "1"), ("B4", "IL-6", "0.5")])
    first = _reply("Do you mean 1.000 or 1000 for TNF?", [panel])
    first["questions"] = [{"text": "Is the top for TNF 1 or 1000?", "options": []}]
    p = Scripted([first, _reply("OK", [], True)])
    a = _ask(h, p, msg, new=True)
    assert len(a["questions"]) == 1 and a["questions"][0]["unit"] == "ng/mL"
    assert [r["top"] for r in a["fill"][0]["values"]["beads"]] == [1500, None, 500]
    b = _ask(h, p, "1")
    panel, = b["bundle"]["entries"]
    assert not b["questions"] and not h.applied
    assert [r["top"] for r in panel["values"]["beads"]] == [1500, 1000, 500]
    assert "IL-4: 1,5 ng/mL read as 1.5 ng/mL = 1,500 pg/mL" in panel["check_items"]


@pytest.mark.parametrize("value,expected", [("1.250.000", 1250000), ("12,25", 12.25), ("0,125", .125), ("1.000", 1)])
def test_numeric_corrections_read_the_same_way_as_messages(value, expected):
    from legendplex_analyzer.assistant import tasks
    entries, _ = _origin_case("B4 IL-6 top 5 pg/mL", _panel_entry([("B4", "IL-6", "5")]))
    corrected = tasks.corrected_entry(entries[0], {"beads": [dict(id="B4", analyte="IL-6", top=value)]})
    assert corrected["edits"][0]["panel"]["beads"][0]["top"] == expected
    assert corrected["values"]["beads"][0]["top"] == expected


def test_shared_unit_survives_one_malformed_top():
    message = "A5 IL-4, B3 TNF, B4 IL-6. Top concentrations in order: 1,5 / 2,3,4 / 1.000 ng/mL."
    entry = _panel_entry([("A5", "IL-4", "1.5"), ("B3", "TNF", "234"), ("B4", "IL-6", "1")])
    entries, questions = _origin_case(message, entry)
    assert [b["top"] for b in entries[0]["values"]["beads"]] == [1500, None, 1000000]
    q, = questions
    assert q["analyte"] == "TNF" and q["unit"] == "ng/mL"


@pytest.mark.parametrize("targets,extra", [(["columns 3-12"], {}), (["A3", "A4"], {"name": "Donor 01 Unstimulated"})])
def test_mixed_top_keeps_a_named_dilution_even_when_the_model_expands_it(targets, extra):
    suggestions = {f"{r}{c}": {"type": "sample"} for r in "ABCDEFGH" for c in range(3, 13)}
    h = Plate(suggested=suggestions)
    msg = "Custom panel A5 IL-4 top 0,5 ng/mL, B3 TNF top 1.000 pg/mL, B4 IL-6 top 2.5 ng/mL. A3 samples diluted 1:20."
    panel = _panel_entry([("A5", "IL-4", "0.5"), ("B3", "TNF", "1"), ("B4", "IL-6", "2.5")])
    p = Scripted([_reply("Check", [panel, _wells_entry(targets, type="sample", dilution=20, **extra)])])
    a = _ask(h, p, msg, new=True)
    assert a["fill"][1]["values"] == dict(type="sample", wells=["A3"], dilution=20)
    q, = a["questions"]
    assert q["analyte"] == "TNF"
