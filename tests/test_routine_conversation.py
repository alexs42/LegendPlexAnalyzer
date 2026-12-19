"""Generated spellings, corrections, cross-well assertions and outside requests."""
import json
import random
import re
import string

import pytest

from legendplex_analyzer.assistant import evidence, redact, tasks
from test_assistant_chat import keep_earlier
from test_assistant_chat import Plate, Scripted, _ask, _origin_case, _panel_entry, _reply, _wells_entry


def test_a_power_is_one_number_and_has_one_reading():
    rng = random.Random(41717)
    superscript = str.maketrans("+-0123456789", "⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
    for coefficient, power in [(1, 4), (1.5, 3), (.25, -2)] + [
            (rng.randint(10, 99)/10, rng.randint(-3, 5)) for _ in range(8)]:
        expected = coefficient * 10**power
        forms = [f"{coefficient}E{power:+03d}", f"{coefficient}e{power}", f"{coefficient} x 10^{power}",
                 f"{coefficient}×10{str(power).translate(superscript)}"]
        if coefficient == 1:
            forms += ["10^4", "10⁴", "1.000E+04", "1 × 10⁴"]
        for token in forms:
            text = f"IL-4 on A5 top {token} pg/mL. I verified this on the lot certificate."
            measures = evidence.Words([text]).concentrations()
            assert [m["value"] for m in measures] == pytest.approx([expected]), token
            es, qs = _origin_case(text, _panel_entry([("A5", "IL-4", str(expected))]))
            assert not qs and es, (token, qs)
            entry = es[0]
            assert entry["values"]["beads"][0]["top"] == pytest.approx(expected)
            assert entry["values"]["top_confirmed"] and entry["origins"]["A5.top"] == "you said"
            assert len(entry["check_items"]) == 1 and token in entry["check_items"][0]


def test_last_assignment_wins_including_a_followup_without_a_well_or_a_model_entry():
    rng = random.Random(9015)
    for i in range(12):
        well, other = rng.sample(["A3", "B4", "C7", "F9"], 2)
        old, new = rng.sample(range(2, 50), 2)
        first = f"{well} and {other} were diluted 1:{old}."
        for followup in [f"Sorry, make that 1:{new}.", f"Correction, {well} and {other} are 1:{new}."]:
            stale = _wells_entry([well, other], dilution=old)
            es, _ = _origin_case(first+" "+followup, stale)
            assert es[0]["values"]["dilution"] == new
            h = Plate()
            p = Scripted([_reply("OK", [stale]), _reply("OK", [stale] if i % 2 else [])])
            _ask(h, p, first, new=True)
            result = _ask(h, p, followup)
            entries = result["bundle"]["entries"]
            assert {w: e["values"]["dilution"] for e in entries for w in e["values"]["wells"]} == {
                well: new, other: new}
            assert all(f"1:{new}" in " ".join(e["check_items"]) for e in entries)
            assert not h.applied


def test_latest_top_replaces_earlier_evidence_even_if_the_model_omits_the_correction():
    for a, b in [("IL-6", "B4"), ("IL-4", "A5"), ("TNF", "B3")]:
        stale = _panel_entry([(b, a, "9000")])
        for fill in [[], [stale]]:
            h = Plate()
            p = Scripted([_reply("OK", [stale]), _reply("OK", fill)])
            _ask(h, p, f"{a} on {b} top 9 ng/mL. I verified the lot certificate.", new=True)
            entry = _ask(h, p, "Sorry, make that 1.5E3 pg/mL.")["bundle"]["entries"][0]
            assert entry["values"]["beads"][0]["top"] == 1500
            assert not entry["values"]["top_confirmed"]
            assert "1.5E3" in str(entry["check_items"]) and "9000" not in str(entry["check_items"])


def test_unsupported_models_and_competing_assignments_cannot_be_confirmed():
    for old, new in [(400, 250), (5, 10), (1200, 15)]:
        for tail in [f"{old} or {new} pg/mL", f"{old} pg/mL or {new} pg/mL", "unknown"]:
            text = f"IL-4 on bead A5 top {tail}. I verified the lot certificate."
            es, _ = _origin_case(text, _panel_entry([("A5", "IL-4", str(old))]))
            assert es[0]["check"] == "please check" and not es[0]["values"]["top_confirmed"]
            assert es[0]["origins"].get("A5.top") != "you said"
        es, _ = _origin_case([f"A3 is serum diluted 1:{old}.", f"A3 is plasma, 1:{new} or 1:2."],
                             _wells_entry(["A3"], matrix="plasma", dilution=old))
        assert es[0]["check"] == "please check" and "dilution" not in es[0]["values"]


def test_generated_private_words_round_trip_without_a_prefix_list():
    rng = random.Random(53809)
    tokens = ["HX36", "DB57", "C13", "Z0001", "S01", "M11", "R02", "Qπβ27", "Ωτρι", "测试甲", "Ångström37"]
    for i in range(75):
        name = "".join(rng.choices(string.ascii_letters, k=rng.randrange(4, 16)))
        n = rng.randint(14, 999)
        tokens.extend([name, f"{name[:2]}{n}", f"{n}{name}", f"{name}_{n}", f"{name}.{n}", f"{name}-{n}"])
    r = redact.Redactor({}, {})
    text = "Map " + " ".join(tokens) + " to A3."
    coded = r.message(text)
    assert r.restore(coded) == text
    assert coded == r.message(text)
    assert not any(re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", coded) for s in tokens)
    for number in ["1E+04", "1.5E3", "1e4", "1x10^4", "1 × 10⁴", "1×10⁴", "10^4", "10⁴"]:
        text = f"IL-6 on B4 top {number} pg/mL"
        assert r.message(text) == text


def test_only_codes_reach_the_outside_in_history_and_prepared_entries():
    class Outside(Scripted):
        def location(self):
            return "outside"

    for i, token in enumerate(["PX57", "CtQx", "VK3B", "αβχ91", "Z0428", "920DB", "Hx_7"]):
        h = Plate()
        h.id = f"outside-{i}"
        p = Outside([_reply("OK", [_wells_entry(["A3"], name=token)]), _reply("OK")])
        first = _ask(h, p, f"Name A3 {token}.", new=True)
        assert first["bundle"]["entries"][0]["values"]["name"] == token
        preview = tasks.outgoing(h, "chat", {"message": f"Compare {token} with A4."}, names="codes")
        _ask(h, p, f"Compare {token} with A4.")
        assert preview["history"] and preview["bundle"] and len(p.sent[-1]) >= 4
        assert token not in json.dumps([p.sent, preview], ensure_ascii=False)


def test_partial_corrections_rebuild_waiting_values_and_their_evidence():
    for w, other in [("A3", "A4"), ("C7", "B4")]:
        original = _wells_entry([w, other], dilution=10, matrix="serum")
        for next_fill in [[], [original], [_wells_entry([w], dilution=2)]]:
            h = Plate()
            p = Scripted([_reply("OK", [original]), _reply("OK", next_fill), _reply("OK"), _reply("OK")])
            _ask(h, p, f"{w} and {other} are serum diluted 1:10.", new=True)
            _ask(h, p, f"Sorry, make {w} 1:2.")
            for text, value in [(f"Actually {w} is plasma.", 2), (f"Actually {w} is 1:3 or 1:5.", None)]:
                entries = _ask(h, p, text)["bundle"]["entries"]
                seen = {}
                for e in entries:
                    for well in e["values"]["wells"]:
                        for field in ("matrix", "dilution"):
                            if field in e["values"]:
                                assert (well, field) not in seen
                                seen[well, field] = e["values"][field]
                                assert e["edits"][0]["wells"][well][field] == seen[well, field]
                assert seen[w, "matrix"] == "plasma" and seen.get((w, "dilution")) == value
                assert seen[other, "matrix"] == "serum" and seen[other, "dilution"] == 10


def test_withdrawn_or_ambiguous_tops_invalidate_a_waiting_confirmation():
    for text in ["Actually the IL-6 top is unknown.", "Sorry, make that 1500 or 1800 pg/mL.",
                 "Actually the top is 0 pg/mL."]:
        old = _panel_entry([("B4", "IL-6", "9000")])
        for fill in [[], [old]]:
            h = Plate()
            p = Scripted([_reply("OK", [old]), _reply("OK", fill)])
            _ask(h, p, "IL-6 on B4 top 9 ng/mL. I verified the lot certificate.", new=True)
            e = _ask(h, p, text)["bundle"]["entries"][0]
            assert e["check"] == "please check" and e["origins"].get("B4.top") != "you said"
            assert e["values"]["beads"][0]["top"] is None
            assert not e["values"]["top_confirmed"] and not e["edits"][0]["panel"]["top_confirmed"]


def test_latest_explicit_well_fields_survive_an_empty_or_stale_model_reply():
    fields = [
        ("name", "Orbit", "Babel", "Name A3 Orbit.", "Actually, name A3 Babel."),
        ("group", "LPS", "Wash", "A3 is group LPS.", "Correction, A3 is group Wash."),
        ("replicate", 1, 2, "A3 is replicate 1.", "Actually A3 is replicate 2."),
        ("type", "control", "sample", "A3 is a control.", "Actually A3 is a sample."),
    ]
    for field, old, new, message, correction in fields:
        stale = _wells_entry(["A3"], **{field: old})
        for fill in ([], [stale]):
            h = Plate()
            p = Scripted([_reply("OK", [stale]), _reply("OK", fill)])
            _ask(h, p, message, new=True)
            e, = _ask(h, p, correction)["bundle"]["entries"]
            assert e["values"][field] == new and e["origins"][field] == "you said"
            assert e["edits"][0]["wells"]["A3"][field] == new and not h.applied


def test_overbroad_proposals_keep_only_the_wells_in_the_current_assignment():
    for current, extra in [("A5", "A6"), ("C7", "B4"), ("A6", "A3")]:
        h = Plate()
        p = Scripted([_reply("OK", [_wells_entry(["A3", "A4"], dilution=2, matrix="serum")]),
                      _reply("OK", [_wells_entry([current, extra], dilution=5, matrix="plasma")])])
        _ask(h, p, "A3 and A4 are serum, 1:2. The control is 1:10.", new=True)
        result = _ask(h, p, f"Make {current} plasma at 1:5.")
        entry, = result["fill"]
        assert entry["values"] == dict(wells=[current], matrix="plasma", dilution=5)
        assert entry["check"] == "please check" and current in entry["check_items"][0]
        assert set(entry["edits"][0]["wells"]) == {current}
        assert not h.applied


def correction_cases():
    # Alternate a new instruction, an implicit correction and a scoped restatement.
    for field, old, new, other, start, endings in [
        ("dilution", 16, 2, 40, "Use 1:16 for wells A3 and A4.",
         ["Please replace that dilution with 1:2.", "Sorry, make that 1:2.", "Those two should both be diluted 1:2.",
          "No, use 1:2 for both wells.", "I checked my notes. The dilution was 1:2.", "I was wrong. Both were diluted 1:2.",
          "Actually A3 and A4 are 1:2, not 1:16.", "Use 1:2 instead of 1:16.", "Change the dilution factor to 2."]),
        ("matrix", "serum", "plasma", "urine", "A3 and A4 are serum.",
         ["Please replace that matrix with plasma.", "Sorry, make that plasma.", "No, plasma for both.",
          "The sample matrix was plasma.", "A3 and A4 are plasma, not serum."]),
        ("group", "Rest", "Wash", "LPS", "A3 and A4 are in group Rest.",
         ["Please replace that group with Wash.", "Sorry, make that Wash.", "No, group Wash for both.",
          "The group was Wash.", "Change the group for A3 and A4 to Wash.", "Use Wash instead of Rest."]),
        ("name", "North", "South", "East", "A3 and A4 are from donor North.",
         ["Please replace that name with South.", "Sorry, make that South.", "No, donor South for both.",
          "The sample name was South.", "Change the name for A3 and A4 to South.", "Use South for the sample name."]),
        ("top", "8000", "6750", "1234", "IL-6 on bead B4 has a top of 8 ng/mL. I verified the lot certificate.",
         ["Please replace that top standard with 6.75 ng/mL.", "Sorry, make that 6.75 ng/mL.",
          "No, 6750 pg/mL.", "The top standard was 6750 pg/mL.", "IL-6 top is 6,75 ng/mL."]),
        ("layout", "cols12-side-blank-top", "rowsAB-below", "cols12-side-top-first",
         "Standards in columns 1 and 2, duplicates side by side, blank in row A.",
         ["Please replace that layout with rows A and B.", "Sorry, make that rows A and B.",
          "No, rows A and B.", "Use rows A-B for the standards.", "The layout was rows A and B."]),
    ]:
        def row(x):
            if field == "top":
                return _panel_entry([("B4", "IL-6", x)])
            if field == "layout":
                return dict(_wells_entry([]), form="standards", preset=x)
            return _wells_entry(["A3", "A4"], **{field: x})

        for message in endings:
            for answer in (new, old, None, other):
                yield field, start, message, row(old), [] if answer is None else [row(answer)], new


@pytest.mark.parametrize("field,start,message,initial,reply,expected", list(correction_cases()))
def test_accept_all_uses_only_the_latest_assignment(field, start, message, initial, reply, expected):
    from legendplex_analyzer.engine import plate

    h = Plate()
    answer = _reply("OK", reply, True)
    if reply == [initial]:
        role = "standard layout" if field == "layout" else field
        answer["questions"] = [{"text": f"Should I keep the previous {role}?", "options": ["Yes", "No"]}]
    p = Scripted([_reply("OK", [initial]), answer, _reply("OK", [initial])])
    first = _ask(h, p, start, new=True)["bundle"]
    assert first
    result = _ask(h, p, message)
    assert not h.applied and not result["questions"]
    assert result["bundle"]["id"] != first["id"]
    conv = tasks.conversation(h.id)
    with pytest.raises(ValueError):
        tasks.apply_bundle(h, conv, first["id"])
    # A later model replay is not new evidence for the original value.
    again = _ask(h, p, "Check the reporter channel.")
    for bundle in (result["bundle"], again["bundle"]):
        origin = "earlier" if bundle is again["bundle"] else "you said"
        entry, = bundle["entries"]
        if field == "layout":
            assert entry["values"]["preset"] == expected and entry["origins"]["preset"] == origin
        elif field == "top":
            assert entry["values"]["beads"][0]["top"] == float(expected)
            assert entry["origins"]["B4.top"] == origin and not entry["values"]["top_confirmed"]
        else:
            assert entry["values"][field] == expected and entry["origins"][field] == origin
    tasks.apply_bundle(h, conv, again["bundle"]["id"])
    assert not h.applied
    keep_earlier(h)
    session = h.state()["session"]
    if field == "top":
        assert session["panel"]["beads"][0]["top"] == float(expected)
    elif field == "layout":
        assert session["wells"] == plate.preset_wells(expected)
    else:
        assert [session["wells"][w][field] for w in ("A3", "A4")] == [expected, expected]


@pytest.mark.parametrize("retraction", ["Replace that dilution for A3 with 1:1,23,45.", "Actually, not 1:5."])
def test_matrix_limits_a_dilution_correction_and_a_retraction_cannot_be_accepted(retraction):
    h = Plate()
    rows = [_wells_entry(["A3"], matrix="plasma", dilution=16), _wells_entry(["A4"], matrix="serum", dilution=8)]
    p = Scripted([_reply("OK", rows), _reply("OK", [_wells_entry(["A3", "A4"], dilution=16)]),
                  _reply("OK", rows)])
    _ask(h, p, "A3 is plasma at 1:16. A4 is serum at 1:8.", new=True)
    result = _ask(h, p, "No, 1:5 for the plasma wells.")
    assert not result["questions"]
    def waiting(answer):
        return tasks.CH._waiting_wells(answer["bundle"]["entries"])
    assert waiting(result) == {"A3": dict(matrix="plasma", dilution=5), "A4": dict(matrix="serum", dilution=8)}
    answer = _ask(h, p, retraction)
    assert answer["questions"] and "dilution" not in waiting(answer)["A3"]
    tasks.apply_bundle(h, tasks.conversation(h.id), answer["bundle"]["id"])
    assert not h.applied
    keep_earlier(h)
    assert "dilution" not in h.state()["session"]["wells"]["A3"]
    # With no wells named the retraction applies to every waiting dilution.
    assert h.state()["session"]["wells"]["A4"].get("dilution") == (8 if "A3" in retraction else None)


@pytest.mark.parametrize("offline", [True, False])
def test_no_model_answer_still_replaces_the_pending_factor(offline):
    class Missing(Scripted):
        def _complete(self, messages, schema, options):
            if offline and self.sent:
                raise tasks.ProviderError("Offline", "unreachable")
            return super()._complete(messages, schema, options)

    h = Plate()
    p = Missing([_reply("OK", [_wells_entry(["A3"], dilution=16)]), {}, {}])
    _ask(h, p, "A3 is diluted 1:16.", new=True)
    result = _ask(h, p, "Please replace that dilution with 1:2.")
    assert not h.applied and not result["questions"]
    tasks.apply_bundle(h, tasks.conversation(h.id), result["bundle"]["id"])
    assert h.state()["session"]["wells"]["A3"]["dilution"] == 2
