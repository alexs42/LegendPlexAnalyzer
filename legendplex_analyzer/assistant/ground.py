"""Numbers in an answer: references to facts are filled in, numbers written directly are checked.

The model is asked to write every number as a reference to a fact, ``{C4.A6.signal}``; the application replaces
the reference by the value from the facts. A reference to a key that was not sent is marked. A number written
directly as digits is compared with the facts that belong to the wells and analytes named in the same sentence
(with all facts when the sentence names none); a number that matches none of them, allowing for rounding, is
marked so that the interface can underline it. Small whole numbers (up to 12) are not checked, because they
are mostly counts and levels in ordinary words, and numbers that occur in the instructions or the question
(such as the accepted recovery of 75 to 125%) are allowed.
"""
from __future__ import annotations

import math
import re

from .context import fmt_fact
from .evidence import numeric_tokens

REF = re.compile(r"\{([A-Za-z0-9_@.\-]+)\}")
WELL = re.compile(r"\b[A-H](?:1[0-2]|[1-9])\b")
BEAD = re.compile(r"\b[AB]\d{1,2}\b")
PROTECTED = re.compile(r"\b(?:[A-H](?:1[0-2]|[1-9])|[AB]\d{1,2}|[45]PL|C[0-9]|S\d{2}|D\d{2}|[A-Za-z]+_\d{2}|"
                       r"IL-\d+[A-Za-z0-9]*|[A-Za-z]+-?\d+[A-Za-z]*)\b")
BOUNDARY = re.compile(r"[.!?](?=\s|$)|\n")


def sentences(text: str):
    """Start and end of each sentence: a full stop, question or exclamation mark followed by a space ends one."""
    start = 0
    for m in BOUNDARY.finditer(text):
        yield start, m.end()
        start = m.end()
    if start < len(text):
        yield start, len(text)


def fill_references(text: str, values: dict) -> tuple[str, list[dict]]:
    """Replace ``{key}`` by its value. Returns the text and the list of references with their outcome."""
    marks: list[dict] = []
    out, pos = [], 0
    for m in REF.finditer(text or ""):
        key = m.group(1)
        out.append(text[pos:m.start()])
        start = sum(len(s) for s in out)
        if key in values:
            shown = fmt_fact(values[key]).strip('"')
            out.append(shown)
            marks.append({"start": start, "end": start + len(shown), "text": shown, "key": key, "kind": "reference"})
        else:
            shown = f"[{key}?]"
            out.append(shown)
            marks.append({"start": start, "end": start + len(shown), "text": shown, "key": key,
                          "kind": "unknown_reference",
                          "explanation": "The answer refers to a fact that was not sent to the model."})
        pos = m.end()
    out.append((text or "")[pos:])
    return "".join(out), marks


def _numbers(text: str):
    """Keep offsets in the original prose while checking the canonical value."""
    for m, canonical, _ in numeric_tokens(text):
        a, b = m.span()
        if a and text[a - 1] in "+-−":
            a -= 1
            if canonical and text[a] != "+":
                canonical = "-" + canonical
        if re.match(r"\w", text[b:]) and not re.match(r"[fnpuµμm]g\s*(?:/|per)\s*ml\b", text[b:], re.I):
            continue
        yield a, b, canonical


def _matches(v: float, raw: str, candidates: list[float]) -> bool:
    dec = 6 if "e" in raw.lower() else len(raw.partition(".")[2])
    for f in candidates:
        if f is None or not math.isfinite(f):
            continue
        if abs(v - f) <= 0.5 * 10 ** (-dec) + 1e-9:
            return True
        if f != 0 and abs(v - f) / abs(f) <= 0.01:
            return True
        # Integers written without decimals for large values: 12300 for 12345, three significant digits.
        if f != 0 and dec == 0 and abs(v) >= 100:
            mag = math.floor(math.log10(abs(f)))
            if abs(round(f, -mag + 2) - v) <= 0.5 * 10 ** max(mag - 2, 0):
                return True
    return False


def _numeric(values: dict) -> dict[str, float]:
    out = {}
    for k, v in values.items():
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, (int, float)) and math.isfinite(v):
            out[k] = float(v)
    return out


def check_numbers(text: str, values: dict, also_allowed: str | list[str] = "", skip: list[tuple[int, int]] | None = None) -> list[dict]:
    """Mark numbers written directly that do not match the facts of the wells and analytes named nearby."""
    numeric = _numeric(values)
    messages = also_allowed if isinstance(also_allowed, list) else [also_allowed or ""]
    allowed = [abs(float(v)) for message in messages for _, _, v in _numbers(message) if v is not None]
    skip = skip or []
    marks = []
    text = text or ""
    numbers = iter(_numbers(text))
    current = next(numbers, None)
    for s_start, s_end in sentences(text):
        sentence = text[s_start:s_end]
        wells = set(WELL.findall(sentence))
        beads = set(BEAD.findall(sentence))
        if wells or beads:
            cand = [v for k, v in numeric.items()
                    if any(part in wells or part in beads for part in re.split(r"[.@]", k))]
            # facts of the plate and of the curve are always relevant
            cand += [v for k, v in numeric.items() if k.startswith("plate.")]
        else:
            cand = list(numeric.values())
        protected = [(m.start(), m.end()) for m in PROTECTED.finditer(sentence)]
        while current and current[0] < s_end:
            a, b, canonical = current
            current = next(numbers, None)
            if any(s <= a < e for s, e in skip) or any(s <= a - s_start < e for s, e in protected):
                continue
            raw = text[a:b]
            if canonical is not None:
                v = float(canonical)
                if _matches(abs(v), canonical, allowed) or (v.is_integer() and abs(v) <= 12 and "." not in canonical):
                    continue
                if _matches(v, canonical, cand):
                    continue
            marks.append({"start": a, "end": b, "text": raw, "kind": "unmatched_number",
                          "explanation": "This number does not occur in the facts that were sent for the wells "
                                         "and analytes named in this sentence."})
    return marks


def ground_text(text: str, values: dict, also_allowed: str | list[str] = "") -> tuple[str, list[dict]]:
    """Fill in references, then check the remaining numbers. Returns the final text and all marks."""
    filled, refs = fill_references(text, values)
    skip = [(m["start"], m["end"]) for m in refs]
    return filled, refs + check_numbers(filled, values, also_allowed, skip)
