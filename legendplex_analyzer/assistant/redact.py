"""Prepare the copy of the plate and the conversation sent to a model.

Only a model inside the operator's own network can receive plain sample names, groups, matrices,
calibration sets, custom panel names and tube labels. With codes selected, and always outside that
network, samples become S01, S02 and so on. Controls, standards, groups, matrices, non-default
sets and custom panels use CT01, SD01, GR1, M1, K1 and PN1. Labels are represented by the
importer's coded reading. Library panel names, analytes, bead codes, positions and measurements
remain available. Review items and result rows have identifiers such as I01 and R01.

For every provider the session name, operator, notes, file names and paths are removed. The
session form stays local. Known private text and explicit assignments are withheld from messages,
drafts and conversation history. Free text is matched against known names, with exact case for
names shorter than three characters. Coded messages also replace unrecognised words with reversible aliases.
Codes are translated back in replies, leaving references to facts intact.
"""
from __future__ import annotations

import copy
import re
from functools import lru_cache
from pathlib import Path, PurePath

from . import evidence

WITHHELD = "[withheld]"
QUESTION_NOTE = ("Names of samples, groups, matrices, calibration sets and panels in your question are replaced by "
                 "codes before it is sent (names of one or two characters only when typed exactly as in the plate "
                 "map). Private details stay local. Unfamiliar words are coded.")
QUESTION_NOTE_PLAIN = ("Your message goes as typed to the model on your own network, with the names of the plate; "
                       "file paths, the session name, your name and notes are left out.")


def question_note(names: str) -> str:
    return QUESTION_NOTE_PLAIN if names == "plain" else QUESTION_NOTE


CODE_RE = re.compile(r"(?<![\w])(Z\d{4,}|S\d{2,}|CT\d{2,}|SD\d{2,}|GR\d+|M\d+|K\d+|PN\d+|R\d{2,}|I\d{2,})(?![\w])")
REF_RE = re.compile(r"\{[^{}]*\}")
FILE_TOKEN = re.compile(r"(?i)(?<![\w.])[\w\-.()]*[\w\-)]\.(?:fcs|lmd|csv|tsv|txt|xlsx|xls|pdf|pptx?|docx?|png|jpe?g|yaml|yml|json|zip)(?![\w])")
COLUMN_HEADING = re.compile(r"(?i)\b(?:the\s+)?column\s+(['\"\u2018\u201c])[^'\"\u2019\u201d]*['\"\u2019\u201d]")


# Items of review whose texts the engine writes from wells, beads and numbers only; their texts are sent (with names
# replaced, as a precaution). Every other item (files, layout, panel, samples, replicates, dilutions, controls) is
# described to the model only by its kind and its coded fields, because its text may hold file names or names.
TEXT_KINDS = {
    "gate", "displaced", "cluster_missing", "overlap", "capture", "no_oval", "identity_uncertain",
    "band", "ladder", "ladder_spacing", "sparse_identities", "few_beads", "class_shift", "drift",
    "saturation", "split", "carryover", "acquisition_order", "curve", "standard_pending", "standard_replicates",
}
TEXT_STAGES = {"gates", "signals", "curves"}
GENERIC_TITLES = {
    "replicates": "Replicate wells of one line of results disagree.",
    "replicate_conflict": "The replicate results cannot be combined.",
    "dilution": "Results of one sample at several dilutions disagree.",
    "dilution_order": "A higher dilution gave a higher signal.",
    "dilution_plate": "Dilutions disagree throughout the plate.",
    "control": "A control lies outside its expected range.",
    "model_dependent": "A result depends on the model of the curve.",
    "above_range": "Many results lie above the quantifiable range.",
    "no_calibration_set": "Some wells have no standards in their calibration set.",
}
GENERIC_OTHER = "An item about the files, the layout, the panel or the names of the plate."


def item_kind(item: dict) -> str:
    from ..engine.review import _kind

    kind = str(item.get("kind") or _kind(str(item.get("id") or ""))).lower()
    return re.sub(r"[^a-z_]", "", kind)


# Session details are local fields. Recognise assignments before constructing the request,
# including when the operator gives both fields in the same sentence.
_META = re.compile(
    r"\b(?:(?P<name>(?:(?:re)?name|call|title|set|change)\s+(?:(?:this|the|my)\s+)?"
    r"(?:session|run|experiment)(?:\s+(?:name|title))?|rename(?=\s+to\b)|"
    r"session\s+(?:name|title)|session(?=\s*(?:[:=]|is\b|called\b|named\b)))|"
    r"(?P<operator>(?:(?:set|change|use)\s+(?:the\s+)?)?operator(?:\s+name)?|my name|i am(?=\s+(?-i:[A-Z])))|"
    r"(?P<notes>(?:session\s+)?notes?(?=\s*(?:[:=]|is\b|are\b|says?\b))))"
    r"\s*(?:(?:to|is|are|as|named|called|says?)\s+|[:=]\s*|\s+)"
    r"(?P<value>\"[^\"]+\"|“[^”]+”|'[^']+'|.+?)"
    r"(?=\s+(?:and|then|with|for|as)\b|[,;\n!?]|\.(?:\s|$)|$)", re.I)
# Strip whole private spans before replacing individual words. A separator in a
# quoted path, a dotted name or a professional title is part of the value.
_PATH = re.compile(r"""(?ix)
    (?:["'“](?:[a-z]:[\\/]|(?:~|\.\.?)?/(?!\s)|\\\\)[^"'”\n]*["'”])
    |(?<![\w/])(?:[a-z]:[\\/]|(?:~|\.\.?)?/(?!\s)|\\\\)[^"'<>;,\n!?]*
    |(?<![\w/])[\w.-]+[\\/][\w .-]+\.(?:fcs|lmd|csv|tsv|txt|xlsx?|pdf|pptx?|docx?|png|jpe?g|ya?ml|json|zip)\b
    |(?<![\w/])(?!(?:S?\d+/){2})[\w.-]+[\\/](?:[\w.-]+[\\/])+[^"'<>;,\n!?]+
""")
_RECORD = re.compile(
    r"\b(?:medical\s+record|record|mrn|accession|patient|subject|participant|case|chart|hospital)"
    r"(?:\s+(?:no\.?|number|id|identifier|name))?\s*(?:is\s+|to\s+|[:=#]\s*)?"
    r"[^,;\n!?]*(?=,|;|\n|!|\?|$)", re.I)
_CONTACT = re.compile(r"(?i)\b[\w.+-]+@[\w.-]+\.\w+\b|\b(?:\d[ -]?){7,}\b")
_PRIVATE_VALUE = (r"""("[^"]+"|“[^”]+”|'[^']+'|[\w-]+(?:[.'][\w-]+)*(?:[ \t]+[\w-]+(?:[.'][\w-]+)*)*?)"""
                  r"(?=\s+(?:in|as|and|or|with|at|for|from|to|then|group|matrix|dilut\w*|1:)\b|"
                  r"\.(?:\s|$)|[,;\n!?]|$)")


# Free-text protection is deliberately broader than local form extraction.
# Leave titles, quoted values and comments together. A dictated note can span
# sentences, so the remainder of that message stays local.
_NOTE = re.compile(r"(?is)\b(?:(?:for|in|to|under)\s+(?:the\s+|my\s+)?(?:session\s+)?notes?\b|"
                   r"(?:add|write|enter|save|record|append|set|include|make)\s+(?:a\s+|the\s+)?(?:session\s+)?notes?\b|"
                   r"notes\b(?!\s*\?)|note\s*(?:[:=]|is\b|says?\b|reads?\b|are\b|that\b|should\b|will\b|include\b)).*")
_REVERSE = re.compile(r"(?i)(?:\b(?:enter|use|save|record|put|write|set|add|list|log|assign|type)\s+|^|(?<=[,;])\s*)"
                      r"[^;\n!?]+?\s+(?:as|in|for|to|is)\s+(?:(?:my|the|this)\s+)?"
                      r"(?:operator|technician|(?:session|run|experiment)(?: name| title| notes?)?|notes?)\b")
_PRIVATE_CLAUSE = re.compile(
    r"(?i)\b(?:operator|technician|analyst|my name|i am (?:the operator|(?-i:[A-Z]))|i'm (?:(?-i:[A-Z])|the operator)|"
    r"(?:session|run|experiment)\s+(?:name|title)|session(?=\s*(?:[:=]|is\b|called\b|named\b|(?-i:[A-Z0-9])|[\"“']))|"
    r"(?:rename|name|title|call|set|change|save|label)\s+(?:(?:the|this|my)\s+)?(?:session|run|experiment)|rename(?=\s+to\b))"
    r"(?:[^;!?\n.]|\.(?!\s|$)|(?<=\b[a-z])\.)*")
_DOB = re.compile(r"(?i)\b(?:dob|date of birth|born)\b[^;\n!?]*")
# Only spans with positive quantity grammar may pass as numbers. A number
# elsewhere in the same request may have exactly the same spelling.
_UNIT = (r"(?:[fpnumkµμ](?:g|l|mol|m)|mol|iu|(?<!\d)[glu]|units?|(?:cells?|copies)(?=\s*(?:/|per )\s*[munµμ]?l\b)|"
         r"sec(?:onds?)?|min(?:utes?)?|"
         r"hours?|micro(?:liters?|litres?)|milli(?:liters?|litres?)|percent|"
         r"(?<!\d)(?:(?:(?:standard|calibration)\s+)?levels?|(?:(?:sample|positive|blank|control|standard)\s+)?wells?|"
         r"beads?|(?:gated\s+)?events?|replicates?|standards?|columns?|rows?)|[-–]?fold)\b"
         r"(?:\s*(?:/|per )\s*[munµμ]?l\b)?|[%×](?!\w)")
_WELL = r"(?:[a-h](?:1[0-2]|[1-9])|[ab]1[34]|c0)"
_POSITIONS = re.compile(r"\b(?:wells?|beads?)\s+" + _WELL + r"\b"
                        r"(?:\s*(?:,\s*(?:and\s+)?|and\s+|[-–/&])\s*" + _WELL + r"\b)*", re.I)
_RATIO = r"(?<![\w./-])1\s*:\s*\d+(?:[.,]\d+)?(?:e[+−-]?\d+)?(?!\w|[./-]\d)"
_ASSAY = re.compile(_RATIO + r"|(?<![-/])" + evidence._DIGITS.pattern +
                    r"(?:\s*±\s*\d+(?:[.,]\d+)?)?\s*(?:" + _UNIT + r")", re.I)
_PUBLIC_CODE = re.compile(_WELL, re.I | re.ASCII)
_ROLE = re.compile(r"(?:\b(?:donors?|patients?|subjects?|participants?|specimens?|animals?|mice|mouse|"
                   r"samples?|tubes?|record|mrn|identifiers?|ids?|nos?\.)|#)\s*[:=#(]*\s*$", re.I)
_LIST_JOIN = re.compile(r"""[\s'"()]* (?:[,/&]|and\b|or\b) [\s'"()]* (?:and\s+)?""", re.I | re.X)


def _except_quantities(pattern, replacement, text):
    """Exempt an occurrence, never the number globally."""
    if not pattern.search(text):
        return text
    spans = [m.span() for p in (_ASSAY, _POSITIONS) for m in p.finditer(text)]
    return pattern.sub(lambda m: m[0] if any(a <= m.start() < b for a, b in spans) else replacement, text)


def private_spans(text, *, coding=False):
    """Remove local metadata in direct and inverse dictation before coding names."""
    text = re.sub(r"\b(Dr|Prof|Mrs?|Ms|Mx)\.(?=\s+\w)", r"\1", text, flags=re.I)
    for pattern in (_REVERSE, _NOTE, _PRIVATE_CLAUSE):
        text = pattern.sub(WITHHELD, text)
    return text if coding else _DOB.sub(WITHHELD, text)


def dictated_meta(message: str) -> dict:
    """Private values introduced by explicit assignments in the operator's message."""
    values = {}
    message = re.sub(r"\b(Dr|Prof|Mrs?|Ms|Mx)\.(?=\s+\w)", r"\1", message, flags=re.I)
    for m in _META.finditer(message):
        key = next(k for k in ("name", "operator", "notes") if m[k])
        value = m["value"].strip(" \"'“”")
        if value:
            values[key] = value
    return values


def _identifier_positions(text, tokens):
    """Extend an explicit role across a list of positions or apparent units."""
    listed, start, end = False, 0, 0
    for hit in tokens.finditer(text):
        if listed and hit[0].casefold() in ("and", "or"):
            continue
        listed = bool(_ROLE.search(text[start:hit.start()]) or
                      (listed and _LIST_JOIN.fullmatch(text[end:hit.start()])))
        start, end = hit.span()
        if listed:
            yield hit.start()


def register_message(coder, message: str) -> None:
    """Register names before coding the first turn and any later replay of that turn."""
    coder.add_withheld(dictated_meta(message).values())
    for m in re.finditer(r"\b(?:operator|my name|i am|by)\b\s*(?:is|to|=|:)?\s*"
                         r"(?:(?:dr|prof|mrs?|ms|mx)\.?\s+)?" + _PRIVATE_VALUE, message, re.I):
        if m[1][0].isupper() or m[0].lower().startswith(("operator", "my name")):
            coder.add_withheld([m[1].strip(" .\"'“”")])
    # Keep recognisable names in reverse assignments private if a later
    # turn refers to them without repeating the field name.
    for m in _REVERSE.finditer(message):
        name = re.sub(r"(?i)^(?:enter|use|save|record|put|write|set|add|list|log|assign|type)\s+", "", m[0].strip())
        name = re.split(r"(?i)\s+(?:as|in|for|to|is)\s+", name)[0].strip(" .\"'“”")
        if name:
            coder.add_withheld([name])
    if coder.plain:
        for m in re.finditer(r"\b(?:mrn|record|accession|chart)\b\s*(?:no\.?|number|id)?\s*"
                             r"(?:is\s+|[:=#]\s*)?([\w-]*\d[\w-]*)", message, re.I):
            coder.add_withheld([m[1]])
        return
    # Unknown numbers receive stable sample codes even with no identifying
    # words. The grammar exempts only the actual quantity occurrence.
    coder.literals.update(CODE_RE.findall(message))
    _, tokens = _vocabulary()
    listed = set(_identifier_positions(message, tokens))
    for hit in tokens.finditer(message):
        value = hit[0]
        if hit["quantity"] or hit["term"]:
            continue
        if re.fullmatch(r"\d+(?:[./-]\d+)*", value) or (_PUBLIC_CODE.fullmatch(value) and hit.start() in listed):
            coder.add_names("sample", [value])
    for kind, pattern in (
        ("sample", r"(?:sample|donor|specimen|tube)\s+(?:name|id|identifier|number|label)\s+(?!(?:is|to|named|called)\b)"),
        ("sample", r"(?:name|call|label|rename)\s+(?:well\s+)?[a-h](?:1[0-2]|[1-9])\s+(?:as\s+|to\s+)?"),
        ("sample", r"(?:sample|donor|specimen|tube)(?:\s+(?:name|id|identifier|number|label))?\s*(?:named|called|is|to|=|:)\s*"),
        ("sample", r"(?:(?:well\s+)?[a-h]\d{1,2}\s+(?:is|to|as|=|:)\s+(?:a\s+)?sample\s+(?:named\s+|called\s+)?)"),
        ("set", r"calibration\s+set\s+(?:(?:named|called|is|to|=|:)\s*)?"),
        ("group", r"(?:group|condition)\s+(?:(?:named|called|is|to|=|:)\s*)?"),
        ("matrix", r"matrix\s*(?:is|=|:|to)\s*"),
        ("panel", r"panel\s+(?:called|named|name(?:\s+is)?)\s*"),
    ):
        for m in re.finditer(r"\b" + pattern + _PRIVATE_VALUE, message, re.I):
            name = m[1].strip(". \"'“”")
            if name.lower() not in ("the", "and", "or", "is", "for", "in", "to", "of", "by"):
                coder.add_names(kind, [name])


def neutral(text: str, *, coding=False) -> str:
    """File names become 'a file' and headings of layout columns 'a column', in any text a model may see."""
    if not text:
        return text
    t = COLUMN_HEADING.sub("a column", _PATH.sub("a path", text))
    if not coding:
        t = _RECORD.sub(WITHHELD, t)
        t = _except_quantities(_CONTACT, WITHHELD, t)
    t = FILE_TOKEN.sub("a file", t)
    t = re.sub(r"(?i)\bthe file a file\b", "a file", t)
    t = re.sub(r"(?i)\bthe layout a file\b", "a layout file", t)
    t = re.sub(r"(?i)\b(?:file|layout) a file\b", "a file", t)
    return t[:1].upper() + t[1:] if t[:1].islower() and text[:1].isupper() else t
NAME_TABLE = {"sample": "sample", "control": "control", "standard": "standard", "blank": "standard"}
NAME_PREFIX = {"sample": "S", "control": "CT", "standard": "SD"}


@lru_cache(maxsize=1)
def library_panel_names() -> frozenset:
    """Names of the panels shipped with the program; they identify no study and need no code."""
    folder = Path(__file__).resolve().parent.parent / "panels"
    names = set()
    for p in folder.glob("*.yaml"):
        try:
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.startswith("name:"):
                    names.add(line.split(":", 1)[1].strip().strip('"').strip("'"))
                    break
        except OSError:
            continue
    return frozenset(names)


@lru_cache(maxsize=1)
def _vocabulary():
    """Only reviewed, bundled words. Neither prompts nor operator data extend this set."""
    root = Path(__file__).resolve().parent
    common = set((root / "common_words.txt").read_text(encoding="utf-8").split())
    common.update("""withheld assay analyte analytes kit kits panel panels reporter signal signals channel channels
        scatter classification cytometer bead beads gates gate curve curves plate map matrix matrices serum plasma
        cluster clusters oval ovals fit fits peak peaks size sizes shifted ladder spacing identity lies away
        upper lower median fluorescent signal singlets intensity band bands count counts apply_pending go_to
        supernatant lysate urine saliva whole csf medium buffer culture cell blood fluid standard standards control
        controls blank serial replicate replicates concentration concentrations calibration calibrated threshold
        dilution dilutions dilute diluted diluting undiluted factor fold units unit level levels aliquot aliquots
        condition conditions treatment unstimulated stimulated mouse human subjects subject participant participants
        specimens specimen donors donor patients patient samples sample tube tubes barcode barcodes identifiers
        identifier id ids status pending quantifiable unconfirmed confirmed accepted rejected missing unknown
        withheld check review held warning results summary summarize summarise history entry entries agreement
        alpha beta gamma delta kappa lambda pg ng ug µg μg mg fg ml ul µl μl percent per file path folder
        events gated cells copies microliters singlets intensity fluorescence median recovery acquired
        adjusted measured values experiment assignment assignments assign excluded suggested proposed findings
        answer questions options fill values field form preset why go step tab requests proposals true false null
        data code codes read applies current still replicate set level type title detail sample settings""".split())
    # Match complete public names. Splitting IL-6 into words would make 6 public everywhere.
    terms = set(library_panel_names()) | {"cluster A", "cluster B", "size A", "size B"}
    terms.update("""LEGENDplex LEGENDPlex LPS MFI CV DF LOD LLOQ ULOQ FCS FSC-A FSC-H SSC-A SSC-H
                 4PL 5PL APC PE TNF IL-1beta IL-1alpha IFN-gamma TNF-alpha pg/mL ng/mL µg/mL μg/mL
                 ug/mL mg/mL fg/mL mL µL μL uL""".split())
    for path in (root.parent / "panels").glob("*.yaml"):
        for name in re.findall(r'analyte:\s*"?([^",}\n]+)', path.read_text(encoding="utf-8")):
            terms.update(re.findall(r"[\w-]+", name))
    exact = "|".join(re.escape(x) for x in sorted(terms, key=lambda x: (-len(x), x))
                     if len(x) > 1 and not x.isdecimal())
    token = re.compile(r"(?P<quantity>(?i:" + _ASSAY.pattern + r"))|(?<!\w)(?:"
                       r"(?P<term>" + exact + r")(?!\w)|(?:[A-Z]\.){2,}|"
                       r"\d+(?:[.-]\d+)+(?!\w)|\w+)")
    return common, token


def _sentence_start(text, start):
    prefix = text[:start].rstrip(" \t\"'“‘(")
    return not prefix or (prefix[-1] in ".!?\n" and not re.search(r"\b(?:no|mr|ms|dr|prof)\.$", prefix, re.I))


def _texts(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _texts(v)]
    return []


def _norm(v) -> str:
    return "" if v is None else str(v).strip()


class Redactor:
    """Codes for names, the coded copies of analysis and state, and the way back from codes to names."""

    def __init__(self, analysis: dict, state: dict | None = None, active: bool = True, names: str = "codes"):
        """``names`` "codes" replaces names by codes (always for a provider outside the own network); "plain" keeps
        names of samples, groups, matrices, sets and panels as they are (inside the own network, so that the model
        can tell that "1s" and "1x" belong to the same subject). Withheld text stays out in both cases."""
        self.active = active
        self.plain = names == "plain"
        self.raw_analysis = analysis or {}
        self.raw_state = state or {}
        self.codes: dict[str, dict[str, str]] = {"sample": {}, "control": {}, "standard": {}, "group": {},
                                                 "matrix": {}, "set": {}, "panel": {}}
        self.item_ids: dict[str, str] = {}
        self.withheld: list[str] = []
        self.backward: dict[str, str] = {}
        self.tokens: dict[str, str] = {}
        self.literals = set()
        self.result_names: dict[str, str] = {}
        self.sample_keys: dict[str, str] = {}
        if not active:
            self.analysis, self.state = self.raw_analysis, self.raw_state
            return
        self._collect()
        session = self.raw_state.get("session") or {}
        meta = session.get("meta") or {}
        self.add_withheld([session.get("name"), meta.get("name"), meta.get("operator"), meta.get("notes")])
        self.analysis = self._code_analysis()
        self.state = self._code_state()
        self._result_names()

    # ---- codes -------------------------------------------------------------------------------------------------
    def _add(self, kind: str, value, prefix: str, width: int) -> None:
        v = _norm(value)
        if self.plain or not v or v in self.codes[kind]:
            return
        if kind == "set" and v == "1":
            return
        table = self.codes[kind]
        number = len(table) + 1
        while True:
            code = f"{prefix}{number:0{width}d}"
            if code != v and code not in self.literals and code not in table.values():
                table[v] = code
                return
            number += 1

    def _collect(self) -> None:
        a, session = self.raw_analysis, (self.raw_state.get("session") or {})
        wells = list(a.get("wells") or []) + [dict(w, well=k) for k, w in (session.get("wells") or {}).items()
                                               if isinstance(w, dict)]
        for w in wells:
            t = NAME_TABLE.get(w.get("type") or "sample", "sample")
            self._add(t, w.get("name"), NAME_PREFIX[t], 2)
            self._add("group", w.get("group"), "GR", 1)
            self._add("matrix", w.get("matrix"), "M", 1)
            self._add("set", w.get("set"), "K", 1)
        for s in a.get("samples") or []:
            t = NAME_TABLE.get(s.get("type") or "sample", "sample")
            self._add(t, s.get("name"), NAME_PREFIX[t], 2)
            self._add("group", s.get("group"), "GR", 1)
            self._add("matrix", s.get("matrix"), "M", 1)
            self._add("set", s.get("set"), "K", 1)
        for d in a.get("dilutions") or []:
            t = NAME_TABLE.get(d.get("type") or "sample", "sample")
            self._add(t, d.get("name"), NAME_PREFIX[t], 2)
            self._add("group", d.get("group"), "GR", 1)
            self._add("set", d.get("set"), "K", 1)
        for s in a.get("sets") or []:
            self._add("set", s, "K", 1)
        for c in (a.get("curves") or {}).values():
            self._add("set", c.get("set"), "K", 1)
        panel = _norm((session.get("panel") or {}).get("name"))
        if panel and panel not in library_panel_names():
            self._add("panel", panel, "PN", 1)
        for i, item in enumerate(a.get("review") or []):
            if item.get("id") is not None:
                self.item_ids[str(item["id"])] = f"I{i + 1:02d}"
        for kind, table in self.codes.items():
            for name, code in table.items():
                self.backward[code] = name
        for raw, code in self.item_ids.items():
            self.backward[code] = raw
        # Text that never leaves
        meta = session.get("meta") or {}
        withheld = [session.get("name"), meta.get("name"), meta.get("operator"), meta.get("notes")]
        source = session.get("source") or {}
        for f in [source.get("path")] + list(source.get("files") or []):
            path = f.get("path") if isinstance(f, dict) else f
            if path:
                withheld += [str(path), PurePath(str(path)).name, PurePath(str(path)).stem]
            if isinstance(f, dict):
                withheld += [f.get("name"), f.get("file")]
        for w in wells:
            withheld += [w.get("note"), w.get("file")]
            if w.get("file"):
                withheld += [PurePath(str(w["file"])).name, PurePath(str(w["file"])).stem]
        for entry in self.raw_state.get("log") or []:
            if isinstance(entry, dict) and entry.get("source") in ("operator", "assistant", "batch", "batch file", None):
                withheld += [entry.get("reason"), entry.get("by")]
        withheld += _texts(session.get("exclusions")) + _texts(session.get("resolved"))
        withheld += _texts((session.get("suggestions") or {}).get("notes"))
        for c in (a.get("curves") or {}).values():
            withheld += [pt.get("reason") for pt in c.get("points") or []]
        skip = {"operator", "assistant", "importer", "engine", "batch", "automatic", "preview", "accepted", "ok"}
        self.withheld = sorted({_norm(t) for t in withheld if _norm(t) and len(_norm(t)) >= 3
                                and _norm(t).lower() not in skip}, key=len, reverse=True)
        # File names and folders are named as such in sentences, the rest is withheld outright
        files = set()
        for f in [source.get("path")] + list(source.get("files") or []):
            path = f.get("path") if isinstance(f, dict) else f
            if path:
                files |= {str(path), PurePath(str(path)).name}
            if isinstance(f, dict):
                files |= {str(x) for x in (f.get("name"), f.get("file")) if x}
        for w in wells:
            if w.get("file"):
                files |= {str(w["file"]), PurePath(str(w["file"])).name}
        self.replacement = {t: ("a folder" if source.get("path") and t in (str(source.get("path")),
                                                                         PurePath(str(source.get("path"))).name)
                                else "a file" if t in files else WITHHELD) for t in self.withheld}

    def add_names(self, kind: str, values) -> None:
        """Code further names (from a form the operator has not applied yet, from the labels), when names are
        coded; the way back is kept."""
        prefix = {"sample": ("S", 2), "group": ("GR", 1), "matrix": ("M", 1), "set": ("K", 1), "panel": ("PN", 1)}
        if not self.active or self.plain or kind not in prefix:
            return
        for v in values or []:
            v = _norm(v)
            if not v or (kind == "panel" and v in library_panel_names()):
                continue
            self._add(kind, v, *prefix[kind])
            code = self.codes[kind].get(v)
            if code:
                self.backward[code] = v

    def add_withheld(self, texts) -> None:
        """Text that never leaves, for every provider (a session name or operator typed in a form or the
        conversation but not applied yet)."""
        if not self.active:
            return
        new = {_norm(t) for t in texts or [] if _norm(t)}
        new -= set(self.withheld)
        if new:
            self.withheld = sorted(set(self.withheld) | new, key=len, reverse=True)
            self.replacement.update({t: WITHHELD for t in new})

    def name_code(self, well_type, value):
        """The code of the name of a sample, control or standard (each kind has its own codes)."""
        return self.code(NAME_TABLE.get(well_type or "sample", "sample"), value)

    def code(self, kind: str, value):
        v = _norm(value)
        if not v:
            return value
        if kind == "set" and v == "1":
            return "1"
        if self.plain and isinstance(value, str):
            return self.hide(value)
        return self.codes[kind].get(v, value)

    def curve_key(self, key: str) -> str:
        if not self.active or "@" not in str(key):
            return key
        bead, s = str(key).split("@", 1)
        return f"{bead}@{self.code('set', s)}"

    # ---- coded copies -----------------------------------------------------------------------------------------
    def hide(self, text: str, *, coding=False) -> str:
        """Free text (the operator's question, the details of an item of review): remove withheld text and replace
        known names by codes, without regard to case."""
        if not self.active or not text:
            return text
        text = private_spans(text, coding=coding)
        for item in self.withheld:
            text = re.sub(r"(?<![\w])" + re.escape(item) + r"(?![\w])", self.replacement.get(item, WITHHELD), text,
                          flags=re.I if len(item) >= 3 else 0)
        pairs = [(name, code) for table in self.codes.values() for name, code in table.items()]
        pairs += list(self.item_ids.items())
        for name, code in sorted(pairs, key=lambda p: len(p[0]), reverse=True):
            # Short names are replaced only when typed exactly, so that 'a' never replaces the article.
            flags = re.I if len(name) >= 3 else 0
            pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", flags)
            if any(c.isdigit() for c in name):
                text = _except_quantities(pattern, code, text)
            else:
                text = pattern.sub(code, text)
        return neutral(text, coding=coding)

    def message(self, text: str) -> str:
        """Code every unrecognised token in outside-bound conversation text."""
        if not text or not self.active:
            return text
        register_message(self, text)
        if self.plain:
            return self.hide(text)
        safe, tokens = _vocabulary()

        def alias(token):
            if token not in self.tokens:
                n = len(self.tokens) + 1
                code = f"Z{n:04d}"
                while code in self.backward or code in self.literals or code in text:
                    n += 1
                    code = f"Z{n:04d}"
                self.tokens[token] = code
                self.backward[code] = token
            return self.tokens[token]

        # Literal strings such as S01 can themselves be identifiers. Protect
        # them before hide() inserts genuine, locally assigned aliases.
        text = CODE_RE.sub(lambda m: alias(m[0]), text)
        text = self.hide(text, coding=True)

        listed = set(_identifier_positions(text, tokens))

        def word(m):
            token = m[0]
            if m["quantity"]:
                # Preserve only a complete measurement. A number explicitly
                # introduced as an identifier can also end with unit letters.
                if re.search(r"(?:#|\b(?:id|mrn|no\.|record number|identifier))\s*[:=(]?\s*$", text[:m.start()], re.I):
                    return alias(token)
                if m.start() in listed and re.fullmatch(r"\d+[^\W\d_]+", token):
                    return alias(token)
                if re.search(r"\d\s+\d|\d[.,'’]\d+[.,'’]\d", token):
                    return alias(token)
                return token
            if m["term"] or token in self.backward or _PUBLIC_CODE.fullmatch(token):
                return token
            if token in safe or (token.istitle() and len(token) > 1 and token.lower() in safe and
                                 _sentence_start(text, m.start())):
                return token
            return alias(token)
        return tokens.sub(word, text)

    def _code_sample_key(self, s: dict) -> str:
        """The key of one line of results in the coded copy: name, group, dilution, matrix and calibration set,
        so that two lines that differ in any of these never share a key."""
        name = self.name_code(s.get("type"), s.get("name")) or ""
        group = self.code("group", s.get("group")) or ""
        dil = s.get("dilution")
        try:
            dil_text = "" if dil is None else f"{float(dil):g}"
        except (TypeError, ValueError):
            dil_text = ""
        matrix = self.code("matrix", s.get("matrix")) or ""
        cal = self.code("set", s.get("set")) or ""
        return "|".join((str(name), str(group), dil_text, str(matrix), str(cal)))

    def _code_analysis(self) -> dict:
        a = copy.deepcopy(self.raw_analysis)
        for b in a.get("beads") or []:
            for k in ("analyte", "unit"):
                if b.get(k):
                    b[k] = self.message(b[k])
        files = a.get("files") or {}
        if files.get("text"):
            files["text"] = self.message(files["text"])
        if files.get("panels"):
            files["panels"] = [self.message(x) for x in files["panels"]]
        for w in a.get("wells") or []:
            w["name"] = self.name_code(w.get("type"), w.get("name")) if w.get("name") else w.get("name")
            w["group"] = self.code("group", w.get("group")) if w.get("group") else w.get("group")
            if w.get("matrix"):
                w["matrix"] = self.code("matrix", w["matrix"])
            if w.get("set") not in (None, ""):
                w["set"] = self.code("set", w["set"])
            for k in ("file", "note", "notes", "label"):
                w.pop(k, None)
        key_map, used = {}, set()
        for s in a.get("samples") or []:
            old = s.get("key")
            for f, kind in (("group", "group"), ("matrix", "matrix"), ("set", "set")):
                if s.get(f) not in (None, ""):
                    s[f] = self.code(kind, s[f])
            if s.get("name") not in (None, ""):
                s["name"] = self.name_code(s.get("type"), s["name"])
            new = self._code_sample_key(s)
            n = 2
            while new in used:                   # two lines that are alike in every field still get their own key
                new = f"{self._code_sample_key(s)}#{n}"
                n += 1
            used.add(new)
            s["key"] = new
            key_map[old] = s["key"]
            self.sample_keys[old] = s["key"]
            s.pop("label", None)
        t = a.get("summary") or {}
        cols = t.get("columns") or []
        if "key" in cols:
            i = cols.index("key")
            for r in t.get("rows") or []:
                if isinstance(r, list) and i < len(r):
                    r[i] = key_map.get(r[i], self.message(str(r[i])))
        for d in a.get("dilutions") or []:
            for f, kind in (("group", "group"), ("set", "set")):
                if d.get(f) not in (None, ""):
                    d[f] = self.code(kind, d[f])
            if d.get("name") not in (None, ""):
                d["name"] = self.name_code(d.get("type"), d["name"])
        if a.get("sets"):
            a["sets"] = [self.code("set", s) for s in a["sets"]]
        curves = {}
        for key, c in (a.get("curves") or {}).items():
            if c.get("set") not in (None, ""):
                c["set"] = self.code("set", c["set"])
            for pt in c.get("points") or []:
                pt.pop("reason", None)
            curves[self.curve_key(key)] = c
        if "curves" in a:
            a["curves"] = curves
        for item in a.get("review") or []:
            kind = item_kind(item)
            item["kind"] = kind
            if item.get("id") is not None:
                item["id"] = self.item_ids.get(str(item["id"]), item["id"])
            with_text = kind in TEXT_KINDS and item.get("stage") in TEXT_STAGES
            if with_text:
                for f in ("title", "detail"):
                    if item.get(f):
                        item[f] = self.message(item[f])
            else:
                item["title"] = GENERIC_TITLES.get(kind, GENERIC_OTHER)
                item["detail"] = ""
            for act in item.get("actions") or []:
                if act.get("label"):
                    act["label"] = self.message(act["label"]) if with_text else ""
                edit = act.get("edit") if isinstance(act.get("edit"), dict) else {}
                if "item" in edit:
                    edit["item"] = self.item_ids.get(str(edit["item"]), edit["item"])
                edit.pop("note", None)
            item.pop("note", None)
        a.pop("guidance", None)
        return a

    def _code_state(self) -> dict:
        session = self.raw_state.get("session") or {}
        kept = {k: copy.deepcopy(session[k]) for k in ("channels", "gating", "signal", "limits", "quant", "gates",
                                                        "bands", "curves") if k in session}
        panel = copy.deepcopy(session.get("panel") or {})
        if panel.get("name"):
            panel["name"] = self.code("panel", panel["name"])
        if panel.get("unit"):
            panel["unit"] = self.message(panel["unit"])
        for key in ("source", "sources", "note", "notes", "top_note", "file"):
            panel.pop(key, None)
        for b in (panel.get("beads") or []) + (panel.get("pending") or []):
            b.pop("note", None)
            if b.get("analyte"):
                b["analyte"] = self.message(b["analyte"])
        kept["source"] = {"channel_names": [self.message(x) for x in
                                            (session.get("source") or {}).get("channel_names") or []]}
        kept["channels"] = {k: self.message(v) if isinstance(v, str) else v
                            for k, v in (kept.get("channels") or {}).items()}
        kept["panel"] = panel
        wells = {}
        for k, w in (session.get("wells") or {}).items():
            if not isinstance(w, dict):
                continue
            w = {f: v for f, v in w.items() if f not in ("note", "notes", "file", "label")}
            for f, kind in (("group", "group"), ("matrix", "matrix"), ("set", "set")):
                if w.get(f) not in (None, ""):
                    w[f] = self.code(kind, w[f])
            if w.get("name") not in (None, ""):
                w["name"] = self.name_code(w.get("type"), w["name"])
            wells[k] = w
        kept["wells"] = wells
        return {"rev": self.raw_state.get("rev"), "session": kept}

    def _result_names(self) -> None:
        """R01, R02, ... in the facts stand for the lines of results; their names for the answer."""
        for i, s in enumerate(self.raw_analysis.get("samples") or []):
            if not s.get("key"):
                continue
            parts = [_norm(s.get("name")), _norm(s.get("group"))]
            dil = s.get("dilution")
            try:
                if dil not in (None, ""):
                    parts.append(f"1:{float(dil):g}")
            except (TypeError, ValueError):
                pass
            parts.append(_norm(s.get("matrix")))
            if _norm(s.get("set")) not in ("", "1"):
                parts.append(f"set {_norm(s.get('set'))}")
            self.result_names[f"R{i + 1:02d}"] = ", ".join(p for p in parts if p)

    # ---- the way back ----------------------------------------------------------------------------------------
    def figure_map(self) -> dict[str, str]:
        """Figures are drawn from the coded copy, so no further renaming is needed."""
        return {}

    def restore(self, value):
        """Replace codes by names in a text, or in every text of a nested answer."""
        if not self.active:
            return value
        if isinstance(value, str):
            def back(m):
                code = m.group(1)
                return self.backward.get(code) or self.result_names.get(code) or code
            # Codes inside a reference to a fact stay, so that the reference still resolves.
            out, pos = [], 0
            for m in REF_RE.finditer(value):
                out.append(CODE_RE.sub(back, value[pos:m.start()]))
                out.append(m.group(0))
                pos = m.end()
            out.append(CODE_RE.sub(back, value[pos:]))
            return "".join(out)
        if isinstance(value, list):
            return [self.restore(v) for v in value]
        if isinstance(value, dict):
            return {k: self.restore(v) for k, v in value.items()}
        return value

    def legend(self) -> list[dict]:
        out = [{"code": code, "name": name} for code, name in self.backward.items()]
        out += [{"code": code, "name": name} for code, name in self.result_names.items()]
        return out
