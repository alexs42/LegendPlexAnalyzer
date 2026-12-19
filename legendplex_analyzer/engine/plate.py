"""The plate map: what each of the 96 wells contains.

A well is described by its type ("standard", "sample", "control", "blank" or "empty"), the standard level (0 is
the blank, the highest level is the top standard), the sample name and group (for example a donor and a
treatment), the dilution factor of the sample, the calibration set it belongs to (default "1"; a plate can carry
two standard series, for example one in assay buffer and one in matrix), expected concentrations for controls,
and a note. Wells with identical content are replicates and are numbered automatically.
"""
from __future__ import annotations

import csv
import math
import re
from pathlib import Path

ROWS = "ABCDEFGH"
COLS = list(range(1, 13))
WELLS = [f"{r}{c}" for r in ROWS for c in COLS]
TYPES = ("standard", "sample", "control", "blank", "empty")
FIELDS = ("type", "level", "name", "group", "matrix", "dilution", "set", "replicate", "expected", "expected_unit", "tolerance", "note")


def well_index(well: str) -> tuple[int, int]:
    """Row index (0 for A) and column number (1 to 12)."""
    return ROWS.index(well[0]), int(well[1:])


def sort_wells(wells) -> list[str]:
    return sorted(wells, key=well_index)


def blank_well() -> dict:
    return {"type": "empty", "level": None, "name": "", "group": "", "matrix": "", "dilution": None, "set": "1", "replicate": None,
            "expected": None, "expected_unit": None, "tolerance": None, "note": ""}


def plain_error(exc: Exception) -> str:
    """A conversion error in words for people."""
    text = str(exc)
    if "could not convert" in text or "invalid literal" in text:
        return "a number was expected, but the entry is not a number."
    return text


def _number(v, what: str) -> float:
    """A number typed or read from a file, by the one reader of the application ("1,000" is one thousand)."""
    from .numbers import read_number

    return read_number(v, what)


def normalise_entry(entry: dict) -> dict:
    """Fill in defaults and coerce types of one well description."""
    w = blank_well()
    for k, v in (entry or {}).items():
        if k in w:
            w[k] = v
    t = str(w["type"] or "empty").strip().lower()
    if t not in TYPES:
        raise ValueError(f"The well type must be one of {', '.join(TYPES)}; {t!r} is not.")
    w["type"] = t
    if t == "blank":
        w["level"] = 0
    if w["level"] is not None and w["level"] != "":
        lv = _number(str(w["level"]).strip().lstrip("Cc"), "The standard level")
        if lv != int(lv) or lv < 0:
            raise ValueError("The standard level must be a whole number from 0 (the blank) upwards.")
        w["level"] = int(lv)
    else:
        w["level"] = None
    if t == "standard" and w["level"] is None:
        raise ValueError("A standard well needs its level (0 for the blank).")
    if w["dilution"] in ("", None):
        w["dilution"] = None
    else:
        d, question = parse_dilution(w["dilution"])
        if question:
            raise ValueError(f"A dilution factor is 1 or more (10 for a ten-fold dilution); {w['dilution']} is not. "
                             f"Did you mean 1:{d:g}?")
        w["dilution"] = d
    w["name"] = str(w["name"] or "").strip()
    w["group"] = str(w["group"] or "").strip()
    w["matrix"] = str(w.get("matrix") or "").strip()
    w["set"] = str(w["set"] or "1").strip() or "1"
    w["note"] = str(w["note"] or "")
    if w["expected"] in ("", None):
        w["expected"] = None
    elif not isinstance(w["expected"], dict):
        raise ValueError("Expected concentrations of a control are given per analyte, for example {\"IL-6\": 250}.")
    else:
        # every expected value through the number reader ("1,000" is one thousand); a value that cannot be read is refused
        exp = {}
        for k, v in w["expected"].items():
            f = _number(v, f"The expected concentration of {k}")
            if not f > 0:
                raise ValueError(f"The expected concentration of {k} must be a positive number.")
            exp[str(k)] = f
        w["expected"] = exp or None
    w["expected_unit"] = (str(w.get("expected_unit") or "").strip() or None) if w["expected"] else None
    if w["tolerance"] not in (None, ""):
        w["tolerance"] = _number(w["tolerance"], "The tolerance of a control")
    else:
        w["tolerance"] = None
    return w


def content_key(w: dict, well: str | None = None) -> tuple:
    """What makes two wells replicates of each other: type, name, group, matrix, dilution, level and calibration set.
    A sample or control without a name is a replicate of nothing (pass its well to keep it apart)."""
    if w.get("type") in ("sample", "control") and not w.get("name") and well:
        # no name: the well itself (marked so that it can never equal the name of a named sample)
        return (w.get("type"), None, well, w.get("group", ""), w.get("matrix", ""), w.get("dilution"), w.get("level"), w.get("set", "1"))
    return (w.get("type"), w.get("name", ""), w.get("group", ""), w.get("matrix", ""), w.get("dilution"), w.get("level"), w.get("set", "1"))


def number_replicates(wells: dict[str, dict]) -> dict[str, dict]:
    """Number replicate wells 1, 2, ... in plate order (row by row). Samples and controls without a name are never
    counted as replicates of one another."""
    counts: dict[tuple, int] = {}
    out = {}
    for well in sort_wells(wells):
        w = dict(wells[well])
        if w.get("type") in (None, "empty"):
            w["replicate"] = None
        elif w.get("type") in ("sample", "control") and not w.get("name"):
            w["replicate"] = 1
        else:
            k = content_key(w)
            counts[k] = counts.get(k, 0) + 1
            w["replicate"] = counts[k]
        out[well] = w
    return out


def well_label(w: dict, levels: int | None = None) -> str:
    """Short description of a well for people, for example "Standard C7", "Blank" or "Donor 1, LPS, 1:10"."""
    t = w.get("type")
    if t == "standard":
        return f"Standard C{w.get('level')}" + (f" (set {w['set']})" if w.get("set", "1") != "1" else "")
    if t == "blank":
        return "Blank"
    if t == "empty":
        return "Empty"
    parts = [p for p in (w.get("name"), w.get("group"), w.get("matrix")) if p]
    if w.get("dilution"):
        parts.append(f"1:{w['dilution']:g}")
    text = ", ".join(parts) or ("Control" if t == "control" else "Sample")
    return ("Control " + text) if t == "control" and not text.lower().startswith("control") else text


# --------------------------------------------------------------------------------------------------
# Presets for common standard layouts
# --------------------------------------------------------------------------------------------------
def _std(level: int) -> dict:
    return normalise_entry({"type": "standard", "level": level})


PRESETS = {
    "cols12-side-blank-top": "Standards in columns 1 and 2, duplicates side by side, blank (C0) in row A and top standard in row H.",
    "cols12-side-top-first": "Standards in columns 1 and 2, duplicates side by side, top standard in row A and blank (C0) in row H.",
    "cols12-below": "Standards in columns 1 and 2, duplicates one below the other: C0 in A1 and B1, the next level in C1 and D1, continuing down column 2.",
    "rowsAB-below": "Standards in rows A and B, duplicates one below the other: C0 in A1 and B1, the next level in A2 and B2, and so on.",
}


def presets() -> dict[str, str]:
    """Available standard layouts, with a description of each."""
    return dict(PRESETS)


def preset_wells(preset: str, levels: int = 8) -> dict[str, dict]:
    """Well descriptions of the standards for one preset layout."""
    out: dict[str, dict] = {}
    if preset == "cols12-side-blank-top":
        for lv in range(min(levels, 8)):
            for c in (1, 2):
                out[f"{ROWS[lv]}{c}"] = _std(lv)
    elif preset == "cols12-side-top-first":
        for i, lv in enumerate(range(levels - 1, max(levels - 9, -1), -1)):
            if i >= 8:
                break
            for c in (1, 2):
                out[f"{ROWS[i]}{c}"] = _std(lv)
    elif preset == "cols12-below":
        for lv in range(min(levels, 8)):
            col = 1 + lv // 4
            r0 = 2 * (lv % 4)
            out[f"{ROWS[r0]}{col}"] = _std(lv)
            out[f"{ROWS[r0 + 1]}{col}"] = _std(lv)
    elif preset == "rowsAB-below":
        for lv in range(min(levels, 12)):
            out[f"A{lv + 1}"] = _std(lv)
            out[f"B{lv + 1}"] = _std(lv)
    else:
        raise ValueError(f"There is no preset layout named {preset!r}.")
    return out


# --------------------------------------------------------------------------------------------------
# Remapping the plate (rotated or mirrored plates)
# --------------------------------------------------------------------------------------------------
TRANSFORMS = {
    "rotate180": "the plate turned by 180 degrees",
    "mirror_rows": "rows in reverse order (A read as H)",
    "mirror_columns": "columns in reverse order (1 read as 12)",
    "swap_standard_columns": "the two standard columns exchanged",
}


def transform_well(well: str, kind: str, std_cols: tuple[int, int] | None = None) -> str:
    r, c = well_index(well)
    if kind == "rotate180":
        return f"{ROWS[7 - r]}{13 - c}"
    if kind == "mirror_rows":
        return f"{ROWS[7 - r]}{c}"
    if kind == "mirror_columns":
        return f"{ROWS[r]}{13 - c}"
    if kind == "swap_standard_columns" and std_cols:
        a, b = std_cols
        if c == a:
            return f"{ROWS[r]}{b}"
        if c == b:
            return f"{ROWS[r]}{a}"
        return well
    return well


def remap(wells: dict[str, dict], kind: str) -> dict[str, dict]:
    """The plate map moved by one of the transforms: the content listed for well W is placed in its image."""
    std_cols = None
    if kind == "swap_standard_columns":
        cols = sorted({well_index(w)[1] for w, e in wells.items() if e.get("type") in ("standard", "blank")})
        if len(cols) != 2:
            return dict(wells)
        std_cols = (cols[0], cols[1])
    return {transform_well(w, kind, std_cols): dict(e) for w, e in wells.items()}


# --------------------------------------------------------------------------------------------------
# Reading well descriptions from labels
# --------------------------------------------------------------------------------------------------
_REP_SUFFIX = r"(?:[\s_.-]*\((\d)\)|[\s_.-]*(?:rep[\s_.-]*|r)?(\d)|[\s_.-]*(?:dup|duplicate)|[\s_.-]*[abd])?"
_STD = re.compile(r"^(?:(?:std|standard|stnd|cal|calibrator)[\s_.-]*(?:c|level|lvl)?|c)[\s_.-]*(\d{1,2})" + _REP_SUFFIX + r"\s*$", re.I)
_STD_SUFFIX = re.compile(r"^[A-Za-z0-9]+[_-](?:std|standard|c)[\s_.-]*(\d{1,2})" + _REP_SUFFIX + r"\s*$", re.I)
_BLANK = re.compile(r"\b(blank|assay buffer|buffer|diluent)\b", re.I)
_EMPTY = re.compile(r"^\s*(empty|unused|none|-)\s*$", re.I)
_QC = re.compile(r"^\s*(qc|quality control)\b", re.I)
_LBLNUM = r"(\d{1,3}(?:[,' ]\d{3})+(?:\.\d+)?|\d+,\d(?![\d,])|\d+(?:\.\d+)?)"      # 1,000, 1 000, 1000 alike; 1,5
_DIL = [
    re.compile(r"(?<![\d.])1\s*[:/]\s*" + _LBLNUM + r"(?![\d,])", re.I),
    re.compile(r"(?<![\d.])1\s*to\s*" + _LBLNUM + r"(?![\d,])", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?:x|dil(?:ution)?\s*)" + _LBLNUM + r"(?![\d.,])", re.I),
    re.compile(r"(?<![A-Za-z0-9.,])" + _LBLNUM + r"\s*x(?![A-Za-z0-9])", re.I),
    re.compile(r"(?<=[\s_])1-" + _LBLNUM + r"(?![\d.,])"),
]
_REP = re.compile(r"(?:\s*\((\d)\)|[_.-](\d)|[\s_.-]+(?:rep|r)\s*(\d)|[\s_.-]+(?:dup|duplicate))\s*$", re.I)
_REMARK = re.compile(r"[\s_-]*\b(bad|not good|repeat(ed)?|redo|failed|clog(ged)?|discard)\b[\s_-]*", re.I)


def parse_label(text: str, levels: int = 8) -> tuple[dict, str]:
    """A suggested well description from a sample label, and how confident the reading is ("high" or "low")."""
    t = str(text or "").strip()
    if not t:
        return normalise_entry({}), "low"
    remark = ""
    m = _REMARK.search(t)
    if m:
        remark = f"The label says: {t}."
        t = (t[:m.start()] + " " + t[m.end():]).strip()
    entry, conf = _parse(t, levels)
    if remark:
        entry["note"] = remark
    return entry, conf


def _parse(t: str, levels: int) -> tuple[dict, str]:
    if _EMPTY.match(t):
        return normalise_entry({"type": "empty"}), "high"
    m = _STD.match(t) or _STD_SUFFIX.match(t)
    if m and int(m.group(1)) < max(levels, 1):
        return normalise_entry({"type": "standard", "level": int(m.group(1))}), "high"
    if _BLANK.search(t):
        return normalise_entry({"type": "blank", "level": 0}), "high"
    typ = "control" if _QC.match(t) else "sample"
    rest = t
    dil = None
    for rx in _DIL:
        dm = rx.search(rest)
        if dm:
            dil = _number(dm.group(1), "The dilution in the label")
            rest = (rest[:dm.start()] + " " + rest[dm.end():]).strip()
            break
    rm = _REP.search(rest)
    if rm:
        rest = rest[:rm.start()].strip()
    tokens = [x for x in re.split(r"[\s_]+", rest) if x and x not in ("-",)]
    if typ == "control" and tokens and _QC.match(tokens[0]):
        tokens = tokens[1:] or ["QC"]
    if len(tokens) >= 2 and re.fullmatch(r"\d+[A-Za-z]?", tokens[1]) and re.fullmatch(r"[A-Za-z]+", tokens[0]):
        name, group = f"{tokens[0]} {tokens[1]}", " ".join(tokens[2:])
    elif tokens:
        name, group = tokens[0], " ".join(tokens[1:])
    else:
        name, group = "", ""
    entry = normalise_entry({"type": typ, "name": name, "group": group, "dilution": dil})
    return entry, ("high" if name else "low")


def duplicate_of(label, present: set[str]) -> str:
    """The label itself, or, for a label that ends in "d" while the label without it is also present (lower case in
    `present`), the label without the "d": the second of two such labels is the duplicate of the first."""
    text = str(label or "").strip()
    if len(text) > 1 and text[-1] in "dD" and text[:-1].strip().lower() in present:
        return text[:-1].strip()
    return text


def suggest(labels: dict[str, str], levels: int = 8) -> dict:
    """A suggested plate map from the sample labels of the files, with notes on labels that could not be read."""
    wells, notes, low = {}, [], []
    # a label followed by "d" is the duplicate of that label when the label itself is also on the plate ("S7serum" and
    # "S7serumd", "12" and "12d"): the rule is the existence of the partner, not the letter alone
    present = {str(v).strip().lower() for v in labels.values()}
    for well in sort_wells(labels):
        entry, conf = parse_label(duplicate_of(labels[well], present), levels)
        wells[well] = entry
        if conf == "low":
            low.append(well)
    if low:
        notes.append("The labels of wells " + ", ".join(low) + " could not be read with confidence; check them.")
    n_std = sum(1 for e in wells.values() if e["type"] == "standard")
    if not n_std:
        notes.append("No standard wells were recognised in the labels; assign the standards or choose a preset layout.")
    return {"wells": number_replicates(wells), "notes": notes}


# --------------------------------------------------------------------------------------------------
# Reading and writing layout files
# --------------------------------------------------------------------------------------------------
def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):
        return ""
    s = str(v).strip()
    return "" if s.lower() == "nan" else s


COLUMN_SYNONYMS = {
    "well": ("well", "position", "well position", "well id", "wellid", "pos"),
    "type": ("type", "role", "well type", "kind", "sample type"),
    "name": ("name", "sample", "sample name", "sample id", "id", "donor", "subject", "display name"),
    "level": ("level", "standard", "standard level", "std", "std level", "calibrator"),
    "group": ("group", "sample group", "condition", "treatment", "stimulation"),
    "matrix": ("matrix", "sample matrix", "fluid", "body fluid", "specimen", "specimen type", "sample material", "material"),
    "dilution": ("dilution", "dilution factor", "factor", "dil", "dil factor", "dilution fold", "fold", "df", "d f",
                 "fold dilution", "dilutions", "sample dilution", "dilution of sample", "final dilution", "total dilution"),
    "replicate": ("replicate", "rep", "replicate number"),
    "set": ("set", "calibration set", "standard set"),
    "expected": ("expected", "expected concentration", "nominal"),
    "expected_unit": ("expected unit", "expected concentration unit"),
    "tolerance": ("tolerance", "tol"),
    "note": ("note", "notes", "comment", "comments", "remark"),
    "label": ("label", "description", "content", "tube name"),
}


def _colname(h) -> str:
    """A column name for comparison: case, spaces, underscores, hyphens and dots do not matter ("D.F." = "df")."""
    return re.sub(r"[\s_\-.]+", " ", str(h)).strip().lower()


_SYN = {_colname(x).replace(" ", ""): f for f, syn in COLUMN_SYNONYMS.items() for x in syn}


MATRIX_WORDS = re.compile(r"^(serum|plasma|edta[ -]?plasma|citrate[ -]?plasma|heparin[ -]?plasma|supernatant|cell culture supernatant|"
                          r"culture medium|medium|lysate|cell lysate|tissue lysate|urine|saliva|csf|cerebrospinal fluid|"
                          r"bal|bronchoalveolar lavage|sputum|tears|synovial fluid|follicular fluid|amniotic fluid|"
                          r"peritoneal fluid|cervicovaginal lavage|breast milk|milk|buffer|assay buffer|whole blood|blood)$", re.I)


def column_plan(header: list[str], mapping: dict | None = None, values: list[list[str]] | None = None) -> list[tuple[int, str, str | None]]:
    """How each column of a layout table is understood, by position: [(index, heading as written, field or None)].

    Headings are compared without case, spaces, underscores, hyphens and dots. `mapping` assigns fields by hand: a key
    is a column index (0 for the first column) or a heading; a heading as written exactly applies only to the columns with
    that very heading, and only when no column carries it exactly is it compared in the normalised form. A column headed
    "sample type" whose values are sample materials (serum, plasma, supernatant, lysate and the like) is the matrix.
    `values[j]` are the cells of column j (optional; used for that decision)."""
    mapping = dict(mapping or {})
    by_index = {int(k): v for k, v in mapping.items() if isinstance(k, int) or (isinstance(k, str) and k.isdigit() and k not in header)}
    exact, caseless, loose = {}, {}, {}
    lowered = [str(h).strip().lower() for h in header]
    for k, v in mapping.items():
        if not isinstance(k, str) or (k.isdigit() and k not in header):
            continue
        if k in header:
            exact[k] = v                                    # a heading as written applies to exactly those columns
        elif k.strip().lower() in lowered:
            caseless[k.strip().lower()] = v                 # the same heading in other case
        else:
            loose[_colname(k).replace(" ", "")] = v         # only when no column carries the heading itself
    out = []
    for j, h in enumerate(header):
        key = _colname(h).replace(" ", "")
        if j in by_index:
            f = by_index[j]
        elif h in exact:
            f = exact[h]
        elif str(h).strip().lower() in caseless:
            f = caseless[str(h).strip().lower()]
        elif key in loose:
            f = loose[key]
        else:
            f = _SYN.get(key) if key else None
            if key == "sampletype" and values is not None and j < len(values):
                cells = [str(v).strip() for v in values[j] if str(v).strip()]
                if cells and sum(1 for v in cells if MATRIX_WORDS.match(v)) >= 0.5 * len(cells):
                    f = "matrix"
        out.append((j, h, f))
    return out


def understand_columns(header: list[str], mapping: dict | None = None, values: list[list[str]] | None = None) -> dict[str, str | None]:
    """How each column of a layout table is understood: heading (as written) -> field, or None when the column is not
    used (see `column_plan`, which keeps columns with equal headings apart). This is the one place where layout columns
    are recognised; the interface asks the server for it."""
    return {h: f for _j, h, f in column_plan(header, mapping, values) if h}


_NUM = r"(\d[\d.,' \u00a0\u202f]*\d|\d)"
_DIL_TEXT = [re.compile(r"^1\s*[:/]\s*" + _NUM + r"$"), re.compile(r"^" + _NUM + r"\s*[x×]$", re.I),
             re.compile(r"^[x×]\s*" + _NUM + r"$", re.I), re.compile(r"^1\s*to\s*" + _NUM + r"$", re.I)]


def parse_dilution(v) -> tuple[float | None, bool]:
    """A dilution factor from "10", "1:10", "1/10", "10x", "x10" or "1 to 10" (all 10). A number below 1, such as 0.1,
    is read as its inverse (10) with a question to the operator. Returns (factor or None when empty, question)."""
    if v is None:
        return None, False
    if isinstance(v, (int, float)):
        f = float(v)
    else:
        t = str(v).strip()
        if not t:
            return None, False
        for rx in _DIL_TEXT:
            m = rx.match(t)
            if m:
                return _number(m.group(1), "A dilution factor"), False
        f = _number(t, "A dilution factor")
    if not math.isfinite(f) or f <= 0:
        raise ValueError("A dilution factor must be a positive number, for example 10 or 1:10 for a ten-fold dilution.")
    if f < 1:
        return 1.0 / f, True
    return f, False


class Layout(dict):
    """Well descriptions read from a layout file, with `columns` (how each column was understood), `unused` (columns
    that were not used), `questions` (wells whose reading should be confirmed) and `notes` (all of these in words)."""

    columns: dict
    notes: list
    unused: list
    questions: list
    plan: list


def _xlsx_values(path: Path) -> list[list]:
    """The cells of the first sheet of a workbook as their stored values. A cell that holds a formula without a stored
    result (a file written by a program that does not calculate) would read as empty; it is refused with its address."""
    from openpyxl import load_workbook

    values = load_workbook(path, data_only=True, read_only=True).worksheets[0]
    formulas = load_workbook(path, data_only=False, read_only=True).worksheets[0]
    rows = [list(r) for r in values.iter_rows(values_only=True)]
    for i, row in enumerate(formulas.iter_rows(values_only=True)):
        for j, f in enumerate(row):
            if isinstance(f, str) and f.startswith("=") and (i >= len(rows) or j >= len(rows[i]) or rows[i][j] is None):
                from openpyxl.utils import get_column_letter

                raise ValueError(f"{path.name}: cell {get_column_letter(j + 1)}{i + 1} holds the formula {f} but no stored result. "
                                 "Open the file in your spreadsheet program and save it there, so that the results are stored.")
    width = max((len(r) for r in rows), default=0)
    return [[("" if v is None else v) for v in r] + [""] * (width - len(r)) for r in rows]


def read_layout(path: str | Path, levels: int = 8, mapping: dict | None = None) -> "Layout":
    """Read a plate map from CSV or XLSX, either in long form (one row per well) or as an 8 x 12 grid of labels.

    In long form the columns are recognised by common names (well or position; type or role; sample, name or id;
    level or standard; group, condition or treatment; matrix or fluid; dilution, DF or factor; replicate or rep; ...),
    or by `mapping` (column index or heading -> field), column by column, so that two columns with the same heading stay
    apart. The result records how each column was understood (`columns`, and `plan` by position), the columns that were
    not used (`unused`) and the wells whose dilution needs confirming (`questions`). A table whose wells, or whose types
    and names, cannot be found is refused with a message, as is a table that lists the same well twice or whose dilution
    columns disagree.
    """
    import pandas as pd

    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        raw = pd.DataFrame(_xlsx_values(path), dtype=object)
    elif path.suffix.lower() == ".xls":
        raw = pd.read_excel(path, header=None, dtype=object)
    else:
        raw = pd.read_csv(path, header=None, dtype=object, keep_default_na=False, encoding="utf-8-sig")
    grid = raw.fillna("")
    header = [_cell(v) for v in grid.iloc[0].tolist()]
    body = grid.iloc[1:]
    columns_values = [[_cell(v) for v in body.iloc[:, j].tolist()] for j in range(len(header))]
    plan = column_plan(header, mapping, columns_values)
    fields = [f for _j, _h, f in plan if f]
    if "well" in fields:
        from .fcs import normalize_well

        if not ({"type", "name", "label", "level"} & set(fields)):
            raise ValueError(f"{path.name}: no column could be read as the type, name or label of the wells "
                             f"(columns: {', '.join(header)}). Name them, or give the meaning of each column.")
        first: dict[str, int] = {}
        for j, _h, f in plan:
            if f and f not in first:
                first[f] = j
        multi = {"group": [j for j, _h, f in plan if f == "group"], "matrix": [j for j, _h, f in plan if f == "matrix"],
                 "dilution": [j for j, _h, f in plan if f == "dilution"]}
        used = set(first.values()) | {j for js in multi.values() for j in js}
        # columns of the group or the matrix that carry any value; with several, each value is named by its column
        active = {f: [j for j in multi[f] if any(v != "" for v in columns_values[j])] for f in ("group", "matrix")}
        heading = {j: h for j, h, _f in plan}
        wells = Layout()
        seen: dict[str, int] = {}
        disagree: dict[str, list] = {}
        questions: list[str] = []
        labels_present = {v.lower() for v in columns_values[first["label"]]} if "label" in first else set()
        for i in range(len(body)):
            row = body.iloc[i]
            cell = lambda j: _cell(row.iloc[j])
            w = normalize_well(cell(first["well"]))
            if not w:
                continue
            if w in seen:
                raise ValueError(f"{path.name}: well {w} is listed twice (rows {seen[w]} and {i + 2}).")
            seen[w] = i + 2
            entry: dict = {}
            for f in FIELDS:
                if f in first and f not in ("dilution", "group", "matrix") and cell(first[f]) != "":
                    entry[f] = cell(first[f])
            # every column that describes the group (condition, treatment) or the matrix is kept, also when some are blank:
            # with several, each value is named by its column, so that wells that differ in any of them are never replicates
            for f in ("group", "matrix"):
                parts = [(heading[j], cell(j)) for j in active[f] if cell(j) != ""]
                if parts:
                    entry[f] = parts[0][1] if len(active[f]) == 1 else "; ".join(f"{h}: {v}" for h, v in parts)
            # the dilution, from every column that can be read as one (by position); columns that disagree are an error
            vals = []
            for j in multi["dilution"]:
                if cell(j) == "":
                    continue
                try:
                    d, q = parse_dilution(cell(j))
                except ValueError as exc:
                    raise ValueError(f"{path.name}, well {w}, column {j + 1} ('{heading[j]}'): {plain_error(exc)}") from None
                vals.append((j, d))
                if q:
                    questions.append(w)
            if vals:
                if any(abs(d / vals[0][1] - 1) > 1e-9 for _j, d in vals[1:]):
                    key = " and ".join(f"column {j + 1} ('{heading[j]}')" for j, _d in vals)
                    disagree.setdefault(key, []).append(w)
                entry["dilution"] = vals[0][1]
            if "label" in first and cell(first["label"]) and "type" not in entry:
                lab, _c = parse_label(duplicate_of(cell(first["label"]), labels_present), levels)
                entry = {**lab, **{k: v for k, v in entry.items() if k != "type"}}
            if "expected" in entry and isinstance(entry["expected"], str):
                entry["expected"] = _parse_expected(entry["expected"])
            if entry.get("type") in (None, "") and entry:
                entry["type"] = "standard" if entry.get("level") not in (None, "") else "sample"
            try:
                wells[w] = normalise_entry(entry)
            except ValueError as exc:
                raise ValueError(f"{path.name}, well {w}: {plain_error(exc)}") from None
        if disagree:
            cols, ws = next(iter(disagree.items()))
            raise ValueError(f"{path.name}: the {cols} can both be read as the dilution and disagree in well"
                             f"{'s' if len(ws) > 1 else ''} {', '.join(sort_wells(ws))}. Keep one of them, or name the other differently.")
        out = Layout(number_replicates(wells))
        out.columns = {h.lower().strip(): f for _j, h, f in plan if h}
        out.plan = [{"index": j, "column": h, "field": f} for j, h, f in plan]
        out.unused = [h if h else f"column {j + 1}" for j, h, _f in plan if j not in used]
        out.questions = sort_wells(questions)
        out.notes = [f"The column '{h}' of the layout was not used." for h in out.unused]
        if questions:
            out.notes.append(f"The dilution of well{'s' if len(questions) > 1 else ''} {', '.join(out.questions)} was written as a number "
                             "below 1 and was read as its inverse (0.1 as 1:10); check that this is meant.")
        samples = [e for e in out.values() if e and e.get("type") in ("sample", "control")]
        if samples and all(e.get("dilution") in (None, "") for e in samples):
            # also when the column was read but is empty; not when the labels of the wells gave the dilutions
            out.notes.append("No dilution factors were read; all samples are treated as undiluted.")
        return out
    # grid form: find the cell "A" in the first column and numbers 1..12 in the header row
    start = None
    for i in range(len(grid)):
        if _cell(grid.iloc[i, 0]).upper() == "A":
            start = i
            break
    if start is None:
        raise ValueError(f"{path.name} is neither a long table with a column 'well' nor an 8 x 12 grid with rows A to H.")
    hdr = [_cell(v) for v in grid.iloc[start - 1].tolist()] if start > 0 else [""] + [str(c) for c in COLS]
    colmap = {}
    for j, h in enumerate(hdr):
        try:
            c = int(float(h))
        except ValueError:
            continue
        if 1 <= c <= 12:
            colmap[j] = c
    wells = {}
    for i in range(start, min(start + 8, len(grid))):
        row = _cell(grid.iloc[i, 0]).upper()
        if row not in ROWS:
            continue
        for j, c in colmap.items():
            label = _cell(grid.iloc[i, j])
            if label:
                wells[f"{row}{c}"], _c = parse_label(label, levels)
    out = Layout(number_replicates(wells))
    out.columns = {"grid": "labels of an 8 x 12 plate"}
    out.notes, out.unused, out.questions, out.plan = [], [], [], []
    return out


def _parse_expected(text: str) -> dict | None:
    """Expected concentrations written as "IL-6=250; TNF=80"."""
    out = {}
    for part in re.split(r"[;|]", text):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = _number(v.strip(), f"The expected concentration of {k.strip()}")
    return out or None


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(v):
    """A value for a CSV cell: numbers stay numbers; text that a spreadsheet would read as a formula (beginning with
    = + - @, a tab or a carriage return) gets a leading apostrophe."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    t = str(v)
    return "'" + t if t.startswith(FORMULA_START) else t


def write_layout(state: dict, path: str | Path) -> None:
    """Write the plate map of a session in long form (CSV, or XLSX when the name ends in .xlsx)."""
    wells = state["session"]["wells"] if "session" in state else state
    rows = []
    for well in WELLS:
        w = wells.get(well)
        if not w or w.get("type") == "empty":
            continue
        exp = w.get("expected")
        rows.append({"well": well, "type": w.get("type"), "level": "" if w.get("level") is None else w["level"],
                     "name": w.get("name", ""), "group": w.get("group", ""), "matrix": w.get("matrix", ""),
                     "dilution": "" if w.get("dilution") is None else f"{w['dilution']:g}", "set": w.get("set", "1"),
                     "expected": "; ".join(f"{k}={v!r}" for k, v in exp.items()) if exp else "",
                     "expected_unit": w.get("expected_unit") or "",
                     "tolerance": "" if w.get("tolerance") is None else f"{w['tolerance']:g}", "note": w.get("note", "")})
    path = Path(path)
    cols = ["well", "type", "level", "name", "group", "matrix", "dilution", "set", "expected", "tolerance", "note"]
    if any(r["expected_unit"] for r in rows):
        cols.insert(cols.index("expected")+1, "expected_unit")
    if path.suffix.lower() == ".xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.append(cols)
        for r in rows:
            ws.append([r[c] for c in cols])
        # every text cell is written as text, whatever it begins with (never as a formula)
        for row in ws.iter_rows(min_row=1):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
        wb.save(path)
        return
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows({c: csv_cell(r[c]) for c in cols} for r in rows)
