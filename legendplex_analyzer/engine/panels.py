"""Bead panels.

A panel names the analytes of a kit and the beads that carry them. Beads come in one or two size classes:
A (smaller beads) and B (larger beads), which form separate clusters on forward against side scatter. Within a
size class every bead identity has its own level of the classification dye, and that level rises steadily with
the bead number (A4 is dimmer than A5). A panel lists, for every bead, its identifier, size class, analyte and
the concentration of the top standard. The standard series is described either by the number of levels and the
dilution step between them (C7 is the top standard, C6 is C7 divided by the step, and so on; C0 is the blank) or
by an explicit list of concentrations per level for each analyte.

The top concentrations depend on the kit lot and are printed on its certificate, so a panel carries the flag
`top_confirmed`, which the operator sets after checking them. A panel may lack the top concentration of some or all
analytes (when no public source states it); such a panel still loads, and the beads are gated and their signals
measured, but no concentration can be read for those analytes until the value is entered.
"""
from __future__ import annotations

import copy
import csv
import math
import re
from pathlib import Path

import yaml

LIBRARY_DIR = Path(__file__).resolve().parent.parent / "panels"


class PanelError(ValueError):
    """A panel that cannot be used, with the reason in plain words."""


def bead_number(bead_id: str) -> int:
    m = re.search(r"(\d+)", str(bead_id))
    return int(m.group(1)) if m else 0


def demo_panel() -> dict:
    """The simulated 13-analyte panel used by the demonstration plate."""
    beads = [
        ("A4", "A", "IL-2", 10000), ("A5", "A", "IL-4", 5000), ("A6", "A", "IL-5", 10000),
        ("A7", "A", "IL-13", 10000), ("A8", "A", "IL-6", 10000), ("A10", "A", "IL-10", 10000),
        ("B2", "B", "IFN-γ", 10000), ("B3", "B", "TNF", 10000), ("B4", "B", "IL-1β", 10000),
        ("B5", "B", "CXCL8 (IL-8)", 50000), ("B6", "B", "CCL2 (MCP-1)", 20000), ("B7", "B", "IL-12p70", 5000),
        ("B9", "B", "IL-17A", 10000),
    ]
    return validate({
        "name": "Demonstration panel, 13 analytes (simulated)",
        "unit": "pg/mL",
        "source": "Simulated by LegendPlex Analyzer for demonstration; not a commercial kit.",
        "top_confirmed": True,
        "standards": {"levels": 8, "step": 4},
        "beads": [{"id": i, "size": s, "analyte": a, "top": t} for i, s, a, t in beads],
    })


def _num(v, what: str) -> float:
    """A number of a panel or certificate by the one reader of the application ("10,000" is ten thousand)."""
    from .numbers import read_number

    try:
        return read_number(v, what)
    except ValueError as exc:
        raise PanelError(str(exc)) from None


_STEP = re.compile(r"^\s*(?:1\s*[:/]\s*(?P<a>\S+)|(?P<b>\S+?)\s*(?:x|×|-?\s*fold)|(?P<c>\S+))\s*$", re.I)


def read_step(v) -> float:
    """The dilution step between standard levels: a number from 2 to 20, "1:4", "4x" or "4-fold" (all 4)."""
    allowed = "Give the step as a number from 2 to 20, or as 1:4, 4x or 4-fold."
    m = _STEP.match(str(v)) if not isinstance(v, (int, float)) or isinstance(v, bool) else None
    text = v if isinstance(v, (int, float)) and not isinstance(v, bool) else (m and (m.group("a") or m.group("b") or m.group("c")))
    if text is None:
        raise PanelError(f"The dilution step between standard levels '{v}' cannot be read. {allowed}")
    try:
        step = _num(text, "The dilution step between standard levels")
    except PanelError:
        raise PanelError(f"The dilution step between standard levels '{v}' cannot be read. {allowed}") from None
    if not 2.0 <= step <= 20.0:
        raise PanelError(f"The dilution step between standard levels must lie between 2 and 20; {v} is outside this range. {allowed}")
    return step


class _TextLoader(yaml.SafeLoader):
    """YAML without implicit numbers: every number is read as text and then by the number reader of the application, so
    that an unquoted 1:10 is not taken as a number to base 60 (70), nor 1,000 as text that later fails."""


_TextLoader.yaml_implicit_resolvers = {k: [(tag, rx) for tag, rx in v if tag not in ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float")]
                                       for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()}


def load_yaml_text(stream) -> object:
    """Load YAML with numbers kept as text (see _TextLoader)."""
    return yaml.load(stream, Loader=_TextLoader)


# the fields a panel, its standard series and each of its beads may have; anything else is refused, because an unquoted
# number with a thousands comma inside braces ({top: 10,000}) is split by YAML into "top: 10" and a field "000"
PANEL_KEYS = ("name", "unit", "standards", "beads", "pending", "top_confirmed", "confirmed", "source", "sources", "species",
              "catalog", "kit", "description", "note", "notes", "top_note", "file")
PENDING_KEYS = ("analyte", "top", "size", "note")
STANDARDS_KEYS = ("levels", "step")
BEAD_KEYS = ("id", "size", "analyte", "top", "concentrations", "note")
_SPLIT_ADVICE = ('A number with a comma written without quotes inside braces, such as {top: 10,000} or {step: 2,5}, is split '
                 'at the comma; write 10000 or "10,000" (and 2.5 or "2,5").')


def _unknown_key(where: str, key, allowed: tuple, line: int | None = None) -> PanelError:
    at = f"Line {line}: " if line else ""
    text = (f"{at}{where} has a field '{key}' that is not known. The known fields are {', '.join(allowed)}.")
    if re.match(r"\s*\d", str(key)):
        text += " " + _SPLIT_ADVICE
    return PanelError(text)


def _bead_label(b) -> str:
    return f"The entry of bead {b}" if b else "An entry of the bead list"


def _check_keys(p: dict) -> None:
    """Refuse fields of the panel, of its standards and of its beads that are not known (see PANEL_KEYS)."""
    for k in p:
        if k not in PANEL_KEYS:
            raise _unknown_key("The panel", k, PANEL_KEYS)
    st = p.get("standards")
    if isinstance(st, dict):
        for k in st:
            if k not in STANDARDS_KEYS:
                raise _unknown_key("The standards entry", k, STANDARDS_KEYS)
    for b in p.get("beads") or []:
        if isinstance(b, dict):
            for k in b:
                if k not in BEAD_KEYS:
                    raise _unknown_key(_bead_label(b.get("id")), k, BEAD_KEYS)
    for x in p.get("pending") or []:
        if isinstance(x, dict):
            for k in x:
                if k not in PENDING_KEYS:
                    raise _unknown_key("An analyte without bead code", k, PENDING_KEYS)


def _check_yaml_keys(text: str) -> None:
    """The check of _check_keys on the YAML text itself, so that the refusal names the line."""
    try:
        root = yaml.compose(text, Loader=_TextLoader)
    except yaml.YAMLError:
        return                                    # the loader reports the syntax error itself
    if not isinstance(root, yaml.MappingNode):
        return
    wrapped = next((v for k, v in root.value if k.value == "panel" and isinstance(v, yaml.MappingNode)), None)
    root = wrapped or root

    def keys(node, where, allowed):
        for k, _v in node.value:
            if k.value not in allowed:
                raise _unknown_key(where, k.value, allowed, k.start_mark.line + 1)

    keys(root, "The panel", PANEL_KEYS)
    for k, v in root.value:
        if k.value == "standards" and isinstance(v, yaml.MappingNode):
            keys(v, "The standards entry", STANDARDS_KEYS)
        if k.value == "pending" and isinstance(v, yaml.SequenceNode):
            for x in v.value:
                if isinstance(x, yaml.MappingNode):
                    keys(x, "An analyte without bead code", PENDING_KEYS)
        if k.value == "beads" and isinstance(v, yaml.SequenceNode):
            for b in v.value:
                if isinstance(b, yaml.MappingNode):
                    bid = next((x.value for kk, x in b.value if kk.value == "id" and isinstance(x, yaml.ScalarNode)), None)
                    keys(b, _bead_label(bid), BEAD_KEYS)


def validate(panel: dict) -> dict:
    """Check a panel and return a normalised copy. Beads are put in ascending bead number within each size class."""
    if not isinstance(panel, dict):
        raise PanelError("A panel must be a set of named fields (name, unit, standards, beads).")
    _check_keys(panel)
    p = copy.deepcopy(panel)
    p.setdefault("name", "Unnamed panel")
    p.setdefault("unit", "pg/mL")
    p.setdefault("source", "")
    p["top_confirmed"] = bool(p.get("top_confirmed", p.pop("confirmed", False)))
    st = dict(p.get("standards") or {})
    # An explicit empty field means the operator still needs to supply it.
    # A missing key in an ordinary panel file retains the documented default.
    levels = st.get("levels", 8)
    if levels is not None:
        levels = int(_num(levels, "The number of standard levels"))
    if levels is not None and not 3 <= levels <= 16:
        raise PanelError(f"The standard series must have between 3 and 16 levels including the blank; this panel states {levels}.")
    step = st.get("step", 4)
    if step is not None:
        step = read_step(step)
    st["levels"] = levels
    st["step"] = step
    p["standards"] = st
    # an analyte whose bead code is not known yet is kept apart, as pending, until its code is entered
    pending_in = list(p.get("pending") or [])
    beads = []
    for b in p.get("beads") or []:
        if not isinstance(b, dict):
            raise PanelError("Every entry of the bead list must name a bead code, an analyte and a top concentration.")
        if str(b.get("id") or "").strip():
            beads.append(b)
        elif str(b.get("analyte") or "").strip():
            pending_in.append({k: v for k, v in b.items() if k in PENDING_KEYS})
        else:
            raise PanelError("Every bead needs an identifier such as A4 or B13, or at least the name of its analyte.")
    if not 1 <= len(beads) + len(pending_in) <= 14:
        raise PanelError(f"A panel holds between 1 and 14 beads; this one holds {len(beads) + len(pending_in)}.")
    seen = set()
    out = []
    for b in beads:
        bid = str(b.get("id", "")).strip()
        if bid in seen:
            raise PanelError(f"The bead {bid} is listed twice.")
        seen.add(bid)
        size = str(b.get("size") or bid[:1]).strip().upper()
        if size not in ("A", "B"):
            raise PanelError(f"The size class of bead {bid} must be A (small beads) or B (large beads), not {size}.")
        analyte = str(b.get("analyte", "")).strip() or bid
        conc = b.get("concentrations")
        top = b.get("top")
        if conc:
            conc = [_num(c, f"A standard concentration of bead {bid}") for c in conc]
            if not all(math.isfinite(c) for c in conc):
                raise PanelError(f"The standard concentrations of bead {bid} must be finite numbers.")
            if levels is None:
                raise PanelError("Give the number of levels for the explicit series, including the blank.")
            if len(conc) != levels - 1:
                raise PanelError(f"Bead {bid} lists {len(conc)} standard concentrations, but the series has {levels - 1} levels above the blank.")
            if any(c <= 0 for c in conc) or any(b2 <= a2 for a2, b2 in zip(conc, conc[1:])):
                raise PanelError(f"The standard concentrations of bead {bid} must be positive and rise from the lowest to the top level.")
            top = conc[-1]
        if top in ("", None):
            top = None
        else:
            top = _num(top, f"The top concentration of bead {bid} ({analyte})")
            if not math.isfinite(top) or top <= 0:
                raise PanelError(f"The top concentration of bead {bid} ({analyte}) must be a positive, finite number.")
        if not conc and step is None and (p["top_confirmed"] or any(r.get("concentrations") for r in beads)):
            raise PanelError(f"Bead {bid} needs either a dilution step for the series or a list of concentrations per level.")
        entry = {k: v for k, v in b.items() if k not in ("id", "size", "analyte", "top", "concentrations")}
        entry.update({"id": bid, "size": size, "analyte": analyte, "top": None if top is None else float(top)})
        if conc:
            entry["concentrations"] = conc
        out.append(entry)
    out.sort(key=lambda e: (e["size"], bead_number(e["id"]), e["id"]))
    p["beads"] = out
    coded = {str(b["analyte"]).strip().lower() for b in out}
    pending = []
    for x in pending_in:
        if not isinstance(x, dict):
            raise PanelError("An analyte without bead code must be given with its name.")
        analyte = str(x.get("analyte") or "").strip()
        if not analyte:
            raise PanelError("An analyte without bead code must be given with its name.")
        if analyte.lower() in coded or analyte.lower() in {q["analyte"].lower() for q in pending}:
            continue                          # its code has been entered, or it is listed twice
        top = x.get("top")
        if top in ("", None):
            top = None
        else:
            top = _num(top, f"The top concentration of {analyte}")
            if not math.isfinite(top) or top <= 0:
                raise PanelError(f"The top concentration of {analyte} must be a positive, finite number.")
        size = str(x.get("size") or "").strip().upper() or None
        if size not in (None, "A", "B"):
            raise PanelError(f"The size class of {analyte} must be A (small beads) or B (large beads), not {size}.")
        entry = {"analyte": analyte, "top": top, "size": size}
        if x.get("note"):
            entry["note"] = str(x["note"])
        pending.append(entry)
    if pending:
        p["pending"] = pending
    else:
        p.pop("pending", None)
    if not p["unit"] and any(r.get("top") for r in out + pending):
        raise PanelError("Enter the concentration unit before supplying top concentrations.")
    if p["top_confirmed"] and levels is None:
        raise PanelError("Enter the number of standard levels before confirming the panel.")
    return p


def needs_series(panel):
    """Can the level count and concentrations be established for every coded bead?"""
    series = panel["standards"]
    return series["levels"] is None or (series["step"] is None and
                                        any(not b.get("concentrations") for b in panel["beads"]))


def usable(panel: dict | None) -> bool:
    """A panel with at least one bead whose code is known: the gates and curves can be derived from it. A panel that
    holds only analytes without bead code (pending) is kept, but nothing is derived until a code is entered."""
    return bool(panel) and bool(panel.get("beads"))


def pending_names(panel: dict | None) -> list[str]:
    """The analytes of a panel whose bead code is not known yet."""
    return [x["analyte"] for x in (panel or {}).get("pending") or []]


def classes(panel: dict) -> dict[str, list[str]]:
    """Size class -> bead identifiers in ascending classification order."""
    out: dict[str, list[str]] = {}
    for b in panel["beads"]:
        out.setdefault(b["size"], []).append(b["id"])
    return dict(sorted(out.items()))


def bead(panel: dict, bead_id: str) -> dict:
    for b in panel["beads"]:
        if b["id"] == bead_id:
            return b
    raise KeyError(bead_id)


def nominal(panel: dict, bead_id: str, level: int) -> float:
    """Nominal concentration of a standard level for one bead; the blank (level 0) is 0."""
    if level is None or int(level) <= 0:
        return 0.0
    b = bead(panel, bead_id)
    if needs_series(panel):
        return float("nan")
    levels = int(panel["standards"]["levels"])
    level = int(level)
    if level > levels - 1:
        return float("nan")
    if b.get("concentrations"):
        return float(b["concentrations"][level - 1])
    if b.get("top") is None:
        return float("nan")
    step = float(panel["standards"]["step"])
    return float(b["top"]) / step ** (levels - 1 - level)


def load_library() -> list[dict]:
    """Panels shipped with the application (the folder `panels`), followed by the demonstration panel."""
    out = []
    if LIBRARY_DIR.is_dir():
        for f in sorted(LIBRARY_DIR.glob("*.y*ml")):
            try:
                p = read_panel(f)
            except (PanelError, OSError, yaml.YAMLError):
                continue
            p["file"] = f.name
            out.append(p)
    demo = demo_panel()
    demo["file"] = ""
    out.append(demo)
    return out


def read_panel(path: str | Path) -> dict:
    """Read a panel from YAML, or from CSV with the columns bead, size, analyte, top (and optionally unit, levels, step)."""
    path = Path(path)
    if path.suffix.lower() in (".yaml", ".yml"):
        text = path.read_text(encoding="utf-8")
        try:
            _check_yaml_keys(text)
        except PanelError as exc:
            raise PanelError(f"{path.name}, {str(exc)[0].lower()}{str(exc)[1:]}") from None
        data = load_yaml_text(text)
        if isinstance(data, dict) and "panel" in data and isinstance(data["panel"], dict):
            data = data["panel"]
        return validate(data)
    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        if not rows:
            raise PanelError(f"{path.name} holds no beads.")
        for i, r in enumerate(rows, start=2):
            if None in r:
                raise PanelError(f"{path.name}, row {i}: the row has more cells than the table has headings. A number written with "
                                 "a comma (10,000) must be in quotes, or written without separators (10000).")
        norm = [{str(k).strip().lower(): (v or "").strip() for k, v in r.items()} for r in rows]
        known = ("bead", "id", "bead id", "size", "analyte", "top", "unit", "levels", "step", "panel", "source", "note")
        for k in norm[0]:
            if k and k not in known and not re.fullmatch(r"c\d+", k):
                raise PanelError(f"{path.name}: the column '{k}' is not known. The known columns are {', '.join(known)} and c1, c2, "
                                 "... for concentrations per level.")
            if not k and any(r[k] for r in norm):
                raise PanelError(f"{path.name}: a column without a heading holds values. A number written with a comma (10,000) "
                                 "must be in quotes, or written without separators (10000).")
        first = norm[0]
        beads = []
        for r in norm:
            bid = r.get("bead") or r.get("id") or r.get("bead id")
            conc = [r[k] for k in sorted((k for k in r if re.fullmatch(r"c\d+", k)), key=lambda k: int(k[1:])) if r[k]]
            entry = {"id": bid, "size": r.get("size") or (bid or "")[:1], "analyte": r.get("analyte", ""),
                     "top": r.get("top") or None}
            if conc and len(conc) > 1:
                entry["concentrations"] = [_num(c, "A standard concentration") for c in conc]
            beads.append(entry)
        panel = {"name": first.get("panel") or path.stem, "unit": first.get("unit") or "pg/mL",
                 "standards": {"levels": int(_num(first.get("levels") or 8, "The number of standard levels")), "step": read_step(first["step"]) if first.get("step") else
                               (None if any(b.get("concentrations") for b in beads) else 4.0)},
                 "beads": beads, "source": first.get("source", "")}
        return validate(panel)
    raise PanelError(f"{path.name}: a panel is read from a YAML or CSV file.")


def write_panel(panel: dict, path: str | Path) -> None:
    """Write a panel as YAML (by default) or CSV (when the file name ends in .csv)."""
    panel = validate(panel)
    path = Path(path)
    if path.suffix.lower() == ".csv":
        if needs_series(panel) or not panel["unit"]:
            raise PanelError("Complete the standard series and unit before saving as CSV, or save as YAML.")
        levels = panel["standards"]["levels"]
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            cols = [f"c{i}" for i in range(1, levels)]
            w.writerow(["bead", "size", "analyte", "top", "unit", "levels", "step", "panel"] + cols)
            for b in panel["beads"]:
                conc = b.get("concentrations") or []
                w.writerow([b["id"], b["size"], b["analyte"], "" if b.get("top") is None else repr(float(b["top"])), panel["unit"], levels,
                            "" if panel["standards"]["step"] is None else repr(float(panel["standards"]["step"])), panel["name"]]
                           + [repr(float(c)) for c in conc] + [""] * (len(cols) - len(conc)))
            for x in panel.get("pending") or []:
                w.writerow(["", x.get("size") or "", x["analyte"], "" if x.get("top") is None else repr(float(x["top"])), panel["unit"],
                            levels, "" if panel["standards"]["step"] is None else repr(float(panel["standards"]["step"])), panel["name"]]
                           + [""] * len(cols))
        return
    data = {k: panel[k] for k in ("name", "unit", "source", "top_confirmed", "standards", "beads")}
    data.update({k: v for k, v in panel.items() if k not in data and k != "file"})
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True)


def missing_tops(panel: dict) -> list[str]:
    """Beads whose top standard concentration is not known."""
    return [b["id"] for b in panel["beads"] if b.get("top") is None and not b.get("concentrations")]


# --------------------------------------------------------------------------------------------------
# Top concentrations pasted from the certificate of a kit lot
# --------------------------------------------------------------------------------------------------
_UNITS = {"fg/ml": 1e-3, "pg/ml": 1.0, "ng/ml": 1e3, "µg/ml": 1e6, "ug/ml": 1e6, "μg/ml": 1e6, "mg/ml": 1e9}
_CERT_VALUE = re.compile(r"^\s*(?P<num>[+-]?[\d.,'   ]*\d)\s*(?P<unit>[^\d\s].*)?$")


def _plain(x: float) -> str:
    """A concentration for a note: thousands separated, no exponent ("2,000,000", "10,000", "0.5")."""
    if abs(x - round(x)) < 1e-9 * max(1.0, abs(x)):
        return f"{round(x):,d}"
    return f"{x:,.6f}".rstrip("0").rstrip(".")


def _unit_key(u: str) -> str:
    return re.sub(r"\s+", "", u).replace("μ", "µ").lower()


def unit_factor(source, target):
    """Scale a concentration without changing the physical quantity."""
    a, b = _unit_key(source), _unit_key(target)
    if a == b:
        return 1.
    if a not in _UNITS or b not in _UNITS:
        raise PanelError(f"Cannot convert expected concentrations from {source} to {target}.")
    return _UNITS[a] / _UNITS[b]


def _name_key(s: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(s).casefold().replace("α", "a").replace("β", "b").replace("γ", "g"))


def read_certificate(text: str, panel: dict) -> dict:
    """Top concentrations of the standard pasted from a kit's certificate, matched to the beads of a panel.

    Each line names an analyte (or a bead) and gives its concentration, with or without a unit, the parts separated by
    tabs, semicolons or several blanks ("IL-6<tab>10 ng/mL", "TNF; 10,000 pg/mL", "A4   5000"). Numbers are read by the
    one number reader of the application. The units pg/mL, ng/mL and µg/mL (also ug/ml, in any case) are converted to the
    unit of the panel, and the conversion is stated in the note ("10 ng/mL = 10,000 pg/mL"); a line without a unit is read
    in the unit of the panel, which the note says. An unknown unit, a ratio such as 1:10, or a number that can be read in
    two ways is an error of that line.

    Returns {"unit": unit of the panel, "matches": [{bead, analyte, value, unit, text, note}], "unmatched": [lines that name
    no bead of the panel], "missing": [beads of the panel without a line], "errors": [{line, text, message}]}.
    """
    from .numbers import read_number

    unit = str(panel.get("unit") or "pg/mL")
    target = _UNITS.get(_unit_key(unit))
    keys: dict[str, str] = {}
    for b in panel.get("beads", []):
        names = [b["id"], b.get("analyte", "")]
        m = re.match(r"^(.*?)\s*\((.*)\)\s*$", str(b.get("analyte", "")))
        if m:
            names += [m.group(1), m.group(2)]
        for n in names:
            if _name_key(n):
                keys.setdefault(_name_key(n), b["id"])
    out = {"unit": unit, "matches": [], "unmatched": [], "missing": [], "errors": []}
    seen: dict[str, int] = {}
    for i, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"\t|;|\s{2,}", line) if p.strip()]
        if len(parts) < 2:
            out["errors"].append({"line": i, "text": line, "message": "The line does not give an analyte and a concentration "
                                  "separated by a tab, a semicolon or several blanks."})
            continue
        name, rest = parts[0], " ".join(parts[1:])
        bead = keys.get(_name_key(name))
        if bead is None:
            out["unmatched"].append(line)
            continue
        if re.search(r"\d\s*[:/]\s*\d", rest.split()[0] if rest.split() else ""):
            out["errors"].append({"line": i, "text": line, "message": f"'{rest}' is a ratio, not a concentration."})
            continue
        m = _CERT_VALUE.match(rest)
        if not m:
            out["errors"].append({"line": i, "text": line, "message": f"No concentration could be read from '{rest}'."})
            continue
        try:
            value = read_number(m.group("num"), f"The concentration of {name}", f"line {i}")
        except ValueError as exc:
            out["errors"].append({"line": i, "text": line, "message": str(exc)})
            continue
        given = (m.group("unit") or "").strip()
        if given:
            factor = _UNITS.get(_unit_key(given))
            if factor is None or target is None:
                out["errors"].append({"line": i, "text": line, "message": f"The unit '{given}' is not known; use pg/mL, ng/mL or µg/mL."})
                continue
            conv = value * factor / target
            note = "" if factor == target else f"{_plain(value)} {given} = {_plain(conv)} {unit}"
        else:
            conv, note = value, f"no unit given; read as {unit}, the unit of the panel"
        if not math.isfinite(conv) or conv <= 0:
            out["errors"].append({"line": i, "text": line, "message": "A top concentration must be a positive number."})
            continue
        if bead in seen:
            out["errors"].append({"line": i, "text": line, "message": f"{bead} is also given on line {seen[bead]}."})
            continue
        seen[bead] = i
        analyte = next((b.get("analyte", b["id"]) for b in panel.get("beads", []) if b["id"] == bead), bead)
        out["matches"].append({"bead": bead, "analyte": analyte, "value": float(conv), "unit": unit, "text": line, "note": note})
    out["missing"] = [b["id"] for b in panel.get("beads", []) if b["id"] not in seen]
    return out
