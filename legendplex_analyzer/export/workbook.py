"""Tabular exports: an Excel workbook, a tidy CSV table and a wide table for graphing programs.

All three are built from the ``analysis`` object of the session (see the design specification, section 4) and
from ``info``, a small description of the session (name, operator, settings, files, decision log) assembled by
``collect_info``. No number is computed here: every value is copied from the analysis, so that the exports
always agree with the interface.

The workbook holds nine sheets:

* "Read me": what the two bases, the marks and the colours mean.
* "Results (adjusted for dilution)" and "Results (in the well)": one row per sample (replicate wells combined),
  one column per analyte.
* "Every well": one row per well and analyte with bead count, signal, both concentrations, intervals and status.
* "Standard curves": one row per analyte with model, parameters and limits.
* "Standards": every standard well with its back-calculated concentration and recovery, and every standard
  level with its recovery range and coefficient of variation.
* "Quality": the review items and how each was resolved.
* "Decisions": the decision log.
* "Settings": the settings used, the panel, and the raw files with their SHA-256 checksums.

Concentrations are stored as numbers, displayed with three significant digits. A result outside the
quantifiable range keeps its number and carries a mark after it, for example ``2.41 (<LLOQ)``; the mark is part
of the cell format, so that the cell remains a number that formulas can use. Where no number exists (signal
below the curve's bottom, above its top, or too few beads), the cell holds a short text such as ``< LOD``.
"""
from __future__ import annotations

import csv
import datetime as _dt
import io
import math
import os
from typing import Any, Iterable, Mapping

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ..assistant.usage import assistant_summary

SOFTWARE = "LegendPlex Analyzer"

# --------------------------------------------------------------------------------------------------------------
# Status of a result
# --------------------------------------------------------------------------------------------------------------
#: status (as written by the engine) -> (mark appended to a number, text when there is no number, explanation)
STATUS = {
    "quantifiable": ("", "", "Quantifiable: within the quantifiable range of the standard curve (LLOQ to ULOQ)."),
    "detected, below LLOQ": ("(<LLOQ)", "< LLOQ",
                             "(<LLOQ) Detected, below LLOQ: the signal is above the limit of detection (LOD) but "
                             "below the lower limit of quantification (LLOQ). The value is reported; it is less "
                             "precise than a value within the quantifiable range."),
    "below LOD": ("", "< LOD",
                  "< value: below the limit of detection. The analyte was not detected; the number after < is the "
                  "limit of detection on the same scale (in the well, or multiplied by the dilution factor)."),
    "above ULOQ": ("", "> ULOQ",
                   "> value: above the upper limit of quantification (ULOQ). The number after > is the ULOQ on the "
                   "same scale; measure the sample again at a higher dilution to obtain a value."),
    "limits unavailable": ("(no limits)", "limits unavailable",
                           "(no limits) Limits unavailable: the limit of detection or the quantifiable range of "
                           "this curve could not be determined, so the value cannot be judged against them."),
    "not reportable": ("", "not reportable",
                       "not reportable: the well has too few beads of this analyte, the curve is not usable, or no "
                       "signal could be determined."),
    "identity uncertain": ("", "withheld",
                           "withheld: bead identity uncertain in this well. Its classification signal is shifted so far "
                           "that beads of one kind may lie in the band of another; the value is given once the operator "
                           "has fitted the ovals and bands to the well or confirmed the bands."),
}
WITHHELD_NOTE = "bead identity uncertain in this well"
#: statuses that are reported as a bound ("< value" or "> value") rather than as a number
BOUNDS = {"below LOD": ("<", "lod"), "above ULOQ": (">", "uloq")}
STATUS_ORDER = list(STATUS)

GREY = "FF364352"                      # secondary text, 10:1 on white
INK = "FF0B121B"
BLUE = "FF0F2742"                      # the deep blue of the title bar of the interface
LINE = "FFC8D2DC"
HEAD_FILL = "FFE8EEF5"
TITLE_FONT = Font(name="Calibri", size=15, bold=True, color=BLUE)
NOTE_FONT = Font(name="Calibri", size=11, color=GREY)
HEAD_FONT = Font(name="Calibri", size=11, bold=True, color=BLUE)
BODY_FONT = Font(name="Calibri", size=11, color=INK)
LOW_FONT = Font(name="Calibri", size=11, color=GREY, italic=True)
HIGH_FONT = Font(name="Calibri", size=11, color="FF7A4E00", bold=True)
HEAD_BORDER = Border(bottom=Side(style="medium", color=BLUE))
WRAP = Alignment(wrap_text=True, vertical="top")


def ramp_color(rank: int, of: int) -> str:
    """Colour of a bead glyph as RRGGBB: one ramp from light rose through red to dark plum.

    Identity in LEGENDplex is carried by the intensity of the classification dye, so the glyphs of a size class
    are steps of one ramp, ordered like the classification intensity of the beads. Neighbouring steps are hard
    to tell apart, so the printed bead code always accompanies the glyph.
    """
    stops = [(0.0, (0xF1, 0xA7, 0xB1)), (0.5, (0xD1, 0x2E, 0x45)), (1.0, (0x5C, 0x14, 0x40))]
    t = 0.5 if of <= 1 else max(0.0, min(1.0, rank / (of - 1)))
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            u = (t - t0) / (t1 - t0)
            return "{:02X}{:02X}{:02X}".format(*[round(a + (b - a) * u) for a, b in zip(c0, c1)])
    return "5C1440"


def glyph(bead: Mapping[str, Any]) -> tuple[str, int]:
    """The bead glyph as a character and its point size: a small circle for size class A, a larger one for B."""
    return ("\u25CF", 9) if str(bead.get("size", "A")).upper() == "A" else ("\u25CF", 13)


def analyte_label(bead: Mapping[str, Any]) -> str:
    name = bead.get("analyte") or bead.get("id") or ""
    return f"{name}"


# --------------------------------------------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------------------------------------------
def finite(v) -> float | None:
    """A float, or None for missing, infinite or undefined values."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def sig_format(v: float, suffix: str = "") -> str:
    """Excel number format that shows ``v`` with three significant digits (integers from 1,000 upward)."""
    a = abs(float(f"{v:.3g}"))
    if a == 0:
        base = "0"
    elif a >= 1000:
        base = "#,##0"
    elif a >= 100:
        base = "0"
    elif a >= 10:
        base = "0.0"
    elif a >= 1:
        base = "0.00"
    elif a >= 0.1:
        base = "0.000"
    elif a >= 0.01:
        base = "0.0000"
    else:
        base = "0.00E+00"
    return base + (f'" {suffix}"' if suffix else "")


def sig_text(v, digits: int = 3) -> str:
    """Text with three significant digits, for CSV files and the report (thousands without separators)."""
    f = finite(v)
    if f is None:
        return ""
    if f == 0:
        return "0"
    a = abs(f)
    if a >= 10 ** digits:
        return f"{f:.0f}"
    if a < 1e-3:
        return f"{f:.{digits - 1}e}"
    s = f"{float(f'{f:.{digits}g}'):.{max(0, digits - 1 - math.floor(math.log10(a)))}f}"
    return s


def group_number(v) -> str:
    """Three significant digits, with thousands separators from 1,000 upward (2.10, 41.3, 10,000)."""
    f = finite(v)
    if f is None:
        return ""
    if abs(f) >= 1000:
        return f"{float(f'{f:.3g}'):,.0f}"
    return sig_text(f)


def curve_key(bead: str, calib_set=None) -> str:
    """Key of a curve in ``analysis["curves"]``: the bead for calibration set "1", ``bead@set`` otherwise."""
    return bead if calib_set in (None, "", "1", 1) else f"{bead}@{calib_set}"


def limits_of(analysis, bead: str, calib_set=None) -> dict:
    curves = analysis.get("curves") or {}
    c = curves.get(curve_key(bead, calib_set)) or curves.get(bead) or {}
    return c.get("limits") or {}


def bound_for(analysis, bead: str, status: str | None, *, adjusted: bool, dilution=None, calib_set=None,
              given=None) -> float | None:
    """The limit that a censored result is reported against, on the scale of the column.

    Below LOD: the limit of detection. Above ULOQ: the upper limit of quantification. On the adjusted scale the
    limit is multiplied by the dilution factor of the well or sample. ``given`` (a bound supplied by the engine)
    takes precedence.
    """
    if status not in BOUNDS:
        return None
    if finite(given) is not None:
        return finite(given)
    lim = finite(limits_of(analysis, bead, calib_set).get(BOUNDS[status][1]))
    if lim is None:
        return None
    if not adjusted:
        return lim
    d = finite(dilution)
    return lim * d if d is not None else None


def display(value, status: str | None, bound=None) -> tuple[float | None, str | None, str]:
    """How a concentration is shown: ``(number, None, mark)`` or ``(None, text, "")``.

    Results below the limit of detection or above the upper limit of quantification are bounds, written as
    ``< 2.10`` or ``> 10,000``; they never appear as numbers. A result without a number is a short text.
    """
    status = status or ""
    if status in BOUNDS:
        b = finite(bound)
        return None, (f"{BOUNDS[status][0]} {group_number(b)}" if b is not None and b > 0 else STATUS[status][1]), ""
    mark, text, _ = STATUS.get(status, ("", status, ""))
    f = finite(value)
    if f is None or status in ("not reportable", "identity uncertain"):
        return None, (text or "not available"), ""
    return f, None, mark


def round_sig(v: float, digits: int = 3) -> float:
    """``v`` rounded to three significant digits, as it is displayed."""
    return float(f"{v:.{digits}g}")


def put_conc(cell, value, status: str | None, bound=None, extra: str = "", rounded: bool = False):
    """Write a concentration for display: a number with its status mark, or the text of a bound.

    ``extra`` is added to the mark, for example "1 of 2" for a mean of one of two replicate wells. With
    ``rounded`` the number itself is rounded to the three significant digits shown (display columns).
    """
    num, text, mark = display(value, status, bound)
    if num is not None and rounded:
        num = round_sig(num)
    if num is None:
        cell.value = f"{text} ({extra})" if extra else text
        cell.alignment = Alignment(horizontal="right")
        cell.font = HIGH_FONT if status == "above ULOQ" else LOW_FONT
        if status == "identity uncertain":
            cell.comment = Comment(WITHHELD_NOTE.capitalize() + ".", SOFTWARE)
        return
    if extra:
        mark = f"({mark[1:-1]}; {extra})" if mark else f"({extra})"
    cell.value = num
    cell.number_format = sig_format(num, mark)
    cell.font = LOW_FONT if (mark and "LLOQ" in mark or "no limits" in mark) else BODY_FONT


def dilution_format(v) -> str:
    """Number format of a dilution factor: 2, 10, 2.5."""
    f = finite(v)
    return "0" if f is None or float(f).is_integer() else "0.###"


def put_num(cell, value, fmt: str | None = None):
    f = finite(value)
    cell.value = f
    if f is not None:
        cell.number_format = fmt or sig_format(f)


# --------------------------------------------------------------------------------------------------------------
# Session description
# --------------------------------------------------------------------------------------------------------------
def collect_info(state: Mapping[str, Any] | None = None, **given) -> dict:
    """Describe a session for the exports: name, operator, notes, settings, panel, files, decision log.

    ``state`` is the state of the engine, ``{"rev", "session", "log"}``. Values passed as keyword arguments win.
    """
    state = state or {}
    sess = state.get("session") if isinstance(state.get("session"), Mapping) else state
    meta = sess.get("meta") or {}
    source = sess.get("source") if isinstance(sess.get("source"), Mapping) else {}
    info = {
        "name": sess.get("name") or meta.get("name") or "",
        "operator": meta.get("operator") or sess.get("operator") or "",
        "notes": meta.get("notes") or sess.get("notes") or "",
        "software": SOFTWARE,
        "version": "",
        "exported": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "settings": {},
        "channels": dict(sess.get("channels") or {}),
        "panel": dict(sess.get("panel") or {}),
        "files": [],
        "resolved": dict(sess.get("resolved") or {}),
        "folder": source.get("path") or "",
        "log": [],
        "assistant": state.get("assistant") or [],
    }
    for key in ("gating", "signal", "curves", "limits", "quant"):
        if isinstance(sess.get(key), Mapping):
            info["settings"][key] = dict(sess[key])
    files = source.get("files") if source else sess.get("files")
    if isinstance(files, Mapping):
        files = [{"well": w, **(f if isinstance(f, Mapping) else {"file": f})} for w, f in files.items()]
    if isinstance(files, list):
        info["files"] = [dict(f) for f in files if isinstance(f, Mapping)]
    if isinstance(state.get("log"), list):
        info["log"] = [e for e in state["log"] if isinstance(e, Mapping)]
    info.update({k: v for k, v in given.items() if v is not None})
    if not info.get("version"):
        try:
            from .. import __version__ as v  # type: ignore[attr-defined]
            info["version"] = str(v)
        except Exception:
            pass
    return info


# --------------------------------------------------------------------------------------------------------------
# Tables derived from the analysis
# --------------------------------------------------------------------------------------------------------------
def _rows(block: Mapping[str, Any] | None) -> list[dict]:
    """Rows of a column-oriented table ``{"columns": [...], "rows": [[...], ...]}`` as dictionaries."""
    if not block:
        return []
    cols = block.get("columns") or []
    out = []
    for r in block.get("rows") or []:
        out.append(dict(r) if isinstance(r, Mapping) else dict(zip(cols, r)))
    return out


def beads_of(analysis: Mapping[str, Any]) -> list[dict]:
    beads = [dict(b) for b in analysis.get("beads") or []]
    counts: dict[str, int] = {}
    for b in beads:
        counts[b.get("size", "A")] = counts.get(b.get("size", "A"), 0) + 1
    seen: dict[str, int] = {}
    for b in beads:
        size = b.get("size", "A")
        b.setdefault("rank", seen.get(size, 0))
        seen[size] = seen.get(size, 0) + 1
        b.setdefault("of", counts.get(size, len(beads)))
        b.setdefault("unit", "pg/mL")
    return beads


def wells_of(analysis) -> dict[str, dict]:
    return {w["well"]: dict(w) for w in analysis.get("wells") or [] if "well" in w}


def sets_of(analysis) -> list[str]:
    """The calibration sets of the plate (usually only "1")."""
    sets = [str(x.get("id", x) if isinstance(x, Mapping) else x) for x in analysis.get("sets") or []]
    return sets or ["1"]


def curve_items(analysis) -> list[tuple[dict, str, dict]]:
    """(bead, calibration set, curve) for every curve, in bead order and then set order."""
    beads = beads_of(analysis)
    curves = analysis.get("curves") or {}
    out = []
    for b in beads:
        for key, c in curves.items():
            if not isinstance(c, Mapping):
                continue
            bead = c.get("bead") or key.split("@")[0]
            if bead != b["id"]:
                continue
            out.append((b, str(c.get("set") or (key.split("@")[1] if "@" in key else "1")), c))
    order = {s: i for i, s in enumerate(sets_of(analysis))}
    bead_order = {b["id"]: i for i, b in enumerate(beads)}
    out.sort(key=lambda t: (bead_order.get(t[0]["id"], 0), order.get(t[1], 99), t[1]))
    return out


def sample_rows(analysis) -> list[dict]:
    """Samples (replicate wells combined) with their values per analyte, in the order of the analysis."""
    by_key: dict[Any, dict[str, dict]] = {}
    for r in _rows(analysis.get("summary")):
        by_key.setdefault(r.get("key"), {})[r.get("bead")] = r
    wells = wells_of(analysis)
    out = []
    for s in analysis.get("samples") or []:
        if s.get("type") in ("standard", "empty"):
            continue
        first = wells.get((s.get("wells") or [None])[0], {})
        out.append({**s, "set": s.get("set") or first.get("set") or "1", "values": by_key.get(s.get("key"), {})})
    return out


NUMERIC_STATUSES = ("quantifiable", "detected, below LLOQ", "limits unavailable")


def well_display(row: Mapping[str, Any] | None, *, adjusted: bool) -> str:
    """Short text of the result of one well on one scale: "35.0", "2.41 (<LLOQ)", "> 5,000", "not reportable"."""
    if not row:
        return "no result"
    num, text, mark = display(row.get("adjusted" if adjusted else "in_well"), row.get("status"),
                              row.get("adjusted_bound" if adjusted else "in_well_bound"))
    if row.get("status") == "identity uncertain":
        return f"withheld ({WITHHELD_NOTE})"
    return text if num is None else f"{group_number(num)} {mark}".strip()


def replicate_info(analysis, sample: Mapping[str, Any], bead: str, summary: Mapping[str, Any] | None, *,
                   adjusted: bool, by_well: Mapping[tuple, dict] | None = None) -> dict:
    """Which replicate wells carry the combined value of a sample, and what the others read.

    Uses the engine's ``n_used``, ``n_wells`` and ``wells`` where present; otherwise they are derived from the
    status of each well. ``mixed`` is true when no combined value exists although the wells read differently
    (for example one number and one bound).
    """
    summary = summary or {}
    if by_well is None:
        by_well = {(r["well"], r["bead"]): r for r in well_rows(analysis)}
    wells = [w for w in sample.get("wells") or []]
    rows = {w: by_well.get((w, bead)) for w in wells}
    value = finite(summary.get("adjusted" if adjusted else "in_well"))
    status = summary.get("status")
    used = summary.get("wells") if isinstance(summary.get("wells"), list) else None
    if used is None:
        if value is not None:
            used = [w for w, r in rows.items() if r and r["status"] in NUMERIC_STATUSES and finite(r["in_well"]) is not None]
        elif status in BOUNDS:
            used = [w for w, r in rows.items() if r and r["status"] == status]
        else:
            used = []
    n_wells = int(summary.get("n_wells") or len(wells) or 0)
    n_used = int(summary["n_used"]) if summary.get("n_used") is not None else len(used)
    others = [(w, well_display(rows.get(w), adjusted=adjusted)) for w in wells if w not in used]
    kinds = {("number" if r["status"] in NUMERIC_STATUSES and finite(r["in_well"]) is not None else r["status"])
             for r in rows.values() if r and r["status"] not in ("not reportable", "identity uncertain")}
    withheld = [w for w, r in rows.items() if r and r["status"] == "identity uncertain"]
    mixed = len(kinds) > 1               # one value and one bound, or bounds on both sides: written as they are
    return {"wells": wells, "used": list(used), "n_used": n_used, "n_wells": n_wells, "others": others,
            "mixed": mixed, "replicates": [(w, well_display(rows.get(w), adjusted=adjusted)) for w in wells],
            "has_value": value is not None or status in BOUNDS,
            "withheld": withheld,
            "all_withheld": status == "identity uncertain",
            "note": summary.get("note") or "", "lost": n_wells > 1 and n_used < n_wells and not mixed}


def replicate_note(info: Mapping[str, Any], analyte: str) -> str:
    """A sentence on the replicate wells of one mean, or "" when every well contributed."""
    if info.get("all_withheld"):
        return f"{analyte}: withheld; " + ", ".join(f"{w} {t}" for w, t in info["replicates"]) + "."
    if info["mixed"]:
        reads = ", ".join(f"{w} {t}" for w, t in info["replicates"])
        if info["has_value"] and info["used"]:
            return (f"{analyte}: the replicate wells read {reads}; the combined value of the analysis rests on "
                    f"{', '.join(info['used'])} only.")
        return f"{analyte}: no combined value, because the replicate wells disagree ({reads})."
    if not info["lost"]:
        return ""
    used = ", ".join(info["used"]) or "none"
    others = "; ".join(f"{w} {t}" for w, t in info["others"])
    return (f"{analyte}: value from {info['n_used']} of {info['n_wells']} wells ({used})"
            + (f"; {others}" if others else "") + ".")


def well_rows(analysis) -> list[dict]:
    """One row per well and analyte, joining wells, signals and concentrations."""
    wells = wells_of(analysis)
    beads = {b["id"]: b for b in beads_of(analysis)}
    sig = {(r.get("well"), r.get("bead")): r for r in _rows(analysis.get("signals"))}
    conc = {(r.get("well"), r.get("bead")): r for r in _rows(analysis.get("concentrations"))}
    keys = list(dict.fromkeys([*sig.keys(), *conc.keys()]))
    order = {w: i for i, w in enumerate(wells)}
    border = {b: i for i, b in enumerate(beads)}
    keys.sort(key=lambda k: (order.get(k[0], 10 ** 6), border.get(k[1], 10 ** 6)))
    sample_of = {w: smp for smp in analysis.get("samples") or [] for w in smp.get("wells") or []}
    out = []
    for well, bead in keys:
        w = wells.get(well, {})
        b = beads.get(bead, {"id": bead, "analyte": bead})
        s = sig.get((well, bead), {})
        c = conc.get((well, bead), {})
        status = c.get("status", "")
        calib_set = c.get("set") or w.get("set") or "1"
        lim = limits_of(analysis, bead, calib_set)
        row = {"well": well, "type": w.get("type", ""), "label": w.get("label", ""), "name": w.get("name", ""),
               "group": w.get("group", ""), "matrix": w.get("matrix") or (sample_of.get(well) or {}).get("matrix") or "",
               "sample_key": (sample_of.get(well) or {}).get("key"), "dilution": w.get("dilution"), "level": w.get("level"),
               "replicate": w.get("replicate"), "set": calib_set, "analyte": b.get("analyte", bead), "bead": bead,
               "unit": b.get("unit", ""), "n": s.get("n"), "n_used": s.get("n_used"), "signal": s.get("signal"),
               "signal_lo": s.get("lo"),
               "signal_hi": s.get("hi"), "basis": s.get("basis", ""), "cv": s.get("cv"),
               "minority": s.get("minority"), "drift_pct": s.get("drift_pct"),
               "in_well": c.get("in_well"), "lo": c.get("lo"), "hi": c.get("hi"),
               "adjusted": c.get("adjusted"), "adjusted_lo": c.get("adjusted_lo"),
               "adjusted_hi": c.get("adjusted_hi"), "status": status,
               "expected": c.get("expected"), "recovery": c.get("recovery"),
               "lod": lim.get("lod"), "lloq": lim.get("lloq"), "uloq": lim.get("uloq")}
        row["in_well_bound"] = bound_for(analysis, bead, status, adjusted=False, calib_set=calib_set,
                                         given=c.get("bound"))
        row["adjusted_bound"] = bound_for(analysis, bead, status, adjusted=True, dilution=w.get("dilution"),
                                          calib_set=calib_set, given=c.get("adjusted_bound"))
        if status in BOUNDS:          # a bound is reported as "< value" or "> value", never as zero
            for k in ("in_well", "adjusted", "lo", "hi", "adjusted_lo", "adjusted_hi"):
                if (finite(row[k]) or 0) <= 0:
                    row[k] = None
        out.append(row)
    return out


# --------------------------------------------------------------------------------------------------------------
# Workbook
# --------------------------------------------------------------------------------------------------------------
def _header(ws: Worksheet, row: int, labels: list[str], widths: list[float] | None = None):
    for j, label in enumerate(labels, start=1):
        c = ws.cell(row=row, column=j, value=label)
        c.font = HEAD_FONT
        c.fill = PatternFill("solid", fgColor=HEAD_FILL)
        c.border = HEAD_BORDER
        c.alignment = Alignment(wrap_text=True, vertical="bottom")
    if widths:
        for j, wdt in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(j)].width = wdt


def _title(ws: Worksheet, title: str, lines: Iterable[str] = (), span: int = 10) -> int:
    ws.cell(row=1, column=1, value=title).font = TITLE_FONT
    r = 2
    for line in lines:
        c = ws.cell(row=r, column=1, value=line)
        c.font = NOTE_FONT
        r += 1
    return r + 1


def _print_setup(ws: Worksheet, title_rows: str | None = None, landscape: bool = True, pages_wide: int = 1):
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.fitToWidth = pages_wide
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.5
    if title_rows:
        ws.print_title_rows = title_rows


def _bead_header(cell, bead: Mapping[str, Any]):
    ch, size = glyph(bead)
    color = "FF" + ramp_color(int(bead.get("rank", 0)), int(bead.get("of", 1)))
    cell.value = CellRichText(TextBlock(InlineFont(rFont="Calibri", sz=size, color=color), ch),
                              TextBlock(InlineFont(rFont="Calibri", sz=11, b=True, color=GREY), " " + str(bead.get("id", ""))),
                              TextBlock(InlineFont(rFont="Calibri", sz=11, b=True, color=BLUE), " " + analyte_label(bead)))
    cell.fill = PatternFill("solid", fgColor=HEAD_FILL)
    cell.alignment = Alignment(horizontal="center", vertical="bottom", wrap_text=True)


def _results_sheet(wb: Workbook, analysis, info, adjusted: bool):
    title = "Results (adjusted for dilution)" if adjusted else "Results (in the well)"
    ws = wb.create_sheet(title)
    beads = beads_of(analysis)
    units = sorted({b.get("unit", "") for b in beads if b.get("unit")})
    unit_text = units[0] if len(units) == 1 else "the unit given under each analyte"
    combine = _combine_text(info)
    if adjusted:
        lines = [f"Concentration in the original sample: the concentration measured in the well multiplied by the "
                 f"dilution factor of the well. Unit: {unit_text}."]
    else:
        lines = [f"Concentration measured in the well, read off the standard curve, before any correction for "
                 f"dilution. Unit: {unit_text}."]
    lines.append(f"Each row is one sample. Every well is converted to a concentration first; the replicate wells "
                 f"of a sample are then combined as the {combine}.")
    lines.append("A number without a mark is quantifiable. Other results are marked as follows.")
    for st in STATUS_ORDER[1:]:
        lines.append(f"    {STATUS[st][2]}")
    lines.append("    (1 of 2) The mean rests on fewer wells than the sample has, because another well was not "
                 "reportable. Two results joined by / are replicate wells of which one gave a value and the other "
                 "only a bound; they are shown as they are. The last column names the wells.")
    lines.append("Below the table: the coefficient of variation (CV) between replicate wells, of the concentrations "
                 "and of the signals. The sheet \"Every well\" lists every well with its 95% interval.")
    r0 = _title(ws, title, lines)
    multi_set = len(sets_of(analysis)) > 1
    samples = sample_rows(analysis)
    has_matrix = any(s.get("matrix") for s in samples)
    fixed = (["Sample", "Group"] + (["Matrix"] if has_matrix else []) + ["Type", "Dilution", "Wells"]
             + (["Calibration set"] if multi_set else []))
    col = {name: j for j, name in enumerate(fixed, start=1)}
    widest: dict[int, int] = {}

    by_well = {(r["well"], r["bead"]): r for r in well_rows(analysis)}
    notes_col = len(fixed) + len(beads) + 1

    def table(r_head: int, kind: str) -> int:
        _header(ws, r_head, fixed + [""] * len(beads) + (["Notes on replicate wells"] if kind == "value" else []))
        for j, b in enumerate(beads, start=len(fixed) + 1):
            _bead_header(ws.cell(row=r_head, column=j), b)
            sub = b.get("unit", "") if kind == "value" else "%"
            u = ws.cell(row=r_head + 1, column=j, value=sub)
            u.font = NOTE_FONT
            u.alignment = Alignment(horizontal="center")
            u.border = HEAD_BORDER
        for j in range(1, len(fixed) + 1):
            ws.cell(row=r_head + 1, column=j).border = HEAD_BORDER
        ws.row_dimensions[r_head].height = 30
        r = r_head + 2
        for s in samples:
            ws.cell(row=r, column=col["Sample"], value=s.get("name") or s.get("key") or "")
            ws.cell(row=r, column=col["Group"], value=s.get("group") or None)
            if has_matrix:
                ws.cell(row=r, column=col["Matrix"], value=s.get("matrix") or None)
            ws.cell(row=r, column=col["Type"], value=_type_word(s.get("type")))
            put_num(ws.cell(row=r, column=col["Dilution"]), s.get("dilution"), dilution_format(s.get("dilution")))
            ws.cell(row=r, column=col["Wells"], value=", ".join(s.get("wells") or []))
            if multi_set:
                ws.cell(row=r, column=col["Calibration set"], value=s.get("set"))
            notes = []
            for j, b in enumerate(beads, start=len(fixed) + 1):
                v = s["values"].get(b["id"]) or {}
                cell = ws.cell(row=r, column=j)
                if kind == "value":
                    status = v.get("status")
                    bound = bound_for(analysis, b["id"], status, adjusted=adjusted, dilution=s.get("dilution"),
                                      calib_set=s.get("set"),
                                      given=v.get("adjusted_bound" if adjusted else "bound"))
                    value = v.get("adjusted" if adjusted else "in_well")
                    rep = replicate_info(analysis, s, b["id"], v, adjusted=adjusted, by_well=by_well)
                    if rep.get("all_withheld"):
                        put_conc(cell, None, "identity uncertain")
                        shown = "withheld"
                    elif rep["mixed"]:
                        cell.value = " / ".join(t for _, t in rep["replicates"])
                        cell.alignment = Alignment(horizontal="right")
                        cell.font = LOW_FONT
                        shown = cell.value
                    else:
                        extra = f"{rep['n_used']} of {rep['n_wells']}" if rep["lost"] else ""
                        put_conc(cell, value, status, bound, extra)
                        num, text, mark = display(value, status, bound)
                        shown = (text if num is None else f"{group_number(num)} {mark}".strip()) + (
                            f" ({extra})" if extra else "")
                    widest[j] = max(widest.get(j, 0), len(shown))
                    note = replicate_note(rep, analyte_label(b))
                    if note:
                        notes.append(note)
                else:
                    put_num(cell, v.get(kind), "0.0")
            if kind == "value" and notes:
                c = ws.cell(row=r, column=notes_col, value=" ".join(notes))
                c.font = NOTE_FONT                              # one line: the text runs on to the right
            r += 1
        if not samples:
            ws.cell(row=r, column=1, value="No samples have been assigned on the plate map.").font = NOTE_FONT
            r += 1
        return r

    r = table(r0, "value")
    end_main = r
    r += 1
    ws.cell(row=r, column=1, value="CV of the concentrations between replicate wells (%)").font = HEAD_FONT
    r = table(r + 1, "cv")
    r += 1
    ws.cell(row=r, column=1, value="CV of the signals between replicate wells (%)").font = HEAD_FONT
    r = table(r + 1, "signal_cv")
    widths = {"Sample": max(12, min(34, _longest(ws, col["Sample"], r0, end_main) + 2)),
              "Group": max(10, min(24, _longest(ws, col["Group"], r0, end_main) + 2)), "Matrix": 14, "Type": 10,
              "Dilution": 9, "Wells": max(9, min(22, _longest(ws, col["Wells"], r0, end_main) + 2)),
              "Calibration set": 10}
    for name, j in col.items():
        ws.column_dimensions[get_column_letter(j)].width = widths[name]
    for j in range(len(fixed) + 1, len(fixed) + len(beads) + 1):
        ws.column_dimensions[get_column_letter(j)].width = max(12, min(30, widest.get(j, 0) * 1.1 + 3))
    ws.column_dimensions[get_column_letter(notes_col)].width = 60
    ws.freeze_panes = ws.cell(row=r0 + 2, column=len(fixed) + 1)
    _print_setup(ws, f"{r0}:{r0 + 1}", pages_wide=2)


def _longest(ws: Worksheet, col: int, r0: int, r1: int) -> int:
    n = 0
    for r in range(r0, r1):
        v = ws.cell(row=r, column=col).value
        n = max(n, len(str(v)) if v is not None else 0)
    return n


def _type_word(t) -> str:
    return {"sample": "Sample", "control": "Control", "blank": "Blank", "standard": "Standard",
            "empty": "Empty"}.get(str(t or ""), str(t or ""))


def _combine_text(info) -> str:
    q = (info.get("settings") or {}).get("quant") or {}
    how = str(q.get("combine") or q.get("replicates") or q.get("replicate_mean") or "geometric").lower()
    return "arithmetic mean" if how.startswith("arith") else "geometric mean"


def _every_well_sheet(wb: Workbook, analysis):
    ws = wb.create_sheet("Every well")
    rows = well_rows(analysis)
    multi_set = len(sets_of(analysis)) > 1
    has_expected = any(finite(r["expected"]) is not None or finite(r["recovery"]) is not None for r in rows)
    cols: list[tuple[str, float, Any]] = [
        ("Well", 6, lambda c, r: setattr(c, "value", r["well"])),
        ("Type", 9, lambda c, r: setattr(c, "value", _type_word(r["type"]) or None)),
        ("Sample", 22, lambda c, r: setattr(c, "value", r["name"] or r["label"] or None)),
        ("Group", 14, lambda c, r: setattr(c, "value", r["group"] or None)),
    ]
    if any(r["matrix"] for r in rows):
        cols.append(("Matrix", 12, lambda c, r: setattr(c, "value", r["matrix"] or None)))
    cols += [
        ("Dilution", 8, lambda c, r: put_num(c, r["dilution"], dilution_format(r["dilution"]))),
        ("Replicate", 9, lambda c, r: put_num(c, r["replicate"], "0")),
        ("Standard level", 8, lambda c, r: put_num(c, r["level"], "0")),
    ]
    if multi_set:
        cols.append(("Calibration set", 9, lambda c, r: setattr(c, "value", r["set"])))
    cols += [
        ("Analyte", 14, lambda c, r: setattr(c, "value", r["analyte"])),
        ("Bead", 6, lambda c, r: setattr(c, "value", r["bead"])),
        ("Unit", 7, lambda c, r: setattr(c, "value", r["unit"] or None)),
        ("Beads counted", 8, lambda c, r: put_num(c, r["n"], "0")),
        ("Beads in the reported population", 10, lambda c, r: put_num(c, r["n_used"], "0")),
        ("Signal (median fluorescence)", 12, lambda c, r: put_num(c, r["signal"])),
        ("Signal 95% interval, low", 11, lambda c, r: put_num(c, r["signal_lo"])),
        ("Signal 95% interval, high", 11, lambda c, r: put_num(c, r["signal_hi"])),
        ("Signal basis", 24, lambda c, r: setattr(c, "value", _basis_word(r["basis"]) or None)),
        ("Robust CV of the beads (%)", 9, lambda c, r: put_num(c, r["cv"], "0.0")),
        ("Smaller population, or beads outside the main population (%)", 13,
         lambda c, r: put_num(c, _pct(r["minority"]), "0.0")),
        ("Change during acquisition (%)", 11, lambda c, r: put_num(c, r["drift_pct"], "0.0")),
        ("In the well", 19, lambda c, r: put_conc(c, r["in_well"], r["status"], r["in_well_bound"], rounded=True)),
        ("In the well (number)", 11, lambda c, r: put_num(c, r["in_well"])),
        ("In the well, 95% low", 11, lambda c, r: put_num(c, r["lo"])),
        ("In the well, 95% high", 11, lambda c, r: put_num(c, r["hi"])),
        ("Adjusted for dilution", 19, lambda c, r: None if r["type"] == "standard" else
            put_conc(c, r["adjusted"], r["status"], r["adjusted_bound"], rounded=True)),
        ("Adjusted (number)", 11, lambda c, r: put_num(c, r["adjusted"])),
        ("Adjusted, 95% low", 11, lambda c, r: put_num(c, r["adjusted_lo"])),
        ("Adjusted, 95% high", 11, lambda c, r: put_num(c, r["adjusted_hi"])),
        ("Status", 20, lambda c, r: setattr(c, "value", r["status"] or None)),
    ]
    if has_expected:
        cols += [("Expected concentration", 11, lambda c, r: put_num(c, r["expected"])),
                 ("Recovery of the expected concentration (%)", 11, lambda c, r: put_num(c, r["recovery"], "0.0"))]
    _header(ws, 1, [c[0] for c in cols], [c[1] for c in cols])
    ws.row_dimensions[1].height = 80
    r = 2
    for row in rows:
        for j, (_, _, put) in enumerate(cols, start=1):
            put(ws.cell(row=r, column=j), row)
        r += 1
    ws.freeze_panes = "B2"
    if r > 2:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{r - 1}"
    _print_setup(ws, "1:1", pages_wide=2)


def _pct(v):
    f = finite(v)
    if f is None:
        return None
    return f * 100 if abs(f) <= 1 else f


def _basis_word(b) -> str:
    return {"main_median": "median of main population", "median": "median", "peak": "peak of distribution",
            "geometric_mean": "geometric mean", "trimmed_mean": "trimmed mean"}.get(str(b or ""), str(b or ""))


def _curves_sheet(wb: Workbook, analysis, info):
    ws = wb.create_sheet("Standard curves")
    items = curve_items(analysis)
    multi_set = len(sets_of(analysis)) > 1
    labels = ["Analyte", "Bead", "Calibration set", "Size class", "Unit", "Top standard", "Model",
              "Reason for the model", "Weighting", "A: signal without analyte", "D: signal at saturation",
              "C: concentration scale", "B: steepness", "G: asymmetry", "Standard wells used",
              "Standard wells left out", "Blank signal", "Limit of blank (signal)", "Limit of detection (signal)",
              "LOD", "LLOQ", "ULOQ", "Curve quality", "Message", "Residual sum of squares, 4PL",
              "Residual sum of squares, 5PL", "AICc, 4PL", "AICc, 5PL", "F test of the fifth parameter, p"]
    widths = [16, 6, 9, 6, 7, 9, 7, 36, 9, 11, 11, 13, 10, 10, 8, 8, 10, 10, 10, 10, 10, 10, 9, 44, 11, 11, 10, 10, 11]
    lines = ["One row per analyte. Signals are in the units of the reporter channel; limits of concentration are "
             "in the unit of the analyte, in the well.",
             "4PL: four-parameter logistic, f(x) = D + (A − D) / (1 + (x / C)^B). "
             "5PL adds the asymmetry G: f(x) = D + (A − D) / (1 + (x / C)^B)^G.",
             "LOD: limit of detection. LLOQ and ULOQ: lower and upper limits of quantification, the bounds of "
             "the quantifiable range. An empty limit could not be determined from these standards.",
             "AICc: Akaike information criterion corrected for small samples (lower is better). The F test asks "
             "whether the fifth parameter improves the fit beyond chance."]
    if multi_set:
        lines.append("The plate carries more than one standard series (calibration set); every sample is read off "
                     "the curve of its own set.")
    r0 = _title(ws, "Standard curves", lines)
    _header(ws, r0, labels, widths)
    if not multi_set:
        ws.column_dimensions["C"].hidden = True
    ws.row_dimensions[r0].height = 45
    weighting = ((info.get("settings") or {}).get("curves") or {}).get("weighting", "")
    r = r0 + 1
    for b, calib_set, cv in items:
        p = cv.get("params") or {}
        lim = cv.get("limits") or {}
        pts = cv.get("points") or []
        used = sum(1 for q in pts if q.get("used"))
        _bead_header(ws.cell(row=r, column=1), b)
        ws.cell(row=r, column=1).fill = PatternFill()
        ws.cell(row=r, column=1).alignment = Alignment(horizontal="left")
        ws.cell(row=r, column=2, value=b.get("id"))
        ws.cell(row=r, column=3, value=calib_set)
        ws.cell(row=r, column=4, value=b.get("size"))
        ws.cell(row=r, column=5, value=b.get("unit"))
        put_num(ws.cell(row=r, column=6), b.get("top"))
        ws.cell(row=r, column=7, value=cv.get("model"))
        ws.cell(row=r, column=8, value=cv.get("reason") or None).alignment = WRAP
        ws.cell(row=r, column=9, value=cv.get("weighting") or weighting or None)
        for j, k in ((10, "a"), (11, "d"), (12, "c"), (13, "b"), (14, "g")):
            put_num(ws.cell(row=r, column=j), p.get(k))
        ws.cell(row=r, column=15, value=used if pts else None)
        ws.cell(row=r, column=16, value=(len(pts) - used) if pts else None)
        for j, k in ((17, "blank_signal"), (18, "lob_signal"), (19, "lod_signal"), (20, "lod"), (21, "lloq"),
                     (22, "uloq")):
            put_num(ws.cell(row=r, column=j), lim.get(k))
        ws.cell(row=r, column=23, value={"good": "good", "check": "check", "none": "no usable curve"}.get(
            cv.get("quality"), cv.get("quality")))
        ws.cell(row=r, column=24, value=cv.get("message") or None).alignment = WRAP
        m = cv.get("models") or {}
        put_num(ws.cell(row=r, column=25), (m.get("4PL") or {}).get("sse"))
        put_num(ws.cell(row=r, column=26), (m.get("5PL") or {}).get("sse"))
        put_num(ws.cell(row=r, column=27), (m.get("4PL") or {}).get("aicc"), "0.0")
        put_num(ws.cell(row=r, column=28), (m.get("5PL") or {}).get("aicc"), "0.0")
        put_num(ws.cell(row=r, column=29), m.get("p"), "0.000")
        for j in range(1, 30):
            c = ws.cell(row=r, column=j)
            c.alignment = Alignment(horizontal=c.alignment.horizontal, vertical="top", wrap_text=c.alignment.wrap_text)
        r += 1
    if not items:
        ws.cell(row=r, column=1, value="No standard curve could be fitted: no standard wells are assigned on the "
                                       "plate map.").font = NOTE_FONT
        r += 1
    ws.freeze_panes = ws.cell(row=r0 + 1, column=2)
    _print_setup(ws, f"{r0}:{r0}")


def _header_at(ws: Worksheet, row: int, labels: list[str]):
    for j, label in enumerate(labels, start=1):
        c = ws.cell(row=row, column=j, value=label)
        c.font = HEAD_FONT
        c.fill = PatternFill("solid", fgColor=HEAD_FILL)
        c.border = HEAD_BORDER
        c.alignment = Alignment(wrap_text=True, vertical="bottom")
    ws.row_dimensions[row].height = 30


def _standards_sheet(wb: Workbook, analysis):
    ws = wb.create_sheet("Standards")
    items = curve_items(analysis)
    wells = wells_of(analysis)
    multi_set = len(sets_of(analysis)) > 1
    lines = ["Every standard well, with the concentration read back off the fitted curve (back-calculated) and its "
             "recovery (back-calculated as a percentage of nominal). Recoveries and CVs are whole percent, the "
             "precision at which they are compared with the acceptance criteria.",
             "Influence: the largest change of any concentration within the quantifiable range when this well is "
             "left out of the fit.",
             "Residual: difference between measured and fitted signal on the log10 scale. Wells left out of the fit "
             "are shown in grey italics."]
    r0 = _title(ws, "Standards", lines)
    labels = ["Analyte", "Bead", "Calibration set", "Well", "Level", "Nominal concentration", "Signal",
              "Used in the fit", "Fitted signal", "Back-calculated concentration", "Recovery (%)",
              "Residual (log10)", "Influence (%)", "Reason for leaving it out"]
    _header(ws, r0, labels, [14, 6, 9, 6, 6, 12, 11, 8, 11, 13, 9, 9, 9, 40])
    if not multi_set:
        ws.column_dimensions["C"].hidden = True
    ws.row_dimensions[r0].height = 45
    r = r0 + 1
    for b, calib_set, cv in items:
        for q in cv.get("points") or []:
            ws.cell(row=r, column=1, value=analyte_label(b))
            ws.cell(row=r, column=2, value=b.get("id"))
            ws.cell(row=r, column=3, value=calib_set)
            ws.cell(row=r, column=4, value=q.get("well"))
            lvl = q.get("level", (wells.get(q.get("well")) or {}).get("level"))
            ws.cell(row=r, column=5, value=f"C{lvl}" if lvl is not None else None)
            put_num(ws.cell(row=r, column=6), q.get("nominal"))
            put_num(ws.cell(row=r, column=7), q.get("signal"))
            ws.cell(row=r, column=8, value="yes" if q.get("used") else "no")
            put_num(ws.cell(row=r, column=9), q.get("fitted"))
            put_num(ws.cell(row=r, column=10), q.get("back"))
            put_num(ws.cell(row=r, column=11), q.get("recovery"), "0")      # whole percent, as judged
            put_num(ws.cell(row=r, column=12), q.get("residual"), "0.000")
            put_num(ws.cell(row=r, column=13), q.get("influence_pct"), "0.0")
            ws.cell(row=r, column=14, value=q.get("reason") or None)
            if not q.get("used"):
                for j in range(1, 15):
                    ws.cell(row=r, column=j).font = LOW_FONT
            r += 1
    end_points = r
    r += 1
    ws.cell(row=r, column=1, value="Standard levels").font = HEAD_FONT
    r += 1
    _header_at(ws, r, ["Analyte", "Bead", "Calibration set", "Level", "Nominal concentration",
                       "Lowest recovery (%)", "Highest recovery (%)", "CV of predicted concentration (%)",
                       "Within the acceptance limits"])
    r += 1
    for b, calib_set, cv in items:
        for lv in cv.get("levels") or []:
            ws.cell(row=r, column=1, value=analyte_label(b))
            ws.cell(row=r, column=2, value=b.get("id"))
            ws.cell(row=r, column=3, value=calib_set)
            ws.cell(row=r, column=4, value=f"C{lv.get('level')}" if lv.get("level") is not None else None)
            put_num(ws.cell(row=r, column=5), lv.get("nominal"))
            rec = lv.get("recovery")
            rec = [finite(x) for x in (rec if isinstance(rec, (list, tuple)) else [rec])]
            rec = [x for x in rec if x is not None]           # recoveries of the wells of the level, in any order
            put_num(ws.cell(row=r, column=6), min(rec) if rec else None, "0")
            put_num(ws.cell(row=r, column=7), max(rec) if rec else None, "0")
            put_num(ws.cell(row=r, column=8), lv.get("cv"), "0")
            ws.cell(row=r, column=9, value="yes" if lv.get("passes") else "no")
            r += 1
    ws.freeze_panes = ws.cell(row=r0 + 1, column=1)
    if end_points > r0 + 1:
        ws.auto_filter.ref = f"A{r0}:N{end_points - 1}"
    _print_setup(ws, f"{r0}:{r0}")


SEVERITY = {"decide": "Decision needed", "look": "Look at this", "note": "Note"}


def _norm(v):
    if isinstance(v, str):
        return v.strip().upper()
    if isinstance(v, (list, tuple)):
        return sorted(_norm(x) for x in v)
    return v


def edit_matches(edit: Mapping[str, Any] | None, action: Mapping[str, Any] | None) -> bool:
    """True if ``edit`` does what the action of a review item proposes (reasons and notes aside)."""
    if not isinstance(edit, Mapping) or not isinstance(action, Mapping) or edit.get("type") != action.get("type"):
        return False
    # This predicate also drives automatic resolutions in the server.
    # A refit requests a new evaluation, never acceptance of its result.
    if action.get("type") in ("resolve_item", "refit_gate", "refit_band"):
        return False
    keys = [k for k in action if k not in ("type", "reason", "note", "by", "source")]
    return bool(keys) and all(_norm(edit.get(k)) == _norm(action.get(k)) for k in keys)


def inferred_resolution(item: Mapping[str, Any], log: list | None) -> dict | None:
    """A resolution made by carrying out one of the item's proposed actions (for example leaving a standard out)."""
    for entry in reversed(log or []):
        if not isinstance(entry, Mapping):
            continue
        edits = entry.get("edits") or ([entry["edit"]] if isinstance(entry.get("edit"), Mapping) else [])
        for e in edits:
            if e.get("type") == "resolve_item" and e.get("item") == item.get("id"):
                return {"resolution": e.get("resolution") or "accepted", "note": e.get("note") or "",
                        "by": entry.get("by"), "when": entry.get("at") or entry.get("when")}
            for a in item.get("actions") or []:
                if edit_matches(e, a.get("edit")):
                    return {"resolution": a.get("label") or describe_edit(e), "note": entry.get("reason") or "",
                            "by": entry.get("by"), "when": entry.get("at") or entry.get("when")}
    return None


def resolution_of(item: Mapping[str, Any], info: Mapping[str, Any] | None = None) -> dict | None:
    """How a review item was resolved (resolution, note, by, when), or None while it is open.

    An item counts as resolved when the operator resolved it explicitly, or carried out one of its proposed
    actions through any edit (for example left the standard out of the curves).
    """
    res = item.get("resolved")
    if not res:
        if str(item.get("id", "")).startswith("identity:"):
            # Only the engine can compare a previous decision with today's gates.
            return None
        return inferred_resolution(item, (info or {}).get("log"))
    rec = dict(res) if isinstance(res, Mapping) else {}
    if isinstance(res, str):
        rec["resolution"] = res
    for k in ("resolution", "note"):
        if item.get(k) and not rec.get(k):
            rec[k] = item[k]
    stored = ((info or {}).get("resolved") or {}).get(item.get("id"))
    if isinstance(stored, Mapping):
        rec = {**stored, **{k: v for k, v in rec.items() if v not in (None, "")}}
    rec.setdefault("resolution", "kept as it is")
    rec["when"] = rec.get("when") or rec.get("at")
    return rec


def _quality_sheet(wb: Workbook, analysis, info=None):
    ws = wb.create_sheet("Quality")
    lines = ["Everything the analysis found worth the operator's attention, in order of importance.",
             "Decision needed: a result depends on a choice the operator must make. Look at this: the plot should "
             "be inspected. Note: an observation that does not call a result into question."]
    r0 = _title(ws, "Quality", lines)
    labels = ["Severity", "Stage", "What was seen", "Why it matters and what can be done", "Wells", "Analytes",
              "Resolved", "Resolution", "Note", "Resolved by", "When"]
    _header(ws, r0, labels, [16, 10, 40, 60, 16, 16, 9, 24, 30, 14, 18])
    r = r0 + 1
    items = analysis.get("review") or []
    for it in items:
        res = resolution_of(it, info)
        vals = [SEVERITY.get(it.get("severity"), it.get("severity")), str(it.get("stage") or "").capitalize(),
                it.get("title"), it.get("detail"), ", ".join(map(str, it.get("wells") or [])),
                ", ".join(map(str, it.get("beads") or [])), "yes" if res else "no",
                (res or {}).get("resolution"), (res or {}).get("note"), (res or {}).get("by"),
                _when((res or {}).get("when"))]
        for j, v in enumerate(vals, start=1):
            c = ws.cell(row=r, column=j, value=v or None)
            c.alignment = WRAP
        r += 1
    if not items:
        ws.cell(row=r, column=1, value="The analysis found nothing that needs review.").font = NOTE_FONT
    ws.freeze_panes = ws.cell(row=r0 + 1, column=1)
    _print_setup(ws, f"{r0}:{r0}")


def describe_edit(edit: Mapping[str, Any] | None) -> str:
    """A plain sentence for one edit of the session."""
    if not isinstance(edit, Mapping):
        return str(edit or "")
    t = edit.get("type", "")
    where = edit.get("well") or edit.get("scope") or ""
    bead = edit.get("bead") or ""
    if t == "set_gate":
        return f"Gate of size class {edit.get('size')} set by hand ({_scope(where)})."
    if t == "refit_gate":
        return f"Gate of size class {edit.get('size')} fitted again to the cluster ({_scope(where)})."
    if t == "clear_well_gate":
        return f"Well-specific gate of size class {edit.get('size')} removed in well {edit.get('well')}."
    if t == "set_band":
        return f"Identity band of bead {bead} set by hand ({_scope(where)})."
    if t == "refit_band":
        return f"Identity band of bead {bead} fitted again ({_scope(where)})."
    if t == "clear_well_band":
        return f"Well-specific identity band of bead {bead} removed in well {edit.get('well')}."
    if t == "auto_gate":
        return "Gates and identity bands placed automatically."
    if t == "exclude_standard":
        return f"Standard well {edit.get('well')} left out of the curve of {_bead_word(bead)}."
    if t == "include_standard":
        return f"Standard well {edit.get('well')} put back into the curve of {_bead_word(bead)}."
    if t == "set_curve":
        parts = [f"model {edit['model']}" if edit.get("model") else "", f"weighting {edit['weighting']}" if edit.get("weighting") else ""]
        return f"Curve of {_bead_word(bead)} set to {' and '.join(p for p in parts if p) or 'new settings'}."
    if t == "set_wells":
        wells = list((edit.get("wells") or {}).keys())
        return f"Plate map changed for {len(wells)} well{'s' if len(wells) != 1 else ''}" + (
            f" ({_short_list(wells)})." if wells else ".")
    if t == "set_channels":
        return "Channels chosen: " + ", ".join(f"{k} = {v}" for k, v in edit.items() if k != "type" and v) + "."
    if t == "set_panel":
        p = edit.get("panel") or {}
        return f"Panel set to {p.get('name', 'a new panel')}."
    if t == "resolve_item":
        return f"Review item resolved: {edit.get('resolution', '')}."
    if t == "reopen_item":
        return "Review item opened again."
    if t == "set_meta":
        return "Session description changed."
    if t in ("set_gating", "set_signal", "set_limits", "set_quant"):
        what = {"set_gating": "Gating", "set_signal": "Signal", "set_limits": "Limit", "set_quant": "Quantification"}[t]
        vals = ", ".join(f"{k} = {v}" for k, v in edit.items() if k != "type")
        return f"{what} settings changed: {vals}."
    return t.replace("_", " ").capitalize()


def _scope(where) -> str:
    return "whole plate" if where in ("plate", "", None) else f"well {where}"


def _bead_word(bead) -> str:
    return "all analytes" if bead in ("all", "", None) else f"bead {bead}"


def _short_list(items: list, n: int = 8) -> str:
    return ", ".join(map(str, items[:n])) + (f" and {len(items) - n} more" if len(items) > n else "")


def _words(t) -> str:
    return " ".join("".join(ch.lower() if ch.isalnum() else " " for ch in str(t or "")).split())


def action_labels(analysis: Mapping[str, Any] | None) -> set[str]:
    """The labels of the actions that the review items offer (the words on their buttons)."""
    return {_words(a.get("label")) for it in (analysis or {}).get("review") or [] for a in it.get("actions") or []
            if a.get("label")}


def reason_text(entry: Mapping[str, Any], labels: set[str] | frozenset = frozenset()) -> str:
    """The reason of a decision, or "" when it only repeats what was done (or the button that did it)."""
    reason = str(entry.get("reason") or "").strip()
    what = entry.get("what") or entry.get("summary") or describe_edit(entry.get("edit"))
    r, w = _words(reason), _words(what)
    if not r or r in w or (w and w in r) or r in labels or r == _words(describe_edit(entry.get("edit"))):
        return ""
    return reason


def _decisions_sheet(wb: Workbook, info, analysis=None):
    ws = wb.create_sheet("Decisions")
    lines = ["Every change that led to these results, in the order in which it was made. Source: operator (by "
             "hand), assistant (a proposal of the Assistant applied by the operator), batch (a batch file), or the "
             "application itself when the files were opened (importer, panel file, layout file).",
             "Before and After list the values that the change replaced and set; long lists are shortened."]
    r0 = _title(ws, "Decisions", lines)
    _header(ws, r0, ["When", "Who", "Source", "What was done", "Before", "After", "Reason"],
            [20, 14, 10, 60, 30, 30, 40])
    labels = action_labels(analysis)
    r = r0 + 1
    for e in info.get("log") or []:
        e = dict(e) if isinstance(e, Mapping) else {"what": str(e)}
        what = e.get("what") or e.get("summary") or describe_edit(e.get("edit"))
        before, after = change_text(e.get("before"), e.get("after"))
        vals = [_when(e.get("when") or e.get("time") or e.get("at")), e.get("by") or e.get("who"),
                e.get("source"), what, before, after, reason_text(e, labels) or None]
        for j, v in enumerate(vals, start=1):
            c = ws.cell(row=r, column=j, value=v if v not in ("", None) else None)
            c.alignment = WRAP
        r += 1
    if r == r0 + 1:
        ws.cell(row=r, column=1, value="No changes were made to the automatic analysis.").font = NOTE_FONT
    ws.freeze_panes = ws.cell(row=r0 + 1, column=1)
    _print_setup(ws, f"{r0}:{r0}")


def _leaves(d, prefix: str = ""):
    if isinstance(d, Mapping) and d:
        for k, v in d.items():
            yield from _leaves(v, f"{prefix}.{k}" if prefix else str(k))
    else:
        yield prefix, d


def _value_text(v) -> str:
    if v in (None, {}, []):
        return "none"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return sig_text(v)
    if isinstance(v, (list, tuple)):
        inner = ", ".join(_value_text(x) for x in v[:6])
        return f"[{inner}{', …' if len(v) > 6 else ''}]"
    return str(v)


def change_text(before, after, limit: int = 6) -> tuple[str | None, str | None]:
    """The values that a change replaced and set, as two short texts ("path: value; ...")."""
    if not before and not after:
        return None, None
    b, a = dict(_leaves(before or {})), dict(_leaves(after or {}))
    keys = [k for k in dict.fromkeys([*b, *a]) if b.get(k) != a.get(k) and not k.endswith(("provenance", "algorithm",
                                                                                          ".at"))]
    if not keys:
        keys = [k for k in dict.fromkeys([*b, *a]) if b.get(k) != a.get(k)]
    keys = [k for k in keys if not any(o != k and o.startswith(k + ".") for o in keys)]   # parents of listed values
    more = f"; and {len(keys) - limit} more" if len(keys) > limit else ""
    bt = "; ".join(f"{k}: {_value_text(b.get(k))}" for k in keys[:limit]) + more
    at = "; ".join(f"{k}: {_value_text(a.get(k))}" for k in keys[:limit]) + more
    return (bt[:600] or None), (at[:600] or None)


def _when(v) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        try:
            return _dt.datetime.fromtimestamp(float(v)).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return str(v)
    s = str(v)
    return s.replace("T", " ")[:19]


def _brief(v, limit: int = 300) -> str | None:
    if v in (None, "", {}, []):
        return None
    if isinstance(v, Mapping):
        s = ", ".join(f"{k}: {_brief(x, 60)}" for k, x in v.items())
    elif isinstance(v, (list, tuple)):
        s = ", ".join(_brief(x, 60) or "" for x in v)
    elif isinstance(v, float):
        s = sig_text(v)
    else:
        s = str(v)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _settings_sheet(wb: Workbook, analysis, info):
    ws = wb.create_sheet("Settings")
    r = _title(ws, "Settings", ["The settings with which these results were computed, the panel, and the raw "
                                "files with their SHA-256 checksums (a checksum identifies the exact content "
                                "of a file)."])
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 50
    ws.column_dimensions["C"].width = 70
    ws.column_dimensions["D"].width = 12

    def section(title):
        nonlocal r
        c = ws.cell(row=r, column=1, value=title)
        c.font = HEAD_FONT
        c.border = HEAD_BORDER
        ws.cell(row=r, column=2).border = HEAD_BORDER
        r += 1

    def pair(k, v):
        nonlocal r
        ws.cell(row=r, column=1, value=str(k)).font = BODY_FONT
        c = ws.cell(row=r, column=2, value=_brief(v, 2000) if not isinstance(v, (int, float)) or isinstance(v, bool)
                    else v)
        c.alignment = Alignment(horizontal="left", wrap_text=True)
        r += 1

    section("Session")
    pair("Name", info.get("name"))
    pair("Operator", info.get("operator"))
    if info.get("notes"):
        pair("Notes", info.get("notes"))
    pair("Software", f"{info.get('software', SOFTWARE)} {info.get('version', '')}".strip())
    pair("Exported", _when(info.get("exported")))
    pair("Analysis revision", analysis.get("rev"))
    r += 1
    if info.get("channels"):
        section("Channels")
        names = {"fsc": "Forward scatter", "ssc": "Side scatter", "classification": "Classification (bead identity)",
                 "reporter": "Reporter (analyte signal)", "time": "Time"}
        for k, v in info["channels"].items():
            if k == "type":
                continue
            pair(names.get(k, k), v)
        r += 1
    for sec, vals in (info.get("settings") or {}).items():
        if not isinstance(vals, Mapping) or not vals:
            continue
        section({"gating": "Gating", "signal": "Signals", "signals": "Signals", "curves": "Standard curves",
                 "curve": "Standard curves", "limits": "Limits", "quant": "Quantification",
                 "qc": "Quality control"}.get(sec, str(sec).capitalize()))
        for k, v in vals.items():
            pair(k, v)
        r += 1
    beads = beads_of(analysis)
    if beads:
        section("Panel")
        panel = info.get("panel") or {}
        if panel.get("name"):
            pair("Panel", panel.get("name"))
        _header_at(ws, r, ["Analyte", "Bead and size class", "Top standard concentration", "Unit"])
        r += 1
        for b in beads:
            ws.cell(row=r, column=1, value=analyte_label(b))
            ws.cell(row=r, column=2, value=f"{b.get('id')} (class {b.get('size')})")
            put_num(ws.cell(row=r, column=3), b.get("top"))
            ws.cell(row=r, column=3).alignment = Alignment(horizontal="left")
            ws.cell(row=r, column=4, value=b.get("unit"))
            r += 1
        r += 1
    files = info.get("files") or []
    if not files:
        files = [{"well": w.get("well"), "file": w.get("file")} for w in analysis.get("wells") or [] if w.get("file")]
    if files:
        section("Raw files")
        _header_at(ws, r, ["Well", "File", "SHA-256 checksum", "Events"])
        r += 1
        for f in files:
            ws.cell(row=r, column=1, value=f.get("well"))
            ws.cell(row=r, column=2, value=f.get("file") or f.get("name") or f.get("path"))
            ws.cell(row=r, column=3, value=f.get("sha256") or f.get("hash")).font = Font(name="Calibri", size=10, color=GREY)
            put_num(ws.cell(row=r, column=4), f.get("events") or f.get("n_events"), "0")
            r += 1
    _print_setup(ws, landscape=False)


def _readme_sheet(wb: Workbook, analysis, info):
    ws = wb.create_sheet("Read me")
    units = sorted({b.get("unit", "") for b in beads_of(analysis) if b.get("unit")})
    unit = units[0] if len(units) == 1 else "the unit of each analyte"
    name = info.get("name") or "this plate"
    ws.cell(row=1, column=1, value=f"Results of {name}").font = TITLE_FONT
    lines = [
        ("Basis", f"Two sheets of results: \"Results (adjusted for dilution)\" gives the concentration in the "
                  f"original sample (in-well concentration × dilution factor); \"Results (in the well)\" gives the "
                  f"concentration measured in the well. Unit: {unit}."),
        ("Marks", "A number without a mark is quantifiable. (<LLOQ): detected, below the lower limit of "
                  "quantification. < x: below the limit of detection x. > x: above the upper limit of "
                  "quantification x. (no limits): the limits of the curve could not be determined. not reportable: "
                  "too few beads or no usable curve. withheld: bead identity uncertain in this well (its "
                  "classification signal is shifted); the value follows once the operator has fitted or confirmed "
                  "the bands of the well."),
        ("Means", "Each row of results combines the replicate wells of one sample. (1 of 2) marks a mean that rests "
                  "on fewer wells than the sample has, because another well was not reportable. Two results joined "
                  "by / are replicate wells of which one gave a value and the other only a bound (or bounds on both "
                  "sides); they are shown as they are. The last column says which wells and why."),
        ("Colours", "Grey italics: below the quantifiable range, or no value. Bold amber: above the quantifiable range. "
                    "Grey italic rows on \"Standards\": standard wells left out of the fit. The coloured dot before "
                    "an analyte is its bead (small dot: small beads, class A; large dot: class B)."),
        ("Sources", "Every number is copied from the analysis shown on screen. \"Every well\" lists each well with "
                    "its bead count, signal and 95% intervals; \"Settings\" lists the settings and the checksums "
                    "of the raw files."),
        ("Assistant", assistant_summary(info.get("assistant"))["text"]),
    ]
    for i, (k, v) in enumerate(lines, start=3):
        head = ws.cell(row=i, column=1, value=k)
        head.font = HEAD_FONT
        head.alignment = Alignment(vertical="top")
        c = ws.cell(row=i, column=2, value=v)
        c.font = BODY_FONT
        c.alignment = WRAP
        ws.row_dimensions[i].height = max(48, 16 * math.ceil(len(v) / 100)) if k == "Assistant" else 48
    ws.cell(row=9, column=1, value="Exported").font = NOTE_FONT
    ws.cell(row=9, column=2, value=f"{_when(info.get('exported'))} with {info.get('software', SOFTWARE)} "
                                   f"{info.get('version') or ''}".strip()).font = NOTE_FONT
    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 120
    ws.sheet_view.showGridLines = False
    _print_setup(ws, landscape=True)


def build(state: Mapping[str, Any] | None, analysis: Mapping[str, Any], info: Mapping[str, Any] | None = None) -> bytes:
    """The workbook as the bytes of an .xlsx file."""
    info = dict(info) if info is not None else collect_info(state)
    wb = Workbook()
    wb.remove(wb.active)
    _readme_sheet(wb, analysis, info)
    _results_sheet(wb, analysis, info, adjusted=True)
    _results_sheet(wb, analysis, info, adjusted=False)
    _every_well_sheet(wb, analysis)
    _curves_sheet(wb, analysis, info)
    _standards_sheet(wb, analysis)
    _quality_sheet(wb, analysis, info)
    _decisions_sheet(wb, info, analysis)
    _settings_sheet(wb, analysis, info)
    for ws in wb.worksheets:                                # text is always text: nothing becomes a formula
        for row in ws.iter_rows():
            for c in row:
                if c.data_type == "f":
                    c.data_type = "s"
    props = wb.properties
    props.creator = SOFTWARE
    props.lastModifiedBy = SOFTWARE
    props.title = f"Results: {info.get('name')}" if info.get("name") else "Results"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def write(state, analysis, path, info=None) -> None:
    """Write the workbook to ``path`` (the batch command calls ``write(state, analysis, path)``)."""
    if isinstance(state, (str, os.PathLike)):                   # also accept write(path, state, analysis)
        state, analysis, path = analysis, path, state
    with open(path, "wb") as f:
        f.write(build(state, analysis, info))


# --------------------------------------------------------------------------------------------------------------
# CSV tables
# --------------------------------------------------------------------------------------------------------------
CSV_COLUMNS = ["well", "type", "sample", "group", "matrix", "dilution", "replicate", "standard_level", "calibration_set",
               "analyte", "bead", "unit", "bead_count", "beads_used", "signal", "signal_lo", "signal_hi", "in_well", "in_well_lo",
               "in_well_hi", "adjusted", "adjusted_lo", "adjusted_hi", "censoring", "in_well_bound",
               "adjusted_bound", "lod", "lloq", "uloq", "status"]


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_text(v) -> str:
    """Text for a CSV cell; text that a spreadsheet would read as a formula gets a leading apostrophe."""
    t = "" if v is None else str(v)
    return "'" + t if t.startswith(FORMULA_START) else t


def _csv_num(v) -> str:
    f = finite(v)
    if f is None:
        return ""
    return repr(f) if not f.is_integer() else str(int(f)) if abs(f) < 1e15 else repr(f)


def protect_csv(text: str) -> str:
    """A CSV table with every text cell that a spreadsheet would read as a formula protected by an apostrophe;
    cells that are numbers stay numbers."""
    rows = list(csv.reader(io.StringIO(text)))
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    for row in rows:
        w.writerow([c if finite(c) is not None and c.strip() == c else csv_text(c) for c in row])
    return out.getvalue()


def results_csv(state, analysis) -> str:
    """Tidy long table: one row per well and analyte with both concentrations, intervals, status, signal and bead
    count.

    Censored results (below the limit of detection, above the upper limit of quantification) have no number in
    ``in_well`` and ``adjusted``; ``censoring`` is ``<`` or ``>`` and ``in_well_bound`` and ``adjusted_bound`` hold
    the limit on each scale. Limits (``lod``, ``lloq``, ``uloq``) are concentrations in the well. Other missing
    numbers are empty; the status column says why.
    """
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for r in well_rows(analysis):
        cens = BOUNDS.get(r["status"], ("", ""))[0]
        w.writerow([csv_text(r["well"]), csv_text(r["type"]), csv_text(r["name"] or r["label"]), csv_text(r["group"]),
                    csv_text(r["matrix"]), _csv_num(r["dilution"]), _csv_num(r["replicate"]), _csv_num(r["level"]), csv_text(r["set"]),
                    csv_text(r["analyte"]), csv_text(r["bead"]), csv_text(r["unit"]),
                    _csv_num(r["n"]), _csv_num(r["n_used"]), _csv_num(r["signal"]), _csv_num(r["signal_lo"]), _csv_num(r["signal_hi"]),
                    "" if cens else _csv_num(r["in_well"]), _csv_num(r["lo"]), _csv_num(r["hi"]),
                    "" if cens else _csv_num(r["adjusted"]), _csv_num(r["adjusted_lo"]),
                    _csv_num(r["adjusted_hi"]), cens, _csv_num(r["in_well_bound"]), _csv_num(r["adjusted_bound"]),
                    _csv_num(r["lod"]), _csv_num(r["lloq"]), _csv_num(r["uloq"]), csv_text(r["status"])])
    return out.getvalue()


WIDE_BASIS = {"adjusted": "adjusted for dilution", "in_well": "in the well"}


def wide_csv(state, analysis, value: str = "adjusted") -> str:
    """Wide table in the layout of a grouped table of GraphPad Prism: one row per sample, and for every analyte
    one column per replicate well; ``value`` is "adjusted" (adjusted for dilution) or "in_well", and the first
    column names it.

    Samples are those of the analysis: wells belong together only when type, name, group, matrix, dilution and
    calibration set all agree, so that a control never merges with a sample of the same name. Only numbers are
    written: censored results (below the limit of detection, above the upper limit of quantification) and results
    without a number are empty cells."""
    beads = beads_of(analysis)
    by_well = {(r["well"], r["bead"]): r for r in well_rows(analysis)}
    replicate = {r["well"]: r["replicate"] or 0 for r in by_well.values()}
    samples = [s for s in analysis.get("samples") or [] if s.get("type") in ("sample", "control")]
    nrep = max((len(s.get("wells") or []) for s in samples), default=1) or 1
    multi_set = len(sets_of(analysis)) > 1
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    head = ["Basis", "Sample", "Type", "Group", "Matrix", "Dilution"] + (["Calibration set"] if multi_set else [])
    for b in beads:
        head += [csv_text(f"{analyte_label(b)} ({b.get('unit', '')}) {i + 1}") for i in range(nrep)]
    w.writerow(head)
    basis = WIDE_BASIS.get(value, value)
    for smp in samples:
        wells = sorted(smp.get("wells") or [], key=lambda x: (replicate.get(x, 0), x))
        line = [basis, csv_text(smp.get("name") or smp.get("key")), csv_text(smp.get("type")),
                csv_text(smp.get("group")), csv_text(smp.get("matrix")), _csv_num(smp.get("dilution"))]
        if multi_set:
            line.append(csv_text(smp.get("set") or "1"))
        for b in beads:
            vals = []
            for x in wells:
                r = by_well.get((x, b["id"])) or {}
                vals.append(None if r.get("status") in BOUNDS else r.get(value))
            line += [_csv_num(v) for v in vals] + [""] * (nrep - len(vals))
        w.writerow(line)
    return out.getvalue()
