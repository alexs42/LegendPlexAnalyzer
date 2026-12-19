"""Read the axes, legend and individual cells of a printed plate."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..engine import plate
from ..engine.numbers import read_number

_RATIO = re.compile(r"(?i)(?<!\w)(?:1\s*[:/]\s*[\d.,]+|[\d.,]+[x×]|neat|undiluted)\b")
_SUFFIX = re.compile(r"(.+?)\s+(" + _RATIO.pattern[4:] + r")", re.I)
_INDEX = re.compile(r"(?i)([^\W\d_][\w.-]*?)[ ._-]*(\d{1,3}|[a-p])")
_CONC = re.compile(r"(?i)([\d.,]+)\s*([fpnumµμ]g/ml)")
_RANGE = re.compile(
    r"(?i)(?<!\w)([^\W\d_][\w.-]*?)[ ._-]*(\d{1,3}|[a-p])\b\s*(?:\(([^)]*)\))?"
    r"\s*(?:to|through|[-–—…])\s*\1[ ._-]*(\d{1,3}|[a-p])\b\s*(?:\(([^)]*)\))?")
_ROLE = re.compile(r"(?i)\b(?:standards?|std|calibration|calibrators?|cal)\b")
_AXIS = re.compile(r"(?i)\b(columns?|rows?)\s+([a-h]|\d{1,2})(?:\s*(to|through|[-–—]|and|,|&)\s*([a-h]|\d{1,2}))?\b")


def _index(text):
    return int(read_number(text)) if text.isdecimal() else ord(text.lower()) - ord("a")


def _scope(text):
    m = _AXIS.search(text)
    if not m:
        return set(plate.WELLS)
    a, b = _index(m[2]), _index(m[4] or m[2])
    nums = {a, b} if m[3] in ("and", "&", ",") else set(range(min(a, b), max(a, b)+1))
    return {w for w in plate.WELLS if _index(w[1:] if m[1].lower().startswith("col") else w[0]) in nums}


def _pattern(text):
    return re.sub(r"\d+", "#", text.casefold())


def suspect(text, neighbours, patterns):
    """A repeated well in the design is normal. A repeated label within a cell is not."""
    if not text:
        return False
    tokens = text.casefold().split()
    if _RATIO.fullmatch(text) or text.count(":") > 1 or len(_RATIO.findall(text)) > 1 or "\n" in text or "\t" in text:
        return True
    if re.fullmatch(r"(.{2,}?)\s*\1(?:\s*\1)*", text.strip(), re.I):
        return True
    if any(tokens[:n] == tokens[n:2*n] for n in range(1, len(tokens)//2 + 1)):
        return True
    if any(other and other.casefold() != text.casefold() and
           (len(other) > 2 and other.isalpha() and other.casefold() in text.casefold() or
            re.search(r"(?<!\w)" + re.escape(other.casefold()) + r"(?!\w)", text.casefold()))
           for other in neighbours):
        return True
    shape = _pattern(text)
    # Adjacent cells that have run together may have different numbers.
    # Check the distribution for this table, including runs with no gap.
    return any(pattern and n >= 1 and len(pattern) > 1 and shape.count(pattern) > 1
               for pattern, n in patterns.items())


def _definitions(text):
    for line in re.split(r"[\n;]|(?<=[.!?])\s+", text):
        for match in _RANGE.finditer(line):
            prefix = match[1].casefold()
            a, b = _index(match[2]), _index(match[4])
            before = line[:match.start()].casefold()
            context = re.split(r"\band\b|,", before)[-1]
            sample = bool(re.search(r"\bsamples?\b", context))
            standard = bool(_ROLE.search(context) or _ROLE.fullmatch(prefix)
                            or _ROLE.search(line[match.end():]) or
                            re.search(r"(?i)blank|top", match[0]))
            if not standard and not sample:
                continue
            low, high = sorted((a, b))
            first, last = (match[3] or "").casefold(), (match[5] or "").casefold()
            reverse = "blank" in (first if a > b else last) or "top" in (last if a > b else first)
            baseline = low == 0 or low == 1 and high == 8 or "blank" in first + last
            for n in range(low, high+1):
                level = high-n if reverse else n-low
                reading = ("standard", level) if baseline else None
                yield prefix, n, _scope(line), reading if standard else ("sample", None)
        endpoints = defaultdict(dict)
        for m in re.finditer(r"(?i)(?<!\w)([^\W\d_][\w.-]*?)[ ._-]*(\d{1,2}|[a-p])\s*(?:=|is|:)\s*"
                             r"(?:the )?(blank|buffer only|top|highest)\b", line):
            end = "blank" if m[3].lower() in ("blank", "buffer only") else "top"
            endpoints[m[1].casefold()][end] = _index(m[2])
        for prefix, ends in endpoints.items():
            if "blank" in ends and "top" in ends:
                for n in range(min(ends.values()), max(ends.values())+1):
                    yield prefix, n, _scope(line), ("standard", abs(n-ends["blank"]))
        # A prefix can also be defined without listing both endpoints.
        for m in re.finditer(r"(?i)(?<![\w.-])([a-z][\w.-]*?)\s*(?:=|means|denotes|:)\s*(standards?|samples?|calibrators?)\b", line):
            for n in range(16):
                yield m[1].casefold(), n, _scope(line), ("sample", None) if m[2].casefold().startswith("sample") else ("standard", n)


def _sample_context(text, w):
    for line in re.split(r"[\n;]|(?<=[.!?])\s+", text):
        if _AXIS.search(line) and w in _scope(line) and (
                re.search(r"(?i)\b(?:samples?|fluid|lysate|medium)\b", line) or
                any(plate.MATRIX_WORDS.fullmatch(word) for word in re.findall(r"\w+", line))):
            return True
    return False


def challenge_roles(book, text, source):
    """Translate a competing interpretation of a legend into well readings."""
    for prefix, index, scope, reading in _definitions(text):
        if reading is None:
            continue
        for (w, p, n) in book.grid_labels:
            if p == prefix and index == n and w in scope:
                role, level = reading
                book.claims[f"well:{w}:type"].append((role, source))
                if level is not None:
                    book.claims[f"well:{w}:level"].append((str(level), source))


def axes(rows):
    if len(rows) < 2 or len(rows[0]) < 2:
        return
    headers = rows[0][1:]
    if not all(re.fullmatch(r"0?[1-9]|1[0-2]", x) for x in headers):
        return
    letters = [r[0].upper() for r in rows[1:]]
    if not all(len(r) == 1 and r in plate.ROWS for r in letters):
        return
    numbers = [str(int(x)) for x in headers]
    if len(set(numbers)) < len(numbers) or len(set(letters)) < len(letters):
        raise ValueError("The grid repeats a row or column. Give each position just once.")
    return letters, numbers


def read(rows, book, source, legend, damaged):
    letters, numbers = axes(rows)
    cells = {(i, j): (a+b, rows[i][j]) for i, a in enumerate(letters, 1) for j, b in enumerate(numbers, 1)}
    book.mapped.add((source["id"], source["page"]))
    patterns = Counter(_pattern(t) for _, t in cells.values() if t)
    definitions = list(_definitions(legend))
    indices, quantities = defaultdict(set), defaultdict(set)
    for _, text in cells.values():
        if m := _INDEX.fullmatch(text):
            indices[m[1].casefold()].add(_index(m[2]))
        if m := _CONC.fullmatch(text):
            quantities[m[2].casefold()].add(read_number(m[1]))
    data = [["Well", "Type", "Name", "Level", "Dilution"]]
    for (i, j), (w, text) in cells.items():
        near = [cells.get(pos, ("", ""))[1] for pos in ((i-1,j), (i+1,j), (i,j-1), (i,j+1))]
        if (i,j) in damaged or suspect(text, near, patterns):
            book.damage(w, f"The cell may include another label or cross a border. It reads “{text}”.", source)
            continue
        if not text:
            continue
        row = {}
        if m := _INDEX.fullmatch(text):
            prefix, n = m[1].casefold(), _index(m[2])
            book.grid_labels[w, prefix, n] = text
            applicable = [(scope, value) for p, idx, scope, value in definitions if prefix == p and n == idx]
            possibilities = {v for scope, v in applicable if w in scope}
            if len(possibilities) == 1 and None not in possibilities:
                role, level = next(iter(possibilities))
                row = dict(type=role, level=level, name=text if role == "sample" else None)
            elif applicable:
                row = None
            elif prefix in ("c", "std", "standard", "cal", "calibrator"):
                series = indices[prefix]
                if 0 in series and (prefix != "c" or _ROLE.search(legend)):
                    row = dict(type="standard", level=n)
                elif prefix != "c" and series == set(range(1,9)) and "blank" not in patterns:
                    row = dict(type="standard", level=n-1)
                else:
                    row = None
            elif not _sample_context(legend, w) and (prefix == "s" or 0 in indices[prefix] or
                    m[2].isdecimal() and n <= 16 and len(prefix) <= 2 or
                    len(indices[prefix]) >= 3 and max(indices[prefix]) <= 16):
                row = None
        if m := _CONC.fullmatch(text):
            amounts = sorted(quantities[m[2].casefold()])
            row = None
            if _ROLE.search(legend) and len(quantities) == 1 and len(amounts) >= 3 and amounts[0] == 0:
                row = dict(type="standard", level=amounts.index(read_number(m[1])))
        if text.casefold() == "top" or text.isdecimal():
            row = None
            if text.casefold() == "top" and _ROLE.search(legend):
                top = {r[1] for _, _, scope, r in definitions if r and r[0] == "standard" and w in scope}
                if top:
                    row = dict(type="standard", level=max(top))
        if row is None or row.get("level") is not None and row["level"] > 15:
            book.damage(w, f"The role or level of “{text}” is unclear. Check the legend.", source, "role")
            continue
        if not row and re.fullmatch(r"(?i)empty|unused|none|-|blank|assay buffer|buffer|diluent|qc(?:\s+.*)?", text):
            row, _ = plate.parse_label(text)
        if not row:
            row = dict(type="sample", name=text)
            if m := _SUFFIX.fullmatch(text):
                row.update(name=m[1], dilution=m[2])
        if row.get("level") is not None:
            book.level_labels[w, text.casefold()] = row["level"]
        data.append([w, row["type"], row.get("name"), row.get("level"), row.get("dilution")])
    return data
