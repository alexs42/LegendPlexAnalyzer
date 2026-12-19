"""Numeric identifiers and assay quantities can have the same spelling in one conversation."""
import re

from legendplex_analyzer.assistant import redact, tasks


def identifiers():
    for number in ("073", "381", "52", "90711"):
        for role in ("donor", "subject", "patient", "participant", "sample", "specimen", "animal", "mouse",
                     "case", "ID", "No.", "#"):
            for phrase in ("{r} {n}", "{r}: {n}", "{r} #{n}", "{r} = {n}", "{r} is {n}",
                           "{r} for well A3 is {n}", "{n} is the {r}", "{n} as the {r}",
                           "{n} ({r})", "{n} {r}", "{r} {n} and 639", "{r} {n}, 639 & 854"):
                yield "Use " + phrase.format(r=role, n=number) + " in A3.", [number] + [
                    n for n in ("639", "854") if n in phrase]
        for role in ("donors", "subjects", "participants", "patients", "specimens", "samples", "mice", "animals"):
            yield f"The {role} for A3 and A4 are {number} and 639 respectively.", [number, "639"]
            yield f"The {role} codes for wells A3 and A4 are {number}, 639.", [number, "639"]
            yield f"{number} and 639 are the {role}.", [number, "639"]
            yield f"{number} and 639, the {role} for A3 and A4.", [number, "639"]
            yield f"Compare {role} {number} (A3) and 639 (A4).", [number, "639"]
            yield f'Use {role} "{number}", "639", and "854".', [number, "639", "854"]
            yield f"The {role} have IDs {number}/639/854.", [number, "639", "854"]
        for source in ("serum from", "plasma from", "blood from", "aliquot of", "donor No.", "sample ID"):
            yield f"In A3 use the {source} {number}.", [number]


def test_generated_identifiers_on_first_later_and_replayed_requests():
    cases = list(identifiers())
    assert len(cases) >= 500
    for text, ids in cases:
        first = redact.Redactor({})
        initial = first.message(text)
        # Recreate the code table for a later request as prepare_args does.
        later = redact.Redactor({})
        redact.register_message(later, text)
        follow = later.message("Compare " + " and ".join(ids) + " in A3.")
        history = tasks.history_messages({"exchanges": [{"message": text, "text": text}], "pending": {}}, later)
        for sent in [initial, follow, *(m["content"] for m in history)]:
            for number in ids:
                assert not re.search(r"(?<!\w)" + number + r"(?!\w)", sent), (text, sent)
                code = later.code("sample", number)
                assert code != number and code in sent and number in later.restore(sent), (text, sent, code)


def quantities():
    for number in ("1", "2", "8", "24", "96", "381", "5000", "1234567"):
        for prefix in ("Sample", "A3 contains", "For donor 639 use", "Subject 639 has", "Specimen", "Patient 639,"):
            for form in ("{n} pg/mL", "{n}ng/mL", "{n} µg/mL", "{n} mg/L", "{n} µL", "1:{n}", "1/{n}",
                         "{n}-fold", "{n}x", "{n} wells", "{n} levels", "{n} beads", "{n} events", "{n}%",
                         "{n} U/mL", "{n} cells/mL", "{n} sample wells", "{n} calibration levels",
                         "dilution factor of {n}", "{n} ± 2 pg/mL"):
                quantity = form.format(n=number)
                yield number, f"{prefix} {quantity} in well A3 on bead B4.", quantity


def test_generated_quantities_even_when_the_same_digits_name_a_donor():
    cases = list(quantities())
    assert len(cases) >= 500
    for number, text, quantity in cases:
        coder = redact.Redactor({})
        for turn in (text, "Donor " + number + ". " + text):
            sent = coder.message(turn)
            assert "A3" in sent and "B4" in sent, (turn, sent)
            # Slash-separated IDs, mixed tokens and bare factors fall outside
            # the quantity grammar, even if the writer meant a dilution.
            if quantity in (f"1/{number}", f"{number}x", f"dilution factor of {number}"):
                assert quantity not in sent and quantity in coder.restore(sent), (turn, sent)
            else:
                assert quantity in sent, (turn, sent)


def test_identifier_lists_end_at_quantities_and_well_references():
    coder = redact.Redactor({})
    text = "Use donors 381 and 639, 50 µL each at 1:2 in wells A3 and H11. Their top is 1.5E3 pg/mL."
    sent = coder.message(text)
    assert "381" not in sent and "639" not in sent
    assert all(x in sent for x in ("50 µL", "1:2", "A3", "H11", "1.5E3 pg/mL"))
    assert coder.restore(sent) == text
    sent = coder.message("Donor H11 in well H11 and donor D12 in well D12.")
    assert sent.count("H11") == sent.count("D12") == 1
    assert "wells H11 and D12" in coder.message("Use wells H11 and D12.")
