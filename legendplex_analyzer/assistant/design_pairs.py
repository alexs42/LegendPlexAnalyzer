"""Keep a bead, its analyte and any amount in the same printed clause."""
from __future__ import annotations

import re

from ..engine.numbers import read_number
from . import chat as CH
from . import design_tables as tables
from . import evidence as E
from .design_agreement import USER, identity

CODE = r"[AB](?:1[0-4]|[1-9])"
_CODES = re.compile(rf"(?i)(?<![\w-]){CODE}(?![\w-])")
_NOT_BEAD = re.compile(r"(?i)\b(?:well|row|column|sample|tube|clone|cat(?:alogue|alog)?|rack|position|measured|"
                       r"limit|result|control|without|never|not|no|or|except|in|from|into|using|diluted)s?\b")
_NAME = r"([\wα-ω][\wα-ω./+‐‑–-]*(?: [\wα-ω+./‐‑–-]+){0,6}?)"
_LEFT = re.compile(rf"(?i)(?:bead\s+)?({CODE})(?:\s+(?:is|carries|has|for|with|corresponds to)\s+|"
                   rf"\s*[:=|–—]\s*|\s*\(\s*|\s+)"+_NAME+r"\)?")
_RIGHT = re.compile(rf"(?i){_NAME}(?:\s+(?:is\s+)?(?:on|uses|maps to|goes with|is)\s+(?:bead\s+)?|"
                    rf"\s*\(\s*(?:bead\s+)?|\s*[:=|–—]\s*(?:bead\s+)?)({CODE})\)?")
_TAIL = re.compile(r"(?i)(?:\s*[,|:–—=]\s*|\s+)(?:(?:the\s+)?(?:top|highest|stock|at)\b"
                   r"(?:\s+standard)?(?:\s+(?:is|of|at))?\s*[:=]?\s*)?"
                   r"([\d.,' \u00a0\u202f]+)(?:\s*([fpnumµμ]g\s*(?:/|per)\s*ml))?\)?$")
_NOTE = re.compile(r"(?i)^(?:(?:correction|erratum|note|update|corrected|revision|amendment|for this lot)\b[^:]{0,70}:\s*)")
_SENTENCES = re.compile(r"[\n;•]+|(?<=[.!?])\s+")
_PARTS = re.compile(rf"(?i)\s+and\s+|,\s*(?=(?:bead\s+)?{CODE}\b|[\w.-]+\s+(?:(?:is\s+)?on\b|\((?:bead\s+)?{CODE}))")


def _parts(line):
    line = _NOTE.sub("", line.strip(" .•\t"))
    if len(_CODES.findall(line)) > 1:
        pieces = _PARTS.split(line)
        if any(len(_CODES.findall(x)) != 1 for x in pieces):
            return
        yield from pieces
    else:
        yield line


def _pair(part, caption):
    part = part.strip(" .•\t")
    if _NOT_BEAD.search(part) or len(_CODES.findall(part)) != 1:
        return
    amount, unit = None, None
    if end := _TAIL.search(part):
        part = part[:end.start()].strip()
        keys = tables.units(end[2] or "") or caption
        if len(keys) == 1:
            unit = next(iter(keys))
            try:
                amount = read_number(E.Words([end[1]]).normalize_numbers(end[1].strip()))
            except ValueError:
                pass
    if m := _LEFT.fullmatch(part):
        code, name = m.groups()
    elif m := _RIGHT.fullmatch(part):
        name, code = m.groups()
    else:
        return
    if (re.search(r"(?i)\b(?:lot|is|on|at|and|with|beads?|has|carries|top|for|receptor|antibody|binding protein)\b", name)
            or name.isdecimal() or re.fullmatch(r"(?i)(?:plasma|serum|lysate|neat|undiluted|blank|empty|unused|standard|buffer)", name)):
        return
    if (not caption and not amount and not re.search(r"(?i)\bbead\b", part)
            and not re.search(r"\d|[-α-ω]", name) and CH.fold(name) not in CH.library_analytes()):
        return
    return code.upper(), name, amount, unit


def read(book, text, source):
    """The model can challenge these readings. It never supplies a missing name."""
    caption, rest = set(), []
    for i, sentence in enumerate(_SENTENCES.split(text), 1):
        if not sentence.strip():
            continue
        origin = source if source == USER else dict(source, place=f"statement {i}")
        pairs = [p for part in _parts(sentence) if (p := _pair(part, caption))]
        if not pairs:
            rest.append(sentence)
            if c := tables.caption_units(sentence):
                caption = c
            elif _CODES.search(sentence):
                caption = set()
            continue
        for code, name, amount, unit in pairs:
            if (not caption and re.fullmatch(rf"(?i){CODE}\s+{_NAME}", sentence.strip(" ."))
                    and not re.search(r"(?i)\b(?:analytes?|beads?|kit|panel)\b", text)):
                rest.append(sentence)
                continue
            book.bead(dict(analyte=name, id=code, top=amount), unit, origin)
            if amount and unit:
                book.observations[f"bead:{identity(name)}:unit"].append((unit, origin))
                book.observations["panel:unit"].append((unit, origin))
                # With no printed display heading, convert prose amounts to the panel unit.
                display = E.UNIT_NAMES[unit] if caption else book.unit
                book.add("panel:unit", display, origin)
                converted = amount * E.UNIT_FACTORS[unit] / E.UNIT_FACTORS[E.unit_key(display)]
                if converted != amount:
                    book.notes.append(f"{name} is listed in {E.UNIT_NAMES[unit]} and reads as {converted:g} {display}.")
    return rest


def challenges(book, text, source):
    """Record explicit alternate pairs even inside longer notes and model explanations."""
    for sentence in _SENTENCES.split(text):
        if not _CODES.search(sentence):
            continue
        for part in list(_parts(sentence)) or [sentence]:
            pair = _pair(part, set())
            if pair and (not source.get("model") or identity(pair[1]) in book.names or
                         re.search(r"(?i)\bbead\b", part)):
                code, name, amount, unit = pair
                book.link(name, code, source)
                if source.get("model") and amount and unit:
                    book.claims[f"bead:{identity(name)}:top"].append((f"{amount} {unit}", source))
                continue
            for token, name in tuple(book.names.items()):
                # A note may have a preamble, an old code or an explanation after the pair.
                label = r"(?<![\w-])" + re.escape(name) + r"(?![\w-])"
                if (re.search(label, part, re.I) and
                        re.search(r"(?i)\b(?:correction|erratum|corrected|revised|actually|instead|changed|swap|replace)\b", part)):
                    for code in _CODES.findall(part):
                        book.link(name, code, source)
                for pattern in (label + rf"\s*(?:is |belongs )?(?:on |[=:–—(]\s*)(?:bead\s+)?({CODE})\b",
                                rf"\b({CODE})\s*(?:carries|has|is|[=:–—(])\s*" + label):
                    for m in re.finditer(pattern, part, re.I):
                        book.link(name, m[1], source)
