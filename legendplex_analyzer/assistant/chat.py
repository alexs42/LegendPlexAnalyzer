"""The conversation with the Assistant: facts of the Plate step, prepared entries, questions and places.

A message of the operator is answered with text and, where the operator gave information that belongs in a form,
with prepared entries (``fill``). Every value of an entry is checked here before the page sees it, and gets its
origin: "you said" (the operator's words in this conversation), "in the form" (the same field), "from the files"
(channel names, labels typed at the cytometer, the bead codes that fit the classification peaks), "from the
library" (the panels shipped with the program) or "usual value" (8 standard levels, a step of 1:4, pg/mL,
duplicates). A bead code, analyte, number or label that occurs in none of these is not filled in; it becomes a
question to the operator instead. The model never invents an entry that reaches a form.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from functools import lru_cache

from . import context as C
from . import evidence as E
from .redact import _META, dictated_meta

FORMS = ["panel", "wells", "standards", "channels", "session", "labels"]
WELL_TYPES = ("standard", "sample", "control", "blank", "empty")
WELL_FIELDS = ("type", "level", "name", "group", "matrix", "dilution", "replicate", "set")
PANEL_FIELDS = ("name", "unit", "levels", "step")
CHANNEL_FIELDS = ("fsc", "ssc", "classification", "reporter", "time")
STEPS = ("plate", "gates", "signals", "curves", "results")
TABS = {"plate": ("wells", "channels", "panel"), "gates": ("plate", "well"), "signals": (), "curves": (),
        "results": ()}
USUAL = {"unit": "pg/mL", "levels": 8, "step": 4}
WELL_ID = re.compile(r"^[A-H](?:1[0-2]|[1-9])$")
BEAD_ID = re.compile(r"^[AB](?:1[0-4]|[1-9])$")


def _s() -> dict:
    return {"type": "string"}


FILL_SCHEMA = {
    "type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["form", "wells", "preset", "values", "beads", "why"],
        "properties": {
            "form": {"type": "string", "enum": FORMS},
            "wells": {"type": "array", "items": _s()},
            "preset": _s(),
            "values": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                    "required": ["field", "value"],
                                                    "properties": {"field": _s(), "value": _s()}}},
            "beads": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                   "required": ["id", "analyte", "top"],
                                                   "properties": {"id": _s(), "analyte": _s(), "top": _s()}}},
            "why": _s()}}}
QUESTIONS_SCHEMA = {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["text", "options", "field", "wells", "value"],
    "properties": {"text": _s(), "options": {"type": "array", "items": _s()},
                   "field": _s(), "wells": {"type": "array", "items": _s()}, "value": _s()}}}
GO_TO_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["step", "tab", "well", "bead"],
                "properties": {"step": _s(), "tab": _s(), "well": _s(), "bead": _s()}}


# --------------------------------------------------------------------------------------------------------------
# Words and numbers of the operator
# --------------------------------------------------------------------------------------------------------------
def fold(text: str) -> str:
    """Lower case, Greek letters and accents spelled out, everything but letters and digits removed."""
    t = unicodedata.normalize("NFKD", str(text or "")).lower()
    for g, latin in (("α", "a"), ("β", "b"), ("γ", "g"), ("δ", "d"), ("κ", "k"), ("λ", "l"), ("μ", "u"),
                     ("µ", "u"), ("ω", "w"), ("τ", "t")):
        t = t.replace(g, latin)
    t = t.replace("alpha", "a").replace("beta", "b").replace("gamma", "g").replace("kappa", "k")
    return re.sub(r"[^a-z0-9]", "", t)


def said_numbers(text: str) -> list[tuple[float, str | None]]:
    """Use the same tokens for proposed options as for field evidence."""
    pattern = r"(?<![\w.])(?<![a-z]-)" + E.NUMBER + r"(?:\s*(k))?\s*(?:" + E.UNIT_RE + ")?"
    return [(E._num(m[1], m[2]) * (1000 if m[3] else 1), m[4] + "/ml" if m[4] else None)
            for m in re.finditer(pattern, E.norm(text))]


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-12 * max(abs(a), abs(b))


# --------------------------------------------------------------------------------------------------------------
# The library of panels
# --------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def library() -> tuple:
    try:
        from ..engine import panels
        return tuple(panels.load_library())
    except Exception:  # noqa: BLE001 - the library is optional context
        return ()


def library_matches(text: str) -> list[dict]:
    """Analytes of the library named in a text, with the panels and bead codes that carry them."""
    words = E.Words([text])
    out = []
    for p in library():
        for b in p.get("beads") or []:
            name = fold(b.get("analyte"))
            if len(name) >= 3 and words.has_name(b.get("analyte")):
                out.append({"analyte": b.get("analyte"), "panel": p.get("name"), "bead": b.get("id"),
                            "top": b.get("top"), "unit": p.get("unit") or "pg/mL"})
    return out


def _panel_keys(name: str) -> list[str]:
    """Folded forms of a library panel's name by which an operator may name it."""
    core = re.sub(r"\(.*?\)", "", name or "")
    core = re.sub(r"\blegendplex\b", "", core, flags=re.I).strip()
    keys = {fold(core)}
    keys.add(fold(re.sub(r"^(human|mouse|rat|nonhuman primate|nhp)\s+", "", core, flags=re.I)))
    return [k for k in keys if len(k) >= 8]


def named_panels(text: str) -> list[dict]:
    """Library panels the conversation names, longest name first (at most three)."""
    words = fold(text)
    hits = []
    for p in library():
        matched = [k for k in _panel_keys(p.get("name")) if k in words]
        if matched:
            hits.append((max(len(k) for k in matched), p))     # the longest name that was said (with species)
    hits.sort(key=lambda x: -x[0])
    # a name with the species beats the same name without it
    best = [p for n, p in hits if n == hits[0][0]] if hits else []
    return best[:3]


def library_analytes() -> dict[str, str]:
    return {fold(b.get("analyte")): b.get("analyte") for p in library() for b in p.get("beads") or []}


# --------------------------------------------------------------------------------------------------------------
# Facts of the Plate step
# --------------------------------------------------------------------------------------------------------------
def plate_facts(analysis: dict, state: dict, view: dict, conversation: str, facts: C.Facts | None = None,
                labels: dict | None = None) -> C.Facts:
    """Compact facts for setting up a plate: wells, selection, panel, what stands in forms, what is missing, what
    the files show, and the library panels that carry the analytes named in the conversation."""
    f = facts if facts is not None else C.Facts()
    session = (state or {}).get("session") or {}
    panel = session.get("panel") or {}
    f.section("Panel")
    if panel and (panel.get("beads") or panel.get("pending")):
        f.add("panel.name", panel.get("name") or "")
        f.add("panel.unit", panel.get("unit") or "")
        st = panel.get("standards") or {}
        f.add("panel.levels", st.get("levels"))
        f.add("panel.step", st.get("step"))
        for b in panel.get("beads") or []:
            f.add(f"panel.{b.get('id')}", f"{b.get('analyte')}, top {C.fmt_fact(b.get('top'))}")
        for i, pnd in enumerate(panel.get("pending") or []):
            f.add(f"panel.pending{i + 1}", f"{pnd.get('analyte')} without bead code, top {C.fmt_fact(pnd.get('top'))}")
    else:
        f.add("panel", "none chosen yet")
    draft = (view or {}).get("draft") or {}
    if draft:
        f.section("What stands in the forms but is not applied yet")
        for form, values in draft.items():
            f.add(f"draft.{form}", C.quote(str(values), 600).strip('"'))
    if (view or {}).get("wells"):
        f.section("Selection")
        f.add("selected_wells", " ".join(view["wells"]))
    files = analysis.get("files") or {}
    f.section("What the files show")
    if files.get("text"):
        f.add("files.summary", files["text"])
    for i, cl in enumerate(files.get("clusters") or []):
        peaks = cl.get("peaks") or []
        best = []
        for p in peaks:
            c = peak_codes(p)
            best.append(c[0] if len(c) == 1 else (" or ".join(c) + " (cannot tell)") if c else "code unknown")
        f.add(f"files.cluster{i + 1}", f"size {cl.get('size') or 'unknown'}, share {cl.get('share', 0):.2f} of "
              f"beads, {len(peaks)} classification peak(s)"
              + (f"; code of each peak from low to high: {'; '.join(best)}" if peaks else ""))
    if files.get("panels"):
        f.add("files.library_panels_with_this_bead_layout", "; ".join(files["panels"]) +
              " (they fit the sizes and peaks; their analytes may differ from this kit's)")
    channels = (session.get("source") or {}).get("channel_names") or []
    if channels:
        f.add("files.channels", " ".join(channels))
    chosen = session.get("channels") or {}
    if chosen:
        f.add("channels.chosen", ", ".join(f"{k} {v}" for k, v in chosen.items() if v))
    f.section("Wells: type, level, name, group, matrix, dilution, set; label typed at the cytometer")
    labels = labels if labels is not None else {r.get("well"): r.get("label")
                                                for r in (session.get("source") or {}).get("files") or []}
    wells = session.get("wells") or {}
    f.add("plate.wells_with_files", f"{len(labels)} wells" + (", all 96" if len(labels) == 96 else ""))
    for w in sorted(set(wells) | set(labels), key=_well_order):
        e = wells.get(w) or {}
        bits = [e.get("type") or "?"]
        if e.get("type") == "standard":
            bits.append(f"C{e.get('level')}")
        for k in ("name", "group", "matrix"):
            if e.get(k):
                bits.append(f"{k} {C.quote(e[k], 60)}")
        if e.get("dilution"):
            bits.append(f"dil {C.fmt_fact(e['dilution'])}")
        if e.get("set") not in (None, "", "1"):
            bits.append(f"set {e.get('set')}")
        if labels.get(w):
            bits.append(f"label {C.quote(labels[w], 60)}")
        f.add(w, "; ".join(bits))
    f.section("What is missing")
    for m in missing(analysis, state, labels):
        f.add("missing", m)
    for i, p in enumerate(named_panels(conversation)):
        f.section(f"Library panel named in the conversation: {p.get('name')}")
        st = p.get("standards") or {}
        f.add(f"library_panel{i + 1}.name", p.get("name"))
        f.add(f"library_panel{i + 1}.unit", p.get("unit") or "pg/mL")
        f.add(f"library_panel{i + 1}.series", f"{st.get('levels') or 8} levels, step {st.get('step') or 4}")
        f.add(f"library_panel{i + 1}.beads", "; ".join(
            f"{b.get('id')} {b.get('analyte')} top {C.fmt_fact(b.get('top'))}" for b in p.get("beads") or []))
        if not p.get("top_confirmed"):
            f.add(f"library_panel{i + 1}.tops", "not confirmed: the lot's certificate decides")
    matches = library_matches(conversation)
    if matches:
        f.section("Library panels that carry the analytes named in the conversation")
        for m in matches[:12]:
            f.add(f"library.{fold(m['analyte'])}", f"{m['analyte']} on bead {m['bead']} in {m['panel']}, "
                  f"top in that panel {C.fmt_fact(m['top'])} {m['unit']} (the lot may differ)")
    try:
        from ..engine import plate as _plate
        f.section("Presets for the standards")
        lv = ((panel.get("standards") or {}).get("levels")) or 8
        for k, v in _plate.presets().items():
            by_level = {}
            for w, e in _plate.preset_wells(k, lv).items():
                by_level.setdefault(e.get("level"), []).append(w)
            shown = [lvl for lvl in sorted(by_level) if lvl is not None]
            shown = shown[:2] + shown[-1:] if len(shown) > 3 else shown
            f.add(f"preset.{k}", v + " Wells: " + "; ".join(f"C{lvl} in {'+'.join(by_level[lvl])}"
                                                           for lvl in shown) + ".")
    except Exception:  # noqa: BLE001
        pass
    return f


def _well_order(w: str) -> tuple:
    return (w[:1], int(w[1:]) if w[1:].isdigit() else 0)


def missing(analysis: dict, state: dict, labels: dict | None = None) -> list[str]:
    session = (state or {}).get("session") or {}
    panel = session.get("panel") or {}
    out = []
    if not panel or not (panel.get("beads") or panel.get("pending")):
        out.append("a panel: which analytes on which bead codes, with the top concentrations of the lot")
    else:
        if panel.get("pending"):
            out.append("bead codes of: " + ", ".join(p.get("analyte") or "?" for p in panel["pending"]))
        tops = [b.get("id") for b in panel.get("beads") or [] if not b.get("top")]
        tops += [p.get("analyte") for p in panel.get("pending") or [] if not p.get("top")]
        if tops:
            out.append("top concentrations of: " + ", ".join(str(t) for t in tops))
    wells = session.get("wells") or {}
    present = set(labels) if labels is not None else {r.get("well") for r in
                                                      (session.get("source") or {}).get("files") or []}
    untyped = [w for w in present if (wells.get(w) or {}).get("type") in (None, "", "empty")]
    if untyped:
        out.append(f"the type of {len(untyped)} wells with files")
    if not any((w or {}).get("type") == "standard" for w in wells.values()):
        out.append("the standard wells")
    no_dil = [w for w, e in wells.items() if (e or {}).get("type") == "sample" and not (e or {}).get("dilution")]
    if no_dil:
        out.append(f"the dilution of {len(no_dil)} sample wells (1 when undiluted)")
    return out


# --------------------------------------------------------------------------------------------------------------
# Checking prepared entries
# --------------------------------------------------------------------------------------------------------------
# A question the operator wants to be asked is not an assertion, even in history.
ASK_ME = re.compile(r"""\bask me\s*:?\s*["'“‘]([^?"”’]+\?)["'”’]""", re.I)


def _session_text(message):
    """Resolve the role of 'name' before looking for a replacement sample label."""
    if re.search(r"\b(?:samples?|donors?|wells?|[a-h](?:1[0-2]|[1-9]))\b", message, re.I):
        message = re.sub(r"\brename(?=\s+to\b)", "rename sample", message, flags=re.I)
    return re.sub(r"\b(?:(?:name|title)\s+of\s+(?:(?:the|this|my)\s+)?(?:session|run|experiment)|"
                  r"(?:session|run|experiment)(?:['’]s)?\s+(?:name|title))\b", "session name", message, flags=re.I)


def _without_meta(message):
    return _META.sub("session", _session_text(message))


class Sources:
    """What a value may come from: the operator's own words (field by field, see ``evidence``), what stands in the
    forms for the same field, the importer's reading of the labels (plate map only), the files (an unambiguous bead
    code, a detected channel), the library (a panel the operator named), and usual values."""

    def __init__(self, messages, analysis: dict, state: dict, draft: dict | None = None, pending=(), *, answering=False):
        if isinstance(messages, str):
            messages = [messages]
        messages = [ASK_ME.sub("", str(m)) for m in messages or [] if m]
        original = [_session_text(m) for m in messages]
        self.meta = dictated_meta(original[-1]) if original else {}
        messages = [_META.sub("session", m) for m in original]
        session = (state or {}).get("session") or {}
        self.session = session
        self.panel = session.get("panel") or {}
        self.pending = list(pending)
        self.withdrawn = {}
        self.withdraw_forms = set()
        self.restated = {}
        self.previous = next((e for e in self.pending if e["form"] == "panel"), {})
        if self.previous:
            self.panel = self.previous["edits"][0]["panel"]
        self.form = E.Form(state, draft)
        self.library = library()
        analytes = {b.get("analyte") for p in self.library for b in p.get("beads") or [] if b.get("analyte")}
        analytes |= {b.get("analyte") for b in (self.panel.get("beads") or []) + (self.panel.get("pending") or [])
                     if b.get("analyte")}
        self.words = E.Words(messages, sorted(analytes))
        self.meta_words = E.Words(original) if original != messages else self.words
        self.said = self.words.text
        self.latest = self.words.norm[-1] if self.words.norm else ""
        self.said_fold = fold(" ".join(messages))
        self.numbers = [x for m in messages for x in said_numbers(m)]
        self.channels = list((session.get("source") or {}).get("channel_names") or [])
        self.labels = [r.get("label") or "" for r in (session.get("source") or {}).get("files") or []]
        files = analysis.get("files") or {}
        # A code counts as read from the files only when it is the one code that fits its peak; when several fit
        # about as well, each is merely possible (an option to offer, not a value to fill in).
        peaks = [p for cl in files.get("clusters") or [] for p in cl.get("peaks") or []]
        self.file_codes = {peak_codes(p)[0] for p in peaks if len(peak_codes(p)) == 1}
        self.file_candidates = {c for p in peaks for c in peak_codes(p)}
        self.suggested = ((session.get("suggestions") or {}).get("wells") or {})
        self.present = {r.get("well") for r in (session.get("source") or {}).get("files") or [] if r.get("well")}
        self.named = named_panels(" ".join(messages))
        # A short reply already has exact targets. It is never a correction
        # to all other waiting wells or beads with the same field.
        waiting = {} if answering else _waiting_wells(self.pending)
        self.dilutions = _dilution_statements(self, waiting)
        self.revisions = _revisions(self, waiting)
        self.concern = None
        if pending and not answering and not only_agrees(self.latest) and not refuses(self.latest):
            self.concern = Concern(messages[-1] if messages else "", pending)
            self.withdraw_forms.update(self.concern.forms)
            self.revisions = _pending_revisions(self)

    def suggested_value(self, wells: list[str], key: str):
        """The value the importer read from the labels for all these wells, when they agree."""
        vals = {json.dumps((self.suggested.get(w) or {}).get(key), sort_keys=True) for w in wells}
        if len(vals) == 1:
            v = json.loads(vals.pop())
            return v if v not in (None, "") else None
        return None

    def number_origin(self, value: float, unit: str | None = None) -> str | None:
        """Whether a number stands anywhere in the operator's words (used only to keep guessed options out)."""
        for v, _u in self.numbers:
            if _close(v, value):
                return "you said"
        return None

    def library_bead(self, analyte: str) -> list[dict]:
        a = fold(analyte)
        return [{"panel": p.get("name"), "bead": b.get("id"), "top": b.get("top"), "unit": p.get("unit")}
                for p in self.library for b in p.get("beads") or [] if fold(b.get("analyte")) == a]


def peak_codes(peak: dict, close: float = 0.5) -> list[str]:
    """Codes that fit a classification peak about as well as the best one (relative fit of at least ``close``)."""
    return [c.get("bead") for c in peak.get("candidates") or [] if c.get("bead") and (c.get("fit") or 0) >= close]


def _words(text: str) -> list[str]:
    return [fold(w) for w in re.split(r"[\s,;:/()+-]+", str(text or "")) if fold(w)]


def _flat(x) -> list:
    if isinstance(x, dict):
        return [v for val in x.values() for v in _flat(val)]
    if isinstance(x, list):
        return [v for val in x for v in _flat(val)]
    return [x] if x not in (None, "") else []


def _pairs(values: list) -> dict:
    out = {}
    for p in values or []:
        if isinstance(p, dict) and p.get("field"):
            out[str(p["field"]).strip().lower()] = str(p.get("value") or "").strip()
    return out


def _number(text: str, src: Sources | None = None) -> float | None:
    raw = str(text).strip()
    try:
        n = float(src.words.model_number(raw) if src else E.read_words(raw)[0])
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return _close(float(a), float(b))
    except (TypeError, ValueError):
        return fold(str(a)) == fold(str(b))


def complete_forms(raw: list, src: Sources) -> list:
    """Recover unambiguous parts of a multi-form request the model omitted.

    Only the latest message can initiate a new form here. These candidates still pass exactly the
    same checks as model candidates. A label reading supplies defaults, the explicit edits win.
    """
    msg = src.latest
    items = [dict(x) for x in raw]
    if not msg or only_agrees(msg) or refuses(msg) or is_question_only(msg):
        return [] if src.pending else items
    # A correction can arrive without a model row or without a repeated
    # bead name. Recover only values that the same evidence check binds.
    if src.previous:
        beads = src.previous["values"]["beads"]
        names = {b["analyte"] for b in beads if b.get("analyte")}
        named = {a for a in library_analytes().values() if src.words.has_name(a)}
        pairs, _, _ = src.words.panel_pairs(names | named)
        supplied = {E.norm(b.get("analyte")) for x in items if x.get("form") == "panel" for b in x.get("beads", [])}
        for b in beads:
            name = E.norm(b.get("analyte"))
            pair = pairs.get(name)
            if pair and pair["message"] == len(src.words.norm)-1:
                src.withdraw_forms.add("panel")
                for x in items:
                    if x.get("form") == "panel":
                        x["why"] = ""
                if name not in supplied:
                    items.append({"form": "panel", "beads": [dict(b, top=str(pair["value"] or ""))]})
        series = E.Words(src.words.messages[-1:])
        for k in ("levels", "step"):
            if series.numbers_for(k) and not any(k in _pairs(x.get("values")) for x in items if x.get("form") == "panel"):
                n = sorted(series._field_matches(k))[-1][2]
                items.append({"form": "panel", "values": [{"field": k, "value": str(n)}]})
    if not re.search(r"\b(?:standards?|wells?|columns?|rows?|presets?|c[0-7]|blank|labels?|plate map|layout)\b", msg):
        items = [x for x in items if x.get("form") not in ("standards", "labels") and not (
                 x.get("form") == "wells" and "level" in _pairs(x.get("values")))]
    if (not re.search(r"\b(?:labels?|samples?|donors?|plate map|layout)\b", msg) or
            (src.revisions and not re.search(r"\blabels?\b", msg))):
        items = [x for x in items if x.get("form") != "labels"]
    if re.search(r"\b(?:kit|panel|mix|beads?|tops?)\b", msg):
        existing = {fold(b.get("analyte")) for x in items for b in x.get("beads", [])}
        for clause in E.clauses(msg):
            codes = re.findall(r"\b[ab](?:1[0-4]|[1-9])\b", clause)
            if len(codes) != 1 or not src.words.has_code(codes[0]):
                continue
            names = [n for n in library_analytes().values() if E.name_pattern(n).search(clause)]
            if len(names) != 1 or fold(names[0]) in existing:
                continue
            tops = E.Words([clause]).concentrations()
            top = str(tops[0]["value"]) if len(tops) == 1 else ""
            items.append({"form": "panel", "beads": [{"id": codes[0], "analyte": names[0], "top": top}]})
    allowed = E.preset_from_words(msg)
    layout = any(e["form"] == "standards" for e in src.pending)
    if allowed is not None and (re.search(r"\b(?:standards?|c0|blank)\b", msg) or
                                (layout and (E.CORRECTION.search(msg) or "layout" in msg or
                                             re.fullmatch(r"(?:use )?rows? a\s*(?:and|[-–/&]|to)\s*b[.!]?", msg)))):
        items = [x for x in items if x.get("form") != "standards"]
        if layout:
            src.withdraw_forms.add("standards")
        if len(allowed) == 1:
            items.append({"form": "standards", "preset": next(iter(allowed))})
        elif layout:
            items.append({"form": "standards"})
    # A model can put the matrix in a labels entry. The importer supplies the map only.
    # Treat any explicitly dictated matrix as a separate well edit on those samples.
    for item in list(items):
        if item.get("form") != "labels":
            continue
        matrix = _pairs(item.get("values")).get("matrix")
        if matrix and E.Words([msg]).has_name(matrix):
            selected = expand_wells(item.get("wells"), src.present) if item.get("wells") else src.present
            wells = sorted((w for w in selected if src.suggested.get(w, {}).get("type") == "sample"), key=_well_order)
            if wells:
                items.append({"form": "wells", "wells": wells, "values": [{"field": "matrix", "value": matrix}]})
    blocks = list(re.finditer(r"\b(?:columns?|cols?)\s*(\d{1,2})\s*(?:through|to|[-–])\s*(\d{1,2})\b", msg))
    samples = []
    for idx, block in enumerate(blocks):
        if not 1 <= int(block[1]) <= int(block[2]) <= 12:
            continue
        clause = msg[block.end():blocks[idx+1].start() if idx+1 < len(blocks) else len(msg)]
        clause = re.split(r"[;\n]|\.(?!\d)", clause, 1)[0]
        # A single block may have its description before or after the column numbers.
        if len(blocks) == 1:
            clause = re.split(r"[;\n]|\.(?!\d)", msg[:block.start()])[-1] + " " + clause
        if re.search(r"\b(?:standards?|blank|c0|c7)\b", clause):
            continue
        ds = E.Words([clause]).dilutions()
        if not re.search(TYPE_WORDS["sample"], clause) and not (ds and "sample" in msg):
            continue
        wells = expand_wells([f"columns {block[1]}-{block[2]}"], src.present)
        samples.extend(wells)
        fields = {} if re.search(r"\blabels?\b", msg) else {"type": "sample"}
        if len(ds) == 1:
            fields["dilution"] = str(next(iter(ds)))
        matrices = set(re.findall(r"\b(?:serum|plasma|supernatant)\b", clause))
        if len(matrices) == 1:
            fields["matrix"] = matrices.pop()
        absent = {}
        for key, value in fields.items():
            missing = set(wells)
            for x in items:
                if x.get("form") == "wells" and key in _pairs(x.get("values")):
                    missing.difference_update(expand_wells(x.get("wells"), src.present))
            if missing:
                group = tuple(w for w in wells if w in missing)
                absent.setdefault(group, []).append({"field": key, "value": value})
        for group, values in absent.items():
            items.append({"form": "wells", "wells": list(group), "values": values})
    if (re.search(r"\b(?:use|read|from|take|follow)\b[^.;\n]{0,45}\blabels?\b", msg)
            and not any(x["form"] == "labels" for x in items) and
            (samples or re.search(r"\b(?:all|plate|samples?|every)\b", msg))):
        items.append({"form": "labels", "wells": samples})
    latest = E.Words([msg]).channel_roles(src.channels)
    if latest and re.search(r"\b(?:classification|reporter|scatter)\b", msg):
        items = [x for x in items if x.get("form") != "channels"]
        items.append({"form": "channels", "values": [{"field": k, "value": v} for k, v in latest.items()]})
    if src.concern:
        items = _scoped_items(items, src)
    pending = _waiting_wells(src.pending)
    for field, revised in src.revisions.items():
        # Split only the superseded fields away from the model's row.
        # A separate statement for another well must survive the correction.
        targets = {w for wells in revised.values() for w in wells}
        for item in list(items):
            if item.get("form") != "wells":
                continue
            ws = expand_wells(item.get("wells"), src.present)
            values = [v for v in item.get("values", []) if v["field"].strip().lower() == field]
            if not values or not targets.intersection(ws):
                continue
            item["values"] = [v for v in item.get("values", []) if v["field"].strip().lower() != field]
            item["why"] = ""
            if rest := [w for w in ws if w not in targets and field not in pending.get(w, {})]:
                items.append({"form": "wells", "wells": rest, "values": values})
        for value, wells in revised.items():
            wells.sort(key=_well_order)
            for well in wells:
                src.withdrawn.setdefault(well, {})[field] = value
            if value is None:
                continue
            items.append({"form": "wells", "wells": wells, "values": [{"field": field, "value": str(value)}]})
    return sorted(items, key=lambda x: {"labels": 0, "standards": 2}.get(x.get("form"), 1))


def check_entries(raw: list, src: Sources, levels_default: int = 8) -> tuple[list[dict], list[dict]]:
    """Checked entries (values, origins, missing fields, edits, the values they were prepared against) and
    questions for values that were not accepted."""
    entries, questions = [], list(src.words.ambiguities)
    for well, fields in src.withdrawn.items():
        for field, value in fields.items():
            if value is not None or (field == "dilution" and _open_dilution(src, [well])):
                continue
            choices = []
            old = src.concern.remove[well][field] if src.concern else None
            if field == "dilution":
                readings = set(src.words.dilutions())
                if src.concern and field in src.concern.explicit:
                    readings.update(n for _, n in _bare_numbers(src.latest))
                choices = [f"1:{_fmt(n)}" for n in sorted(readings) if not _same(n, old)]
            elif field == "matrix":
                choices = sorted(m for m in E._MATRICES if src.words.has_name(m) and not _same(m, old))
            questions.append({"form": "wells", "field": field, "wells": [well], "options": choices,
                              "text": f"Please check which {field} applies to {well}."})
    # A model may return one panel entry per bead. Validate them as one panel, before laying out standards.
    raw = [item for item in raw or [] if isinstance(item, dict)]
    panels = [x for x in raw if x.get("form") == "panel"]
    if panels:
        panel = dict(panels[0], beads=[b for x in panels for b in x.get("beads") or []],
                     values=[v for x in panels for v in x.get("values") or []])
        raw = [panel] + [x for x in raw if x.get("form") != "panel"]
    for item in raw:
        if not isinstance(item, dict):
            continue
        form = item.get("form")
        try:
            if form == "panel":
                e, q = _check_panel(item, src)
            elif form == "wells":
                e, q = _check_wells(item, src)
            elif form == "standards":
                levels = next((x["values"]["levels"] for x in entries if x["form"] == "panel"), None)
                e, q = _check_standards(item, src, levels or (src.panel.get("standards") or {}).get("levels")
                                        or levels_default)
            elif form == "channels":
                e, q = _check_channels(item, src)
            elif form == "session":
                e, q = _check_session(item, src)
            elif form == "labels":
                e, q = _check_labels(item, src)
            else:
                continue
        except Exception:  # noqa: BLE001 - an entry that cannot be read is left out
            continue
        if e and (not e.get("edits") or not engine_accepts(e["edits"])):
            e = None                           # an entry the program would refuse is never offered
        if e:
            e.setdefault("why", strip_claims(str(item.get("why") or "")))
            if e["form"] == "wells" and e["values"]["wells"] != expand_wells(item.get("wells"), src.present):
                e["why"] = ""  # The model explained a larger set of wells.
            e["against"], e["replaces"] = prepared_against(e, src.session)
            if e["form"] == "standards":
                # Keep the original values for any layout chosen in the same selector.
                from ..engine import plate
                for preset in plate.presets():
                    layout = plate.preset_wells(preset, e["levels"])
                    e["against"].update(current_values([{"type": "set_wells", "wells": layout}], src.session))
            # A repeated suggestion after a manual edit must not silently reset its baseline.
            proposed = proposed_values(e["edits"])
            for old in src.pending:
                was = proposed_values(old["edits"])
                for key, value in old["against"].items():
                    if key in e["against"] and (key == "panel:beads" or proposed.get(key) == was.get(key)):
                        e["against"][key] = value
            entries.append(e)
        questions.extend(q)
    if src.concern:
        for form, field, prompt in (("panel", "top", "the top concentration and unit"),
                                    ("standards", "preset", "the layout of the standards")):
            if form in src.concern.forms and not any(x.get("form") == form for x in entries + questions):
                questions.append({"form": form, "field": field, "options": [],
                                  "text": f"Please check {prompt}."})
    return entries, questions


def engine_accepts(edits: list[dict]) -> bool:
    """Whether the engine's own checks accept the edits of an entry (the panel and the plate map)."""
    from ..engine import panels as _panels
    from ..engine import plate as _plate
    try:
        for ed in edits:
            if ed.get("type") == "set_panel":
                _panels.validate(ed["panel"])
            elif ed.get("type") == "set_wells":
                for w, entry in (ed.get("wells") or {}).items():
                    if not WELL_ID.match(w):
                        return False
                    _plate.normalise_entry(dict(entry))
    except (ValueError, KeyError, TypeError):
        return False
    return True


# --------------------------------------------------------------------------------------------------------------
# Values an entry was prepared against, and conflicts at the time it is applied
# --------------------------------------------------------------------------------------------------------------
def panel_members(panel: dict) -> list:
    return sorted(b.get("id") or b.get("analyte") or "" for b in
                  (panel.get("beads") or []) + (panel.get("pending") or []))


def panel_fields(panel):
    """One inventory for display, corrections and stale-value detection, including explicit series."""
    st = panel.get("standards") or {}
    fields = {f"panel:{k}": v for k, v in panel.items() if k not in ("standards", "beads", "pending")}
    fields.update({"panel:levels": st.get("levels"), "panel:step": st.get("step"),
                   "panel:beads": panel_members(panel), "panel:top_confirmed": panel.get("top_confirmed")})
    for b in (panel.get("beads") or []) + (panel.get("pending") or []):
        key = b.get("id") or b.get("analyte")
        for k, v in b.items():
            fields[f"bead:{key}:{k}"] = v
    return fields


def current_values(edits: list[dict], session: dict) -> dict:
    """Baseline of every field the entry can replace, including removed panel members."""
    out = {}
    panel = session.get("panel") or {}
    wells = session.get("wells") or {}
    chans = session.get("channels") or {}
    meta = dict(session.get("meta") or {}, name=session.get("name"))
    for ed in edits or []:
        t = ed.get("type")
        if t == "set_panel":
            before = panel_fields(panel)
            after = panel_fields(ed["panel"])
            out.update({k: before.get(k) for k in dict.fromkeys([*before, *after])})
        elif t == "set_wells":
            for w, vals in (ed.get("wells") or {}).items():
                for k in vals or {}:
                    out[f"well:{w}:{k}"] = (wells.get(w) or {}).get(k)
        elif t in ("set_channels", "set_meta"):
            prefix, saved = ("channel", chans) if t == "set_channels" else ("meta", meta)
            out.update({f"{prefix}:{k}": saved.get(k) for k in ed if k != "type"})
    return out


def proposed_values(edits: list[dict]) -> dict:
    out = {}
    for ed in edits or []:
        t = ed.get("type")
        if t == "set_panel":
            out.update(panel_fields(ed["panel"]))
        elif t == "set_wells":
            for w, vals in (ed.get("wells") or {}).items():
                for k, v in (vals or {}).items():
                    out[f"well:{w}:{k}"] = v
        elif t in ("set_channels", "set_meta"):
            # Inventory the actual edit, including fields the model cannot propose.
            prefix = "channel" if t == "set_channels" else "meta"
            out.update({f"{prefix}:{k}": v for k, v in ed.items() if k != "type"})
    return out


def _place(key: str) -> dict:
    """A key as the page shows it: {"field", "well"?, "bead"?}."""
    kind, _, rest = key.partition(":")
    if kind == "well":
        well, _, field = rest.partition(":")
        return {"field": field, "well": well}
    if kind == "bead":
        bead, _, field = rest.partition(":")
        return {"field": field, "bead": bead}
    return {"field": rest, "form": {"panel": "panel", "channel": "channels", "meta": "session"}.get(kind, kind)}


def prepared_against(entry: dict, session: dict) -> tuple[dict, list[dict]]:
    """The values the entry was prepared against, and the fields whose value it replaces (old and new)."""
    now = current_values(entry.get("edits") or [], session)
    new = proposed_values(entry.get("edits") or [])
    return dict(now), replacements(now, new)


def replacements(now, new):
    replaces = []
    for key in dict.fromkeys([*new, *now]):
        value = new.get(key)
        old = now.get(key)
        if old != value:
            replaces.append(dict(_place(key), old=old, new=value))
    return replaces


def without_conflicts(entry: dict, session: dict) -> tuple[list[dict], list[dict]]:
    """The edits of an entry without the fields that the operator changed after it was prepared, and those
    conflicts (a field the operator set is never overwritten)."""
    against = entry.get("against") or {}
    now = current_values(entry.get("edits") or [], session)
    new = proposed_values(entry.get("edits") or [])
    conflicts = [dict(_place(k), entry=entry.get("id"), key=k, prepared_against=against.get(k), now=now.get(k),
                      proposed=new.get(k))
                 for k in now if now.get(k) != against.get(k)]
    bad = {c["key"] for c in conflicts}
    if not bad:
        return list(entry.get("edits") or []), []
    edits = []
    panel_now = session.get("panel") or {}
    for ed in entry.get("edits") or []:
        t = ed.get("type")
        if t == "set_wells":
            wells = {}
            for w, vals in (ed.get("wells") or {}).items():
                keep = {k: v for k, v in (vals or {}).items() if f"well:{w}:{k}" not in bad}
                if keep:
                    wells[w] = keep
            if wells:
                edits.append(dict(ed, wells=wells))
        elif t == "set_panel":
            if any(k.startswith(("panel:", "bead:")) and k != "panel:name" and not k.endswith(":top") for k in bad):
                # Units and identities determine the interpretation of every top. Keep this panel intact.
                continue
            p = json.loads(json.dumps(ed.get("panel") or {}))
            st_now = panel_now.get("standards") or {}
            for k in ("unit", "name"):
                if f"panel:{k}" in bad:
                    p[k] = panel_now.get(k)
            for k in ("levels", "step"):
                if f"panel:{k}" in bad:
                    p.setdefault("standards", {})[k] = st_now.get(k)
            have = {fold(key): b for b in (panel_now.get("beads") or []) + (panel_now.get("pending") or [])
                    for key in (b.get("id"), b.get("analyte")) if key}
            for b in p.get("beads") or []:
                key = b.get("id") or b.get("analyte")
                if f"bead:{key}:top" in bad:
                    if p.get("unit") != panel_now.get("unit"):
                        break  # A retained top cannot be reinterpreted in another unit.
                    p["top_confirmed"] = False
                    b["top"] = (have.get(fold(key)) or have.get(fold(b.get("analyte"))) or {}).get("top")
            else:
                edits.append({"type": "set_panel", "panel": p})
        elif t in ("set_channels", "set_meta"):
            prefix = "channel" if t == "set_channels" else "meta"
            keep = {k: v for k, v in ed.items() if k != "type" and f"{prefix}:{k}" not in bad}
            if keep:
                edits.append(dict(keep, type=t))
        else:
            edits.append(ed)
    return edits, conflicts


# --------------------------------------------------------------------------------------------------------------
# The panel
# --------------------------------------------------------------------------------------------------------------
def _fmt(v: float) -> str:
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.15g}"


def _for_wells(text, pos, wells, present):
    before = re.split(r"[;\n]|[,.](?!\d)", text[:pos])[-1]
    refs = [m[0].replace("through", "to") for m in _WELL_BLOCK.finditer(before)]
    return not refs or set(wells).issubset(expand_wells(refs, present))


def _number_checks(src, field, value, wells=()):
    for text, pos, number, raw in reversed(list(src.words.number_readings(field))):
        if _close(number, value) and _for_wells(text, pos, wells, src.present):
            return [f"{field} {raw} read as {_fmt(value)}"]
    return []


def _open_dilution(src, wells):
    """Keep one question attached to the unreadable factor, even if the model guessed a value."""
    if src.words.readings:
        for pos, reading in src.words.readings[-1].items():
            q = reading["question"]
            if (q and re.search(r"(?:1\s*[:/]|dilut\w*(?:\s+by)?)\s*$", src.latest[:pos])
                    and _for_wells(src.latest, pos, wells, src.present)):
                q.update(form="wells", field="dilution", wells=wells)
                return True
    return False


def _unit_name(key: str | None) -> str:
    return E.UNIT_NAMES.get(key or "pg/ml", "pg/mL")


def _said_top(src: Sources, top_text: str, panel_unit: str, pair=None, attributed=()) -> tuple[float, dict] | None:
    """A top concentration the model wrote, held against the operator's words: (value in pg/mL, the said
    concentration it rests on), or None. A short answer to a top question already includes the asked unit."""
    text = E.words_to_digits(str(top_text or "")).strip()
    m = E._DIGITS.match(text)
    # Model output may echo a localised quantity. Only the operator's
    # unambiguous numeric evidence below can authorise its use.
    n = _number(m[0], src) if m else None
    if n is None or n <= 0:
        return None
    suffix = text[m.end():].strip()
    mu = E.unit_key(suffix)
    if suffix and not mu:
        return None
    target = n * E.UNIT_FACTORS[mu] if mu else None
    pu = E.unit_key(panel_unit) or "pg/ml"
    if pair:
        # A named pair wins over the same digits with another analyte's unit.
        v, u = pair["value"], pair["unit"]
        if v is None:
            return None
        pg = v * E.UNIT_FACTORS[u or pu]
        if _close(v, n) or _close(pg, target if target is not None else n * E.UNIT_FACTORS[pu]):
            return pg, pair
        return None
    concs = [c for c in reversed(src.words.concentrations())
             if (c["message"], c["pos"]) not in attributed]
    if len(concs) > 1:
        return None
    for c in concs:
        if c["unit"] and _close(c["value"] * E.UNIT_FACTORS[c["unit"]], target if target is not None else n * E.UNIT_FACTORS[pu]):
            return c["value"] * E.UNIT_FACTORS[c["unit"]], c
    for c in concs:                       # the model kept the number but lost or changed the unit
        if c["unit"] and _close(c["value"], n):
            return c["value"] * E.UNIT_FACTORS[c["unit"]], c
    return None


def _check_panel(item: dict, src: Sources) -> tuple[dict | None, list]:
    vals = _pairs(item.get("values"))
    cur = src.panel or {}
    st = cur.get("standards") or {}
    origins, questions, missing_fields, notes = {}, [], [], []
    # ---- unit of the whole panel: only when the operator says it as the panel's unit (or it stands in the form)
    unit = cur.get("unit") or USUAL["unit"]
    prior = src.previous.get("origins", {})
    origins["unit"] = prior.get("unit", "in the form" if cur.get("unit") else "usual value")
    if vals.get("unit"):
        u = E.unit_key(vals["unit"])
        if u and (src.words.says_panel_unit(vals["unit"]) or any(E.unit_key(x) == u
                                                                   for x in src.form.panel_field("unit"))):
            unit = _unit_name(u)
            origins["unit"] = "you said" if src.words.says_panel_unit(unit) else "in the form"
        elif u and u != E.unit_key(unit) and not any(c["unit"] == u for c in src.words.concentrations()):
            questions.append({"form": "panel", "field": "unit", "options": [_unit_name(u), unit],
                              "text": f"Is {_unit_name(u)} the unit of the whole panel? The standards and all "
                                      f"results of a panel share one unit."})
    # ---- the series of standards
    series = {k: st.get(k, USUAL[k]) for k in ("levels", "step")}
    for k in ("levels", "step"):
        origins[k] = prior.get(k, "in the form" if k in st else "usual value")
        if vals.get(k):
            n = _number(vals[k].removeprefix("1:") if k == "step" else vals[k], src)
            statements = sorted(src.words._field_matches(k))
            if statements:
                n = statements[-1][2]
            if not n or not ((k == "levels" and 3 <= n <= 16 and n == int(n)) or (k == "step" and 2 <= n <= 20)):
                continue
            if any(_close(n, x) for x in src.words.numbers_for(k)) or \
                    any(_same(n, x) for x in src.form.panel_field(k)):
                series[k] = int(n) if k == "levels" else n
                origins[k] = "you said" if n in src.words.numbers_for(k) else "in the form"
            elif _close(n, USUAL[k]) and k not in st:
                series[k], origins[k] = (int(n) if k == "levels" else n), "usual value"
    # ---- beads: the panel as it stands, with the model's beads merged in by code or analyte
    beads = [{"id": b.get("id") or "", "analyte": b.get("analyte") or "",
              "pg": (float(b["top"]) * E.UNIT_FACTORS[E.unit_key(cur.get("unit")) or "pg/ml"]) if b.get("top") else None}
             for b in (cur.get("beads") or []) + (cur.get("pending") or [])]
    touched, unsure = [], []
    for b in beads:
        key = b["id"] or b["analyte"]
        for field in ("id", "analyte", "top"):
            if b["pg" if field == "top" else field]:
                tag = f"{key}.{field}"
                origins[tag] = prior.get(tag, "in the form")
        if any(x.startswith((b["analyte"] or key) + ": ") and x.endswith("?")
               for x in src.previous.get("check_items", [])):
            unsure.append(b)
    all_names = {b.get("analyte") for b in beads + (item.get("beads") or []) if b.get("analyte")}
    named = {a for a in library_analytes().values() if src.words.has_name(a)}
    pairs, codes, attributed = src.words.panel_pairs(all_names | named)
    latest = E.Words(src.words.messages[-1:])
    latest_tops = {name: c for name, c in pairs.items() if c["message"] == len(src.words.messages) - 1}
    measures = latest.concentrations()
    readings, mismatched = {}, set()
    for name, c in latest_tops.items():
        if c.get("question"):
            analyte = next(a for a in all_names | named if E.norm(a) == name)
            c["question"].update(form="panel", field="top", analyte=analyte)
            if c["unit"]:
                c["question"]["unit"] = _unit_name(c["unit"])
            c["question"]["text"] = f"For {analyte}, " + c["question"]["text"][0].lower() + c["question"]["text"][1:]
    changing_name = bool(cur and re.search(r"\b(?:rename|name|call)\s+(?:(?:the|this|my)\s+)?(?:panel|kit|mix)\b", src.latest))
    if changing_name:
        # A model may echo an earlier library choice or the empty form's defaults.
        # No quantity from history authorises changing a field during a rename.
        unit = cur["unit"] if cur.get("unit") and not latest.says_panel_unit(unit) else unit
        for k in ("step", "levels"):
            if k in st and not latest.numbers_for(k):
                series[k] = st[k]
    for b in item.get("beads") or []:
        bid = str(b.get("id") or "").strip().upper()
        analyte = str(b.get("analyte") or "").strip()
        top_text = str(b.get("top") or "").strip()
        if changing_name and not (analyte and latest.has_name(analyte)):
            continue
        expected_code = codes.get(E.norm(analyte))
        if not bid and expected_code:
            bid = expected_code
        if bid and expected_code and bid != expected_code:
            questions.append({"form": "panel", "field": "id", "analyte": analyte,
                              "text": f"Which bead code carries {analyte}?", "options": [expected_code]})
            bid = ""
        known = next((x for x in beads if analyte and fold(x["analyte"]) == fold(analyte)), None)
        by_code = next((x for x in beads if bid and x["id"] == bid), None)
        if known and by_code and by_code is not known:
            questions.append({"form": "panel", "field": "id", "analyte": analyte,
                              "text": f"Which bead code carries {analyte}?", "options": []})
            continue
        known = known or by_code
        draft = src.form.draft_bead(analyte or bid) or {}
        if (analyte and draft.get("analyte") and fold(draft["analyte"]) != fold(analyte)) or (
                bid and draft.get("id") and bid != draft["id"]):
            draft = {}
        # analyte: a whole name in the operator's words, or the analyte already in the form
        if analyte:
            if src.words.has_name(analyte) and not src.words.only_person_name(analyte):
                origin_a = "you said"
            elif (known and fold(known["analyte"]) == fold(analyte)) or draft.get("analyte") == analyte:
                origin_a = "in the form"
            elif src.words.said_form(analyte) and not src.words.only_person_name(src.words.said_form(analyte)):
                analyte, origin_a = src.words.said_form(analyte), "you said"
            else:
                questions.append({"form": "panel", "field": "analyte",
                                  "text": f"Which analyte is on bead {bid}?" if bid else
                                  "Which analyte does the kit measure?", "options": []})
                continue
        else:
            origin_a = None
        # code: a code as a code in the operator's words, the one code the files show, or the code in the form
        code = ""
        if bid:
            if BEAD_ID.match(bid) and src.words.has_code(bid):
                code, origins[f"{bid}.id"] = bid, "you said"
            elif BEAD_ID.match(bid) and bid in src.file_codes:
                code, origins[f"{bid}.id"] = bid, "from the files"
            elif BEAD_ID.fullmatch(bid) and ((known and known["id"] == bid) or draft.get("id") == bid):
                code = bid
            else:
                questions.append({"form": "panel", "field": "id", "analyte": analyte,
                                  "text": f"Which bead code carries {analyte or 'this analyte'}? It is in the "
                                          "manual or on the certificate of the kit.",
                                  "options": sorted(src.file_candidates - src.file_codes)[:4]})
        if not analyte and not code:
            continue
        target = known
        if target is None:
            target = {"id": code, "analyte": analyte, "pg": None}
            beads.append(target)
        else:
            target["id"] = code or target["id"]
            target["analyte"] = analyte or target["analyte"]
        key = target["id"] or target["analyte"]
        if origin_a:
            origins[f"{key}.analyte"] = origin_a
        if code and f"{code}.id" not in origins:
            origins[f"{code}.id"] = "in the form"
        # A top needs a concentration with its unit.
        name = E.norm(target["analyte"])
        pair = pairs.get(name)
        direct = latest_tops.get(name)
        if src.concern and key in src.concern.tops:
            direct = _replacement_top(src, key, direct, measures, unit)
            target["pg"] = None
            origins.pop(f"{key}.top", None)
            if target in unsure:
                unsure.remove(target)
            if direct:
                target["pg"] = direct["value"] * E.UNIT_FACTORS[direct["unit"] or E.unit_key(unit) or "pg/ml"]
                origins[f"{key}.top"] = "you said"
                readings[name] = direct
                if not direct["unit"]:
                    unsure.append(target)
            elif not (pair and pair.get("question")):
                questions.append({"form": "panel", "field": "top", "analyte": target["analyte"],
                                  "text": f"Please check the top concentration and unit for {target['analyte'] or key}.",
                                  "options": [f"{_fmt(m['value'])} {_unit_name(m['unit'])}" for m in measures
                                              if m.get("value") and m["unit"]]})
            touched.append(target)
            continue
        if pair and (pair.get("ambiguous") or (pair["value"] is not None and pair["value"] <= 0)):
            target["pg"] = None
            origins.pop(f"{key}.top", None)
            questions.append({"form": "panel", "field": "top", "analyte": target["analyte"],
                              "text": f"Which top concentration applies to {target['analyte']}?", "options": []})
            touched.append(target)
            continue
        if direct and direct.get("question"):
            target["pg"] = None
            origins.pop(f"{key}.top", None)
            # Leave this field alone even if the model guesses an earlier top or another bead's value.
            touched.append(target)
            continue
        if src.previous and not measures:
            top_text = ""
        if len(all_names) == 1 and len(measures) == 1 and not any(latest.has_name(n) for n in all_names | named):
            pair = direct = measures[0]
        if direct and (not direct["unit"] or direct["value"] <= 0):
            direct = None
        if top_text or direct:
            if direct:
                if top_text and not _said_top(src, top_text, unit, direct):
                    mismatched.add(name)
                got = direct["value"] * E.UNIT_FACTORS[direct["unit"]], direct
            else:
                got = _said_top(src, top_text, unit, pair, attributed)
            if got and not math.isfinite(got[0]):
                got = None
            if got:
                if target in unsure:
                    unsure.remove(target)
                target["pg"] = got[0]
                origins[f"{key}.top"] = "you said"
                said = got[1]
                readings[name] = said
                if said["unit"] is None:
                    unsure.append(target)
                elif not said.get("raw") and E.unit_key(unit) != said["unit"]:
                    notes.append(f"{target['analyte'] or key}: {_fmt(said['value'])} {_unit_name(said['unit'])} "
                                 f"entered as {_fmt(got[0] / E.UNIT_FACTORS[E.unit_key(unit) or 'pg/ml'])} {unit}")
            else:
                n_m = _number(re.sub(r"[^\d.,' ]+$", "", top_text).strip())
                same = bool(known is not None and known.get("pg") and n_m and
                            _close(known["pg"] / E.UNIT_FACTORS[E.unit_key(unit) or "pg/ml"], n_m))
                draft_top = _number(str(draft.get("top") or ""))
                if not pair and draft_top and n_m and _close(n_m, draft_top):
                    draft_unit = (src.form.draft.get("panel") or {}).get("unit") or unit
                    if E.unit_key(draft_unit):
                        target["pg"] = draft_top * E.UNIT_FACTORS[E.unit_key(draft_unit)]
                        origins[f"{key}.top"] = "in the form"
                        same = True
                if not same:                    # a value the operator did not give is asked for, not filled in
                    questions.append({"form": "panel", "field": "top", "analyte": target["analyte"],
                                      "text": f"What is the top concentration of {target['analyte'] or key} on the "
                                              "certificate of this lot, with its unit?", "options": []})
        touched.append(target)
    # ---- a panel of the library that the operator named: its codes, analytes and series; said tops stay
    lib = None if src.concern and src.concern.tops else _named_panel_for(item, vals, src)
    if lib is not None:
        said_tops = {}
        for t in beads:
            if t.get("pg") and origins.get(f"{t['id'] or t['analyte']}.top") == "you said":
                said_tops[fold(t["analyte"] or t["id"])] = t["pg"]
        unsure_names = {fold(t["analyte"]) for t in unsure}
        origins = {k: v for k, v in origins.items() if not re.search(r"\.(id|analyte|top)$", k)}
        questions = [q for q in questions if q.get("field") not in ("id", "analyte", "top", "unit")]
        lst = lib.get("standards") or {}
        unit = lib.get("unit") or unit
        series = {"levels": lst.get("levels", 8), "step": lst.get("step", 4)}
        origins.update({"unit": "from the library", "levels": "from the library", "step": "from the library"})
        beads, touched, unsure, unconfirmed = [], [], [], False
        for b in lib.get("beads") or []:
            pg = said_tops.get(fold(b.get("analyte"))) or said_tops.get(fold(b.get("id")))
            entry = {"id": b.get("id"), "analyte": b.get("analyte"), "pg": pg}
            for k in ("id", "analyte"):
                origins[f"{b.get('id')}.{k}"] = "from the library"
            if pg is not None:
                origins[f"{b.get('id')}.top"] = "you said"
                touched.append(entry)
                if fold(b.get("analyte")) in unsure_names:
                    unsure.append(entry)
            elif b.get("top"):
                entry["pg"] = float(b["top"]) * E.UNIT_FACTORS[E.unit_key(unit) or "pg/ml"]
                origins[f"{b.get('id')}.top"] = "from the library"
                unconfirmed = unconfirmed or not lib.get("top_confirmed")
            beads.append(entry)
        if unconfirmed:
            missing_fields.append("tops checked against the certificate of the lot (library values filled in)")
        name, origins["name"] = lib.get("name"), "from the library"
    else:
        name = cur.get("name") or ""
        origins["name"] = prior.get("name", "in the form" if name else "usual value")
        if vals.get("name"):
            lib_names = {fold(p.get("name")) for p in src.library}
            if (usable_text(vals["name"]) and fold(vals["name"]) not in lib_names and any(
                    re.search(r"\b(?:panel|kit|mix)\b", cl) and E.Words([cl]).has_name(vals["name"])
                    and not E.well_role(cl, "name", vals["name"]) for cl in E.clauses(src.latest))):
                name = vals["name"][:80]
                origins["name"] = "you said" if src.words.has_name(vals["name"]) else "usual value"
    if not touched and lib is None and not any(origins.get(k) == "you said" and vals.get(k) for k in PANEL_FIELDS):
        return None, questions
    factor = E.UNIT_FACTORS[E.unit_key(unit) or "pg/ml"]
    if cur.get("unit") and unit != cur["unit"] and any(b["pg"] for b in beads):
        notes.append(f"panel concentrations converted from {cur['unit']} to {unit}")
    # Overlay validated edits on the imported records. Explicit levels are
    # authoritative in the engine, so a new top must also update the last level.
    base = lib if lib is not None else cur
    ratio = E.UNIT_FACTORS[E.unit_key(base.get("unit")) or "pg/ml"] / factor
    original = {b.get("id") or b["analyte"]: b for b in (base.get("beads") or []) + (base.get("pending") or [])}
    out_beads, records = [], []
    for b in beads:
        old = original.get(b["id"] or b["analyte"], {})
        top = b["pg"] / factor if b["pg"] else None
        if old.get("top") and top and _close(top, old["top"] * ratio):
            top = old["top"] * ratio
        row = {"id": b["id"], "analyte": b["analyte"], "top": top}
        if old.get("concentrations"):
            row["concentrations"] = [x * ratio for x in old["concentrations"][:-1]] + [top]
        out_beads.append(row)
        record = {**old, **row}
        if b["id"]:
            record.setdefault("size", b["id"][:1])
            record["analyte"] = b["analyte"] or b["id"]
        else:
            record.pop("id", None)
        records.append(record)
    for b in out_beads:
        if b["top"] is None:
            missing_fields.append(f"top of {b['analyte'] or b['id']}")
        if not b["id"]:
            missing_fields.append(f"bead code of {b['analyte']}")
    if not name:
        names = [b["analyte"] for b in out_beads if b["analyte"]]
        name = (names[0] + " single-analyte kit") if len(names) == 1 else (
            "Custom panel of " + ", ".join(names) if names else "Panel")
        origins["name"] = "usual value"
    out = {"name": name, "unit": unit, "levels": series["levels"], "step": series["step"], "beads": out_beads}
    entry = {"form": "panel", "values": out, "origins": origins, "missing": missing_fields, "notes": notes,
             "edits": None}
    for b in out_beads:
        key = b["id"] or b["analyte"]
        pair = pairs.get(E.norm(b["analyte"]))
        if (pair and pair["value"] is not None and b["top"] is not None and
                _close(b["top"] * factor, pair["value"] * E.UNIT_FACTORS[pair["unit"] or E.unit_key(unit) or "pg/ml"])):
            readings.setdefault(E.norm(b["analyte"]), pair)
            origins[f"{key}.top"] = "you said"
    # Several concentrations in the conversation, and numbers said without a unit: shown again to be checked
    said_conc = [b for b in out_beads if b["top"] is not None and
                 origins.get(f"{b['id'] or b['analyte']}.top") == "you said"]
    items = []
    for b in said_conc:
        said = readings.get(E.norm(b["analyte"])) or {}
        inferred = any(fold(u["analyte"]) == fold(b["analyte"]) for u in unsure)
        label = b["analyte"] or b["id"]
        key = b["id"] or b["analyte"]
        value = f"{_fmt(b['top'])} {unit}" + ("?" if inferred else "")
        if not said and ratio == 1 and key in original and original[key].get("top") == b["top"]:
            prior_check = next((x for x in src.previous.get("check_items", [])
                                if x.startswith(label + ": ") and " read as " in x), None)
            if prior_check:
                items.append(prior_check)
                continue
        if said.get("raw"):
            given = " " + _unit_name(said["unit"]) if said["unit"] else ""
            read = (f"{_fmt(said['value'])}{given} = " if given and said["unit"] != E.unit_key(unit) else "")
            value = f"{said['raw']}{given} read as {read}{value}"
        if said.get("raw") or len(said_conc) > 1 or inferred or E.norm(b["analyte"]) in mismatched:
            items.append(f"{label}: {value}")
    for field in ("step", "levels"):
        if origins[field] == "you said":
            items.extend(_number_checks(src, field, series[field]))
    unsupported = [q for q in questions if q.get("field") == "top"]
    for q in unsupported:
        items.append(q["text"])
    if items:
        entry["check"], entry["check_items"] = "please check", items
    if out_beads:
        panel = {k: v for k, v in base.items() if k not in ("beads", "pending")}
        panel.update(name=name, unit=unit, standards=series, beads=records)
        unchanged = (lib is None and panel_members(panel) == panel_members(cur) and all(
            b.get("analyte") == original.get(b.get("id") or b["analyte"], {}).get("analyte") and
            b.get("top") == (original[b.get("id") or b["analyte"]].get("top") or 0) * ratio
            for b in records))
        panel["top_confirmed"] = out["top_confirmed"] = bool(unchanged and cur.get("top_confirmed") and not unsupported and not latest.ambiguities)
        entry["edits"] = [{"type": "set_panel", "panel": panel}]
        confirmed = re.search(r"\b(?:confirmed|checked|verified|matches|match|i confirm|we confirm)\b", src.latest)
        pending = re.search(r"\b(?:not|no|never|unconfirmed|still|need|pending|yet|please|will|must|should|might|"
                            r"could|would|before|until|whether|if|old|previous|to be|awaiting|without|cannot|unable|unverified|[a-z]+n['’]t)\b|\?", src.latest)
        certificate = re.search(r"\b(?:certificate|lot|coa)\b", src.latest)
        # A statement about another value, or about verifying an unrelated
        # field, is not an attestation of the proposed concentrations.
        unrelated = re.search(r"\b(?:confirmed|checked|verified|i confirm|we confirm)\s+(?:(?:a|the|my|our)\s+)?"
                              r"(?:operator|name|matrix|layout|dilution|serial|channel|other|previous|different|old)\b",
                              src.latest)
        # A panel-wide flag is justified only when every exact name/value/unit
        # was verified in this turn. A stale value or a rejected proposal cannot qualify.
        def verified(b):
            pair = latest_tops.get(E.norm(b["analyte"]))
            return (b["id"] and b["top"] and pair and pair["unit"] and pair["value"] is not None and
                    _close(b["top"] * factor, pair["value"] * E.UNIT_FACTORS[pair["unit"]]))
        if (confirmed and certificate and not pending and not questions and not unsure and not unrelated
                and len(measures) == len(out_beads) and not latest.ambiguities
                and all(verified(b) for b in out_beads)):
            entry["edits"][0]["panel"]["top_confirmed"] = out["top_confirmed"] = True
            origins["top_confirmed"] = "you said"
    return entry, questions


ROWS = "ABCDEFGH"


def compact_wells(wells: list[str]) -> str:
    """Wells in few words: whole columns as "columns 3-6", the rest by name."""
    ws = set(wells or [])
    full = [c for c in range(1, 13) if all(f"{r}{c}" in ws for r in ROWS)]
    parts, run = [], []
    for c in full + [None]:
        if c is not None and (not run or c == run[-1] + 1):
            run.append(c)
            continue
        if run:
            parts.append(f"column {run[0]}" if len(run) == 1 else f"columns {run[0]}-{run[-1]}")
        run = [c] if c is not None else []
    rest = [w for w in sorted(ws, key=_well_order) if not w[1:].isdigit() or int(w[1:]) not in full]
    if rest:
        parts.append(" ".join(rest[:24]) + (f" and {len(rest) - 24} more" if len(rest) > 24 else ""))
    return ", ".join(parts)


def expand_wells(items: list, present: set | None = None) -> list[str]:
    """Wells from names and blocks: "A1", "A3:H6" or "A3-H6" (a rectangle), "columns 3-6", "column 7",
    "rows A-B", "row H". Only wells with a file are kept when the plate's wells are known."""
    out = []

    def add(w):
        if w not in out and (not present or w in present):
            out.append(w)
    for raw in items or []:
        t = str(raw).strip().upper().replace("–", "-").replace(" TO ", "-")
        m = re.match(r"^(?:COL(?:UMN)?S?)\s*(\d{1,2})(?:\s*-\s*(\d{1,2}))?$", t)
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            for c in range(min(a, b), max(a, b) + 1):
                for r in ROWS:
                    if 1 <= c <= 12:
                        add(f"{r}{c}")
            continue
        m = re.match(r"^(?:ROWS?)\s*([A-H])(?:\s*-\s*([A-H]))?$", t)
        if m:
            a, b = ROWS.index(m.group(1)), ROWS.index(m.group(2) or m.group(1))
            for r in ROWS[min(a, b):max(a, b) + 1]:
                for c in range(1, 13):
                    add(f"{r}{c}")
            continue
        m = re.match(r"^([A-H])(\d{1,2})\s*[:-]\s*([A-H])(\d{1,2})$", t)
        if m:
            r1, r2 = sorted((ROWS.index(m.group(1)), ROWS.index(m.group(3))))
            c1, c2 = sorted((int(m.group(2)), int(m.group(4))))
            for c in range(c1, min(c2, 12) + 1):
                for r in ROWS[r1:r2 + 1]:
                    add(f"{r}{c}")
            continue
        if WELL_ID.match(t):
            add(t)
    return out


def _named_panel_for(item: dict, vals: dict, src: Sources) -> dict | None:
    """The library panel an entry stands for: one the conversation names, matching the entry's name if it has one,
    and only while no panel of another name is chosen."""
    if not src.named or not named_panels(src.latest) or re.search(r"\brename\b", src.latest):
        return None
    cur = (src.panel or {}).get("name")
    name = vals.get("name") or ""
    exact = [p for p in src.named if name and fold(name) == fold(p.get("name"))]
    for p in exact + [p for p in src.named if p not in exact]:
        keys = _panel_keys(p.get("name"))
        if name and not any(k in fold(name) for k in keys) and fold(name) != fold(p.get("name")):
            continue
        if cur and fold(cur) != fold(p.get("name")):
            continue
        return p
    return None


# --------------------------------------------------------------------------------------------------------------
# The plate map
# --------------------------------------------------------------------------------------------------------------
TYPE_WORDS = {"sample": r"sample|serum|plasma|supernatant|donor|patient|subject|mouse|mice|lysate|fluid|specimen",
              "standard": r"standard|\bstd\b|calibrat", "control": r"control|\bqc\b",
              "blank": r"blank|buffer only|background", "empty": r"empty|unused|nothing|no sample"}


def _type_origin(t: str, wells: list[str], src: Sources) -> str | None:
    """Where a well type comes from: the scientist's words, the form, or the importer's reading of the labels."""
    if _assigned(src, wells, lambda clause: re.search(TYPE_WORDS[t], clause, re.I), field="type"):
        return "you said"
    if all(any(_same(t, v) for v in src.form.well_field(w, "type")) for w in wells):
        return "in the form"
    if src.suggested_value(wells, "type") == t:
        return "from the files"
    return None


_WELL_BLOCK = re.compile(r"\b(?:[a-h](?:1[0-2]|[1-9])(?:\s*(?:to|[-–:])\s*[a-h](?:1[0-2]|[1-9]))?"
                         r"|(?:col(?:umn)?s?\s*\d{1,2}|rows?\s*[a-h])(?:\s*(?:through|to|[-–])\s*(?:\d{1,2}|[a-h]))?)\b")


def _well_clauses(text):
    """Keep lists of wells together while separating distinct assignments."""
    blocks = list(_WELL_BLOCK.finditer(text))
    for left, right in reversed(list(zip(blocks, blocks[1:]))):
        if re.fullmatch(r"\s*(?:,|,?\s*and)\s*", text[left.end():right.start()]):
            text = text[:left.end()] + " " + text[right.start():]
    return E.clauses(text)


def _waiting_wells(pending):
    waiting = {}
    for entry in pending:
        for edit in entry["edits"]:
            if edit["type"] == "set_wells":
                for w, fields in edit["wells"].items():
                    waiting.setdefault(w, {}).update(fields)
    return waiting


def question_wells(question: dict, session: dict) -> list[str]:
    """Explicit positions for navigation and replies that supply a value."""
    present = {r["well"] for r in (session.get("source") or {}).get("files", []) if r.get("well")}
    text = E.norm(question["text"])
    refs = question.get("wells") or [m[0].replace("through", "to") for m in _WELL_BLOCK.finditer(text)]
    return expand_wells(refs, present)


RESTATE = "Please state the value and list the wells it applies to."


def checked_confirmation(question, src):
    """Compose one question from one complete, checked target. Never parse its prose."""
    from ..engine import plate
    field, wells, raw = question["field"], question["wells"], question["value"]
    if (field not in WELL_FIELDS or not raw.strip() or not wells or
            any(not WELL_ID.fullmatch(w) for w in wells) or expand_wells(wells, src.present) != wells):
        return None
    candidate = {"form": "wells", "wells": wells, "values": [{"field": field, "value": raw}]}
    entries, asked = check_entries([candidate], src)
    if asked or len(entries) != 1:
        return None
    # Reject a narrowed set, an inferred extra field or a corrected model value.
    try:
        value = plate.normalise_entry({field: raw})[field]
    except (ValueError, TypeError):
        return None
    entry, = entries
    if field == "replicate":
        value = _number(raw, src)
    if entry["form"] != "wells" or entry["values"] != {"wells": wells, field: value}:
        return None
    value = entry["values"][field]
    label = {"name": "sample name", "set": "calibration set"}.get(field, field)
    shown = f"1:{str(value).removesuffix('.0')}" if field == "dilution" else str(value)
    text = f"Set {label} {shown} for wells {', '.join(wells)}?"
    return {"text": text, "form": "wells", "field": field, "wells": wells, "value": value,
            "options": ["Yes", "No"]}, entry


def question_reply(q: dict, message: str, session: dict, pending: list):
    """Only a reply supplying a value can make a candidate from question context."""
    if only_agrees(message):
        return None
    field = q.get("field")
    text = q["text"]
    reply = message.strip().rstrip(".!").strip()
    if q.get("form") == "panel" and field == "top":
        name = q.get("analyte")
        if not name:
            names = [b["analyte"] for e in pending if e["form"] == "panel"
                     for b in e["values"].get("beads", []) if b.get("analyte")]
            if not names:
                panel = session.get("panel") or {}
                names = [b["analyte"] for b in panel.get("beads", []) + panel.get("pending", []) if b.get("analyte")]
            mentioned = [a for a in names if E.Words([text]).has_name(a)]
            if len(mentioned or names) != 1:
                return None
            name = (mentioned or names)[0]
        if not re.fullmatch(r"[\d.]+\s*(?:[fpnumµμ]g\s*(?:/|per)\s*ml)?", E.norm(reply), re.I):
            return None
        if not re.search("[a-z]", E.norm(reply), re.I):
            panel = next((e["values"] for e in pending if e["form"] == "panel"), session.get("panel") or {})
            reply += " " + (q.get("unit") or panel.get("unit") or USUAL["unit"])
        return f"{name} top {reply}", {"form": "panel", "beads": [{"analyte": name, "top": reply}]}
    if field == "preset" and q.get("form") == "standards":
        presets = E.preset_from_words(E.norm(reply)) or set()
        if len(presets) == 1 and presets.issubset(q.get("options") or presets):
            return reply, {"form": "standards", "preset": presets.pop()}
    if q.get("form") != "wells":
        return None
    wells = question_wells(q, session)
    if not wells:
        return None
    if field == "matrix":
        value = re.sub(r"^(?:(?:yes|no)[, ]+)?(?:(?:it|the matrix) (?:is|was) )?", "", reply, flags=re.I)
        if E.norm(value) not in E._MATRICES:
            return None
        assertion = f"matrix is {value}"
    elif field == "dilution":
        match = re.fullmatch(r"(?:1\s*(?::|/|in|to)\s*)?([\d.,]+)(?:x|-fold| \(undiluted\))?", reply, re.I)
        if not match:
            return None
        value = match[1]
        assertion = f"diluted 1:{value}"
    elif field in ("group", "sample", "type", "set") and reply in q.get("options", []):
        field = "name" if field == "sample" else field
        value = reply
        assertion = f"{'sample' if field == 'name' else field} is {value}"
    else:
        return None
    return assertion, {"form": "wells", "wells": wells, "values": [{"field": field, "value": value}]}


def _well_refs(clause, present):
    refs = [m[0].replace("through", "to") for m in _WELL_BLOCK.finditer(clause)
            if not re.search(r"\b(?:bead|code|level|standard)\s*$", clause[:m.start()])]
    return set(expand_wells(refs, present))


def _dilution_statements(src, waiting):
    """Keep the last positive assertion and its exact reading for each addressed well.

    A correction can refer back to the preceding block. A description of a
    different specimen cannot. A choice between factors proves neither.
    """
    facts = {}
    previous = set()
    matrices = {w: row.get("matrix") for w, row in (src.session.get("wells") or {}).items()}
    matrices.update({w: row["matrix"] for w, row in waiting.items() if "matrix" in row})
    for turn, text in enumerate(src.words.norm):
        if is_question_only(text):
            continue
        scope = set()
        cursor = 0
        for clause in _well_clauses(text):
            named = _well_refs(clause, src.present)
            if named:
                scope = named
                matrix = _matrix_in(clause)
                if matrix:
                    matrices.update(dict.fromkeys(scope, matrix))
            elif re.search(r"\b(?:controls?|standards?|blanks?)\b", clause):
                scope = set()
            # Clauses are already canonical. Re-tokenizing them as isolated
            # messages would lose their decimal convention.
            words = E.Words([])
            words.norm = [clause]
            matches = sorted(words._dilution_matches(), key=lambda m: m[1])
            unreadable = re.search(r"(?:1\s*[:/]|dilut\w*(?:\s+by)?)\s*unresolved\b", clause)
            if not matches and not unreadable and not ("dilut" in clause and E.ALTERNATIVE.search(clause)):
                continue
            local = []
            for _, pos, value in matches:
                if value <= 0 or (pos >= 0 and E.rejected(clause[:pos])):
                    continue
                local.append((pos, value))
            if not scope and re.search(r"\b(?:controls?|standards?|blanks?|series|step)\b", clause):
                continue
            if not scope:
                # A restatement can omit the wells and every word of correction.
                # A named subset takes precedence over the last block, even if
                # the operator discussed another matrix more recently.
                targets = {w for w in waiting if "dilution" in waiting[w]}
                matrix = _matrix_in(clause)
                if matrix and re.search(r"\b" + matrix + r" (?:wells?|samples?)\b", clause):
                    known = targets or previous
                    scope = {w for w in known if _same(matrices.get(w), matrix)}
                    if not scope and any(matrices.get(w) for w in known):
                        continue
                elif re.search(r"\b(?:both|all)\b", clause):
                    scope = targets
                scope = scope or previous or targets
            pos, value = local[-1] if local and not unreadable else (-1, None)
            if E.ALTERNATIVE.search(clause) or (len(set(v for _, v in local)) > 1 and not E.CORRECTION.search(clause)):
                value = None
            # _well_clauses removes list punctuation. Locate the number
            # itself in the untouched text, not by the new clause length.
            at = text.find(clause[pos:], cursor) if pos >= 0 else -1
            if at >= 0:
                cursor = at + 1
            raw = src.words.readings[turn].get(at, {}).get("raw")
            for w in scope or {None}:
                # "1:2, not 1:16" affirms 1:2. A later retraction alone leaves the field open.
                if not local and w in facts and facts[w][3] == turn and matches and all(
                        E.rejected(clause[:m[1]]) for m in matches):
                    continue
                correction = (w in facts or bool(E.CORRECTION.search(text)) or len(matches) > 1
                              or bool(re.search(r"\b(?:not|rather than)\s+1\s*[:/]", text)))
                facts[w] = (value, raw, correction, turn)
            previous = scope
    return facts


def _matrix_in(clause):
    """Return the asserted matrix, an open choice, or no matrix statement."""
    if not any(m in clause for m in E._MATRICES):
        return ""
    if re.search(r"\b(?:replace|change|switch)\b", clause):
        clause = re.split(r"\b(?:with|to)\b", clause)[-1].strip()
    clause = re.split(r"\b(?:instead of|rather than)\b", clause)[0]
    matches = [m for m in E._MATRICES if E.well_role(clause, "matrix", m)]
    if not matches:
        return ""
    longest = max(matches, key=len)
    if all(m in longest for m in matches) and not E.ALTERNATIVE.search(clause):
        return longest
    return None


def _spelling(token, message):
    """Recover the operator's spelling, including words normalised as Greek letters."""
    raw = re.search(r"(?<![\w-])" + re.escape(token) + r"(?![\w-])", message, re.I)
    if raw:
        return raw[0]
    return next((m[0] for m in re.finditer(r"[\w-]+", message) if E.norm(m[0]) == token), None)


def _stated_fields(clause, message):
    """Read only explicit replacements for fields already waiting in the bar."""
    def single(choices):
        return next(iter(choices)) if len(choices) == 1 and not E.ALTERNATIVE.search(clause) else None

    matrix = _matrix_in(clause)
    if matrix != "":
        yield "matrix", matrix
    elif "matrix" in clause and E.ALTERNATIVE.search(clause):
        yield "matrix", None
    if "replicate" in clause or "level" in clause:
        words = E.Words([clause])
        for field in ("replicate", "level"):
            if field in clause and (numbers := words.numbers_for(field)):
                yield field, single(numbers)
    types = re.findall(r"\b(?:is|are|as|type|to)\s+(?:a\s+)?(sample|control|blank|standard|empty)s?\b", clause)
    if types:
        yield "type", single(types)
    # Remove well references from the grammar, keeping the original spelling of the value.
    phrase = _WELL_BLOCK.sub("", clause)
    if re.search(r"\b(?:session|operator|panel|kit|my) name\b", phrase):
        return
    phrase = re.sub(r"\s+for\s+(?:(?:both|these|the)\s*)?(?:wells?)?\s*$", "", phrase)
    phrase = re.sub(r"\s+(?:instead|rather than|not)\b.*$", "", phrase).strip()
    for field, role in (("name", r"(?:re)?name(?: the sample)?|call(?:ed)?|named|donor|subject|patient|"
                                 r"sample(?: name| id)?|specimen"),
                        ("group", r"group|condition|treatment"), ("set", r"calibration set")):
        if E.ALTERNATIVE.search(phrase) and re.search(r"\b(?:" + role + r")\b", phrase):
            if field != "name" or re.search(r"\b(?:name|donor|subject|patient|specimen|sample id)\b", phrase):
                yield field, None
            continue
        match = re.search(r"\buse ([\w-]+) (?:for|as) (?:the |that )?(?:" + role + r")$", phrase)
        if not match:
            match = re.search(r"\b(?:" + role + r")\b(?:\s+for\s*(?:wells?)?)?\s*"
                              r"(?:(?:from\s+)?[\w-]+\s+(?=to |with |should ))?"
                              r"(?:(?:is(?: now)?|was|to|as|called|named|with|should (?:now )?be)\s+|[:=]\s*)?"
                              r'("[^"]+"|“[^”]+”|[\w-]+(?: [\w-]+)?)$', phrase)
        if not match or E.rejected(phrase[:match.start()]):
            continue
        token = match[1].strip('"“”')
        if not token.strip() or token.split()[0] in ("is", "was", "to", "as", "with", "for", "name", "group",
                                                     "matrix", "diluted", "dilution", "list", "labels"):
            continue
        if field == "name" and match[0].startswith("sample ") and not match[0].startswith(("sample name ", "sample id ")):
            if token in E._MATRICES or " " in token:
                continue
        if " " in token and not match[1].startswith(('"', "“")) and re.search(r"\b(in|at|of|from|with|by|for)\b", token):
            continue
        if raw := _spelling(token, message):
            yield field, single([raw])


# Scope is decided before reading any value or model reply. An unrecognised
# instruction can invalidate more fields, never fewer.
_FIELD_WORDS = {
    "dilution": r"\b(?:dilut\w*|undiluted|neat|factors?|df|fold)\b|\b1\s*(?:[:/]|in\b|to\b)\s*\d|\d\s*(?:-?fold\b|x\b|×)",
    "top": r"\b(?:tops?|highest|concentrations?|calibrators?|units?|[fpnum]g|(?:femto|pico|nano|micro|milli)grams?)\b"
           r"|(?:[fpnum]?g|iu|u)\s*(?:/|per )\s*m?l\b",
    "matrix": r"\b(?:matrix|matrices|" + "|".join(E._MATRICES) + r")\b",
    "group": r"\b(?:groups?|grouped|conditions?|treatments?)\b",
    "name": r"\b(?:(?:re)?name[ds]?|call(?:ed)?|labell?ed|labels?|donors?|subjects?|patients?|specimens?|sample ids?)\b",
    "layout": r"\b(?:layouts?|presets?|col(?:umn)?s?|rows?|plate map|standards|blank|c0|across|side by side)\b",
    "type": r"\b(?:types?|controls?|blanks?|as (?:a )?samples?|is (?:a )?sample)\b",
    "level": r"\blevels?\b", "replicate": r"\breplicates?\b", "set": r"\bcalibration set\b",
    "panel": r"\b(?:panels?|kits?|mix|analytes?|beads?|step)\b",
    "channels": r"\b(?:channels?|classification|reporter|scatter)\b",
    "session": r"\b(?:session|operator)\b",
}
_NON_VALUES = set("""field fields log that it both this these those the a an as from is was are were now for to in on of
    i we you they he she me my our your their them its still wrong incorrect mistaken different
    should be with and or into all each two either neither please yes no same other only instead value values
    well wells sample samples specimen specimens donor group name matrix label labels condition dilution factor id ids
    column columns row rows alone too also another others only here there again neither either one
    correct correction unknown change make use set replace switch actually sorry""".split())


def usable_text(value):
    return isinstance(value, str) and bool(set(re.findall(r"[^\W_]+", value.casefold())) - _NON_VALUES)


def matrix_value(value, message=""):
    """A known matrix or a literal quoted by the operator. Model quotes are not evidence."""
    if not usable_text(value):
        return None
    literal = value.strip().strip('"“”’‘\'').strip()
    if literal.casefold() in E._MATRICES:
        return literal
    for m in re.finditer(r'''(?<!\w)(?:"([^"]+)"|“([^”]+)”|'([^']+)'|‘([^’]+)’)(?!\w)''', message):
        quoted = next(t for t in m.groups() if t is not None).strip()
        if quoted.casefold() == literal.casefold() and len(quoted) <= 80:
            return quoted
    return None


def refuses(message):
    return bool(re.fullmatch(r"\s*(?:no|nope|no thanks|no thank you|do not|don['’]t|decline|cancel|reject)[.! ]*",
                             message, re.I))


def needs_wells(message):
    """A well value alone cannot borrow positions from the waiting bar."""
    text = E.norm(_without_meta(message))
    if _well_refs(text, None) or is_question_only(text) or re.search(r"\blabels?\b", text):
        return False
    fields = {k for k, pattern in _FIELD_WORDS.items() if re.search(pattern, text)}
    return bool(fields) and fields.issubset(WELL_FIELDS)


class Concern:
    """Which waiting edits must be removed, even on cancellation or an unreadable reply."""

    def __init__(self, message, pending):
        words = E.Words([_without_meta(message)])
        text = words.text
        subject = re.sub(r"\b\d+\s+(?:wells|levels|beads|events|replicates|standards)\b", " ", text)
        kinds = {k for k, pattern in _FIELD_WORDS.items() if re.search(pattern, subject)}
        # A layout can say where the top standard goes without giving its concentration.
        if "layout" in kinds and "top" in kinds and not words.concentrations(include_open=True):
            kinds.discard("top")
        self.explicit = kinds
        self.kinds = kinds.copy() or set(_FIELD_WORDS)
        self.wells = _well_refs(text, None)
        waiting = _waiting_wells([e for e in pending if e["form"] != "standards"])
        # A material can identify a subset just as a list of positions can.
        if not self.wells and "dilution" in kinds:
            subset = re.search(r"\bfor (?:the )?(" + "|".join(E._MATRICES) + r") (?:wells?|samples?)\b", text)
            if subset:
                self.wells = {w for w, row in waiting.items() if _same(row.get("matrix"), subset[1])}
                if self.wells and "matrix" not in text:
                    self.kinds.discard("matrix")
        self.remove = {}
        for w, row in waiting.items():
            if not self.wells or w in self.wells:
                if fields := row.keys() & self.kinds:
                    self.remove[w] = {k: row[k] for k in fields}
        self.forms = set()
        self.tops = {}
        for entry in pending:
            form = entry["form"]
            if form == "standards" and "layout" in self.kinds:
                self.forms.add(form)
            if form == "panel" and "top" in self.kinds:
                beads = entry["values"].get("beads", [])
                named = [b for b in beads if words.has_name(b.get("analyte")) or
                         (b.get("id") and re.search(r"\b" + re.escape(b["id"].lower()) + r"\b", text))]
                if not named and "top" in kinds and any(words.has_name(a) for a in library_analytes().values()):
                    # A top explicitly assigned to another analyte is a separate field.
                    continue
                for b in named or beads:
                    if b.get("top") is not None:
                        self.tops[b.get("id") or b["analyte"]] = b
                if self.tops:
                    self.forms.add(form)
            if form in ("session", "channels") and form in self.kinds:
                self.forms.add(form)


def _bare_numbers(text):
    """Unallocated numbers in the canonical text. Counts, positions and units belong to other fields."""
    for match in re.finditer(r"(?<![\w.:/−-])\d+(?:\.\d+)?(?!\w|[.,]\d|[:/])", text):
        before, after = text[:match.start()], text[match.end():]
        if E.rejected(before) or re.search(r"\b(?:rows?|columns?|levels?|wells?|id|donor|sample|replicate)\s*$", before):
            continue
        if re.match(r"\s*(?:%|(?:wells?|samples?|tubes?|rows?|columns?|levels?|standards?|replicates?|"
                    r"beads?|events?|[fnpum]?g|[mun]?l|fold|x)\b)", after):
            continue
        value = float(match[0])
        if math.isfinite(value) and value > 0:
            yield match.start(), value


def _read_replacement(src, w, field, old):
    """Only current, affirmative field evidence can refill a vacated slot."""
    text = src.latest
    if is_question_only(text) or E.ALTERNATIVE.search(text) or not text:
        return None
    if field == "dilution":
        fact = src.dilutions.get(w, src.dilutions.get(None))
        # The operator may repeat a dilution for a named well. Provenance
        # still requires the independent reading before it can be current.
        if fact and fact[0] and (not _same(fact[0], old) or w in _well_refs(text, src.present)):
            return fact[0]
        if "dilution" in src.concern.explicit and not re.search(r"\b(?:unresolved|not|never|without)\b", text):
            candidates = [(pos, n) for pos, n in _bare_numbers(text) if not _same(n, old)]
            ratios = any(pos < 0 or not E.rejected(text[:pos])
                         for _, pos, _ in src.words._dilution_matches())
            if len(candidates) == 1 and not src.words.concentrations() and not ratios:
                pos, number = candidates[0]
                raw = src.words.readings[-1].get(pos, {}).get("raw")
                src.dilutions[w] = (number, raw, True, len(src.words.norm)-1)
                return number
        return None
    value, turn = src.restated.get((w, field), (None, None))
    if turn != len(src.words.norm)-1 or _same(value, old):
        value = None
    if field == "matrix" and not value:
        matches = {m for m in E._MATRICES if re.search(r"\b" + m + r"\b", text) and
                   not _same(m, old) and E.well_role(text, field, m)}
        if len(matches) == 1:
            value = matches.pop()
    if field in ("name", "group", "matrix"):
        if value and (not usable_text(value) or any(x in _NON_VALUES for x in value.lower().split())):
            value = None
        if not value and field != "matrix" and (field in src.concern.explicit or
                (not src.concern.explicit and len({"name", "group"} & src.concern.remove[w].keys()) == 1)):
            # A single distinct label can precede the field. Ignore the first
            # word of a sentence and the spelling of the withdrawn value.
            labels = set()
            message = src.words.messages[-1]
            for m in re.finditer(r'"([^"]+)"|“([^”]+)”|\b[A-Z][\w-]*\b', message):
                token = m[1] or m[2] or m[0]
                before = message[:m.start()].rstrip()
                if (not usable_text(token) or _same(token, old) or WELL_ID.fullmatch(token)
                        or E.rejected(before.lower()) or token.lower() in E._MATRICES):
                    continue
                # Capitalisation alone cannot turn a person mentioned in a
                # request for help into the value of a waiting field.
                bound = (re.search(r"\b(?:is|was|be|to|with|as|from|read|use|enter|wells?|called|named|that)\s*$",
                                   before, re.I) or re.search(r"[:=]$", before)
                         or re.match(r"\s+(?:(?:for|as|in) (?:the )?)?(?:group|condition|name|label)\b",
                                     message[m.end():], re.I))
                if m[1] or m[2] or bound:
                    labels.add(token)
            if len(labels) == 1:
                value = labels.pop()
    return value


def _pending_revisions(src):
    result = {}
    for w, row in src.concern.remove.items():
        for field, old in row.items():
            value = _read_replacement(src, w, field, old)
            src.restated[w, field] = value, len(src.words.norm)-1
            src.withdrawn.setdefault(w, {})[field] = value
            result.setdefault(field, {}).setdefault(value, []).append(w)
    return result


def _scoped_items(items, src):
    """Limit model and inferred rows to this message. The reader owns all displaced values."""
    scope = src.concern
    result = []
    for x in items:
        form = x.get("form")
        if form == "wells":
            wells = expand_wells(x.get("wells"), src.present)
            if scope.wells:
                wells = [w for w in wells if w in scope.wells]
            if wells:
                values = [v for v in x.get("values", []) if v["field"].strip().lower() in scope.explicit]
                if values:
                    result.append(dict(x, wells=wells, values=values, why="",
                                       narrowed=len(wells) < len(expand_wells(x.get("wells"), src.present))))
        elif form == "panel":
            if "panel" in scope.explicit or "top" in scope.explicit:
                values = x.get("values", []) if "panel" in scope.explicit else []
                beads = [b for b in x.get("beads", []) if b.get("analyte") and
                         src.words.has_name(b["analyte"]) and not scope.tops]
                if values or beads:
                    result.append(dict(x, values=values, beads=beads, why=""))
        elif form == "standards":
            if "layout" in scope.explicit and form not in scope.forms:
                result.append(x)
        elif form == "labels":
            if not scope.remove and not scope.forms and re.search(r"\b(?:read|use|from)\b.*\blabels\b", src.latest):
                result.append(x)
        elif form in scope.explicit:
            result.append(x)
    if scope.tops:
        result.append({"form": "panel", "beads": [dict(b, top="") for b in scope.tops.values()]})
    if "standards" in scope.forms:
        layout = re.split(r"\b(?:instead of|rather than|not)\b", src.latest)[0]
        options = E.preset_from_words(layout) or set()
        old = next(e["values"]["preset"] for e in src.pending if e["form"] == "standards")
        if len(options) == 1 and old not in options and not E.ALTERNATIVE.search(src.latest):
            result.append({"form": "standards", "preset": next(iter(options))})
        else:
            result.append({"form": "standards"})
    return result


def _replacement_top(src, key, direct, measures, unit):
    """No former top, inferred draft value or library default can fill an open correction."""
    scope = src.concern
    old = scope.tops[key]["top"]
    if E.ALTERNATIVE.search(src.latest) or is_question_only(src.latest):
        return None
    if len(scope.tops) == 1 and len(measures) == 1 and not direct:
        if any(src.words.has_name(n) and not _same(n, scope.tops[key].get("analyte"))
               for n in library_analytes().values()):
            return None
        direct = measures[0]
    if not direct or not direct.get("value") or direct["value"] <= 0:
        return None
    pu = E.unit_key(unit) or "pg/ml"
    pg = direct["value"] * E.UNIT_FACTORS[direct["unit"] or pu]
    if math.isfinite(pg) and not _close(pg / E.UNIT_FACTORS[pu], old):
        return direct


def _revisions(src, pending):
    """Bind a replacement to its field before looking at any proposed values."""
    changes = {}
    for w, (value, _, _, turn) in src.dilutions.items():
        if (w and turn == len(src.words.norm)-1 and "dilution" in pending.get(w, {})
                and value != pending[w]["dilution"]):
            changes.setdefault("dilution", {}).setdefault(value, []).append(w)
    if not pending and len(src.words.norm) < 2:
        return changes
    previous = {}
    for turn, text in enumerate(src.words.norm):
        if is_question_only(text):
            continue
        scope = set()
        for clause in _well_clauses(text):
            scope = _well_refs(clause, src.present) or scope
            fields = dict(_stated_fields(clause, src.words.messages[turn]))
            # "Make that South" has a role only when exactly one free-text
            # field is in play. Never infer a group from a donor or vice versa.
            if not fields and E.CORRECTION.search(text):
                phrase = re.sub(r"\s+for\s*$", "", _WELL_BLOCK.sub("", clause)).strip()
                bare = re.fullmatch(r"(?:correction:\s*)?(?:(?:make|change) (?:that|it) (?:to )?|"
                                    r"use |actually |i meant |(?:it )?(?:is |was |should be )(?:now )?)?"
                                    r"([\w-]+)(?: instead(?: of [\w-]+)?)?", phrase)
                roles = {k for w in scope or pending for k in pending.get(w, {}) if k in ("name", "group")}
                if not roles:
                    roles = previous.keys() & {"name", "group"}
                if (bare and len(roles) == 1 and not E.Words([clause]).dilutions()
                        and not _WELL_BLOCK.fullmatch(clause)
                        and bare[1] not in ("sorry", "no", "actually", "correction", "instead", "please")):
                    if raw := _spelling(bare[1], src.words.messages[turn]):
                        fields[roles.pop()] = raw
            for field, value in fields.items():
                if field == "matrix" and re.search(r"\bfor (?:the )?\w+ (?:wells?|samples?)\b", clause):
                    continue
                targets = scope or previous.get(field) or {w for w in pending if field in pending[w]}
                for w in targets:
                    if field in pending.get(w, {}) or w in previous.get(field, ()):
                        src.restated[w, field] = value, turn
                if targets:
                    previous[field] = targets
    for (w, field), (value, turn) in src.restated.items():
        if turn == len(src.words.norm)-1 and field in pending.get(w, {}) and (value is None or value != pending[w][field]):
            changes.setdefault(field, {}).setdefault(value, []).append(w)
    return changes


def _assigned(src, wells, matches, *, field=None):
    """A subsequent assignment of the same field supersedes its former value."""
    bound = {}
    general = False
    previous = set()
    for text in src.words.norm:
        scope = previous if E.CORRECTION.search(text) else set()
        for clause in _well_clauses(text):
            named = _well_refs(clause, src.present)
            if named:
                scope = previous = named
            good = bool(matches(clause))
            if not good and not (field and _mentions_field(clause, field)):
                continue
            if scope:
                bound.update(dict.fromkeys(scope, good))
            else:
                general = good
    return all(bound.get(w, False) for w in wells) if bound else general


def _mentions_field(clause, field):
    if field == "matrix":
        return any(re.search(r"\b" + re.escape(m) + r"\b", clause) for m in E._MATRICES)
    if field == "type":
        return any(re.search(pattern, clause) for pattern in TYPE_WORDS.values())
    if field in ("level", "replicate"):
        return bool(E.Words([clause]).numbers_for(field))
    role = {"name": "name|donor|subject|patient|specimen|tube", "group": "group|condition|treatment"}.get(field, field)
    return bool(re.search(r"\b(?:" + role + r")\s+\w", clause))


def _check_wells(item: dict, src: Sources) -> tuple[dict | None, list]:
    wells = expand_wells(item.get("wells") or [], src.present)
    if not wells:
        return None, []
    vals = _pairs(item.get("values"))
    vals = {k: v for k, v in vals.items() if not re.search(r"\blabels?\b", v, re.I)}
    typed = (src.session.get("wells") or {})
    narrowed = item.get("narrowed", False)
    if "dilution" in vals and vals.get("type", "sample").lower() == "sample" and len(wells) > 1:
        # A model can expand "A3 diluted 1:20" to the entire sample region inferred from labels.
        # A specifically named dilution applies only to its stated wells.
        latest = {w for w, fact in src.dilutions.items() if fact[3] == len(src.words.norm)-1}
        named = latest.intersection(wells)
        if named and None not in latest and named < set(wells):
            wells = [w for w in wells if w in named]
            narrowed = True
            if not re.search(r"\b(?:labels?|names?|groups?)\b", src.latest):
                vals = {k: v for k, v in vals.items() if k not in ("name", "group") or src.words.has_name(v)}
    if set(vals) <= {"dilution", "matrix", "replicate"}:
        wells = [w for w in wells if (typed.get(w) or {}).get("type") not in ("standard", "blank")] or wells
    out, origins, questions = {}, {}, []

    def in_form(field, value):
        return all(any(_same(value, v) for v in src.form.well_field(w, field)) for w in wells)
    t = vals.get("type", "").lower()
    if t in WELL_TYPES:
        origin = _type_origin(t, wells, src)
        if origin:
            out["type"] = t
            origins["type"] = origin
    if vals.get("level") not in (None, ""):
        n = _number(vals["level"].lstrip("Cc"), src)
        if n is not None and n == int(n) and 0 <= n <= 15:
            sug = src.suggested_value(wells, "level")
            origin = ("you said" if _assigned(src, wells, lambda c: n in E.Words([c]).numbers_for("level"), field="level") else
                      "in the form" if in_form("level", int(n)) else "from the files" if sug is not None and int(sug) == n else None)
            if origin:
                out["level"] = int(n)
                origins["level"] = origin
    for k in ("name", "group", "matrix"):
        if usable_text(vals.get(k)):
            value = vals[k]
            if k == "matrix":
                value = matrix_value(value, src.words.messages[-1] if src.words.messages else "")
                if not value:
                    continue
            origin = None
            statements = [src.restated.get((w, k)) for w in wells]
            if any(s and s[0] != value for s in statements):
                continue
            if all(statements):
                origin = "you said"
            elif k != "name" and src.words.only_person_name(value):
                continue
            elif _assigned(src, wells, lambda clause: E.well_role(clause, k, value), field=k):
                origin = "you said"
            elif in_form(k, value):
                origin = "in the form"
            elif k in ("name", "group") and src.suggested_value(wells, k) is not None and \
                    _same(src.suggested_value(wells, k), value):
                origin = "from the files"
            if origin:
                out[k] = value[:80]
                origins[k] = origin
            else:
                questions.append({"form": "wells", "field": "sample" if k == "name" else k, "wells": wells,
                                  "text": f"What {k} should wells {', '.join(wells[:4])}"
                                          f"{'…' if len(wells) > 4 else ''} have?", "options": []})
    if vals.get("dilution") and not _open_dilution(src, wells):
        try:
            from ..engine.plate import parse_dilution
            d, doubt = parse_dilution(src.words.normalize_numbers(vals["dilution"]))
        except (ValueError, TypeError):
            d, doubt = None, True
        origin = None
        facts = [src.dilutions.get(w, src.dilutions.get(None)) for w in wells]
        if all(facts) and len({fact[0] for fact in facts}) == 1:
            stated = facts[0][0]
            if stated and (all(f[2] for f in facts) or (d and not doubt and _close(d, stated))):
                d, doubt, origin = stated, False, "you said"
        elif not src.dilutions and d and in_form("dilution", d):
            origin = "in the form"
        elif not src.dilutions and d and src.suggested_value(wells, "dilution") and _close(float(src.suggested_value(wells, "dilution")), d):
            origin = "from the files"
        if d and not doubt and origin:
            out["dilution"] = d
            origins["dilution"] = origin
        else:
            questions.append({"form": "wells", "field": "dilution", "wells": wells,
                              "text": f"How were the samples in {', '.join(wells[:4])} diluted before they went "
                                      "on the plate?", "options": ["1 (undiluted)", "1:2", "1:10"]})
    if vals.get("replicate"):
        n = _number(vals["replicate"], src)
        stated = _assigned(src, wells, lambda c: n in E.Words([c]).numbers_for("replicate"), field="replicate")
        if n and n == int(n) and 0 < n <= 4 and (stated or in_form("replicate", int(n))):
            out["replicate"] = int(n)
            origins["replicate"] = "you said" if stated else "in the form"
    if vals.get("set") and not src.words.only_person_name(vals["set"]):
        from ..engine import plate as _plate
        if vals["set"] in _plate.presets() and not src.concern:
            return _check_standards({"preset": vals["set"]}, src, 8)
        pattern = r"\b(?:calibration\s+)?set\s*(?:is|=|:|number)?\s+" + re.escape(E.norm(vals["set"])) + r"(?![\w:/])"
        named_set = _assigned(src, wells, lambda c: re.search(pattern, c), field="set")
        if named_set or in_form("set", vals["set"]):
            out["set"] = vals["set"][:40]
            origins["set"] = "you said" if named_set else "in the form"
    if t == "sample" and "type" not in out and any(origins.get(k) in ("you said", "from the files", "in the form")
                                                   for k in ("name", "group", "matrix", "dilution")):
        out["type"], origins["type"] = "sample", "usual value"   # names, groups and dilutions belong to samples
    if out.get("type") == "standard" and "level" not in out:
        out.pop("type")
    if not out:
        return None, questions
    edit = {"type": "set_wells", "wells": {w: dict(out) for w in wells}}
    entry = {"form": "wells", "values": dict(out, wells=wells), "origins": origins, "missing": [], "edits": [edit]}
    items = [q["text"] for q in questions]
    if origins.get("dilution") == "you said":
        for raw in dict.fromkeys(f[1] for f in facts):
            if raw:
                items.append(f"{compact_wells(wells)}: dilution {raw} read as {_fmt(d)}")
        if not items and (narrowed or any(f[2] for f in facts)):
            items.append(f"{compact_wells(wells)}: dilution 1:{_fmt(d)}")
    if items:
        entry.update(check="please check", check_items=items)
    return entry, questions


LABEL_FIELDS = ("type", "level", "name", "group", "dilution")


def _check_labels(item: dict, src: Sources) -> tuple[dict | None, list]:
    """Wells set up from the labels typed at the cytometer, as the program read them on import (never as the model
    reads them): type, level, name, group and dilution of each well that the labels describe."""
    wells = (expand_wells(item["wells"], src.present) if item.get("wells")
             else sorted(src.present, key=_well_order))
    per = {}
    for w in wells:
        sug = {k: v for k, v in (src.suggested.get(w) or {}).items() if k in LABEL_FIELDS and v not in (None, "")
               and (k not in ("group", "name") or usable_text(v))}
        if sug.get("type") == "standard" and sug.get("level") is None:
            sug.pop("type")
        if sug and sug.get("type"):
            per[w] = sug
    if not per:
        return None, [{"form": "wells", "field": "type",
                       "text": "The labels of these wells could not be read; how are the wells laid out?",
                       "options": []}]
    return {"form": "labels", "values": label_values(per), "origins": {"wells": "from the files"}, "missing": [],
            "edits": [{"type": "set_wells", "wells": per}]}, []


def label_values(per: dict) -> dict:
    kinds = {}
    for w, v in per.items():
        kind = v.get("type") or "partial"
        kinds[kind] = kinds.get(kind, 0) + 1
    from ..engine.plate import parse_dilution
    example = next((f"{w}: " + ", ".join(str(v[k]) for k in ("name", "group") if v.get(k)) +
                    (f", 1:{parse_dilution(v['dilution'])[0]:g}" if v.get("dilution") else "")
                    for w, v in per.items() if v.get("type") == "sample"), "")
    values = {"wells": list(per), "read": ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())),
              "example": example}
    return values


def _check_standards(item: dict, src: Sources, levels: int) -> tuple[dict | None, list]:
    from ..engine import plate as _plate
    preset = str(item.get("preset") or "").strip()
    allowed = next((a for m in reversed(src.words.norm) if (a := E.preset_from_words(m)) is not None), None)
    if src.concern and "standards" in src.concern.forms:
        allowed = E.preset_from_words(re.split(r"\b(?:instead of|rather than|not)\b", src.latest)[0])
        if not preset:
            old = next(e["values"]["preset"] for e in src.pending if e["form"] == "standards")
            options = sorted(set(allowed or _plate.presets()) - {old})
            return None, [{"form": "standards", "field": "preset", "options": options,
                           "text": "Please check the layout of the standards."}]
    if preset not in _plate.presets():
        return None, [{"form": "standards", "field": "preset", "text": "Where are the standards on the plate?",
                       "options": sorted(allowed) if allowed else list(_plate.presets())[:3]}]
    wells = _plate.preset_wells(preset, levels)
    if allowed is not None and (preset not in allowed or len(allowed) != 1):
        return None, [{"form": "standards", "field": "preset", "options": sorted(allowed),
                       "text": "Which arrangement of the standards do you mean?"}]
    if allowed is not None:
        origin = "you said"
    elif all((src.suggested.get(w) or {}).get("type") == "standard" and
             (src.suggested.get(w) or {}).get("level") == e.get("level") for w, e in wells.items()):
        origin = "from the files"         # the labels name these wells as these levels
    else:
        return None, [{"form": "standards", "field": "preset", "text": "Where are the standards on the plate?",
                       "options": [preset]}]
    return {"form": "standards", "levels": levels, "values": {"preset": preset}, "origins": {"preset": origin}, "missing": [],
            "edits": [{"type": "set_wells", "wells": wells}]}, []


def _check_channels(item: dict, src: Sources) -> tuple[dict | None, list]:
    vals = _pairs(item.get("values"))
    out, origins = {}, {}
    chosen = src.session.get("channels") or {}
    said = src.words.channel_roles(src.channels)
    questions = []
    for k in CHANNEL_FIELDS:
        if not (vals.get(k) and vals[k] in src.channels):
            continue
        if said.get(k) == vals[k]:
            origins[k] = "you said"
        elif said.get(k) is None and chosen.get(k) == vals[k]:
            origins[k] = "from the files"          # the program's own detection, already in the form
        else:
            questions.append({"form": "channels", "field": k, "text": f"Which channel holds the {k} signal?",
                              "options": ([said[k]] if said.get(k) else []) +
                              [c for c in src.channels if c not in ("Time", said.get(k))][:5]})
            continue
        out[k] = vals[k]
    if not out:
        return None, questions
    return {"form": "channels", "values": out, "origins": origins, "missing": [],
            "edits": [dict({"type": "set_channels"}, **out)]}, questions


def _check_session(item: dict, src: Sources) -> tuple[dict | None, list]:
    vals = _pairs(item.get("values"))
    out, origins, questions = {}, {}, []
    for k in ("name", "operator"):
        v = vals.get(k)
        if not v or (k == "name" and not usable_text(v)):
            continue
        role = src.meta_words.meta_role(v)
        if src.meta_words.has_name(v) and role == k and (k != "name" or src.meta.get(k) == v):
            out[k] = v[:80]
            origins[k] = "you said"
        elif src.meta_words.has_name(v):
            questions.append({"form": "session", "field": k, "options": [],
                              "text": f"Is {v} the {'operator' if role == 'operator' else 'session name'}?"})
    if not out:
        return None, questions
    return {"form": "session", "values": out, "origins": origins, "missing": [],
            "edits": [dict({"type": "set_meta"}, **out)]}, questions


def pairing_check(entries: list[dict], message: str) -> list[str]:
    """Wells entries that pair several dilutions of one message with blocks of wells, and panel entries that
    give two or more analytes concentrations in the conversation (H3): marked "please check", with the list."""
    dil = [e for e in entries if e.get("form") == "wells" and (e.get("values") or {}).get("dilution") and
           (e.get("origins") or {}).get("dilution") == "you said"]
    if len({float(e["values"]["dilution"]) for e in dil}) >= 2:
        for e in dil:
            e["check"] = "please check"
            e.setdefault("check_items", [f"{compact_wells(e['values']['wells'])}: dilution 1:{_fmt(e['values']['dilution'])}"])
    return [item for e in entries for item in e.get("check_items", [])]


# A model may describe an entry as complete even when validation rejected it.
# Use the same sentence filter on the stream and on the final answer.
_CHANGE = (r"(?:applied|filled(?:\s+in)?|entered|saved|set(?:\s+up)?|recorded|prepared|completed|updated|"
           r"changed|added|put|assigned|configured|staged|created|mapped|populated|accepted|"
           r"loaded|written|registered|corrected|committed|arranged|placed|done|ready|noted|in place|in the form)")
CLAIM_RE = re.compile(
    r"^\W*(?:applying|saving|accepting|committing)\b|"
    r"\b(?:i|we)(?:['’]ll| will) (?:also |now )?(?:apply|save|accept)\b|"
    r"^(?:Asked:|Still waiting for|Entries prepared:|Applied at the scientist|F\d+ (?:panel|wells|standards))|"
    r"\b(?:i|we)(?:['’](?:ve|d)|\s+have)?\s+(?:(?:also|already|just|now|successfully)\s+)*"
    r"(?:" + _CHANGE + r"|marked|left|taken)\b|"
    r"\b(?:(?:has|have|had|is|are|was|were|been|being|now|already|just|successfully)\s+)+"
    r"(?:all\s+|also\s+|fully\s+|now\s+|already\s+|successfully\s+)*" + _CHANGE + r"\b|"
    r"\b(?:everything|the plate|the setup|the map|all fields)\b[^.!?]{0,45}\b(?:is|are) (?:now |then )?complete\b|"
    r"\b(?:corrected|updated|changed) to\s+\d|"
    r"\bnow\s+(?:reads|holds|shows|contains|has)\b|"
    r"^\W*(?:(?:all|also|now|successfully)\s+)*" + _CHANGE + r"\b|"
    r"\b(?:panel|standards?|wells?|entries|samples?|changes?|fields?|values?|plate|dilutions?)\s+"
    r"(?:successfully\s+)?" + _CHANGE + r"\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def strip_claims(text: str) -> str:
    parts = SENTENCE.split(str(text or "").strip())
    # "Should I set ...?" is a question, even though "I set ..." matches a claim.
    return " ".join(p.strip() for p in parts if not CLAIM_RE.search(p) or (
        p.endswith(("?", "？", "؟")) and (QUESTION_START.match(p) or re.match(r"(?i)^(?:set|can|could|will|would)\b", p))
    )).strip()


def bundle_line(entries: list[dict]) -> str:
    """Summarise actual edits. Count a sample only once even if its matrix came from a second entry."""
    bits, wells, channels, meta = [], {}, {}, []
    for entry in entries:
        for edit in entry.get("edits") or []:
            kind = edit["type"]
            if kind == "set_wells":
                for w, changes in edit["wells"].items():
                    wells.setdefault(w, {}).update(changes)
            elif kind == "set_panel":
                panel = edit["panel"]
                beads = panel.get("beads", []) + panel.get("pending", [])
                n = len(beads)
                missing = []
                for field, title in (("id", "bead code"), ("top", "top")):
                    count = sum(not b.get(field) for b in beads)
                    if count:
                        missing.append(f"{count} without {title}")
                bits.append(f"panel with {n} analyte{'s' if n != 1 else ''} in {panel['unit']}" +
                            (f" ({', '.join(missing)})" if missing else ""))
            elif kind == "set_channels":
                channels.update({k: v for k, v in edit.items() if k != "type"})
            elif kind == "set_meta":
                meta.extend(k for k in edit if k != "type")
    for kind in ("standard", "sample", "control", "blank", "empty", None):
        group = [w for w, v in wells.items() if v.get("type") == kind]
        n = len(group)
        if n:
            title = f"{n} " + (f"{kind} " if kind and kind != "standard" else "") + ("well" if n == 1 else "wells")
            if kind == "standard":
                title = ("standard" if n == 1 else "standards") + " in " + title
            elif kind is None:
                fields = sorted({k for w in group for k in wells[w]})
                title = ", ".join(fields) + " in " + title
            bits.append(title)
    if channels:
        bits.append("channels " + ", ".join(f"{k} {x}" for k, x in channels.items()))
    if meta:
        bits.append("session " + " and ".join(meta))
    return "; ".join(bits)


def well_of_finding(f: dict, fallback: str | None = None) -> dict | None:
    """Resolve well references without treating bead IDs or standard levels as wells."""
    well = (f.get("well") or "").upper()
    if not WELL_ID.fullmatch(well):
        text = " ".join(str(f.get(k) or "") for k in ("what", "evidence", "target"))
        explicit = re.search(r"\bwells?\s+([A-H](?:1[0-2]|[1-9]))\b", text, re.I)
        candidates = [w for w in re.findall(r"\b[A-H](?:1[0-2]|[1-9])\b", text)
                      if w != f.get("bead") and not re.search(r"\b(?:standard|level|bead) " + w + r"\b", text, re.I)]
        evidence = re.search(r"\b([A-H](?:1[0-2]|[1-9]))\.[AB]\d+\.", str(f.get("evidence") or ""))
        if explicit:
            well = explicit[1].upper()
        elif evidence:
            well = evidence[1]
        else:
            well = next(iter(candidates), "")
        if not well and (re.search(r"\b(?:well|replicate)\b", text, re.I) or
                         f.get("kind") in ("replicate_outlier", "two_reporter_populations", "cluster_displaced")):
            well = fallback or ""
            if not WELL_ID.fullmatch(well):
                return None
    f["well"] = well
    if well and not re.search(r"\b" + well + r"\b", f["what"]):
        f["what"] = f"Well {well} — " + f["what"]
    return f


def check_go_to(go: dict | None, analysis: dict) -> dict | None:
    if not isinstance(go, dict):
        return None
    step = str(go.get("step") or "").lower()
    if step not in STEPS:
        return None
    tab = str(go.get("tab") or "").lower()
    well = str(go.get("well") or "").upper()
    bead = str(go.get("bead") or "").upper()
    beads = set(C.bead_ids(analysis))
    return {"step": step, "tab": tab if tab in TABS.get(step, ()) else None,
            "well": well if WELL_ID.match(well) else None, "bead": bead if bead in beads else None}


CODE_RE = re.compile(r"\b([A-Z])\s?(\d{1,2})\b")


def check_options(questions: list, src: "Sources") -> list[dict]:
    """Options may offer only what the facts or the conversation hold: a bead code that fits the files or that the
    library gives for an analyte, a number the scientist said or the library holds. A guessed option is dropped."""
    lib_codes = {b.get("id") for p in src.library for b in p.get("beads") or []
                 if b.get("analyte") and src.words.has_name(b["analyte"])}
    lib_numbers = {float(b.get("top")) for p in src.library for b in p.get("beads") or [] if b.get("top")}
    out = []
    for q in questions or []:
        if not isinstance(q, dict):
            continue
        keep = []
        for o in q.get("options") or []:
            o = str(o)
            codes = [m.group(1) + m.group(2) for m in CODE_RE.finditer(o)] \
                if re.search(r"bead|code", str(q.get("text") or ""), re.I) else []
            if codes and src.file_candidates and not all(c in src.file_candidates for c in codes):
                continue
            if codes and not src.file_candidates and not all(c in lib_codes for c in codes):
                continue
            nums = [v for v, _u in said_numbers(o)]
            if nums and not all(src.number_origin(v) or any(_close(v, n) for n in lib_numbers) or v <= 12
                                for v in nums):
                continue
            keep.append(o)
        out.append({**q, "options": keep})
    return out


AGREE_RE = re.compile(r"^\s*(yes|yeah|yep|ok|okay|fine|right|correct|good|great|perfect|sure|agreed?|i agree|"
                      r"exactly|absolutely|confirm(ed)?|"
                      r"accept(ed)?|apply( (it|them|that|this|these|all))?|do (it|that)|go ahead|please do|"
                      r"that'?s (right|correct|fine|good)|that is (right|correct|fine|good)|looks (good|right|fine)|sounds good)\b",
                      re.I)


QUESTION_START = re.compile(r"^\s*(why|what|how|do|does|did|is|are|was|were|should|shall|which|when|where|who|"
                            r"must|may|is there|are there)\b", re.I)
REQUEST_START = re.compile(r"^\s*(can|could|would|will) you\b|\bplease\b", re.I)


def is_question_only(message: str) -> bool:
    """A message that only asks something ("Why is ...?"); it gets an answer and no entries."""
    m = (message or "").strip()
    if re.match(r"^(?:(?:could|can|would|will) you |please )?(?:explain|compare|describe|summarize|interpret)\b",
                m, re.I) and not re.search(r"\b(?:also|then|and)\s+(?:set|enter|update|fill|prepare)\b", m, re.I):
        return True
    return m.endswith("?") and bool(QUESTION_START.match(m)) and not REQUEST_START.search(m)


def agrees(message: str) -> bool:
    """Whether the message begins with agreement (yes, ok, apply, do it, ...)."""
    return bool(AGREE_RE.match(message or ""))


AGREE_WORDS = {"yes", "yeah", "yep", "ok", "okay", "fine", "right", "correct", "good", "great", "perfect", "sure",
               "agree", "agreed", "confirm", "confirmed", "accept", "accepted", "apply", "it", "them", "that", "this",
               "these", "all", "do", "go", "ahead", "please", "thanks", "thank", "you", "looks", "sounds", "is",
               "that's", "thats", "exactly", "absolutely", "save", "use", "i"}


def only_agrees(message: str) -> bool:
    """A message that contains nothing but agreement ("yes", "ok, apply them", "looks good"); "yes, it is
    serum" is information, not agreement."""
    m = (message or "").strip().replace("’", "'")
    if not agrees(m):
        return False
    if re.search(r"[^a-zA-Z',.!\s]", m):
        return False
    words = re.findall(r"[a-z']+|\d+", m.lower())
    return bool(words) and all(w in AGREE_WORDS for w in words) and "it is" not in m.lower() and \
        not re.search(r"\bis\s+\w", m.lower().replace("that is right", "").replace("that is correct", ""))


QUESTION_FIELDS = [   # words of a question -> the form and field it is about (first match wins)
    (r"bead code|which code|\bcodes?\b", "panel", "id"), (r"\btop\b|certificate|highest standard", "panel", "top"),
    (r"\bunit\b", "panel", "unit"), (r"\blevels?\b", "panel", "levels"), (r"\bstep\b", "panel", "step"),
    (r"analyte|which kit|which panel", "panel", "analyte"), (r"dilut", "wells", "dilution"),
    (r"matrix|serum|plasma|supernatant", "wells", "matrix"), (r"\bgroups?\b|stimulat|treat", "wells", "group"),
    (r"\bnames?\b|\blabels?\b|donor|subject", "wells", "sample"), (r"standard|preset|blank", "standards", "preset"),
    (r"control", "wells", "type"), (r"channel|reporter|classification|detector", "channels", ""),
    (r"operator|session", "session", ""),
]


def question_field(text: str) -> tuple[str, str]:
    for pattern, form, field in QUESTION_FIELDS:
        if re.search(pattern, text or "", re.I):
            return form, field
    return "", ""


def reviewed_top(text: str) -> bool:
    """The bar and the application's choices describe the reading, not a model's arithmetic."""
    return bool(re.search(r"\d\s*[fnpumµμ]g\s*(?:/|per)\s*ml\b", text, re.I)
                or re.search(r"\b(?:decimal|thousands?|separator|comma)\b", text, re.I)
                or (re.search(r"\d", text) and re.search(r"\b(?:did|do) you mean\b", text, re.I))
                or (re.search(r"\b(?:top(?:s| concentration| standard)?|highest standard)\b", text, re.I)
                    and not re.search(r"\b(?:rows?|columns?|blank)\b", text, re.I)
                    and re.search(r"\?|confirm|verif", text, re.I)))


def without_top_readings(text: str) -> str:
    return " ".join(s for s in SENTENCE.split(text) if not reviewed_top(s))


def merge_questions(model_q: list, app_q: list, limit: int = 2) -> list[dict]:
    """At most two questions: those the checks raised first, then the model's own, without repeats. Each names
    the form and field it is about (from the check that raised it, or read from its words), so that the page
    can open that field."""
    out, seen = [], set()
    for q in list(app_q or []) + list(model_q or []):
        if not isinstance(q, dict) or not q.get("text"):
            continue
        key = fold(q["text"])[:40]
        if key in seen:
            continue
        seen.add(key)
        form, field = (q.get("form"), q.get("field")) if q.get("form") else question_field(q["text"])
        item = {"text": str(q["text"]), "options": [str(o) for o in q.get("options") or []][:6],
                "form": form or "", "field": field or ""}
        for k in ("analyte", "wells", "number", "offset", "unit"):
            if q.get(k) is not None:
                item[k] = q[k]
        out.append(item)
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------------------------------------------
# The answer text while it is being written
# --------------------------------------------------------------------------------------------------------------
class AnswerStream:
    """Extract the value of the field "answer" from JSON as it arrives, and give the new text each time."""

    def __init__(self):
        self.sent = 0

    def text_so_far(self, partial: str) -> str:
        m = re.search(r'"answer"\s*:\s*"', partial)
        if not m:
            return ""
        # Decode only complete JSON escapes. A network chunk may split a Unicode escape
        # anywhere, including between the two halves of a surrogate pair.
        body = re.match(r'(?:[^"\\]|\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt]))*', partial[m.end():])[0]
        try:
            value = json.loads('"' + body + '"', strict=False)
        except ValueError:
            return ""
        return value[:-1] if value and 0xD800 <= ord(value[-1]) <= 0xDBFF else value

    def checked_piece(self, partial: str) -> str:
        """Hold a sentence until its end so that claims never appear transiently."""
        text = self.text_so_far(partial)
        end = max((m.end() for m in SENTENCE.finditer(text)), default=0)
        if end <= self.sent:
            return ""
        piece = strip_claims(text[self.sent:end])
        self.sent = end
        return piece + " " if piece else ""

    def new_piece(self, partial: str) -> str:
        t = self.text_so_far(partial)
        piece = t[self.sent:]
        self.sent = len(t)
        return piece


