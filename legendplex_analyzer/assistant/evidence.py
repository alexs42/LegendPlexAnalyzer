"""What the operator's own words establish, and what stands in the forms, field by field.

An entry that the Assistant prepares may say that a value comes from the operator ("you said") only when the
value stands in the operator's own messages as a whole, in a fitting role:

* an analyte as a whole name: "IL-12p70" does not confirm "IL-1", and "TNF" is not found inside "TNFR";
* a bead code as a code: "A10" does not confirm "A1", and "well A3" names a well, not a bead;
* a concentration as a number together with its unit ("10 ng/mL"); a number after "top" without a unit is taken in
  the unit of the panel only with a mark that asks the operator to check it;
* a dilution from a dilution expression ("1:50", "1 in 50", "50-fold", "undiluted"); "1:50" does not confirm 1;
* a channel together with its role ("RL1-A for classification"), a session name or operator together with the
  word that says which it is.

What stands in a form counts only for the same field. The assistant's own answers never count.
"""
from __future__ import annotations

from decimal import Decimal
import math
import re
import unicodedata

UNIT_FACTORS = {"fg/ml": 1e-3, "pg/ml": 1.0, "ng/ml": 1e3, "ug/ml": 1e6, "mg/ml": 1e9}
UNIT_NAMES = {"fg/ml": "fg/mL", "pg/ml": "pg/mL", "ng/ml": "ng/mL", "ug/ml": "µg/mL", "mg/ml": "mg/mL"}
GREEK = {"α": "a", "β": "b", "γ": "g", "δ": "d", "κ": "k", "λ": "l", "µ": "u", "μ": "u", "ω": "w", "τ": "t"}
GREEK_WORDS = (("alpha", "a"), ("beta", "b"), ("gamma", "g"), ("delta", "d"), ("kappa", "k"), ("lambda", "l"))
_SMALL = dict(zip(("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                   "fifteen sixteen seventeen eighteen nineteen").split(), range(20)))
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_ONES = "(?:" + "|".join(list(_SMALL)[1:10]) + ")"
_UNDER_100 = "(?:" + "|".join(_SMALL) + "|(?:" + "|".join(_TENS) + ")(?:[ -]+" + _ONES + ")?)"
_UNDER_1000 = rf"(?:(?:(?:a|{_ONES})[ -]+)?hundred(?:[ -]+(?:and )?{_UNDER_100})?|{_UNDER_100})"
_NUMBER_PHRASE = re.compile(
    rf"\b(?:(?:(?:a|{_UNDER_1000})[ -]+)?thousand(?:[ -]+(?:and )?{_UNDER_1000})?|{_UNDER_1000})(?=\b|fold)",
    re.I)


def words_to_digits(text: str) -> str:
    """Read a complete number phrase before looking for evidence of a numeric value."""
    def convert(match):
        total = part = 0
        for word in re.split(r"[ -]+", match[0].lower()):
            if word == "thousand":
                total += (part or 1) * 1000
                part = 0
            elif word == "hundred":
                part = (part or 1) * 100
            elif word not in ("a", "and"):
                part += _SMALL.get(word, _TENS.get(word, 0))
        return str(total + part)
    # Read a decimal before applying its scale. Otherwise "two point five
    # thousand" would turn into "two point 5000".
    def decimal_words(match):
        left = _NUMBER_PHRASE.sub(convert, match[1])
        right = "".join(_NUMBER_PHRASE.sub(convert, match[2]).split())
        return left + "." + right.replace("-", "")
    digit = r"(?:zero|" + _ONES + r"|\d)"
    text = re.sub(rf"\b({_UNDER_1000}|\d+)[ -]+(?:point|comma)[ -]+({digit}(?:[ -]+{digit})*)\b",
                  decimal_words, text, flags=re.I)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s+(thousand|hundred)\b",
                  lambda m: format(float(m[1]) * (100 if m[2].lower() == "hundred" else 1000), ".15g"), text, flags=re.I)
    text = _NUMBER_PHRASE.sub(convert, text)
    text = re.sub(r"\b(\d+)[ -]+(?:point|comma)[ -]+(\d(?:[ -]+\d)*|\d+)\b",
                  lambda m: m[1] + "." + re.sub(r"[ -]", "", m[2]), text, flags=re.I)
    return text


# Match the whole quantity, even when a group is malformed. A trailing group
# must never become independent evidence for a different value.
_MANTISSA = r"(?:\d+(?:(?:[.,'’]+|[ \u00a0\u202f\u2009](?=\d{3}(?!\d)))\d+)*|[.,]\d+)"
_DIGITS = re.compile(
    r"(?<![\w.,])(?:"
    rf"(?:(?P<coefficient>{_MANTISSA})\s*[xX×*·]\s*)?10"
    r"(?:\s*\^\s*(?P<power>[+−-]?\d+)|(?P<super>[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))"
    rf"|(?P<number>{_MANTISSA})(?:[eE](?P<exponent>[+−-]?\d+))?)")
_GROUP_SPACE = re.compile(r"['’ \u00a0\u202f\u2009]")
NUMBER = r"(\d+)(?:\.(\d+))?"


def _reading(raw: str) -> tuple[str | None, str | None, tuple]:
    """Return a fixed reading, its implied decimal mark, or two possible readings."""
    token = _GROUP_SPACE.sub("", raw)
    if token != raw:
        if not re.fullmatch(r"\d{1,3}(?:['’ \u00a0\u202f\u2009]\d{3})+(?:[.,]\d+)?", raw):
            return None, None, ()
    if token.isdigit():
        return token, None, ()
    single = re.fullmatch(r"(\d*)([.,])(\d+)", token)
    if single:
        left, mark, right = single.groups()
        decimal = (left or "0") + "." + right
        if len(right) == 3 and left.lstrip("0") and raw == token:
            return None, None, (decimal, left + right)
        return decimal, mark, ()
    for group, decimal in ((",", "."), (".", ",")):
        if re.fullmatch(r"[1-9]\d{0,2}(?:" + re.escape(group) + r"\d{3})+(?:" + re.escape(decimal) + r"\d+)?", token):
            return token.replace(group, "").replace(decimal, "."), decimal, ()
    return None, None, ()


def _token_reading(m):
    exponent = m["exponent"] or m["power"] or m["super"]
    if exponent is None:
        return _reading(m[0])
    # In scientific notation a single separator in the mantissa is
    # decimal. Expand before normalization so superscripts cannot become
    # trailing digits, and an exponent cannot supply a separate top.
    raw = m["number"] or m["coefficient"] or "1"
    exponent = unicodedata.normalize("NFKC", exponent).replace("−", "-")
    if len(exponent) > 5 or abs(int(exponent)) > 308:
        return None, None, ()
    if re.fullmatch(r"\d*[.,]\d+", raw):
        value, mark = raw.replace(",", "."), "," if "," in raw else "."
    else:
        value, mark, _ = _reading(raw)
    if value is None:
        return None, None, ()
    return format(Decimal(value + "e" + exponent), "f"), mark, ()


def numeric_tokens(text: str):
    """Resolve separators across one message before interpreting individual clauses."""
    tokens = [(m, *_token_reading(m)) for m in _DIGITS.finditer(text)]
    marks = {mark for _, _, mark, _ in tokens if mark}
    decimal = next(iter(marks), ".")
    for m, value, _, choices in tokens:
        if choices and len(marks) <= 1:
            value = choices[0] if decimal in m[0] else choices[1]
        if value and not math.isfinite(float(value)):
            value = None
        yield m, value, choices


def read_words(text: str, readings=None) -> tuple[str, list[dict]]:
    """Keep the original spelling and location alongside each normalized number."""
    questions, parts = [], []
    pos = 0
    for m, value, choices in numeric_tokens(text):
        parts.append(text[pos:m.start()])
        pos = m.end()
        raw = m[0]
        if value is None:
            suffix = re.match(r"\s*[fnpumµμ]g\s*(?:/|per)\s*ml\b", text[pos:], re.I)
            unit = " " + suffix[0].strip() if suffix else ""
            options = [x.rstrip("0").rstrip(".") + unit if "." in x else x + unit for x in choices]
            prompt = (f"Does {raw}{unit} mean {options[0]} or {options[1]}?" if options else
                      f"Please write {raw}{unit} without grouping separators.")
            questions.append({"text": prompt, "options": options, "number": raw, "offset": m.start()})
        if readings is not None and (not raw.isdecimal() or value is None):
            # Names, Greek letters and number words can change the length of the prefix.
            start = len(_clean(words_to_digits("".join(parts))))
            readings[start] = {"raw": raw, "value": value, "question": questions[-1] if value is None else None}
        parts.append(value or "unresolved")
    parts.append(text[pos:])
    return words_to_digits("".join(parts)), questions


UNIT_RE = r"(fg|pg|ng|ug|mg)\s*(?:/|per)\s*ml\b"
_QUANTITY = r"(?:\d+(?:\.\d+)?|unresolved)"
_TOP_LIST = re.compile(r"\btops?\b(?:\s+(?:standards?|concentrations?))?(?:\s+in (?:that )?order)?"
                       r"\s*(?:are|of|:|=)?\s*((?:" + _QUANTITY + r"\s*/\s*)+" + _QUANTITY + r")\s*" + UNIT_RE)
WELL_WORDS = re.compile(r"\b(wells?|columns?|rows?|in|at)\s*$")
ROLE_WORDS = {"classification": r"classif\w*|identity|bead (?:dye|channel)|apc",
              "reporter": r"reporter|detection|\bpe\b|phycoerythrin|signal channel",
              "fsc": r"forward(?: scatter)?|\bfsc\b", "ssc": r"side(?: scatter)?|\bssc\b", "time": r"\btime\b"}


def norm(text: str) -> str:
    return _clean(read_words(str(text or ""))[0])


def _clean(text: str) -> str:
    """Lower case, accents removed, Greek letters and their names as Latin letters."""
    t = unicodedata.normalize("NFKC", str(text or "")).lower()
    for g, latin in GREEK.items():
        t = t.replace(g, latin)
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    for word, latin in GREEK_WORDS:
        t = re.sub(rf"(?<![a-z])({word})\b", latin, t)
    t = re.sub(r"\b(fg|pg|ng|ug|mg)\s+per\s+ml\b", r"\1/ml", t)
    return t


def _num(whole: str, frac: str | None) -> float:
    return float(whole + ("." + frac if frac else ""))


def unit_key(unit: str | None) -> str | None:
    """'ng/mL', 'ng per ml', 'µg/ml' -> the key of UNIT_FACTORS, or None."""
    if not unit:
        return None
    u = norm(unit).replace(" ", "").replace("per", "/")
    return u if u in UNIT_FACTORS else None


def name_pattern(value: str) -> re.Pattern | None:
    """A pattern for a whole name: its letters and numbers in order, with optional separators between groups, and
    no letter or digit directly before or after."""
    parts = re.findall(r"[^\W\d_]+|\d+(?:\.\d+)?", norm(value))
    if not parts:
        return None
    body = r"[\s\-_/.]?".join(re.escape(p) for p in parts)
    return re.compile(r"(?<![^\W_])" + body + r"(?![^\W_])")


def clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"[;\n]|[,.](?!\d)|\band\b|\bthen\b|\bwhile\b", text) if c.strip()]


_MATRICES = {"serum", "plasma", "supernatant", "cell culture supernatant", "cell-culture supernatant",
             "lysate", "urine", "csf", "saliva", "blood", "whole blood", "buffer", "medium"}


def well_role(clause, field, value):
    """Require affirmative evidence for this role at this occurrence, not mere co-occurrence."""
    pattern = name_pattern(value)
    if not pattern:
        return False
    for hit in pattern.finditer(clause):
        left = clause[:hit.start()].rstrip(" \"'“")
        if re.search(r"\b(?:not|except|never|without)\b[^,;]*$", left):
            continue
        role = re.search(r"\b(sample|donor|subject|specimen|patient|tube|matrix|group|condition|treatment|"
                         r"operator|session|panel|set)(?:\s+(?:name|id|number|label))?"
                         r"(?:\s+(?:is|was|to|as|named|called))?\s*[:=#]?$", left)
        # At the beginning of an instruction, "set" can be a verb. There
        # must still be affirmative evidence of the requested field below.
        if role and not (role[1] == "set" and role.start() == 0 and field != "set"):
            key = role[1]
            if key in ("sample", "donor", "subject", "specimen", "patient", "tube"):
                key = "name"
            if key in ("condition", "treatment"):
                key = "group"
            if key == field:
                return True
            continue
        # A component of a multiword identifier cannot become a matrix
        # just because it is also the name of a common specimen material.
        if field != "name" and re.search(
                r"\b(?:donor|sample|patient|subject|specimen|tube)\s+(?!(?:matrix|group|is|was|in|of)\b)"
                r"(?:(?!(?:matrix|group|in|with|from)\b)[\w-]+\s+)*[\w-]+$", left):
            continue
        suffix = clause[hit.end():].lstrip(" \"'”")
        reverse = re.match(r"(?:as|is|for)\s+(?:the\s+)?(sample|donor|group|matrix)\b", suffix)
        if reverse:
            if field == ("name" if reverse[1] in ("sample", "donor") else reverse[1]):
                return True
            continue
        if field == "matrix" and norm(value) in _MATRICES:
            return True
        if field == "name" and norm(value) not in _MATRICES and re.search(
                r"\b(?:(?:name|rename|call|label)\s+(?:well\s+)?[a-h]\d{1,2}(?:\s+to)?|"
                r"[a-h]\d{1,2}\s*(?:is|was|=|:|to|called|named)|(?:sample\s+)?name\s*(?:is|to|:|=))$", left):
            return True
    return False


def rejected(prefix):
    """A negated alternative or an obsolete protocol supplies no evidence."""
    return bool(re.search(r"\b(?:not|instead of|rather than|ignore|old|formerly|previous|used to be)\b"
                          r"(?:(?![;,.\n]|\b(?:but|now|actually|use|make that)\b).)*$", prefix))


CORRECTION = re.compile(r"\b(?:sorry|actually|correction|corrected|correct that|make (?:that|it)|should (?:both )?be|"
                        r"i meant|we used|now|change|switch|update|replace|instead|i was wrong|no(?=\s*[,!]))\b")
ALTERNATIVE = re.compile(r"\b(?:or|either|maybe|unsure|uncertain|unknown|not sure|don't know)\b")


class Words:
    """The operator's own messages of the conversation (the assistant's answers are not part of them)."""

    def __init__(self, messages: list[str], analytes: list[str] | None = None):
        self.messages = [str(m) for m in messages if m]
        self.analyte_patterns = [p for p in (name_pattern(a) for a in analytes or []) if p]
        self.norm, self.readings, self.ambiguities = [], [], []
        for message in self.messages:
            readings = {}
            canonical, self.ambiguities = read_words(message, readings)
            self.norm.append(_clean(canonical))
            self.readings.append(readings)
        self.text = "\n".join(self.norm)

    def model_number(self, raw: str) -> str:
        """An exact echo retains the message's convention. A normalized value stands alone."""
        for readings in reversed(self.readings):
            for reading in readings.values():
                if raw == reading["raw"]:
                    return reading["value"] or "unresolved"
        return read_words(raw)[0]

    # ---- names and codes ------------------------------------------------------------------------------------
    def has_name(self, value: str) -> bool:
        p = name_pattern(value)
        return bool(p and p.search(self.text))

    def only_person_name(self, value: str) -> bool:
        """Do not reuse a sample identifier outside the role it was supplied for."""
        pattern = name_pattern(value)
        hits = [cl for low in self.norm for cl in clauses(low) if pattern and pattern.search(cl)]
        return bool(hits) and all(well_role(cl, "name", value) for cl in hits)

    def said_form(self, value: str) -> str | None:
        """The operator's own spelling of a name that the model wrote with a Greek letter added ("TNF" for
        "TNF-α"): only a trailing single letter may be dropped, so "IL-1" never stands for "IL-12p70"."""
        parts = re.findall(r"[^\W\d_]+|\d+(?:\.\d+)?", norm(value))
        if len(parts) < 2 or not re.fullmatch(r"[a-z]", parts[-1]):
            return None
        for k in (len(parts) - 1,):
            body = r"[\s\-_/.]?".join(re.escape(p) for p in parts[:k])
            p = re.compile(r"(?<![a-z0-9])" + body + r"(?![a-z0-9])")
            for raw, low in zip(self.messages, self.norm):
                m = p.search(low)
                if m and len(m.group(0)) >= 2 and not m.group(0).isdigit():
                    return raw[m.start():m.end()] if len(raw) == len(low) else m.group(0).upper()
        return None

    def has_code(self, code: str) -> bool:
        """A bead code that stands as a code, not as the name of a well: in a clause that speaks of a bead or a
        code, or that names an analyte, and not right after "well", "column" or "row"."""
        c = norm(code)
        m = re.match(r"^([ab])(\d{1,2})$", c)
        if not m:
            return False
        p = re.compile(rf"(?<![a-z0-9]){m.group(1)}{m.group(2)}(?![a-z0-9])")
        for low in self.norm:
            if p.fullmatch(low.strip(" .!")) and self.analyte_patterns:
                # The code alone is an answer only in an existing discussion of a kit.
                if re.search(r"\b(?:kit|panel|bead|code)\b", self.text):
                    return True
            for cl in clauses(low):
                for hit in p.finditer(cl):
                    if (WELL_WORDS.search(cl[max(0, hit.start() - 12):hit.start()]) or
                            re.match(r"\s+(?:sample\s+)?well\b", cl[hit.end():])):
                        continue
                    rest = cl[:hit.start()] + " " + cl[hit.end():]
                    if re.search(r"\bbeads?\b|\bcodes?\b", cl) or any(ap.search(rest) for ap in self.analyte_patterns):
                        return True
        return False

    # ---- concentrations and dilutions -----------------------------------------------------------------------
    def concentrations(self, *, include_open=False) -> list[dict]:
        """Concentrations with a unit, including lists that share a unit."""
        out = []
        for i, low in enumerate(self.norm):
            spans = []
            # A list of tops can share the unit written after the final value.
            for block in _TOP_LIST.finditer(low):
                for index, token in enumerate(re.finditer(_QUANTITY, block[1])):
                    pos = block.start(1) + token.start()
                    out.append({"value": None if token[0] == "unresolved" else float(token[0]),
                                "unit": block[2] + "/ml", "message": i, "pos": pos, "index": index})
                spans.append(block.span())
            for m in re.finditer(r"(?<![\w.−-])" + NUMBER + r"(\s*(?:k|thousand))?\s*" + UNIT_RE, low):
                if any(a <= m.start() < b for a, b in spans):
                    continue
                clause = re.split(r"[;\n]|[,.](?!\d)", low[:m.start()])[-1]
                if (re.search(r"\b(?:sample|result|unknown|measured|reads?|lod|lloq|uloq)\b", clause)
                        and not re.search(r"\b(?:top|highest|c7)\b", clause)):
                    continue
                v = _num(m.group(1), m.group(2)) * (1000 if m.group(3) else 1)
                out.append({"value": v, "unit": m.group(4) + "/ml", "message": i, "pos": m.start()})
                spans.append((m.start(), m.end()))
            if include_open:
                for pos, reading in self.readings[i].items():
                    if not reading["question"] or any(a <= pos < b for a, b in spans):
                        continue
                    unit = re.match(r"unresolved\s*" + UNIT_RE, low[pos:])
                    if unit or re.search(r"\b(?:top|highest|c7|concentration)\b[^.;,]*$", low[:pos]):
                        out.append({"value": None, "unit": unit[1] + "/ml" if unit else None, "message": i, "pos": pos})
        out.sort(key=lambda c: (c["message"], c["pos"]))
        for c in out:
            reading = self.readings[c["message"]].get(c["pos"])
            if reading:
                c.update(raw=reading["raw"], question=reading["question"])
        return [c for c in out if (include_open or c["value"] is not None)
                and not rejected(self.norm[c["message"]][:c["pos"]])]

    def dilutions(self) -> set[float]:
        return {v for _, _, v in self._dilution_matches() if v > 0}

    def _dilution_matches(self):
        for i, low in enumerate(self.norm):
            lists = [block.span() for block in _TOP_LIST.finditer(low)]
            for m in re.finditer(r"(?<![\w.])1\s*(?::|/|\bin\b|\bto\b)\s*" + NUMBER + r"(?![\w:]|\.\d)", low):
                if any(a <= m.start() < b for a, b in lists):
                    continue
                prefix = low[:m.start()]
                if (re.search(r"\b(?:columns?|rows?|levels?|serial(?: dilution)?|step|standards?)\s*(?:of|at|by)?\s*$",
                              prefix) or re.match(r"\s*(?:serial|series|steps?)\b", low[m.end():])):
                    continue
                # “Donors 1 to 10” is a range. “Samples at 1:10” is a dilution.
                if re.search(r"\b(?:donors?|subjects?|wells?|samples?)\s*$", prefix) and "to" in m[0]:
                    continue
                yield i, m.start(1), _num(m[1], m[2])
            for m in re.finditer(r"(?<![\w.])" + NUMBER + r"\s*-?\s*(?:fold|x)\b", low):
                if re.search(r"\b(?:sample|donor|subject|name|called|label|id)\s*$", low[:m.start()]):
                    continue
                if (re.match(r"\s*(?:increase|decrease|change|higher|lower|signal|serial|series|step|dilution series)\b", low[m.end():])
                        or re.search(r"\b(?:serial(?: dilution)?|step)\s*(?:of|is|=)?\s*$", low[:m.start()])):
                    continue
                yield i, m.start(1), _num(m[1], m[2])
            for m in re.finditer(r"\bx\s*" + NUMBER + r"\b", low):
                yield i, m.start(1), _num(m[1], m[2])
            for m in re.finditer(r"\bdilut\w*\s+(?:factor\s+)?(?:(?:by|of|is|was|to|with)\s+)?" + NUMBER +
                                 r"(?!\s*(?::|/|in\b|to\b|-?fold|x\b)\s*)(?!\w|\.\d)", low):
                if re.match(r"\s*(?:wells?|beads?|events?|levels?|replicates?|standards?|rows?|columns?)\b", low[m.end():]):
                    continue
                yield i, m.start(1), _num(m[1], m[2])
            if re.search(r"undiluted|not diluted|no dilution|without dilution|\bneat\b|were not diluted", low):
                yield i, -1, 1.0

    def numbers_for(self, field: str) -> set[float]:
        """Numbers said for one field of the panel or the plate map."""
        return {v for _, _, v in self._field_matches(field)}

    def _field_matches(self, field):
        integer = r"(\d+)(?!\d|\.\d)"
        step = r"(\d+(?:\.\d+)?)(?!\d|\.\d)"
        pats = {
            "levels": [r"(?<![\w.−-])" + integer + r"\s*(?:standard\s+)?(?:levels|standards|points)\b",
                       r"\blevels\s*(?:of|:|=)?\s*" + integer + r"\b"],
            "step": [r"(?<![\w.−-])" + step + r"\s*-?\s*fold\s+(?:serial|steps?|dilution series|series)",
                     r"\bsteps?\s*(?:of\s*)?(?:1\s*:\s*)?" + step + r"\b",
                     r"(?<![\w.])1\s*:\s*" + step + r"\s*(?:serial|steps?|series)",
                     r"\bserial\w*\s*(?:dilution\w*\s*)?(?:of\s*)?(?:1\s*:\s*)?" + step + r"\b"],
            "level": [r"\bc" + integer + r"\b", r"\blevel\s*" + integer + r"\b"],
            "replicate": [r"\breplicate\s*(?:no\.?|number)?\s*" + integer + r"\b",
                          r"(?<![\w.−-])" + integer + r"(?:st|nd|rd|th)\s+replicate"],
        }
        for i, low in enumerate(self.norm):
            for pat in pats.get(field, []):
                for m in re.finditer(pat, low):
                    if field == "level" and WELL_WORDS.search(low[:m.start()]):
                        continue
                    if not rejected(low[:m.start()]):
                        yield i, m.start(1), float(m[1])

    def number_readings(self, field):
        """The digits at this exact occurrence supplied the field, even for repeated values."""
        matches = self._dilution_matches() if field == "dilution" else self._field_matches(field)
        for i, pos, value in matches:
            if pos in self.readings[i]:
                yield self.norm[i], pos, value, self.readings[i][pos]["raw"]

    def normalize_numbers(self, text: str) -> str:
        return _DIGITS.sub(lambda m: self.model_number(m[0]), text)

    # ---- pairs within one clause ----------------------------------------------------------------------------
    def panel_pairs(self, analytes: set[str]) -> tuple[dict, dict, set]:
        """Keep named tops and codes with their own analyte, even when the model omitted that row.

        A later correction replaces the named pair. Earlier values remain attributed to their original
        analyte so they cannot be recycled as an anonymous top for another bead.
        """
        pats = {norm(a): name_pattern(a) for a in analytes if name_pattern(a)}
        tops, codes, attributed = {}, {}, set()
        concentrations = self.concentrations(include_open=True)
        last_name = None
        for i, low in enumerate(self.norm):
            measures = [c for c in concentrations if c["message"] == i]
            ordered = [c for c in measures if "index" in c]
            if ordered:
                # Use the order in the message, never the order of the model's rows.
                prefix = low[:ordered[0]["pos"]]
                names = sorted((m.start(), a) for a, p in pats.items() for m in p.finditer(prefix))
                if len(names) == len(ordered) == len({a for _, a in names}):
                    for (_, name), c in zip(names, ordered):
                        tops[name] = c
                attributed.update((i, c["pos"]) for c in ordered)
            parts = clauses(low)
            start = 0
            for idx, cl in enumerate(parts):
                start = low.index(cl, start)
                end = start + len(cl)
                begin, start = start, end
                named = [a for a, pat in pats.items() if pat.search(cl)]
                if not named and last_name and (CORRECTION.search(low[:end]) or
                        re.search(r"\b(?:top|highest|concentration|c7)\b", cl) or
                        re.fullmatch(r"(?:please )?(?:use )?" + _QUANTITY + r"\s*" + UNIT_RE, cl)) and not re.search(
                        r"\b(?:controls?|samples?|wells?|results?)\b", cl):
                    named = [last_name]
                if len(named) != 1:
                    if named:
                        last_name = None
                    continue
                name = last_name = named[0]
                ids = [m[0].upper() for m in re.finditer(r"\b[ab](?:1[0-4]|[1-9])\b", cl)
                       if not WELL_WORDS.search(cl[:m.start()]) and not re.match(r"\s+(?:sample\s+)?well\b", cl[m.end():])]
                if len(ids) == 1:
                    codes[name] = ids[0]
                nums = [c for c in measures if begin <= c["pos"] < end and "index" not in c]
                if not nums and idx + 1 < len(parts) and re.match(
                        r"^(?:the )?(?:top|concentration|highest)\b", parts[idx + 1]):
                    following = parts[idx + 1]
                    if not any(p.search(following) for p in pats.values()):
                        stop = low.index(following, end) + len(following)
                        nums = [c for c in measures if end <= c["pos"] < stop and "index" not in c]
                # An explicit alternative or retraction displaces a prior
                # value even when only one of the alternatives has a unit.
                if (ALTERNATIVE.search(cl) and (nums or re.search(r"\b(?:top|c7|concentration)\b", cl))
                        and not re.search(r"\b(?:sample|result|measured)\b", cl)):
                    tops[name] = dict(message=i, pos=begin, value=None, unit=None, ambiguous=True)
                    attributed.update((i, c["pos"]) for c in nums)
                    continue
                if len(nums) > 1 and CORRECTION.search(cl):
                    attributed.update((i, c["pos"]) for c in nums[:-1])
                    nums = nums[-1:]
                if len(nums) > 1:
                    # A choice invalidates previous evidence for this field.
                    tops[name] = dict(nums[-1], value=None, ambiguous=True)
                    attributed.update((i, c["pos"]) for c in nums)
                if len(nums) == 1:
                    tops[name] = nums[0]
                    if not re.search(r"\b(?:all|each|both|same)\b", cl):
                        attributed.add((i, nums[0]["pos"]))
        return tops, codes, attributed

    def concentration_pairs(self, analytes: list[str]) -> dict[str, tuple[float, str | None]]:
        return {a: (c["value"], c["unit"]) for a, c in self.panel_pairs(set(analytes))[0].items()
                if c["value"] is not None}

    def channel_roles(self, channels: list[str]) -> dict[str, str]:
        """Role -> channel where a clause names one channel and one role; a role named in a clause without a
        channel passes to the next clause that names a channel without a role."""
        out, waiting = {}, None
        chans = sorted({c for c in channels if c}, key=len, reverse=True)
        for low in self.norm:
            for cl in clauses(low):
                named = [c for c in chans if re.search(r"(?<![\w-])" + re.escape(c.lower()) + r"(?![\w-])", cl)]
                named = [c for c in named if not any(c != o and c.lower() in o.lower() for o in named)]
                # A channel named PE-A can itself look like a role. Prefer explicit role words.
                clean = cl
                for name in named:
                    clean = clean.replace(name.lower(), "")
                roles = [r for r, pat in ROLE_WORDS.items() if re.search(pat, clean)]
                if not roles:
                    roles = [r for r, pat in ROLE_WORDS.items() if re.search(pat, cl)]
                if len(named) == 1 and len(roles) == 1:
                    out[roles[0]] = named[0]
                    waiting = None
                elif len(roles) == 1 and not named:
                    waiting = roles[0]
                elif len(named) == 1 and not roles and waiting:
                    out[waiting] = named[0]
                    waiting = None
        return out

    def meta_role(self, value: str) -> str | None:
        """'name' or 'operator' when a clause that holds the value says which of the two it is."""
        p = name_pattern(value)
        if not p:
            return None
        for low in self.norm:
            for cl in clauses(low):
                if p.search(cl):
                    if re.search(r"\boperator\b|\bby\b|\bmy name\b|\bi am\b", cl):
                        return "operator"
                    if re.search(r"\bsession\b|\brename\b|\bcall\b|\bname\b|\btitle\b", cl):
                        return "name"
        return None

    def says_panel_unit(self, unit: str) -> bool:
        """The unit of the whole panel, said as such ("the unit is ng/mL", "in ng/mL"), not as the unit of one
        concentration."""
        u = unit_key(unit)
        if not u:
            return False
        stem = u.split("/")[0]
        return bool(re.search(r"(?:units?\s*(?:is|are|:|=|in)?\s*|(?<![\d\s])\s+in\s+)" + stem +
                              r"\s*(?:/|per)\s*ml", self.text))


def preset_from_words(text: str) -> set[str] | None:
    """The presets of the standards that the operator's words allow, or None when they say nothing about it."""
    t = norm(text)
    allowed = {"cols12-side-blank-top", "cols12-side-top-first", "cols12-below", "rowsAB-below"}
    said = False
    top_a = re.search(r"(?<!on )\b(top|highest)\s*(standard|level|std|c7)?\s*(is\s*|goes\s*)?(in|at|on)\s*"
                      r"(row\s*)?a\b", t) or \
        re.search(r"(blank|c0)\s*(is\s*|goes\s*)?(in|at|on)\s*(row\s*)?h\b|(blank|c0)\s*(at|on)\s*(the\s*)?bottom", t) \
        or re.search(r"(top|highest)\s*(standard|level)?\s*first", t)
    top_h = re.search(r"(?<!on )\b(top|highest)\s*(standard|level|std|c7)?\s*(is\s*|goes\s*)?(in|at|on)\s*"
                      r"(row\s*)?h\b", t) or \
        re.search(r"(blank|c0)\s*(is\s*|goes\s*)?(in|at|on)\s*(row\s*)?a\b|(blank|c0)\s*(is\s*)?(at|on)\s*(the\s*)?top",
                  t) or re.search(r"highest\s*(standard\s*)?(in|at)\s*(row\s*)?h\b", t)
    top_h = top_h or re.search(r"\b(?:top|highest)(?: standard)? (?:at|on) (?:the )?bottom\b|"
                               r"\bc0 (?:to|through|down to|-) c7\b|\bc0\s*[-–]\s*c7\b", t)
    top_a = top_a or re.search(r"\bc7\s*(?:to|through|down to|[-–])\s*c0\b", t)
    if top_a and not top_h:
        allowed &= {"cols12-side-top-first"}
        said = True
    elif top_h and not top_a:
        allowed &= {"cols12-side-blank-top"}
        said = True
    if re.search(r"rows?\s*a\s*(and|[-–/]|to|&)\s*b\b|\brow a\b.*\brow b\b|"
                 r"\b(?:first 2|2 top|top 2) rows\b|\ba1\b.*\bb1\b.*\ba8\b.*\bb8\b|"
                 r"\ba1\b.*\ba8\b.*\bb1\b.*\bb8\b", t):
        allowed &= {"rowsAB-below"}
        said = True
    elif re.search(r"columns?\s*1\s*(and|[-–/]|to|&)\s*2\b", t):
        allowed -= {"rowsAB-below"}
        said = True
    if re.search(r"(1|one|each|duplicates?)\s+(below|under(neath)?)\s*(the other|each other|one another)?|"
                 r"below each other|under each other|vertical", t):
        allowed &= {"cols12-below", "rowsAB-below"}
        said = True
    elif re.search(r"side by side|next to each other|horizontal|beside each other", t):
        allowed &= {"cols12-side-blank-top", "cols12-side-top-first"}
        said = True
    return allowed if said else None


class Form:
    """What stands in the forms now: the session as applied, and what the operator typed but did not apply."""

    def __init__(self, state: dict | None, draft: dict | None):
        session = (state or {}).get("session") or {}
        self.panel = session.get("panel") or {}
        self.wells = session.get("wells") or {}
        self.channels = session.get("channels") or {}
        self.meta = dict(session.get("meta") or {}, name=session.get("name"))
        self.draft = draft or {}

    def panel_field(self, field: str) -> list:
        st = self.panel.get("standards") or {}
        now = {"unit": self.panel.get("unit"), "name": self.panel.get("name"), "levels": st.get("levels"),
               "step": st.get("step")}.get(field)
        d = self.draft.get("panel") or {}
        return [v for v in (now, d.get(field), (d.get("standards") or {}).get(field)) if v not in (None, "")]

    def draft_bead(self, key: str) -> dict | None:
        k = norm(key)
        if not k:
            return None
        draft = self.draft.get("panel") or {}
        for b in (draft.get("beads") or []) + (draft.get("pending") or []):
            if norm(b.get("id") or "") == k or norm(b.get("analyte") or "") == k:
                return b
        return None

    def well_field(self, well: str, field: str) -> list:
        now = (self.wells.get(well) or {}).get(field)
        d = self.draft.get("wells") or {}
        typed = (d.get("values") or {}).get(field) if well in (d.get("wells") or []) else None
        return [v for v in (now, typed) if v not in (None, "")]
