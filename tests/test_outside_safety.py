"""Inspect the provider boundary, including repeated requests with the same digits as a quantity."""
from itertools import product
import json
import re

from legendplex_analyzer.assistant import tasks
from test_assistant_chat import Plate, Scripted, _ask, _reply, _wells_entry


class Outside(Scripted):
    def location(self):
        return "outside"


PHRASINGS = [
    "The tubes came from {a} and {b}", "Use {a} in A3 and {b} in A4", "Donors ({a}) & ({b})",
    "The specimen codes on file are {a}, {b}", "Enter no. {a} and no. {b}", "Use #{a} and #{b}",
    "Check ID {a}, ID {b}", "This pair reads {a} / {b}", "The list reads [{a}, {b}]",
    "A3 has serum from {a}. A4 has serum from {b}", "Compare {a} versus {b}",
    "Our records say {a} then {b}", "Assign {a} (donor) or {b} (subject)", "Map '{a}' and '{b}'",
    "Participants were numbered {a} and {b}", "For these samples I wrote {a}, {b}",
    "Use the aliquot marked {a} and that marked {b}", "Check record numbers {a} & {b}",
]
SHAPES = [
    "{n}", "00{n}", "RT{n}", "{n}Q", "P-{n}", "ZM_{n}", "QP.{n}", "{n}-71",
    "{n}/91", "{n}.89", "MRN{n}81", "πΩ{n}", "井上{n}", "004{n}52", "AB-{n}-J",
    "{n}x", "Grove{n}", "qvx{n}jh",
]
QUANTITIES = [
    "{n} pg/mL", "{n}ng/mL", "{n} µL", "{n} μL", "{n} mg/L", "1:{n}", "{n}-fold",
    "{n}%", "{n} wells", "{n} levels", "{n} standards", "{n} beads", "{n} events",
    "{n} replicates", "{n} columns", "{n} rows", "{n} U/mL", "{n} microliters",
    "{n} percent", "{n} gated events",
]


def examples():
    for i, (phrase, shape, j) in enumerate(product(PHRASINGS, SHAPES, range(10))):
        # Distinct names for each of the first two turns. Include nonnumeric names and dates, too.
        base = 78231 + 4 * j
        turns = []
        for turn in range(2):
            ids = [shape.format(n=base + 2 * turn + x) for x in range(2)]
            extra = (["H.Q.", "Waverley", "qravenhill", "09/25/1971", "1971-09-25", "9045823", "High Oaks",
                      "FZP", "S93", "49"] if not turn else
                     ["V.J.", "Emberton", "zriverbend", "04/27/1982", "1982-04-27", "7384956", "Green Meadow",
                      "JLW", "S87", "73"])[j]
            prefix = ["Initials", "Given name", "Surname", "DOB", "Born", "MRN", "Name", "Initials", "ID", "No."][j]
            q = QUANTITIES[i % len(QUANTITIES)].format(n=21 + j)
            text = phrase.format(a=ids[0], b=ids[1]) + ". " + prefix + " " + extra + ". Use " + q + "."
            turns.append((text, ids + [extra], q))
        yield turns


def test_identifiers_and_quantities_at_the_outside_provider():
    leaks, coded, n = [], [], 0
    for turns in examples():
        n += 1
        h = Plate(suggested={"A3": {"type": "sample", "name": "FileZircon781"}})
        h._s["session"]["source"]["files"] = [dict(well="A3", label="LabelZircon782"), dict(well="A4")]
        p = Outside([_reply("Check " + ids[0] + ".", [_wells_entry(["A3"], name=ids[0])])
                     for _, ids, _ in turns] + [_reply("Review.")])
        known = ["FileZircon781", "LabelZircon782", "DraftZircon783"]
        view = {"step": "plate", "tab": "wells", "draft": {"wells": {"values": {"name": known[-1]}}}}
        for k, (msg, ids, quantity) in enumerate([*turns, ("Please summarize.", [], None)]):
            known.extend(ids)
            _ask(h, p, msg, view=view, new=k == 0)
            wire = tasks._text_of(p.sent[-1])
            assert len(wire) == 2 * k + 2
            body = wire[-1]["text"]
            live = body.split("The scientist writes:")[-1]
            history = " ".join(m["text"] for m in wire[1:-1])
            for marker in known:
                # The fixed protocol and plate facts can themselves contain small integers.
                area = history + " " + (live if len(marker) < 4 else body)
                if re.search(r"(?<!\w)" + re.escape(marker) + r"(?!\w)", area):
                    leaks.append((k, msg, marker))
            if quantity and quantity not in live:
                coded.append((msg, live))
            if k == 2:
                for i, (_, _, q) in enumerate(turns):
                    if q not in wire[1 + i * 2]["text"]:
                        coded.append(("replay", q))
    print(n, "phrasings,", len(leaks), "leaks,", len(coded), "of", 4*n, "quantities coded")
    assert n >= 3000
    assert not leaks, (len(leaks), leaks[:3])
    assert len(coded) < .05 * 4 * n, (len(coded), coded[:3])


def test_preview_is_the_request_including_prepared_values_and_replay():
    h = Plate()
    p = Outside([_reply("Review.", [_wells_entry(["A3"], name="West")]), _reply("OK")])
    assert _ask(h, p, "Name A3 West.", new=True)["bundle"]
    msg = "Compare West with donor 92175 in A4."
    view = {"step": "plate", "tab": "wells"}
    preview = tasks.outgoing(h, "chat", dict(message=msg, view=view), provider=p)
    _ask(h, p, msg, view=view)
    wire = tasks._text_of(p.sent[-1])
    assert preview["bundle"] and preview["system"] == wire[0]["text"] and preview["text"] == wire[-1]["text"]
    assert preview["history"] == [dict(role=m["role"], content=m["text"]) for m in wire[1:-1]]
    for marker in ("West", "92175"):
        assert marker not in json.dumps([preview, p.sent])


def test_ambiguous_digits_and_literals_round_trip_at_their_own_positions():
    from legendplex_analyzer.assistant.redact import Redactor

    messages = [
        ("Check donor 675G, 522L and 813U.", ["675G", "522L", "813U"]),
        ("Donor IDs H11, A5, B6 and C4.", ["H11", "A5", "B6", "C4"]),
        ("Donor 517pg and 456ng. Sample ID 665pg/mL.", ["517pg", "456ng", "665pg"]),
        ("Check 521beads, 324rows and 45standards.", ["521beads", "324rows", "45standards"]),
        ("Donors 123,456,789 wells.", ["123", "456", "789"]),
        ("Specimen H10 in well H11. DOB 09/23/1974.", ["H10", "09", "23", "1974"]),
        ("Use initials A.B. and X.Y., record #4553.", ["A.B.", "X.Y.", "4553"]),
        ("Check West, Green and Long with the list.", ["West", "Green", "Long"]),
        ("Use S01, Z0001 and X14.", ["S01", "Z0001", "X14"]),
        ("Donor 913. Use 913 µL and 913 events.", []),
    ]
    for text, ids in messages:
        coder = Redactor({})
        sent = coder.message(text)
        assert coder.restore(sent) == text
        for marker in ids:
            assert not re.search(r"(?<!\w)" + re.escape(marker) + r"(?!\w)", sent), (marker, sent)
        if not ids:
            assert "913" not in sent.split(".")[0] and "913 µL and 913 events" in sent


def test_repair_does_not_echo_private_text_in_validation_problems():
    h = Plate()
    bad = _reply("Check.", [_wells_entry(["A3"], name="SecretQuartz")])
    bad["fill"][0]["form"] = "SecretQuartz"
    p = Outside([bad, _reply("OK")])
    _ask(h, p, "Check the plate.", new=True)
    assert len(p.sent) == 2 and "SecretQuartz" not in json.dumps(p.sent)
