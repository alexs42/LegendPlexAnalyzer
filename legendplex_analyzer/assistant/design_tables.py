"""Locate rows and columns on a design page and pass their values to the plate and panel readers."""
from __future__ import annotations

import csv
import re
import tempfile
from pathlib import Path

from ..engine import panels, plate
from ..engine.fcs import normalize_well
from ..engine.numbers import read_number
from . import chat as CH
from . import evidence as E
from . import design_grid as grid
from .design_agreement import identity


def _read(rows, reader, **kwargs):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "Design.csv"
        with path.open("w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows(rows)
        return reader(path, **kwargs)


def _transpose(rows):
    return [list(col) for col in zip(*rows)]


def printed_grid(rows):
    """Only a complete pair of labelled axes can replace a second transcription."""
    while len(rows) > 1 and rows[0] and rows[0][0] and sum(bool(x) for x in rows[0]) == 1:
        rows = rows[1:]
    if len(rows) < 2 or any(len(r) != len(rows[0]) for r in rows):
        return
    return grid.axes(rows) or grid.axes(_transpose(rows))


def _layout(rows, levels, book, source):
    plan = plate.column_plan(rows[0], values=_transpose(rows[1:]))
    columns = [k for _, _, k in plan]
    if columns.count("well") != 1:
        raise ValueError("Give one column of well positions and label it Well.")
    wi = columns.index("well")
    roles = [i for i, _, k in plan if k in ("type", "name", "level", "label")]
    data = [rows[0]] + [r for r in rows[1:] if any(r[i] for i, _, k in plan if k and k != "well")]
    if len(data) == 1:
        return False
    cells = {normalize_well(r[wi]): r for r in data[1:]}
    if len(cells) < len(data)-1:
        # Keep the two observations separate until the field comparison.
        for row in data[1:]:
            _layout([data[0], row], levels, book, source)
        return True
    if any(columns.count(k) > 1 for k in ("type", "name", "level", "set", "dilution")):
        for w in cells:
            if w:
                book.damage(w, "Two columns give the same field. Check both columns.", source, "disagreement")
        return True
    if None in cells:
        raise ValueError("A well position is missing or unclear. Use A1 to H12.")
    if not roles:
        # The importer needs a role even for a partial edit. Discard this temporary field below.
        data = [data[0] + ["type"], *[r + ["sample"] for r in data[1:]]]
    for i, _, field in plan:
        if field == "dilution":
            for r in data[1:]:
                if str(r[i]).lower() in ("neat", "undiluted"):
                    r[i] = "1"
    result = _read(data, plate.read_layout, levels=levels)
    for w, row in result.items():
        if w in result.questions:
            book.damage(w, "The dilution is below one. Check the direction of the ratio.", source, "role")
            continue
        for field in CH.WELL_FIELDS:
            val = row.get(field)
            if val in (None, "") or field == "replicate":
                continue
            if field == "type" and not any(cells[w][j] not in (None, "") for j in roles):
                continue
            if field == "set" and val == "1" and ("set" not in columns or cells[w][columns.index("set")] != "1"):
                continue
            book.add(f"well:{w}:{field}", val, source)
    book.notes.extend(n for n in result.notes if not n.startswith("No dilution factors were read"))
    return bool(result)


UNIT = re.compile(r"(?i)(?<![a-z])[fpnumµμ]g\s*(?:/|per)\s*ml\b")
_IGNORE = re.compile(r"(?i)\b(?:cat(?:alogue|alog)?|clone|lot|batch|vol(?:ume)?|well|sample|limit|lod|loq|bottom|low)\b")
_NAME = {"target", "analyte", "cytokine", "marker", "specificity", "analyte name", "protein"}
_CODE = {"bead", "bead id", "bead code", "code", "region", "bead region", "bead number", "id"}
_FIELDS = {"unit": "unit", "units": "unit", "levels": "levels", "standard levels": "levels",
           "number of levels": "levels", "step": "step", "dilution step": "step", "panel": "panel"}


def units(text):
    return {E.unit_key(m[0]) for m in UNIT.finditer(text)}


def caption_units(line):
    """An amount or a result elsewhere on a page cannot supply a missing unit."""
    if (re.search(r"(?i)\b(?:sample|measured|control|result|limit|lod|loq|sensitivity|range)\b", line)
            or any(re.search(r"\d\s*$", line[:m.start()]) for m in UNIT.finditer(line))):
        return set()
    return units(line)


def _role(heading):
    h = re.sub(r"[\s_.-]+", " ", UNIT.sub("", heading).casefold()).strip(" ,:()[]#")
    if h in _NAME:
        return "analyte"
    if h in _CODE:
        return "bead"
    if h in _FIELDS:
        return _FIELDS[h]
    if _IGNORE.search(h):
        return "ignore"
    if m := re.fullmatch(r"(?:standard|c)\s*(\d{1,2})", h):
        return "c" + str(int(m[1]))
    if re.search(r"\b(?:top|highest|stock|concentration)\b", h) or UNIT.search(heading):
        return "top"
    return ""


def _axis(rows, names, caption):
    """Find an analyte column from its heading or exact cell matches on the cited page."""
    header = [_role(x) for x in rows[0]]
    if "analyte" in header:
        j = header.index("analyte")
        strength = sum(bool(k) and k != "ignore" for k in header)
        hits = sum(identity(row[j]) in names for row in rows[1:])
        return (3, strength, hits), j, True
    matches = [[i for i, cell in enumerate(col) if identity(cell) in names] for col in zip(*rows)]
    count = max(map(len, matches), default=0)
    candidates = [j for j, hit in enumerate(matches) if len(hit) == count]
    if not count or len(candidates) != 1:
        return
    j = candidates[0]
    headed = 0 not in matches[j]
    if headed and header[j] == "ignore":
        return
    # A single named cell in a transposed record needs corroboration along that axis.
    companions = sum(any(CH.BEAD_ID.fullmatch(c.upper()) or UNIT.search(c) for c in rows[i] if c != rows[i][j])
                     for i in matches[j])
    if not companions and not (headed and ("bead" in header or "top" in header or "unit" in header)
                               or caption and any(c[:1].isdigit() for i in matches[j] for c in rows[i])):
        return
    return (2 if companions else 1, count), j, headed


def _unique(items, label):
    values = set(filter(None, items))
    if len(values) > 1:
        raise ValueError(f"The {label} values disagree. Check the certificate and give one value.")
    return next(iter(values), "")


def _panel(rows, book, source, raw, caption, levels, *, damaged=False):
    names = {identity(b["analyte"]) for item in raw if item["form"] == "panel" for b in item["beads"] if b["analyte"]}
    # Known names can locate an analyte, never supply its code or concentration.
    names.update(identity(name) for name in CH.library_analytes().values())
    names.update(book.names)
    names.discard("")
    options = []
    for data in (rows, _transpose(rows)):
        axis = _axis(data, names, caption)
        if axis:
            options.append((*axis, data))
    if not options:
        return False
    if len(options) == 2 and options[0][0] == options[1][0]:
        raise ValueError("The direction of the panel table is unclear. Use one row per analyte.")
    _, name_col, headed, data = max(options, key=lambda x: x[0])
    headings = data[0] if headed else [""] * len(data[0])
    roles = [_role(h) for h in headings]
    records = data[int(headed):]
    named_axis = roles[name_col] == "analyte"
    roles[name_col] = "analyte"
    # Retain every printed pairing before the panel reader checks distinct
    # codes, duplicate analytes, concentrations or series completeness.
    for row in records:
        for i, role in enumerate(roles):
            if role == "bead" or (not role and "bead" not in roles):
                if CH.BEAD_ID.fullmatch(row[i].upper()):
                    book.link(row[name_col], row[i], source)
    if damaged:
        raise ValueError("A kit table has a merged cell or text across a border. Check the rows before using it.")
    if not named_axis:
        records = [r for r in records if identity(r[name_col]) in names]
    series = sorted((int(k[1:]), i) for i, k in enumerate(roles) if re.fullmatch(r"c\d+", k))
    if series and [n for n, _ in series] != list(range(series[0][0], series[-1][0]+1)):
        raise ValueError("The concentration series has gaps. Give C1 through the highest level in separate columns.")
    common = {}
    for field in ("panel", "step", "levels", "unit"):
        if field in roles:
            idx = roles.index(field)
            common[field] = _unique((row[idx] for row in records), field)
    if common.get("unit") and not E.unit_key(common["unit"]):
        raise ValueError("The concentration unit is unknown. Give the unit on the certificate.")
    if len(series) == 1:
        n, idx = series[0]
        if n > 0 and n + 1 == read_number(common.get("levels") or levels):
            roles[idx] = "top"
        else:
            book.notes.append("One standard level is given. Label the highest concentration as Top or give the level count.")
        series = []
    if series and common.get("levels") and series[-1][0] + 1 != read_number(common["levels"]):
        raise ValueError("The concentration columns disagree with the number of levels. Check the series.")
    if series and not common.get("levels"):
        common["levels"] = str(series[-1][0] + 1)
    if series and series[0][0] == 0:
        if any(row[series[0][1]] and read_number(row[series[0][1]]) != 0 for row in records):
            raise ValueError("The blank has a concentration. Check C0 and the order of the standards.")
        series = series[1:]
    if series and series[0][0] != 1:
        raise ValueError("Start the concentration series at C1, just above the blank.")
    if any(roles.count(k) > 1 for k in ("analyte", "bead", "top", "unit", "levels", "step", "panel")):
        raise ValueError("Two columns describe the same panel field. Label each one separately.")
    if not records:
        return False
    labels = [identity(row[name_col]) for row in records]
    if len(labels) != len(set(labels)):
        book.notes.append("An analyte occurs twice in the table. Check its code and concentration.")
        if headed:
            for i, row in enumerate(records, 1):
                _panel([headings, row], book, dict(source, place=source["place"] + f", row {i+1}"), raw, caption, levels)
            return True
        raise ValueError("Label the columns and give one row per analyte.")
    # For unfamiliar headings, use only the unique code cell and unique quantity.
    # A catalogue number, lot, volume or clone cannot stand for either.
    fields = ["analyte", "bead", "top"] + [f"c{n}" for n, _ in series]
    body, unit_keys = [], []
    for row in records:
        name = row[name_col]
        if not name:
            raise ValueError("An analyte name is missing. Check the rows of the panel table.")
        free = [i for i, role in enumerate(roles) if not role and row[i]]
        code = row[roles.index("bead")] if "bead" in roles else _unique(
            (row[i] for i in free if CH.BEAD_ID.fullmatch(row[i].upper())), "bead code")
        code = code.upper()
        if grid.suspect(name, (), {}):
            raise ValueError("An analyte cell has repeated or merged text. Check the kit table.")
        if code and not CH.BEAD_ID.fullmatch(code):
            raise ValueError("Check the bead codes. Use A1 to A14 or B1 to B14.")
        top = roles.index("top") if "top" in roles else None
        if top is None and not series:
            candidates = [i for i in free if UNIT.search(row[i])]
            if not candidates and (caption or common.get("unit")):
                candidates = [i for i in free if re.fullmatch(r"[\d.,' \u00a0\u202f]+", row[i])]
            if len(candidates) == 1:
                top = candidates[0]
        result = dict(analyte=name, bead=code)
        for field, i in [("top", top)] + [(f"c{n}", j) for n, j in series]:
            if i is None or not row[i]:
                continue
            keys = units(row[i]) | units(headings[i])
            if common.get("unit"):
                keys.add(E.unit_key(common["unit"]))
            unit = _unique(keys | caption, "concentration unit")
            if not unit:
                book.notes.append("A concentration has no unit. Add the unit to the cell, heading or caption.")
                continue
            unit_keys.append(unit)
            result[field] = UNIT.sub("", row[i]).strip()
        body.append(result)
    unit = _unique(unit_keys or [E.unit_key(common.get("unit"))], "concentration unit")
    if unit:
        common["unit"] = E.UNIT_NAMES[unit]
    fields.extend(k for k, v in common.items() if v)
    numeric = fields[2:3+len(series)]
    quantities = E.Words(["\n".join(r[k] for r in body for k in numeric if r.get(k))])
    for row in body:
        for k in numeric:
            if row.get(k):
                row[k] = str(read_number(quantities.normalize_numbers(row[k])))
        if series and row.get("top") and row.get(fields[2+len(series)]) != row["top"]:
            raise ValueError("The top and the last standard disagree. Check the concentrations.")
    if common.get("levels") and not read_number(common["levels"]).is_integer():
        raise ValueError("Give a whole number of levels including the blank.")
    if common.get("step"):
        common["step"] = E.read_words(common["step"])[0]
    body[0].update(common)
    result = _read([fields, *[[r.get(f, "") for f in fields] for r in body]], panels.read_panel)
    for k in ("unit", "levels", "step", "panel"):
        if common.get(k):
            field = "name" if k == "panel" else k
            values = result["standards"] if k in ("step", "levels") else result
            book.add("panel:" + field, values[field], source)
    order = [row["analyte"] for row in body]
    for row in sorted(result.get("beads", []) + result.get("pending", []), key=lambda r: order.index(r["analyte"])):
        book.bead(row, common.get("unit"), source)
    return True


def read(rows, levels, book, source, raw, caption, legend="", damaged=()):
    """Use a recognised layout before looking for bead evidence. Never flatten a grid into prose."""
    if not rows:
        return False
    damaged = set(map(tuple, damaged))
    while len(rows) > 1 and rows[0] and rows[0][0] and sum(bool(x) for x in rows[0]) == 1:
        legend += "\n" + " ".join(rows[0])
        damaged = {(i-1,j) for i,j in damaged if i}
        caption = caption_units(" ".join(rows[0])) or caption
        rows = rows[1:]
    if not rows or not rows[0]:
        return False
    width = max(map(len, rows))
    if source.get("unit") != "sheet" and len(rows) > 1 and any(len(r) != width for r in rows[1:]):
        raise ValueError("Some cells cannot be placed under a heading. Save a table with a cell for each position.")
    if width == len(rows[0])+1 and all(x.isdecimal() for x in rows[0]) and len(rows[1][0]) == 1:
        rows = [[""] + rows[0], *rows[1:]]
    if any(any(r[len(rows[0]):]) for r in rows[1:]):
        raise ValueError("A row has more values than headings. Check the columns and quote numbers containing commas.")
    data = [r + [""] * (width - len(r)) for r in rows]
    for direction, axis in enumerate((data, _transpose(data))):
        if grid.axes(axis):
            bad = {(j,i) for i,j in damaged} if direction else damaged
            if any(not i or not j for i, j in bad):
                raise ValueError("A row or column label crosses a border. Check the whole grid.")
            cells = grid.read(axis, book, source, legend, bad)
            if len(cells) > 1:
                _layout(cells, 16, book, source)
            return True
    layouts = []
    for axis in (data, _transpose(data)):
        if len(axis) < 2:
            continue
        plan = plate.column_plan(axis[0])
        for i, _, field in plan:
            if field == "well":
                count = sum(bool(normalize_well(r[i])) for r in axis[1:])
                layouts.append((count, axis))
    if layouts:
        if len(layouts) > 1 and layouts[0][0] == layouts[1][0]:
            raise ValueError("The well positions are unclear. Use one column headed Well.")
        axis = max(layouts, key=lambda pair: pair[0])[1]
        bad = damaged if axis is data else {(j,i) for i,j in damaged}
        plan = plate.column_plan(axis[0])
        wi = next(i for i, _, k in plan if k == "well")
        clean = [axis[0]]
        for i, row in enumerate(axis[1:], 1):
            w = normalize_well(row[wi])
            if any(r == i for r, _ in bad) or any(grid.suspect(row[j], (), {}) for j, _, k in plan if k in ("name", "label")):
                if w:
                    book.damage(w, "The row has merged or repeated text. Check each cell.", source)
            else:
                clean.append(row)
        return len(clean) == 1 or _layout(clean, levels, book, source)
    return _panel(data, book, source, raw, caption, levels, damaged=bool(damaged))
