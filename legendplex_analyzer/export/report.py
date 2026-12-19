"""The analysis report: one self-contained HTML file that can be read on screen and printed to PDF.

The file needs nothing outside itself: styles are inline, figures are embedded as data (PNG or SVG rendered by
``export/figures.py``), and the typefaces are embedded when the application's font files are present. It
contains, in this order: a summary in plain sentences; the concentrations, adjusted for dilution and in the
well; the standard curves of all analytes with their limits; the recovery of every standard; the gates of all
wells; the review items and how each was resolved; the decision log; a methods paragraph generated from the
settings actually used; the software version and the checksums of the raw files; and a statement of whether and
how the Assistant was used.

Print layout. Text pages follow the paper chosen in the print dialogue (A4 or Letter) in portrait; the wide
results tables and the gates of all wells are placed on landscape pages of the same paper. The content width is
chosen so that it fits both paper sizes.

``build(state, analysis, info, figure)`` returns the document as text. ``figure(kind, fmt, **args)`` returns the
bytes of a figure; the server passes the renderer of the session.
"""
from __future__ import annotations

import base64
import html
import math
import os
from pathlib import Path
from typing import Any, Callable, Mapping

from .. import __version__
from ..assistant.usage import assistant_summary, has_model_request
from . import workbook as wbk
from .workbook import (BOUNDS, STATUS, analyte_label, beads_of, bound_for, curve_items, describe_edit, display,
                       finite, group_number, sample_rows, sets_of, wells_of)

FigureFn = Callable[..., bytes]

FONT_DIR = Path(__file__).resolve().parent.parent / "web" / "fonts"


def esc(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


# --------------------------------------------------------------------------------------------------------------
# Colours (light theme)
# --------------------------------------------------------------------------------------------------------------
def identity_color(rank: int, of: int) -> str:
    """Identity ramp: light rose through red to dark plum, in the order of classification intensity."""
    return "#" + wbk.ramp_color(rank, of).lower()


def glyph_html(bead: Mapping[str, Any], with_name: bool = True) -> str:
    big = str(bead.get("size", "A")).upper() == "B"
    color = identity_color(int(bead.get("rank", 0)), int(bead.get("of", 1)))
    dot = f'<span class="glyph {"gB" if big else "gA"}" style="background:{color}"></span>'
    code = f'<span class="code">{esc(bead.get("id"))}</span>'
    name = f' <span class="an">{esc(analyte_label(bead))}</span>' if with_name else ""
    return f'<span class="bead">{dot}{code}{name}</span>'


# --------------------------------------------------------------------------------------------------------------
# Pieces
# --------------------------------------------------------------------------------------------------------------
GREEK = "U+0370-0377,U+037A-037F,U+0384-038A,U+038C,U+038E-03A1,U+03A3-03FF"
LATIN_EXT = ("U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,"
             "U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF")
EXPORT_FONT_DIR = Path(__file__).resolve().parent / "fonts"
FONT_MIME = {".woff2": ("font/woff2", "woff2"), ".woff": ("font/woff", "woff"), ".ttf": ("font/ttf", "truetype"),
             ".otf": ("font/otf", "opentype")}


def _face(path: Path, weight: str, unicode_range: str | None = None) -> str:
    mime, fmt = FONT_MIME[path.suffix.lower()]
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    rng = f"unicode-range:{unicode_range};" if unicode_range else ""
    return (f"@font-face{{font-family:'IBM Plex Sans';font-style:normal;font-weight:{weight};{rng}"
            f"src:url(data:{mime};base64,{data}) format('{fmt}');}}")


def _font_faces() -> str:
    """IBM Plex Sans, embedded: the subset in ``export/fonts`` (with Greek letters for IL-1β or IFN-γ), or else the
    files of the interface. Without either the report falls back to the system's sans-serif type."""
    faces = []
    for p in sorted(EXPORT_FONT_DIR.glob("*Plex*")) if EXPORT_FONT_DIR.is_dir() else []:
        if p.suffix.lower() not in FONT_MIME or "condensed" in p.stem.lower():
            continue
        name = p.stem.lower()
        weight = ("100 700" if any(k in name for k in ("variable", "wght", "wdth")) else
                  "700" if "bold" in name and "semi" not in name else "600" if "semibold" in name else
                  "500" if "medium" in name else "400")
        rng = GREEK if "greek" in name and "subset" not in name else None
        faces.append(_face(p, weight, rng))
    if faces:
        return "\n".join(faces)
    for stem, rng in (("ibm-plex-sans-latin-wdth-normal.woff2", None),
                      ("ibm-plex-sans-latin-ext-wdth-normal.woff2", LATIN_EXT),
                      ("ibm-plex-sans-greek-wdth-normal.woff2", GREEK)):
        p = FONT_DIR / stem
        if p.is_file():
            faces.append(_face(p, "100 700", rng))
    return "\n".join(faces)


STD_A0, STD_A1, STD_B0, STD_B1 = "#dbe7fb", "#7fa6e6", "#1d4fb0", "#0a2a6e"


def _mix(a: str, b: str, t: float) -> str:
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def standard_shade(level: int, top: int = 7) -> tuple[str, str]:
    """Background and text colour of a standard level, the deep-blue scale of the interface in two halves: light
    cells for the lower levels with dark letters, deep cells for the upper levels with white letters."""
    n = max(2, round(top) + 1)
    lv = max(0, min(n - 1, int(level)))
    first = -(-n // 2)
    if lv < first:
        return _mix(STD_A0, STD_A1, lv / (first - 1) if first > 1 else 0.0), "#0b121b"
    rest = n - first
    return _mix(STD_B0, STD_B1, (lv - first) / (rest - 1) if rest > 1 else 1.0), "#ffffff"


def _img(data: bytes | None, fmt: str, alt: str, cls: str = "") -> str:
    if not data:
        return ""
    mime = {"png": "image/png", "svg": "image/svg+xml", "jpg": "image/jpeg"}[fmt]
    return (f'<img class="{cls}" alt="{esc(alt)}" src="data:{mime};base64,'
            f'{base64.b64encode(data).decode("ascii")}">')


def _figure(figure: FigureFn | None, kind: str, fmt: str, alt: str, caption: str, cls: str = "", **args) -> str:
    if figure is None:
        return ""
    try:
        data = figure(kind, fmt, **args)
    except Exception as exc:                                    # a missing figure must not prevent the report
        return (f'<p class="missing">The figure “{esc(alt)}” could not be drawn ({esc(type(exc).__name__)}: '
                f'{esc(str(exc)[:200])}).</p>')
    if not data:
        return ""
    return f'<figure class="{cls}">{_img(data, fmt, alt)}<figcaption>{caption}</figcaption></figure>'


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _list_words(items: list[str], limit: int = 6) -> str:
    items = [str(i) for i in items]
    if len(items) > limit:
        items = items[:limit] + [f"{len(items) - limit} more"]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _status_counts(analysis) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in wbk._rows(analysis.get("summary")):
        out[r.get("status") or ""] = out.get(r.get("status") or "", 0) + 1
    return out


def _summary(analysis, info) -> str:
    wells = list(wells_of(analysis).values())
    beads = beads_of(analysis)
    used = [w for w in wells if w.get("type") not in ("empty", None)]
    n_std = sum(1 for w in wells if w.get("type") == "standard")
    n_blank = sum(1 for w in wells if w.get("type") == "blank")
    samples = sample_rows(analysis)
    n_samples = sum(1 for s in samples if s.get("type") == "sample")
    n_controls = sum(1 for s in samples if s.get("type") == "control")
    panel = (info.get("panel") or {}).get("name")
    sizes = sorted({b.get("size") for b in beads})
    p = []
    p.append(f"This report describes one plate of {_plural(len(used), 'measured well')}: "
             f"{_plural(n_std, 'standard well')}, " + (f"{_plural(n_blank, 'blank well')}, " if n_blank else "")
             + "and "
             f"{_plural(n_samples, 'sample')}" + (f" and {_plural(n_controls, 'control')}" if n_controls else "")
             + " after replicate wells are combined. "
             f"The panel{(' “' + esc(panel) + '”') if panel else ''} measures {_plural(len(beads), 'analyte')} on "
             f"beads of {_plural(len(sizes), 'size class', 'size classes')} ({', '.join(map(esc, sizes))}).")
    items = curve_items(analysis)
    good = [b for b, s, c in items if c.get("quality") == "good"]
    check = [b for b, s, c in items if c.get("quality") == "check"]
    none = [b for b, s, c in items if c.get("quality") not in ("good", "check")]
    sent = f"Standard curves were fitted for {_plural(len(items), 'analyte')}"
    if len(sets_of(analysis)) > 1:
        sent = f"Standard curves were fitted for {len(items)} combinations of analyte and calibration set"
    sent += f"; {len(good)} {'is' if len(good) == 1 else 'are'} well determined"
    if check:
        sent += (f", {len(check)} {'deserves' if len(check) == 1 else 'deserve'} a closer look "
                 f"({esc(_list_words([analyte_label(b) for b in check]))})")
    if none:
        sent += f", and {len(none)} could not be used ({esc(_list_words([analyte_label(b) for b in none]))})"
    p.append(sent + ".")
    counts = _status_counts(analysis)
    total = sum(counts.values())
    if total:
        parts = []
        for st in ("quantifiable", "detected, below LLOQ", "below LOD", "above ULOQ", "limits unavailable",
                   "not reportable", "identity uncertain"):
            if counts.get(st):
                parts.append(f"{counts[st]:,} {_status_phrase(st)}")
        p.append(f"Of {total:,} results (sample or control × analyte), " + esc(_list_words(parts, 8)) + ".")
        n_wh = _withheld_count(analysis)
        if n_wh:
            wells_wh = sorted({r.get("well") for r in wbk._rows(analysis.get("concentrations"))
                               if r.get("status") == "identity uncertain"})
            p.append(f"{_plural(n_wh, 'result')} of single wells ({esc(_list_words(wells_wh))}) "
                     f"{'is' if n_wh == 1 else 'are'} withheld, because the bead identity in "
                     f"{'that well' if len(wells_wh) == 1 else 'those wells'} is uncertain.")
        high = counts.get("above ULOQ", 0)
        if high:
            p.append(f"{_plural(high, 'result')} lie above the upper limit of quantification and should be measured "
                     "again at a higher dilution.")
    review = [r for r in analysis.get("review") or [] if r.get("severity") in ("decide", "look")]
    open_items = [r for r in review if not wbk.resolution_of(r, info)]
    n_resolved = (len(review) - len(open_items)) + len(gone_resolutions(analysis, info))
    p.append(f"{_plural(n_resolved, 'review item was', 'review items were')} resolved by the operator, by a "
             f"decision or by an edit that carried out the proposed action, and "
             f"{_plural(len(open_items), 'item remains', 'items remain')} open.")
    n_log = len([e for e in info.get("log") or [] if isinstance(e, Mapping)])
    p.append(f"The decision log records {_plural(n_log, 'change')}." if n_log
             else "No changes were made to the automatic analysis.")
    return "<p>" + " ".join(p) + "</p>" + _open_items(open_items)


def gone_resolutions(analysis, info) -> list[tuple[str, dict]]:
    """Resolutions recorded for review items that the analysis no longer raises (for example a standard well that
    was left out of the curves and therefore no longer reads out of order)."""
    present = {r.get("id") for r in analysis.get("review") or []}
    return [(k, v) for k, v in (info.get("resolved") or {}).items() if k not in present and isinstance(v, Mapping)]


def _open_items(items: list) -> str:
    """The review items still open when the report was written, listed where the reader starts."""
    if not items:
        return ("<div class='openbox ok'><p><b>No review item was open when this report was written.</b></p>"
                "</div>")
    lis = []
    for it in items:
        icon, word = SEV.get(it.get("severity"), ("", ""))
        where = ", ".join(map(str, it.get("wells") or []))
        lis.append(f"<li><span class='ic {esc(it.get('severity'))}'>{icon}</span> <b>{esc(word)}:</b> "
                   f"{esc(it.get('title'))}" + (f" <span class='where'>({esc(where)})</span>" if where else "") + "</li>")
    n = len(items)
    return (f"<div class='openbox'><p><b>{n} item{'s were' if n != 1 else ' was'} open when this report was "
            f"written.</b> The results that depend on {'them' if n != 1 else 'it'} should be read with care; the "
            f"section “Review items” explains each one.</p><ul>{''.join(lis)}</ul></div>")


def _status_phrase(st: str) -> str:
    return {"quantifiable": "are quantifiable", "detected, below LLOQ": "are detected below the LLOQ",
            "below LOD": "are below the limit of detection", "above ULOQ": "are above the ULOQ",
            "limits unavailable": "lack limits to judge them", "not reportable": "are not reportable",
            "identity uncertain": "are withheld because the bead identity in their well is uncertain"}.get(st, st)


def _withheld_count(analysis) -> int:
    """Results of single wells withheld because the bead identity in the well is uncertain."""
    return sum(1 for r in wbk._rows(analysis.get("concentrations")) if r.get("status") == "identity uncertain")


MARK = {"detected, below LLOQ": "†", "limits unavailable": "‡"}


def _cell(value, status, bound, lost: str = "") -> str:
    num, text, mark = display(value, status, bound)
    st = esc(status or "")
    if status == "identity uncertain":
        return f'<td class="wh" title="{esc(wbk.WITHHELD_NOTE)}">withheld{lost and f"<sup class=lost>{esc(lost)}</sup>"}</td>'
    if num is None:
        cls = "cens hi" if status == "above ULOQ" else "cens"
        if status == "not reportable":
            text, cls = "n.r.", "nr"
        elif status in MARK:
            return f'<td class="nr" title="{st}">–<sup>{MARK[status]}</sup></td>'
        lost_html = f'<sup class="lost">{esc(lost)}</sup>' if lost else ""
        return f'<td class="{cls}" title="{st}">{esc(text)}{lost_html}</td>'
    sup = f'<sup>{MARK[status]}</sup>' if status in MARK else ""
    cls = "low" if status in MARK else ""
    lost_html = f'<sup class="lost">{esc(lost)}</sup>' if lost else ""
    return f'<td class="{cls}" title="{st}">{esc(group_number(num))}{sup}{lost_html}</td>'


def _compact_well(row, adjusted: bool) -> str:
    """The result of one replicate well in a table cell: "27.7†", "< 17.4", "n.r."."""
    if not row:
        return "–"
    num, text, mark = display(row.get("adjusted" if adjusted else "in_well"), row.get("status"),
                              row.get("adjusted_bound" if adjusted else "in_well_bound"))
    if row.get("status") == "identity uncertain":
        return "withheld"
    if num is None:
        return "n.r." if row.get("status") == "not reportable" else esc(text)
    sup = f"<sup>{MARK[row['status']]}</sup>" if row.get("status") in MARK else ""
    return esc(group_number(num)) + sup


def _dilution(d) -> str:
    """A dilution factor as written on a plate map: 2, 10, 2.5."""
    f = finite(d)
    if f is None:
        return ""
    return f"{f:,.0f}" if abs(f - round(f)) < 1e-9 else f"{f:.3g}"


BASIS = {True: ("Adjusted for dilution", "concentration in the original sample: in-well concentration × dilution "
                                         "factor"),
         False: ("In the well", "concentration measured in the well, before any correction for dilution")}


def _results_table(analysis, adjusted: bool) -> str:
    """One table of concentrations. Its head, which the browser repeats on every printed page, names the basis
    and the unit, so that no printed page shows numbers without them."""
    beads = beads_of(analysis)
    samples = sample_rows(analysis)
    if not samples:
        return "<p>No samples have been assigned on the plate map.</p>"
    multi = len(sets_of(analysis)) > 1
    units = sorted({b.get("unit") for b in beads if b.get("unit")})
    unit = units[0] if len(units) == 1 else "unit of each analyte"
    ncols = 3 + (1 if multi else 0) + len(beads)
    title, words = BASIS[adjusted]
    head = (f"<thead><tr class='basis'><th colspan='{ncols}' class='l'>{esc(title)} · {esc(unit)}"
            f"<span class='basis-words'> — {esc(words)}</span></th></tr>"
            "<tr><th class='l'>Sample</th><th class='l'>Group</th><th>Dilution</th>"
            + ("<th>Set</th>" if multi else "")
            + "".join(f"<th class='bh'>{glyph_html(b)}</th>" for b in beads) + "</tr></thead>")
    by_well = {(r["well"], r["bead"]): r for r in wbk.well_rows(analysis)}
    rows, notes = [], []
    last_group = None
    for s in samples:
        g = " · ".join(x for x in (s.get("group") or "", s.get("matrix") or "") if x)
        sep = " class='sep'" if last_group is not None and g != last_group else ""
        last_group = g
        dil = finite(s.get("dilution"))
        label = s.get("name") or s.get("key")
        cells = [f"<td class='l nm'>{esc(label)}"
                 + (" <span class='ctl'>control</span>" if s.get("type") == "control"
                    and "control" not in str(s.get("name") or "").lower() else "") + "</td>",
                 f"<td class='l grp'>{esc(g)}</td>", f"<td>{esc(_dilution(dil))}</td>"]
        if multi:
            cells.append(f"<td>{esc(s.get('set'))}</td>")
        for b in beads:
            v = s["values"].get(b["id"]) or {}
            st = v.get("status")
            bound = bound_for(analysis, b["id"], st, adjusted=adjusted, dilution=s.get("dilution"),
                              calib_set=s.get("set"), given=v.get("adjusted_bound" if adjusted else "bound"))
            rep = wbk.replicate_info(analysis, s, b["id"], v, adjusted=adjusted, by_well=by_well)
            note = wbk.replicate_note(rep, analyte_label(b))
            if note:
                where = ", ".join(x for x in (esc(label), esc(g), f"dilution {esc(_dilution(dil))}" if dil else "") if x)
                notes.append(f"<b>{where}</b>: {esc(note)}")
            if rep.get("all_withheld"):
                cells.append(_cell(None, "identity uncertain", None))
            elif rep["mixed"]:
                parts = [_compact_well(by_well.get((w, b["id"])), adjusted) for w in rep["wells"]]
                cells.append("<td class='mixed' title='replicate wells: one value and one bound'>"
                             + " /<br>".join(parts) + "</td>")
            else:
                cells.append(_cell(v.get("adjusted" if adjusted else "in_well"), st, bound,
                                   f"{rep['n_used']}/{rep['n_wells']}" if rep["lost"] else ""))
        rows.append(f"<tr{sep}>" + "".join(cells) + "</tr>")
    notes_html = ""
    if notes:
        notes_html = ("<ul class='repnotes'>" + "".join(f"<li>{n}</li>" for n in notes) + "</ul>")
    return (f"<h3>Concentrations {'adjusted for dilution' if adjusted else 'in the well'} ({esc(unit)})</h3>"
            f"<table class='res'>{head}<tbody>{''.join(rows)}</tbody></table>"
            + (f"<p class='note'>Replicate wells. A fraction such as <b>1/2</b> after a value marks a mean of "
               f"fewer wells than the sample has, because another well was not reportable. Two results joined by / "
               f"are replicate wells of which one gave a value and the other only a bound; they are shown as they "
               f"are. The wells concerned:</p>{notes_html}" if notes else ""))


def _curve_table(analysis) -> str:
    items = curve_items(analysis)
    if not items:
        return "<p>No standard curve could be fitted, because no standard wells are assigned on the plate map.</p>"
    multi = len(sets_of(analysis)) > 1
    rows = []
    for b, calib_set, c in items:
        lim = c.get("limits") or {}
        pts = c.get("points") or []
        used = sum(1 for q in pts if q.get("used"))
        q = c.get("quality")
        qword = {"good": "good", "check": "check", "none": "not usable"}.get(q, q or "")
        icon = {"check": "<span class='ic look'>○</span> ", "none": "<span class='ic decide'>◆</span> "}.get(q, "")
        rows.append("<tr>" + f"<td class='l'>{glyph_html(b)}</td>" + (f"<td>{esc(calib_set)}</td>" if multi else "")
                    + f"<td class='l'>{esc(c.get('model'))}</td><td>{used} of {len(pts)}</td>"
                    + "".join(f"<td class='num'>{esc(group_number(lim.get(k)))}</td>" for k in ("lod", "lloq", "uloq"))
                    + f"<td class='l nowrap'>{icon}{esc(qword)}</td>"
                    + f"<td class='l msg'>{esc(c.get('message') or c.get('reason') or '')}</td></tr>")
    unit = sorted({b.get("unit") for b in beads_of(analysis) if b.get("unit")})
    return ("<table class='tab'><thead><tr><th class='l'>Analyte</th>" + ("<th>Set</th>" if multi else "")
            + "<th class='l'>Model</th><th>Standard wells used</th>"
            + f"<th>LOD</th><th>LLOQ</th><th>ULOQ</th><th class='l'>Curve</th><th class='l'>Comment</th></tr></thead>"
            + f"<tbody>{''.join(rows)}</tbody></table>"
            + (f"<p class='note'>Limits are concentrations in the well ({esc(unit[0])}). An empty limit could not be "
               "determined from these standards.</p>" if len(unit) == 1 else ""))


def _standards_table(analysis) -> str:
    items = curve_items(analysis)
    if not items:
        return ""
    wells = wells_of(analysis)
    std_wells: list[str] = []
    for _, _, c in items:
        for q in c.get("points") or []:
            if q.get("well") not in std_wells:
                std_wells.append(q.get("well"))
    std_wells.sort(key=lambda w: (-(wells.get(w, {}).get("level") or 0), w))
    top_level = max([int(wells.get(w, {}).get("level") or 0) for w in std_wells] + [1])
    head = "<thead><tr><th class='l'>Well</th><th>Level</th>" + "".join(
        f"<th class='bh'>{glyph_html(b, with_name=False)}{(' · ' + esc(s)) if len(sets_of(analysis)) > 1 else ''}</th>"
        for b, s, _ in items) + "</tr></thead>"
    lookup = {(id(c), q.get("well")): q for _, _, c in items for q in c.get("points") or []}
    rows = []
    for w in std_wells:
        lvl = (wells.get(w) or {}).get("level")
        chip = ""
        if lvl is not None:
            bg, fg = standard_shade(lvl, top_level)
            chip = f"<span class='lvl' style='background:{bg};color:{fg}'>C{esc(lvl)}</span>"
        cells = [f"<td class='l mono'>{esc(w)}</td><td>{chip}</td>"]
        for _, _, c in items:
            q = lookup.get((id(c), w))
            if not q:
                cells.append("<td></td>")
                continue
            rec = finite(q.get("recovery"))
            txt = f"{rec:.0f}" if rec is not None else ("blank" if (finite(q.get("nominal")) or 0) == 0 else "–")
            if not q.get("used"):
                cells.append(f"<td class='out' title='{esc(q.get('reason') or 'left out of the fit')}'>{txt}</td>")
            else:
                off = rec is not None and not (70 <= rec <= 130)
                cells.append(f"<td class='{'off' if off else ''}'>{txt}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return ("<table class='tab std'>" + head + "<tbody>" + "".join(rows) + "</tbody></table>"
            "<p class='note'>Recovery: the concentration read back off the fitted curve as a percentage of the "
            "nominal concentration. Struck-through values belong to standard wells that were left out of the fit; "
            "bold values lie outside 70 to 130%. A blank well has no nominal concentration.</p>")


SEV = {"decide": ("◆", "Decision needed"), "look": ("○", "Look at this"), "note": ("", "Note")}


def _quality(analysis, info=None) -> str:
    items = analysis.get("review") or []
    if not items and not gone_resolutions(analysis, info or {}):
        return "<p>The analysis found nothing that needs review.</p>"
    out = []
    for it in items:
        icon, word = SEV.get(it.get("severity"), ("", str(it.get("severity") or "")))
        r = wbk.resolution_of(it, info)
        if r:
            who = ", ".join(x for x in (r.get("by"), wbk._when(r.get("when"))) if x)
            resolution = (f"<p class='resol'><b>Resolved:</b> {esc(r.get('resolution') or 'kept as it is')}"
                          + (f". {esc(r.get('note'))}" if r.get("note") else "")
                          + (f" <span class='who'>({esc(who)})</span>" if who else "") + "</p>")
        elif it.get("severity") == "note":
            resolution = ""
        else:
            resolution = "<p class='resol open'><b>Open:</b> not yet resolved by the operator.</p>"
        where = []
        if it.get("wells"):
            where.append("Wells " + esc(", ".join(map(str, it["wells"]))))
        if it.get("beads"):
            where.append("beads " + esc(", ".join(map(str, it["beads"]))))
        out.append(f"<li class='qi {esc(it.get('severity'))}'><p class='qt'><span class='ic {esc(it.get('severity'))}'>"
                   f"{icon}</span> <span class='sev'>{esc(word)}</span> · {esc(str(it.get('stage') or '').capitalize())}"
                   f" · <b>{esc(it.get('title'))}</b></p><p>{esc(it.get('detail'))}"
                   + (f" <span class='where'>{'; '.join(where)}.</span>" if where else "") + f"</p>{resolution}</li>")
    gone = gone_resolutions(analysis, info or {})
    if gone:
        lis = []
        for _, r in gone:
            who = ", ".join(x for x in (r.get("by"), wbk._when(r.get("at") or r.get("when"))) if x)
            lis.append(f"<li><b>{esc(r.get('resolution') or 'accepted')}</b>"
                       + (f". {esc(r.get('note'))}" if r.get("note") else "")
                       + (f" <span class='who'>({esc(who)})</span>" if who else "") + "</li>")
        out.append("<li class='qi'><p class='qt'><b>Resolved items that the analysis no longer raises</b></p>"
                   "<ul class='gone'>" + "".join(lis) + "</ul></li>")
    return "<ol class='quality'>" + "".join(out) + "</ol>"


def _decisions(info, analysis=None) -> str:
    log = info.get("log") or []
    if not log:
        return "<p>No changes were made to the automatic analysis.</p>"
    rows = []
    labels = wbk.action_labels(analysis)
    for e in log:
        e = dict(e) if isinstance(e, Mapping) else {"what": str(e)}
        what = e.get("what") or e.get("summary") or describe_edit(e.get("edit"))
        src = e.get("source") or ""
        rows.append(f"<tr><td class='l mono nowrap'>{esc(wbk._when(e.get('when') or e.get('time') or e.get('at')))}</td>"
                    f"<td class='l'>{esc(e.get('by') or e.get('who') or '')}</td>"
                    f"<td class='l'>{esc(src)}</td><td class='l'>{esc(what)}</td>"
                    f"<td class='l'>{esc(wbk.reason_text(e, labels))}</td></tr>")
    return ("<table class='tab log'><thead><tr><th class='l'>When</th><th class='l'>Who</th><th class='l'>Source</th>"
            "<th class='l'>What was done</th><th class='l'>Reason</th></tr></thead><tbody>" + "".join(rows)
            + "</tbody></table>")


def _get(d: Mapping | None, *keys, default=None):
    """First present value among several possible setting names."""
    d = d or {}
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def _fmt(v, nd: int = 2) -> str:
    f = finite(v)
    if f is None:
        return esc(v)
    return f"{f:g}" if abs(f) >= 1 else f"{f:.{nd}f}"


def methods_text(analysis, info) -> str:
    """Describe the saved analysis settings as explained in docs/METHODS-AND-VALIDATION.md."""
    s = info.get("settings") or {}
    g = s.get("gating") or {}
    sig = s.get("signal") or s.get("signals") or {}
    cur = s.get("curves") or s.get("curve") or {}
    lim = s.get("limits") or {}
    quant = s.get("quant") or {}
    ch = info.get("channels") or {}
    beads = beads_of(analysis)
    items = curve_items(analysis)
    n_wells = sum(1 for w in analysis.get("wells") or [] if w.get("type") not in ("empty", None))
    version = f"{info.get('software', wbk.SOFTWARE)} {info.get('version') or ''}".strip()
    out = [f"FCS files of {n_wells} wells were analysed with {esc(version)}. Recorded values were used without "
           "compensation; logarithmically amplified channels were converted to linear values, and every file was "
           "identified by its SHA-256 checksum."]
    fsc, ssc, cls, rep = ch.get("fsc"), ch.get("ssc"), ch.get("classification"), ch.get("reporter")
    tight, margin = _get(g, "tightness", default=0.2), _get(g, "margin", default=1.05)
    try:
        capture = 100 * (1 - float(tight) ** (float(margin) ** 2))
    except (TypeError, ValueError):
        capture = None
    gate = ("Beads were selected with one oval per size class on forward against side scatter"
            + (f" ({esc(fsc)}, {esc(ssc)})" if fsc and ssc else "")
            + ": the ellipse of the robust covariance of the pooled clusters at which the ring-averaged density "
            f"falls to {_fmt(tight)} of its central value, enlarged {_fmt(margin)}-fold"
            + (f" (about {capture:.0f}% of the single beads of a normal cluster)" if capture else "") + ".")
    if _get(g, "follow", default=True):
        gate += (f" In every well the oval followed the well's own cluster median within "
                 f"{100 * float(_get(g, 'max_shift', default=0.15)):.0f}% of the plate position and "
                 f"{_fmt(_get(g, 'max_shift_sd', default=4.0))} cluster standard deviations.")
    if _get(g, "singlets"):
        gate += " Aggregates were excluded by the ratio of pulse area to height."
    out.append(gate)
    out.append("Bead identity was assigned with one band per bead on the classification channel"
               + (f" ({esc(cls)})" if cls else "") + ", by matching the peaks of each size class to a reference "
               "ladder of the expected beads.")
    method = str(_get(sig, "method", default="main_median"))
    within = _fmt(_get(sig, "main_within", default=3.2))
    mtext = {"main_median": f"the median of the main population (beads within {within}-fold of the median of all "
                            "gated beads)" + (", or the peak of its density for broad distributions"
                                              if _get(sig, "peak_for_broad", default=True) else ""),
             "median": "the median of all gated beads", "geometric_mean": "the geometric mean of the gated beads",
             "trimmed_mean": "the 10% trimmed mean of the gated beads"}.get(method, esc(method))
    out.append(f"The reporter signal{(' (' + esc(rep) + ')') if rep else ''} of each bead was {mtext}; signals from "
               f"fewer than {esc(_get(sig, 'min_beads', 'minimum_beads', default=30))} beads were not reported.")
    overrides = {k: v for k, v in cur.items() if k != "all" and isinstance(v, Mapping)}
    if isinstance(cur.get("all"), Mapping):
        cur = cur["all"]
    model = str(_get(cur, "model", default="auto"))
    weighting = str(_get(cur, "weighting", default="relative"))
    mod = {"auto": "four-parameter logistic, replaced by the five-parameter logistic where an extra-sum-of-squares "
                   "F test gave p &lt; 0.05",
           "4PL": "four-parameter logistic", "5PL": "five-parameter logistic"}.get(model, esc(model))
    wt = {"relative": "squared differences of log10 signal", "none": "unweighted squared differences of signal",
          "1/y": "squared differences of signal weighted by 1/f", "1/y2": "squared differences of signal weighted "
          "by 1/f²"}.get(weighting, esc(weighting))
    boots = sorted({int((c.get("bootstrap") or {}).get("n") or 0) for _, _, c in items
                    if isinstance(c.get("bootstrap"), Mapping)} - {0})
    out.append(f"Standard curves ({mod}) were fitted per analyte by minimising {wt}, every standard well one point"
               + (" and the blank wells anchored at zero concentration" if _get(cur, "blank", default=True) else "")
               + (f"; 95% bands came from {boots[-1]:,} fits to resampled residuals" if boots else "")
               + "."
               + (" Curve settings for single analytes: " + esc("; ".join(
                   f"bead {k}: " + ", ".join(f"{a} {b}" for a, b in v.items()) for k, v in overrides.items())) + "."
                  if overrides else ""))
    rec, ends = _get(lim, "recovery", default=[75, 125]), _get(lim, "recovery_ends", default=None)
    rec_txt = f"{_fmt(rec[0])} to {_fmt(rec[1])}%" if isinstance(rec, (list, tuple)) and len(rec) == 2 else "75 to 125%"
    if isinstance(ends, (list, tuple)) and len(ends) == 2 and list(ends) != list(rec):
        rec_txt += f" ({_fmt(ends[0])} to {_fmt(ends[1])}% at the end levels)"
    lmethod = str(_get(lim, "method", default="replicates"))
    if lmethod == "blank_sd":
        lod = f"the mean signal of the blank wells plus {_fmt(_get(lim, 'k', default=3))} standard deviations"
    else:
        lod = ("the fitted signal without analyte multiplied by 10^(3.29 s), where s is the standard deviation of "
               "log10 signal between replicate wells near the blank (limit of blank: 10^(1.645 s))")
    out.append(f"The limit of detection (LOD) was {lod}, read as a concentration from the curve. The quantifiable "
               f"range (LLOQ to ULOQ) is the "
               f"longest run of at least {esc(_get(lim, 'min_levels', default=2))} consecutive standard levels "
               f"whose wells all recovered within {rec_txt} with a predicted CV of at most "
               f"{_fmt(_get(lim, 'max_cv', default=20))}%"
               + (f" (preset “{esc(_get(lim, 'preset'))}”)" if _get(lim, "preset") else "") + ".")
    comb = "arithmetic" if str(_get(quant, "combine", default="geometric")).startswith("arith") else "geometric"
    out.append("Concentrations were read from the curve of the well's calibration set and multiplied by the dilution "
               "factor; results below the LOD or above the ULOQ are given as bounds and never averaged. Replicate wells "
               f"were converted to concentrations first and combined as the {comb} mean; 95% intervals use the same "
               "resampled curves for all wells.")
    n_wh = _withheld_count(analysis)
    if n_wh:
        out.append(f"In {_plural(len({r.get('well') for r in wbk._rows(analysis.get('concentrations')) if r.get('status') == 'identity uncertain'}), 'well')} "
                   "the classification signal was shifted so far that beads of one kind could lie in the band of "
                   f"another; {_plural(n_wh, 'result')} of these wells {'was' if n_wh == 1 else 'were'} withheld "
                   "until the ovals and bands are fitted to the well or the bands are confirmed.")
    if beads:
        out.append(f"The panel comprised {len(beads)} analytes: "
                   + esc(", ".join(f"{analyte_label(b)} (bead {b.get('id')}, top standard "
                                   f"{group_number(b.get('top'))} {b.get('unit', '')})" for b in beads)) + ".")
    return "<p>" + " ".join(out) + "</p>"


def _count(v) -> str:
    """An exact count with thousands separators (6,274), never rounded."""
    f = finite(v)
    return "" if f is None else f"{int(round(f)):,}"


def _files(info, analysis) -> str:
    files = info.get("files") or [{"well": w.get("well"), "file": w.get("file")} for w in analysis.get("wells") or []
                                  if w.get("file")]
    if not files:
        return "<p>No raw files are recorded.</p>"
    rows = "".join(f"<tr><td class='l mono'>{esc(f.get('well'))}</td><td class='l'>{esc(f.get('file') or f.get('name'))}"
                   f"</td><td class='l hash'>{esc(f.get('sha256') or f.get('hash') or '')}</td>"
                   f"<td class='num'>{esc(_count(f.get('events') or f.get('n_events')))}</td></tr>"
                   for f in files)
    return ("<table class='tab files'><thead><tr><th class='l'>Well</th><th class='l'>File</th>"
            "<th class='l'>SHA-256 checksum</th><th>Events</th></tr></thead><tbody>" + rows + "</tbody></table>")


TASK_WORDS = {"chat": "conversation", "documents": "reading documents",
              "gates_well": "review of the gates of single wells", "gates_plate": "review of the gates of all wells",
              "gates_sheet": "review of the contact sheet", "curve": "review of standard curves",
              "explain_item": "explanation of review items", "summary": "summary of the results",
              "dilutions": "dilutions for a repeat", "question": "questions about the current view"}


def _assistant(info) -> str:
    log = [e for e in info.get("assistant") or [] if isinstance(e, Mapping)]
    disclosure = esc(assistant_summary(log)["text"])
    exchanges = [e for e in log if has_model_request(e)]
    applied = [e for e in info.get("log") or [] if isinstance(e, Mapping) and e.get("source") == "assistant"]
    if not log or not (exchanges or applied):
        return f"<p>{disclosure}</p>"
    models = sorted({" ".join(str(x) for x in (e.get("provider"), e.get("model")) if x) for e in exchanges} - {""})
    thinking = sorted({str(e.get("thinking") or e.get("thinking_used") or e.get("thinking_requested"))
                       for e in exchanges if e.get("thinking") or e.get("thinking_used") or e.get("thinking_requested")})
    prompts = sorted({str(e.get("prompt_version") or (
        f"{(e.get('prompt') or {}).get('name')} {(e.get('prompt') or {}).get('version')}"
        if isinstance(e.get("prompt"), Mapping) else "")) for e in exchanges} - {"", "None"})
    tasks = sorted({TASK_WORDS.get(str(e.get("task")), str(e.get("task"))) for e in exchanges if e.get("task")})
    s = disclosure
    if exchanges:
        s += (f" The Assistant, an optional language model, was consulted {_plural(len(exchanges), 'time')}"
              + (f" ({esc(_list_words(models))})" if models else "")
              + (f", with thinking level {esc(_list_words(thinking))}" if thinking else "")
              + (f" and prompt version {esc(_list_words(prompts))}" if prompts else "") + ".")
        if tasks:
            s += f" It was used for {esc(_list_words(tasks))}."
    s += (f" The operator applied {_plural(len(applied), 'of its proposals', 'of its proposals')}"
          if applied else " None of its proposals was applied")
    s += (". Each applied proposal is marked “assistant” in the decision log." if applied else ".")
    s += " The operator approves every change."
    return f"<p>{s}</p>"


CSS = r"""
:root{--ink:#0b121b;--muted:#364352;--rule:#8795a4;--line:#c8d2dc;--wash:#edf1f5;--paper:#fff;--blue:#0f2742;
--amber:#7a4e00;--teal:#005a51;--decide:#0b121b}
*{box-sizing:border-box}
html{font-size:11pt}
body{margin:0;background:var(--wash);color:var(--ink);
font-family:'IBM Plex Sans',system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif;
line-height:1.45;font-variant-numeric:tabular-nums;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.page{max-width:1264px;margin:24px auto;background:var(--paper);padding:40px 48px 56px;border:1px solid var(--line)}
header{border-bottom:3px solid var(--blue);padding-bottom:14px;margin-bottom:6px}
.kicker{font-size:.82rem;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:600}
h1{font-size:2rem;line-height:1.15;margin:.15em 0 .35em;font-weight:700;color:var(--blue)}
h2{font-size:1.35rem;margin:1.8em 0 .5em;padding-top:.3em;border-top:1px solid var(--line);font-weight:700;color:var(--blue);break-after:avoid}
h3{font-size:1.08rem;margin:1.2em 0 .4em;color:var(--blue);break-after:avoid}
p{margin:.45em 0;max-width:46em}
dl.meta{display:grid;grid-template-columns:max-content 1fr max-content 1fr;gap:.2em 1.2em;margin:0;font-size:.95rem}
dl.meta dt{color:var(--muted)} dl.meta dd{margin:0}
.bead{white-space:nowrap;display:inline-flex;align-items:center;gap:.3em}
.glyph{display:inline-block;border-radius:50%;flex:none;border:.5px solid rgba(0,0,0,.25)}
.gA{width:.55em;height:.55em}.gB{width:.85em;height:.85em}
.code{font-size:.9em;color:var(--muted);font-weight:600}
.an{font-weight:700}
table{border-collapse:collapse;font-size:.9rem}
th{font-weight:700;text-align:right;vertical-align:bottom;padding:.35em .45em;border-bottom:2px solid var(--blue);color:var(--blue)}
td{text-align:right;padding:.22em .45em;border-bottom:1px solid var(--line);vertical-align:top}
th.l,td.l{text-align:left}
thead{display:table-header-group} tr{break-inside:avoid}
table.res{width:100%;margin:.4em 0 1.4em}
table.res th.bh{font-size:.86rem}
table.res th.bh .bead{flex-direction:column;align-items:flex-end;gap:.1em}
table.res th.bh .code{color:var(--blue)}
table.res td{white-space:nowrap}
table.res td.nm{font-weight:700}
table.res tr.sep td{border-top:1.5px solid var(--rule)}
table.res tr.basis th{border-bottom:1px solid var(--line);color:var(--blue);font-size:.95rem;padding-bottom:.3em}
table.res tr.basis .basis-words{color:var(--muted);font-weight:400}
td sup.lost{color:var(--amber);font-weight:700;margin-left:.2em}
td.mixed{color:var(--amber)}
ul.repnotes{font-size:.86rem;color:var(--muted);margin:.2em 0 1em;padding-left:1.2em;columns:2;column-gap:2em}
ul.repnotes li{break-inside:avoid;margin:.1em 0}
ul.repnotes b{color:var(--ink);font-weight:700}
.openbox{border:2px solid var(--blue);border-radius:6px;padding:.5em .9em;margin:.9em 0 .4em;break-inside:avoid}
.openbox.ok{border-color:var(--line)}
.openbox p{margin:.2em 0}
.openbox ul{margin:.3em 0 .1em;padding-left:1.1em;list-style:none}
.openbox li{margin:.15em 0}
ul.gone{margin:.2em 0;padding-left:1.1em;font-size:.95rem}
td.low{color:var(--muted);font-style:italic}
td sup{font-size:.72em;color:var(--muted);font-style:normal;margin-left:.08em;line-height:0}
td.cens{color:var(--muted)} td.cens.hi{color:var(--amber);font-weight:700}
td.nr{color:var(--muted)}
td.wh{color:var(--muted);font-style:italic}
.ctl{font-weight:400;color:var(--muted);font-size:.85em}
table.tab{width:100%;margin:.4em 0 .6em}
td.msg{color:var(--muted)}
table.std td.out{text-decoration:line-through;color:var(--muted)}
table.std td.off{font-weight:700}
table.std th.bh .bead{justify-content:flex-end}
.lvl{display:inline-block;min-width:2.3em;text-align:center;border-radius:4px;padding:0 .3em;font-weight:700}
.note{font-size:.9rem;color:var(--muted)}
.legend{display:flex;flex-wrap:wrap;gap:.3em 1.6em;font-size:.9rem;color:var(--muted);margin:.4em 0 .8em;max-width:none}
.legend b{color:var(--ink);font-weight:600}
figure{margin:.8em 0 1.2em;break-inside:avoid}
figure img{display:block;max-width:100%;height:auto;margin:0 auto}
figcaption{font-size:.9rem;color:var(--muted);margin-top:.4em;max-width:52em}
figcaption b{color:var(--ink)}
.missing{color:var(--amber)}
ol.quality{list-style:none;padding:0;margin:0}
.qi{border-left:3px solid var(--line);padding:.2em 0 .3em .8em;margin:.6em 0;break-inside:avoid}
.qi.decide{border-left-color:var(--blue)} .qi.look{border-left-color:var(--rule)}
.qi p{margin:.15em 0}
.qt .sev{font-weight:700}
.ic{display:inline-block;width:1em;text-align:center}
.ic.decide{color:var(--decide)} .ic.look{color:var(--muted)}
.where{color:var(--muted)}
.resol b{font-weight:700} .who{color:var(--muted)}
.nowrap{white-space:nowrap}
table.files td.hash{color:var(--muted);word-break:break-all}
.landscape{}
footer{margin-top:2.4em;padding-top:.6em;border-top:1px solid var(--line);font-size:.85rem;color:var(--muted)}
@page{margin:14mm 13mm 15mm}
@page wide{size:landscape;margin:10mm 10mm 11mm}
@media print{
 html{font-size:10pt}
 body{background:#fff}
 .page{max-width:none;margin:0;padding:0;border:0}
 table,table.res td,table.res th,table.res th.bh,td.msg,table.files td.hash,ul.repnotes{font-size:10pt}
 table.res td,table.res th{padding:.2em .25em}
 table.res td.grp{white-space:normal}
 .landscape{page:wide}
 .restable + .restable{break-before:page}
 .landscape figure img{max-height:150mm;width:auto}
 figure.curves img{max-height:200mm;width:auto}
 section.landscape{break-before:page}
 h2{margin-top:1.2em}
 a{color:inherit;text-decoration:none}
 footer{display:none}
}
"""


def build(state: Mapping[str, Any] | None, analysis: Mapping[str, Any], info: Mapping[str, Any] | None = None,
          figure: FigureFn | None = None) -> str:
    """The report as one self-contained HTML document."""
    info = dict(info) if info is not None else wbk.collect_info(state)
    beads = beads_of(analysis)
    name = info.get("name") or "Untitled plate"
    panel = (info.get("panel") or {}).get("name") or ""
    version = f"{info.get('software', wbk.SOFTWARE)} {info.get('version') or ''}".strip()
    meta = [("Operator", info.get("operator") or "not stated"), ("Exported", wbk._when(info.get("exported"))),
            ("Panel", panel or f"{len(beads)} analytes"), ("Software", version)]
    meta_html = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in meta)
    legend = ("<div class='legend'><span><b>12.3</b> quantifiable</span>"
              "<span><b>2.41<sup>†</sup></b> detected, below the lower limit of quantification (LLOQ); reported "
              "with less precision</span>"
              "<span><b>&lt; 2.10</b> below the limit of detection; the number is that limit</span>"
              "<span><b>&gt; 10,000</b> above the upper limit of quantification (ULOQ); the number is that "
              "limit</span>"
              "<span><b>n.r.</b> not reportable: too few beads or no usable curve</span>"
              + ("<span><b>1.20<sup>‡</sup></b> the limits of this curve could not be determined, so the value "
                 "cannot be judged against them</span>"
                 if any(r.get("status") == "limits unavailable" for r in wbk._rows(analysis.get("summary"))) else "")
              + ("<span><b>withheld</b> bead identity uncertain in this well: its classification signal is shifted, "
                 "so beads of one kind may lie in the band of another; the value follows once the ovals and bands "
                 "are fitted to the well or the bands are confirmed</span>"
                 if _withheld_count(analysis) else "")
              + "</div>")
    curves_fig = _figure(figure, "curves", "svg", "Standard curves of all analytes",
                         "<b>Standard curves.</b> Signal against concentration for every analyte on logarithmic axes. "
                         "Points are standard wells (open symbols: left out of the fit), the line is the fitted "
                         "curve with its 95% confidence band, and the shaded region is the quantifiable range from "
                         "LLOQ to ULOQ.", "curves")
    gates_fig = _figure(figure, "gates", "png", "Bead gates of the plate",
                        "<b>Bead gates.</b> Left: forward against side scatter of the overlaid events of all wells, "
                        "with the oval of each size class. Middle: the classification histogram of each size class "
                        "with the band that assigns each bead its identity. Right: classification against reporter "
                        "signal, the ladder of beads of each size class.", "gates")
    sheet_fig = _figure(figure, "contact_sheet", "png", "Gates of all wells",
                        "<b>Gates of every well.</b> Forward against side scatter of each well in plate order, with "
                        "the gates that selected its beads. Wells with an open review item are marked.", "sheet")
    title = f"LEGENDplex analysis report: {name}"
    body = f"""
<div class="page">
<header>
  <div class="kicker">LEGENDplex analysis report</div>
  <h1>{esc(name)}</h1>
  <dl class="meta">{meta_html}</dl>
</header>
<section id="summary"><h2>Summary</h2>{_summary(analysis, info)}
{f"<p>{esc(info.get('notes'))}</p>" if info.get('notes') else ""}</section>
<section id="quality"><h2>Review items</h2>
<p class="note">◆ Decision needed: a result depends on a choice of the operator. ○ Look at this: a plot should be
inspected. Notes record observations that do not call a result into question.</p>
{_quality(analysis, info)}
</section>
<section id="results" class="landscape"><h2>Concentrations</h2>
<p>Concentrations adjusted for dilution are the concentrations in the well multiplied by the dilution factor of
the well; they estimate the concentration in the original sample. Every well was converted to a concentration
before the replicate wells of a sample were combined.</p>
{legend}
<div class="restable">{_results_table(analysis, adjusted=True)}</div>
<div class="restable">{_results_table(analysis, adjusted=False)}</div>
</section>
<section id="curves"><h2>Standard curves and limits</h2>
{curves_fig}
{_curve_table(analysis)}
<h3>Recovery of the standards (%)</h3>
{_standards_table(analysis)}
</section>
<section id="gates" class="landscape"><h2>Gates</h2>
{gates_fig}
{sheet_fig}
</section>
<section id="decisions"><h2>Decision log</h2>
{_decisions(info, analysis)}
</section>
<section id="methods"><h2>Methods</h2>
{methods_text(analysis, info)}
</section>
<section id="assistant"><h2>Use of the Assistant</h2>
{_assistant(info)}
</section>
<section id="files"><h2>Software and raw files</h2>
<p>Computed with {esc(version)}, analysis revision {esc(analysis.get('rev'))}. The SHA-256 checksum identifies
the exact content of each raw file; the same files and the same session give the same numbers.</p>
{_files(info, analysis)}
</section>
<footer>{esc(wbk.SOFTWARE)} v{esc(__version__)} · StanicLab internal-use software</footer>
</div>"""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:">
<meta name="generator" content="{esc(version)}">
<title>{esc(title)}</title>
<style>
{_font_faces()}
{CSS}
</style></head>
<body>{body}
</body></html>
"""


def write(state, analysis, path, info=None, figure=None) -> None:
    """Write the report to ``path``; ``figure`` renders the figures (without it the report has none)."""
    if isinstance(state, (str, os.PathLike)):                   # also accept write(path, state, analysis)
        state, analysis, path = analysis, path, state
    Path(path).write_text(build(state, analysis, info, figure), encoding="utf-8")
