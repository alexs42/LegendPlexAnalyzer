"""The tasks of the Assistant and the exchange with the model.

One exchange: the application renders the plots of the task (for a vision model: larger text, plain axes, axes
cropped to the clusters), writes the facts as ``key = value`` lines, and sends both with the instructions of the
task to the chosen provider. The model answers in a fixed JSON schema. When it asks for more (``requests``), the
application serves its read-only tools and asks again, for at most four rounds. A reply that does not match the
schema gets one repair attempt. Proposals are checked against a closed list and translated into the edits of the
application (or into a comparison that only shows an effect); references to facts are filled in; numbers
written directly are checked; and codes that replaced names are translated back.

Every exchange produces a record for the session log: task, provider, model, thinking level, prompt version,
where the data went, what was sent (texts in full, images by kind and checksum) and what came back.
"""
from __future__ import annotations

import base64
import hashlib
import re
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import chat as CH
from . import context as C
from . import evidence as E
from . import pending as P
from . import design
from .ground import ground_text
from .providers import LOCATION_WORDS, CancelToken, Options, ProviderError
from .redact import QUESTION_NOTE, Redactor, question_note, register_message
from .usage import NETWORK, OUTSIDE, SPREADSHEET

VERDICTS = ["ok", "check", "problem", "cannot_tell"]
FINDING_KINDS = ["none", "oval_off_core", "oval_on_debris", "two_clusters_in_oval", "cluster_displaced",
                 "band_off_peak", "band_spans_two_peaks", "two_reporter_populations", "picture_inadequate",
                 "standard_out_of_order", "replicate_outlier", "no_plateau", "curve_poorly_determined", "other"]
ACTIONS = ["refit_gate", "clear_well_gate", "refit_band", "set_gating", "set_curve", "show_effect",
           "choose_population", "set_limits", "exclude_standard", "include_standard"]
ALL_ACTIONS = frozenset(ACTIONS)
GATE_ACTIONS = frozenset({"refit_gate", "clear_well_gate", "refit_band", "show_effect"})
CURVE_ACTIONS = frozenset({"set_curve", "show_effect"})
TOOLS = ["well_facts", "gate_plot", "curve_plot", "sample_results", "review_items"]
MAX_ROUNDS = 4
MAX_REQUESTS_PER_ROUND = 3
TIGHTNESS_STEP = 0.05
TIGHTNESS_RANGE = (0.05, 0.60)


def _str() -> dict:
    return {"type": "string"}


ANSWER_SCHEMA: dict = {
    "type": "object", "additionalProperties": False,
    "required": ["answer", "fill", "questions", "go_to", "apply_pending", "findings", "proposals", "requests"],
    "properties": {
        "answer": _str(),
        "fill": CH.FILL_SCHEMA,
        "questions": CH.QUESTIONS_SCHEMA,
        "go_to": CH.GO_TO_SCHEMA,
        "apply_pending": {"type": "boolean"},
        "findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["target", "well", "size", "bead", "what", "evidence", "verdict", "kind", "confidence"],
            "properties": {"target": _str(), "well": _str(), "size": _str(), "bead": _str(),
                           "what": _str(), "evidence": _str(),
                           "verdict": {"type": "string", "enum": VERDICTS},
                           "kind": {"type": "string", "enum": FINDING_KINDS},
                           "confidence": {"type": "number"}}}},
        "proposals": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["action", "well", "size", "bead", "model", "direction", "value", "why"],
            "properties": {"action": {"type": "string", "enum": ACTIONS}, "well": _str(), "size": _str(),
                           "bead": _str(), "model": _str(), "direction": _str(), "value": _str(), "why": _str()}}},
        "requests": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["tool", "args"],
            "properties": {"tool": {"type": "string", "enum": TOOLS},
                           "args": {"type": "object", "additionalProperties": False,
                                    "required": ["well", "bead", "sample"],
                                    "properties": {"well": _str(), "bead": _str(), "sample": _str()}}}}},
    },
}

TASKS = {
    "documents": {"prompt": "documents", "title": "Propose set-up", "needs": ["_documents"]},
    "chat": {"prompt": "chat", "title": "Conversation", "needs": ["message"]},
    "gates_well": {"prompt": "gates_well", "title": "Review the gates of one well", "needs": ["well"]},
    "gates_plate": {"prompt": "gates_well", "title": "Review the gates of all wells", "needs": []},
    "gates_sheet": {"prompt": "gates_sheet", "title": "Review the contact sheet of the plate", "needs": []},
    "curve": {"prompt": "curve", "title": "Review a standard curve", "needs": ["bead"]},
    "explain_item": {"prompt": "explain_item", "title": "Explain an item of review", "needs": ["item"]},
    "summary": {"prompt": "summary", "title": "Summarise the results", "needs": []},
    "dilutions": {"prompt": "dilutions", "title": "Suggest dilutions for a repeat", "needs": []},
    "question": {"prompt": "question", "title": "Question about the current view", "needs": ["question"]},
}
# Tasks whose judgement must be independent of the rule-based verdicts of the application.
INDEPENDENT = {"gates_well", "gates_plate", "gates_sheet", "curve"}

PROMPT_DIR = Path(__file__).with_name("prompts")


def prompt_text(name: str) -> str:
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")


KNOWLEDGE = ("assay", "app", "system")


def system_prompt() -> str:
    """The constant part of every request: background of the assay, the program, then rules and answer form. It
    comes first and never changes within a session, so that a server can reuse its cache of this prefix."""
    return "\n\n".join(prompt_text(n) for n in KNOWLEDGE)


def prompt_version(task: str) -> str:
    """A version derived from the content of the instructions and the answer schema."""
    name = TASKS.get(task, {"prompt": task})["prompt"]
    h = hashlib.sha256()
    h.update(system_prompt().encode("utf-8"))
    h.update(prompt_text(name).encode("utf-8"))
    h.update(json.dumps(ANSWER_SCHEMA, sort_keys=True).encode("utf-8"))
    return h.hexdigest()[:10]


# --------------------------------------------------------------------------------------------------------------
# Reading and checking the answer
# --------------------------------------------------------------------------------------------------------------
def normalise_answer(obj: Any) -> Any:
    """Fill in empty fields and coerce plain types, without changing anything the model decided."""
    if not isinstance(obj, dict):
        return obj
    out = {"answer": str(obj.get("answer") or ""), "fill": [], "questions": [], "go_to": {},
           "apply_pending": bool(obj.get("apply_pending") is True), "findings": [], "proposals": [],
           "requests": []}
    out["fill"] = [f for f in obj.get("fill") or [] if isinstance(f, dict)]
    for f in out["fill"]:
        for k, empty in (("form", ""), ("wells", []), ("preset", ""), ("values", []), ("beads", []), ("why", "")):
            f.setdefault(k, empty)
    for q in obj.get("questions") or []:
        if not isinstance(q, dict):
            continue
        wells = q.get("wells")
        out["questions"].append({
            "text": str(q.get("text") or ""), "options": [str(o) for o in q.get("options") or []],
            "field": str(q.get("field") or ""), "value": str(q["value"]) if q.get("value") is not None else "",
            "wells": wells if isinstance(wells, list) and all(isinstance(w, str) for w in wells) else []})
    g = obj.get("go_to") if isinstance(obj.get("go_to"), dict) else {}
    out["go_to"] = {k: str(g.get(k) or "") for k in ("step", "tab", "well", "bead")}
    for f in obj.get("findings") or []:
        if not isinstance(f, dict):
            out["findings"].append(f)
            continue
        g = {k: ("" if f.get(k) is None else str(f.get(k))) for k in
             ("target", "well", "size", "bead", "verdict", "kind", "what", "evidence")}
        g["verdict"] = g["verdict"].strip().lower()
        g["kind"] = g["kind"].strip().lower()
        g["well"] = g["well"].strip().upper()
        g["size"] = g["size"].strip().upper()
        g["bead"] = g["bead"].strip().upper()
        try:
            g["confidence"] = min(max(float(f.get("confidence", 0.5)), 0.0), 1.0)
        except (TypeError, ValueError):
            g["confidence"] = 0.5
        out["findings"].append(g)
    for p in obj.get("proposals") or []:
        if not isinstance(p, dict):
            out["proposals"].append(p)
            continue
        q = {k: ("" if p.get(k) is None else str(p.get(k))) for k in
             ("action", "well", "size", "bead", "model", "direction", "value", "why")}
        q["well"], q["size"], q["bead"] = q["well"].strip().upper(), q["size"].strip().upper(), q["bead"].strip().upper()
        out["proposals"].append(q)
    for r in obj.get("requests") or []:
        if not isinstance(r, dict):
            out["requests"].append(r)
            continue
        args = r.get("args") if isinstance(r.get("args"), dict) else {}
        out["requests"].append({"tool": str(r.get("tool") or ""),
                                "args": {k: str(args.get(k) or r.get(k) or "") for k in ("well", "bead", "sample")}})
    return out


def answer_problems(obj: Any, *, require_text: bool = True) -> list[str]:
    from .providers.base import validate
    if not isinstance(obj, dict):
        return ["The answer is not a JSON object."]
    problems = validate(obj, ANSWER_SCHEMA)
    if require_text and not problems and len(re.findall(r"[^\W\d_]", str(obj.get("answer") or ""))) < 1:
        problems = ["The field answer holds no reply; write the reply to the scientist there."]
    return problems


def _gating_tightness(analysis: dict, state: dict | None) -> float:
    for source in (analysis.get("settings") or {}, ((state or {}).get("session") or {}).get("settings") or {}):
        g = source.get("gating") if isinstance(source, dict) else None
        if isinstance(g, dict) and isinstance(g.get("tightness"), (int, float)):
            return float(g["tightness"])
    return 0.20


def requested_standards(message: str, analysis: dict) -> list[dict]:
    """Translate explicit requests only, including the blank, which is level zero.
    An old instruction, question about an effect, or a name in a file cannot authorise a proposal.
    """
    if re.search(r"\b(?:never|not|don't|don’t|without|if|whether|effect|should|why)\b", message, re.I):
        return []
    verbs = {"exclude_standard": r"exclud(?:e|ing)|omit(?:ting)?|remov(?:e|ing)|drop(?:ping)?|"
                                 r"(?:leave|leaving|take|taking)\s+out",
             "include_standard": r"includ(?:e|ing)|restor(?:e|ing)|(?:put|take|add)\s+back"}
    actions = [k for k, pattern in verbs.items() if re.search(r"\b(?:" + pattern + r")\b", message, re.I)]
    if len(actions) != 1:
        return []
    wells = C.wells_by_id(analysis)
    ids = list(dict.fromkeys(re.findall(r"\b[A-H](?:1[0-2]|[1-9])\b", message.upper())))
    targets = [w for w in ids if (wells.get(w) or {}).get("type") in ("standard", "blank")
               and not re.search(r"\bbead\s+" + w + r"\b", message, re.I)]
    names = [b["id"] for b in analysis.get("beads") or []
             if (b["id"] in ids and b["id"] not in targets) or
             (b.get("analyte") and E.Words([message]).has_name(b["analyte"]))]
    if not names and re.search(r"\b(?:for|on)\s+(?!all\b|every\b|the whole\b)\w", message, re.I):
        return []
    return [{"action": actions[0], "well": well, "bead": bead, "why": f"Requested for standard well {well}."}
            for well in targets for bead in names or ["all"]]


def translate_proposals(answer: dict, analysis: dict, state: dict | None, scope: dict) -> list[dict]:
    """Check each proposal against the closed list and the plate, and translate it into edits.

    ``scope`` limits what a task may touch: ``wells`` and ``beads`` (lists, or None for any) and ``plate``
    (whether a change to all wells of the plate may be proposed; only the review of the whole plate allows it).
    A task about one well fills in that well when a proposal names none, so that a question about one well can
    never turn into a change of the whole plate.
    """
    wells = C.wells_by_id(analysis)
    beads = set(C.bead_ids(analysis))
    sizes = {b.get("size") for b in analysis.get("beads") or []}
    curves = analysis.get("curves") or {}
    out = []
    proposals = answer.get("proposals") or []
    if "requested_standards" in scope:
        proposals = scope["requested_standards"] + [p for p in proposals if p.get("action") not in
                                                   ("include_standard", "exclude_standard")]
    for p in proposals:
        q = dict(p)
        q.update({"valid": False, "problem": "", "edits": None, "preview_edits": None, "apply": False})
        action, well, size, bead = p.get("action"), p.get("well", ""), p.get("size", ""), p.get("bead", "")
        only = scope.get("wells") if scope.get("wells") and len(scope["wells"]) == 1 else None
        plate_ok = bool(scope.get("plate"))
        if not well and only and action in ("refit_gate", "clear_well_gate", "refit_band", "show_effect"):
            well = only[0]
            q["well"] = well

        def fail(msg):
            q["problem"] = msg
            out.append(q)

        if action not in ACTIONS:
            fail("This action is not one the Assistant may propose.")
            continue
        if scope.get("actions") is not None and action not in scope["actions"]:
            fail("This kind of proposal does not belong to the question that was asked; it was dropped.")
            continue
        if bead.upper() == "ALL" and action not in ("exclude_standard", "include_standard"):
            fail("A change to all analytes at once cannot be proposed; it was dropped.")
            continue
        if action in ("exclude_standard", "include_standard") and not scope.get("asked_exclusion"):
            fail("Leaving out or taking back a standard is proposed only when the scientist asked for it.")
            continue
        if well and well not in wells:
            fail(f"There is no well {well} on this plate.")
            continue
        if well and scope.get("wells") is not None and well not in scope["wells"]:
            fail(f"Well {well} lies outside the question that was asked.")
            continue
        if bead and bead not in beads and bead.upper() != "ALL":
            fail(f"There is no bead {bead} in this panel.")
            continue
        if bead and scope.get("beads") is not None and bead not in scope["beads"] and not (
                scope.get("beads") == [] and action == "show_effect"):
            fail(f"Bead {bead} lies outside the question that was asked.")
            continue
        both = action == "refit_gate" and size.upper() == "ALL"
        if both and not well:
            fail("Fitting ovals and bands together is proposed for one well; this proposal names none.")
            continue
        if action in ("refit_gate", "clear_well_gate") and size not in sizes and not both:
            fail("The proposal does not name a size class of this panel.")
            continue
        if action in ("refit_gate", "refit_band") and not well and not plate_ok:
            fail("A change to all wells of the plate can be proposed only when the whole plate is reviewed; "
                 "this proposal names no well.")
            continue
        if action == "set_gating" and not plate_ok:
            fail("Making all ovals of the plate tighter or looser can be proposed only when the whole plate is "
                 "reviewed.")
            continue
        if action == "refit_gate" and both:
            q["edits"] = [{"type": "refit_gate", "scope": well, "size": "all", "bands": True}]
        elif action == "refit_gate":
            q["edits"] = [{"type": "refit_gate", "scope": well or "plate", "size": size}]
        elif action == "clear_well_gate":
            if not well:
                fail("Returning to the plate oval needs a well.")
                continue
            q["edits"] = [{"type": "clear_well_gate", "well": well, "size": size}]
        elif action == "refit_band":
            if not bead or bead not in beads:
                fail("Fitting a band again needs a bead.")
                continue
            q["edits"] = [{"type": "refit_band", "scope": well or "plate", "bead": bead}]
        elif action == "set_gating":
            direction = (p.get("direction") or "").lower()
            if direction not in ("tighter", "looser"):
                fail("Changing the ovals of the plate needs the direction tighter or looser.")
                continue
            cur = _gating_tightness(analysis, state)
            new = cur + (TIGHTNESS_STEP if direction == "tighter" else -TIGHTNESS_STEP)
            new = round(min(max(new, TIGHTNESS_RANGE[0]), TIGHTNESS_RANGE[1]), 3)
            if abs(new - cur) < 1e-9:
                fail("The ovals are already at the limit of that direction.")
                continue
            q["edits"] = [{"type": "set_gating", "tightness": new}]
        elif action == "set_curve":
            model = p.get("model") or ""
            if model not in ("4PL", "5PL", "auto"):
                fail("The curve model must be 4PL, 5PL or auto.")
                continue
            if not bead:
                fail("Changing the curve model needs a bead.")
                continue
            key = bead if bead in curves or bead.upper() == "ALL" else None
            if key is None:
                fail(f"There is no standard curve for {bead}.")
                continue
            q["edits"] = [{"type": "set_curve", "bead": "all" if bead.upper() == "ALL" else bead, "model": model}]
        elif action == "choose_population":
            which = (p.get("value") or p.get("direction") or "").lower()
            if not (well and bead and bead in beads and which in ("main", "lower", "upper", "all")):
                fail("Choosing a population needs a well, a bead and main, lower, upper or all.")
                continue
            q["edits"] = [{"type": "choose_population", "well": well, "bead": bead, "which": which}]
        elif action == "set_limits":
            preset = (p.get("value") or p.get("model") or "").lower()
            if preset not in ("exploratory", "stricter"):
                fail("The limits are set to the preset exploratory or stricter.")
                continue
            q["edits"] = [{"type": "set_limits", "preset": preset}]
        elif action in ("exclude_standard", "include_standard"):
            if not well or (wells.get(well) or {}).get("type") not in ("standard", "blank"):
                fail("Leaving out or taking back concerns a standard well.")
                continue
            q["edits"] = [{"type": action, "well": well, "bead": bead or "all"}]
        elif action == "show_effect":
            if not well:
                fail("Showing an effect needs a well.")
                continue
            w = wells[well]
            if w.get("type") == "standard":
                q["preview_edits"] = [{"type": "exclude_standard", "well": well, "bead": bead or "all"}]
            elif bead:
                q["preview_edits"] = [{"type": "choose_population", "well": well, "bead": bead, "which": which}
                                      for which in ("lower", "upper", "all")]
            else:
                fail("Showing the populations of a sample well needs a bead.")
                continue
        q["valid"] = True
        q["apply"] = q["edits"] is not None
        out.append(q)
    return out


# --------------------------------------------------------------------------------------------------------------
# The session as the Assistant sees it
# --------------------------------------------------------------------------------------------------------------
class View:
    """What a task reads from a session: the coded copy of analysis and state (see ``redact``), and figures for a
    vision model drawn from that copy. The events of the wells carry no names and are read from the session."""

    def __init__(self, handle, coder: Redactor | None = None, names: str = "codes"):
        self.handle = handle
        raw_analysis = handle.analysis()
        try:
            raw_state = handle.state()
        except Exception:  # noqa: BLE001 - the state is optional context
            raw_state = {}
        self.coder = coder if coder is not None else Redactor(raw_analysis, raw_state, names=names)
        self.analysis = self.coder.analysis
        self.state = self.coder.state
        self.events = _event_source(handle, raw_state)

    def curve_key(self, bead, well=None):
        """Resolve the same set as the page, in the provider's namespace."""
        key = self.coder.curve_key(bead)
        if "@" in key:
            return key
        sets = self.analysis.get("sets") or ["1"]
        chosen = (C.wells_by_id(self.analysis).get(well) or {}).get("set")
        active = chosen if chosen in sets else sets[0]
        full = f"{key}@{active}"
        return full if active != "1" and full in self.analysis.get("curves", {}) else key

    def figure(self, kind: str, **args) -> bytes:
        args = {k: v for k, v in args.items() if v not in (None, "")}
        return render_for_model(kind, self.state, self.analysis, self.events, **args)


def _event_source(handle, raw_state):
    """The events of single wells: the handle's own source, or the engine of a server session."""
    fn = getattr(handle, "event_source", None)
    if callable(fn):
        return fn()
    engine = getattr(handle, "engine", None)
    if engine is not None:
        from ..server.backend import WellEvents
        return WellEvents(engine, getattr(handle, "_state", None) or raw_state)
    return None


def render_for_model(kind: str, state: dict, analysis: dict, events, **args) -> bytes:
    """Every figure a model receives is drawn here, from the coded copy."""
    from ..export import figures
    return figures.render(kind, state, analysis, events, fmt="png", theme="light", for_model=True, **args)


def gate_images(view: View, well: str) -> list[Callable[[], dict]]:
    """The gates of a well for a vision model, as two images: the size gates, then the identity bands."""
    return [lambda: _image(view, "gates", f"gates_{well}_scatter.png", well=well, part="scatter"),
            lambda: _image(view, "gates", f"gates_{well}_identity.png", well=well, part="identity")]


def _image(view: View, kind: str, name: str, **args) -> dict:
    png = view.figure(kind, **args)
    return {"type": "image", "png": png, "name": name, "kind": kind, "args": args,
            "sha256": hashlib.sha256(png).hexdigest()}


# --------------------------------------------------------------------------------------------------------------
# Preparing one task
# --------------------------------------------------------------------------------------------------------------
def _asked_wells(message: str, analysis: dict) -> list[str]:
    """An explicit well outranks the selection. Do not read a bead or standard level as a well."""
    wells = []
    for m in re.finditer(r"\b[a-h](?:1[0-2]|[1-9])\b", message, re.I):
        before, w = message[:m.start()], m[0].upper()
        if re.search(r"\b(?:bead|code|level|standard)\s*$", before, re.I):
            continue
        if not re.search(r"\bwells?\s*$", before, re.I) and (w in C.bead_ids(analysis) or w.startswith("C")):
            continue
        if w not in wells:
            wells.append(w)
    return wells


def _unsupported_count(text, target, analysis, state):
    if not target or not re.search(r"too few|too low|insufficient|not enough|low bead|below (?:the )?(?:minimum|threshold)", text, re.I):
        return False
    floor = ((state.get("session") or {}).get("signal") or {}).get("min_beads", 30)
    used = [r.get("n_used", r.get("n")) for r in C.rows(analysis.get("signals")) if r["well"] == target]
    return bool(used and all(n is not None and n >= floor for n in used))


def prepare(task: str, args: dict, view: View, *, images: bool = True, verdicts: bool | None = None,
            image_override: list | None = None) -> tuple[C.Facts, list[dict], str, dict]:
    """Facts, images, task instructions and scope of one task."""
    a = view.analysis
    verdicts = (task not in INDEPENDENT) if verdicts is None else verdicts
    facts = C.Facts()
    imgs: list[dict] = []
    scope: dict = {"wells": None, "beads": None, "plate": False, "actions": set()}
    instructions = prompt_text(TASKS[task]["prompt"])
    targets = _asked_wells(args.get("message") or args.get("question") or "", a) if task in ("chat", "question") else []
    if targets and (task != "chat" or CH.is_question_only(args.get("message") or "") or
                    (args.get("view") or {}).get("step") not in (None, "plate")):
        instructions += (" Answer about " + ", ".join(targets) + " using only their current well facts. "
                         "Do not transfer a count, dilution or issue from another well or an earlier answer.")
    if task == "documents":
        instructions, rendered = design.request(args["_documents"], view, instructions)
        return facts, rendered, instructions, scope
    if task == "gates_well":
        well = args["well"]
        C.panel_facts(a, facts)
        C.well_facts(a, well, verdicts=verdicts, facts=facts)
        imgs.extend(gate_images(view, well))
        scope = {"wells": [well], "beads": None, "plate": False, "actions": GATE_ACTIONS}
        instructions = instructions.replace("{well}", well)
    elif task == "gates_sheet":
        C.sheet_facts(a, verdicts=verdicts, facts=facts)
        imgs.append(lambda: _image(view, "contact_sheet", "contact_sheet.png"))
        scope = {"wells": None, "beads": None, "plate": True, "actions": GATE_ACTIONS | {"set_gating"}}
    elif task == "curve":
        key = view.curve_key(args["bead"], args.get("well"))
        C.curve_facts(a, key, verdicts=verdicts, facts=facts)
        imgs.append(lambda: _image(view, "curve", f"curve_{key}.png", bead=key))
        bead = (a.get("curves") or {}).get(key, {}).get("bead") or key.split("@")[0]
        std = [p.get("well") for p in (a.get("curves") or {}).get(key, {}).get("points") or []]
        scope = {"wells": std, "beads": [bead], "plate": False, "actions": CURVE_ACTIONS}
        instructions = instructions.replace("{bead}", bead)
    elif task == "explain_item":
        wanted = view.coder.item_ids.get(str(args.get("item")), args.get("item"))
        item = next((i for i in a.get("review") or [] if i.get("id") == wanted), None)
        if item is None:
            raise ProviderError("This item of review no longer exists.", "bad_request")
        C.review_facts(a, item=item["id"], facts=facts)
        w = (item.get("wells") or [None])[0]
        b = (item.get("beads") or [None])[0]
        stage = item.get("stage") or ""
        if w and stage in ("gates", "gating", "signals", "plate", ""):
            C.well_facts(a, w, verdicts=True, facts=facts)
            imgs.append(lambda: _image(view, "gates", f"gates_{w}.png", well=w))
        elif b and b in (a.get("curves") or {}):
            C.curve_facts(a, b, verdicts=True, facts=facts)
            imgs.append(lambda: _image(view, "curve", f"curve_{b}.png", bead=b))
        elif w:
            C.well_facts(a, w, verdicts=True, facts=facts)
        scope = {"wells": item.get("wells") or [], "beads": item.get("beads") or [], "plate": False,
                 "actions": (GATE_ACTIONS if stage in ("gates", "gating", "signals", "plate", "") else set()) |
                 (CURVE_ACTIONS if b and b in (a.get("curves") or {}) else set())}
    elif task == "summary":
        C.panel_facts(a, facts)
        C.results_facts(a, facts=facts)
        imgs.append(lambda: _image(view, "results", "results.png"))
    elif task == "dilutions":
        C.dilution_facts(a, facts=facts)
        C.results_facts(a, facts=facts)
    elif task == "question":
        v = args.get("view") or {}
        well, bead, sample = v.get("well") or args.get("well"), v.get("bead") or args.get("bead"), \
            v.get("sample") or args.get("sample")
        if targets:
            well, sample = targets[0], None
        step = v.get("step") or ""
        if bead:
            bead = view.curve_key(bead, well) if step == "curves" else view.coder.curve_key(bead)
        if sample:
            sample = view.coder.sample_keys.get(sample, sample)
        scope = {"wells": [well] if well else [], "beads": [bead.split("@")[0]] if bead else [], "plate": False,
                 "actions": (GATE_ACTIONS if well else set()) | (CURVE_ACTIONS if bead else set())}
        C.panel_facts(a, facts)
        for w in targets or ([well] if well else []):
            C.well_facts(a, w, verdicts=True, facts=facts)
        scope["targets"] = targets
        if bead and bead in (a.get("curves") or {}):
            C.curve_facts(a, bead, verdicts=True, facts=facts)
        if sample:
            C.sample_facts(a, sample, facts=facts)
        if targets and len(targets) == 1 and step != "curves":
            imgs.append(lambda: _image(view, "gates", f"gates_{well}.png", well=well))
        elif step == "results" or (not well and not bead):
            imgs.append(lambda: _image(view, "results", "results.png"))
        elif step == "curves" and bead:
            imgs.append(lambda: _image(view, "curve", f"curve_{bead}.png", bead=bead))
        elif well:
            imgs.append(lambda: _image(view, "gates", f"gates_{well}.png", well=well))
        elif bead:
            imgs.append(lambda: _image(view, "curve", f"curve_{bead}.png", bead=bead))
    elif task == "chat":
        v = args.get("view") or {}
        step = (v.get("step") or "plate").lower()
        well, bead, sample = v.get("well"), v.get("bead"), v.get("sample")
        if bead:
            bead = view.curve_key(bead, well) if step == "curves" else view.coder.curve_key(bead)
        if sample:
            sample = view.coder.sample_keys.get(sample, sample)
        said = " ".join(args.get("said") or []) + " " + (args.get("message") or "")
        requested = requested_standards(args.get("message") or "", a)
        scope = {"wells": None, "beads": None, "plate": True, "actions": ALL_ACTIONS,
                 "asked_exclusion": bool(requested), "requested_standards": requested}
        facts.section("Where the scientist is")
        facts.add("view.step", step)
        session = view.state.get("session") or {}
        if (session.get("signal") or {}).get("min_beads") is not None:
            facts.add("signal.min_beads", session["signal"]["min_beads"], "minimum used beads per analyte and well")
        if (session.get("quant") or {}).get("combine"):
            facts.add("replicates.mean", session["quant"]["combine"])
        if v.get("tab"):
            facts.add("view.tab", v.get("tab"))
        question = args.get("message") or ""
        compare = (re.search(r"\b(?:versus|vs|between groups|highest|largest)\b", question, re.I)
                   or (re.search(r"\bcompar\w*\b", question, re.I) and
                       (re.search(r"\bgroups?\b", question, re.I) or
                        any(E.Words([question]).has_name(s["group"]) for s in a.get("samples", []) if s.get("group")))))
        groups = {s["group"] for s in a.get("samples", []) if s.get("group")}
        if targets and (step != "plate" or CH.is_question_only(question)) and (a.get("beads") or a.get("wells")):
            scope.update(targets=targets, wells=targets, plate=False)
            C.panel_facts(a, facts)
            for w in targets:
                C.well_facts(a, w, verdicts=True, facts=facts)
            if step == "gates" and len(targets) == 1 and targets[0] in C.wells_by_id(a):
                imgs.extend(gate_images(view, targets[0]))
        elif compare and len(groups) > 1 and step == "results":
            words = E.Words([question])
            focus = [b["id"] for b in a.get("beads", []) if b.get("analyte") and words.has_name(b["analyte"])
                     or words.has_name(b["id"])]
            C.panel_facts(a, facts)
            scope["comparison"] = C.group_facts(a, facts, focus)
            C.curves_brief(a, facts=facts)
            instructions += (" The program will append the exact per-group figures, sample names, maxima and "
                             "bounds. Give the biological interpretation in words only. Do not repeat numbers or "
                             "donor names. Do not infer a difference when comparison is limited by censoring.")
        elif step == "plate" or not (a.get("beads")):
            raw_files = ((view.coder.raw_state.get("session") or {}).get("source") or {}).get("files") or []
            labels = coded_labels(view.coder, raw_files)
            CH.plate_facts(a, view.state, v, said, facts, labels=labels)
        else:
            C.panel_facts(a, facts)
            if well:
                C.well_facts(a, well, verdicts=True, facts=facts)
            if bead and bead in (a.get("curves") or {}):
                C.curve_facts(a, bead, verdicts=True, facts=facts)
            if sample:
                C.sample_facts(a, sample, facts=facts)
            definition = re.search(r"\b(?:mean|meaning|interpret|read)\b", question, re.I) and re.search(
                r"†|[<>]\s*x|\d+ of \d+ wells|not reportable|identity uncertain|dagger", question, re.I)
            if definition:
                instructions += (" Explain the notation in general. Give no example from the plate unless asked. "
                                 "Replicates refer to wells at the same dilution.")
            if step == "results" and not sample and not definition:
                C.results_facts(a, facts=facts)
            elif step in ("results", "curves", "signals"):
                C.curves_brief(a, facts=facts)
            C.review_facts(a, wells=[well] if well else None, facts=facts)
            if step == "gates" and well:
                imgs.extend(gate_images(view, well))
            elif step == "gates":
                imgs.append(lambda: _image(view, "contact_sheet", "contact_sheet.png"))
        if step == "curves" and bead and bead in (a.get("curves") or {}):
            imgs.append(lambda: _image(view, "curve", f"curve_{bead}.png", bead=bead))
    else:
        raise ProviderError(f"There is no task called '{task}'.", "bad_request")
    rendered = []
    if image_override is not None:
        rendered = list(image_override)
    elif images:
        rendered = [make() for make in imgs]
    return facts, rendered, instructions, scope


def coded_labels(coder: Redactor, files: list[dict]) -> dict:
    """The labels typed at the cytometer, as they may be sent. Inside the own network with plain names they go as
    typed (withheld text removed). When names are coded, the raw text never leaves: the importer's reading of each
    label goes instead, with its names coded (a label can hold a name that the plate map does not)."""
    if coder.plain or not coder.active:
        return {r.get("well"): coder.hide(r.get("label") or "") for r in files if r.get("well")}
    sug = ((coder.raw_state.get("session") or {}).get("suggestions") or {}).get("wells") or {}
    for kind, key in (("sample", "name"), ("group", "group"), ("matrix", "matrix")):
        coder.add_names(kind, [(v or {}).get(key) for v in sug.values()])
    out = {}
    for r in files:
        w = r.get("well")
        if not w:
            continue
        v = sug.get(w) or {}
        if not (r.get("label") or "").strip():
            out[w] = ""
        elif not v.get("type"):
            out[w] = "(label not read; not sent)"
        else:
            bits = [v["type"]]
            if v.get("level") is not None and v["type"] in ("standard", "blank"):
                bits.append(f"C{v['level']}")
            for k, kind in (("name", "sample"), ("group", "group"), ("matrix", "matrix")):
                if v.get(k):
                    bits.append(f"{k} {coder.code(kind, v[k])}")
            if v.get("dilution"):
                bits.append(f"1:{float(v['dilution']):g}")
            out[w] = "read as " + ", ".join(bits)
    return out


def serve_request(req: dict, view: View, verdicts: bool, codes_back: dict, *,
                  allow_plots: bool = True) -> tuple[C.Facts, list[dict], str]:
    """Serve one read-only tool. Returns facts, images and a sentence on what was served."""
    a = view.analysis
    tool, args = req.get("tool"), req.get("args") or {}
    well, bead, sample = args.get("well", "").upper(), args.get("bead", "").upper(), args.get("sample", "")
    f = C.Facts()
    wells = C.wells_by_id(a)
    if tool in ("gate_plot", "curve_plot") and not allow_plots:
        return f, [], "No additional plots are available. Judge from the evidence already provided."
    if tool == "well_facts" and well in wells:
        C.well_facts(a, well, verdicts=verdicts, facts=f)
        return f, [], f"Facts of well {well}."
    if tool == "gate_plot" and well in wells:
        C.well_facts(a, well, verdicts=verdicts, facts=f)
        return f, [make() for make in gate_images(view, well)], f"Gates of well {well}."
    if tool == "curve_plot" and bead in (a.get("curves") or {}):
        C.curve_facts(a, bead, verdicts=verdicts, facts=f)
        return f, [_image(view, "curve", f"curve_{bead}.png", bead=bead)], f"Standard curve of {bead}."
    if tool == "sample_results":
        key = codes_back.get(sample.upper())
        if key:
            C.sample_facts(a, key, facts=f)
            return f, [], f"Results of sample {sample.upper()}."
    if tool == "review_items":
        if not verdicts:
            return f, [], ("The items of review are not available in this task, because the review is meant to be "
                           "independent of the rules of the application.")
        C.review_facts(a, facts=f)
        return f, [], "Items of review."
    return f, [], "The requested well, bead or sample does not exist."


# --------------------------------------------------------------------------------------------------------------
# One exchange
# --------------------------------------------------------------------------------------------------------------
class Budget:
    """Time and cost limits of one task, shared by the calls of a plate review."""

    def __init__(self, seconds: float, cost_usd: float | None):
        self.deadline = time.monotonic() + seconds
        self.cost_limit = cost_usd
        self.cost = 0.0
        self.lock = threading.Lock()

    def add(self, usage: dict) -> None:
        with self.lock:
            self.cost += float(usage.get("cost_usd") or 0.0)

    def check(self) -> None:
        if time.monotonic() > self.deadline:
            raise ProviderError("The time limit of this task was reached.", "timeout")
        if self.cost_limit is not None and self.cost >= self.cost_limit:
            raise ProviderError(f"The cost limit of {self.cost_limit:.2f} US dollars for this task was reached.",
                                "refused")


def _text_of(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "text": content, "images": []})
        else:
            out.append({"role": m["role"], "text": "\n".join(p["text"] for p in content if p["type"] == "text"),
                        "images": [{k: p.get(k) for k in ("name", "kind", "args", "sha256")} for p in content
                                   if p["type"] == "image"]})
    return out


def request_text(task, instructions, facts, question, message, has_images):
    """One rendering for the preview and the first request, with identical quoting and length limits."""
    user = instructions if task == "documents" else instructions + "\n\n" + facts.block()
    if question:
        user += "\n\nThe scientist asks:\n" + C.quote(question, 2000)
    if message:
        user += "\n\nThe scientist writes:\n" + C.quote(message, 4000)
    if not has_images and task in INDEPENDENT:
        user += ("\n\nNo image is attached to this message. Judge from the facts alone, and use the verdict "
                 "cannot_tell where the facts are not enough.")
    return user


def sent_payload(messages, pending, coder, question):
    """The same shape for a preview and for each actual provider request."""
    history, images = [], []
    for i, msg in enumerate(messages[1:], 1):
        parts = msg["content"]
        if isinstance(parts, str):
            text = parts
        else:
            text = "\n".join(p["text"] for p in parts if p["type"] == "text")
            images.extend({"title": p["name"], "data_url": "data:image/png;base64," +
                           base64.b64encode(p["png"]).decode("ascii"), "message": i}
                          for p in parts if p["type"] == "image")
        if i < len(messages) - 1:
            history.append({"role": msg["role"], "content": text})
    return {"system": messages[0]["content"], "history": history, "text": text, "images": images,
            "bundle": [coder.message(entry_summary(e)) for e in pending] if history else [],
            "question_as_sent": question, "question_note": question_note("plain" if coder.plain else "codes")}


def exchange(provider, task: str, args: dict, view: View, options: Options, *,
             budget: Budget | None = None, images: bool = True, image_override: list | None = None,
             verdicts: bool | None = None, emit: Callable | None = None) -> dict:
    """Run one task (or one message of the conversation) and return the checked answer with its record.

    ``args`` may carry ``history``: earlier exchanges of the conversation as messages, already coded for this
    provider; ``said``: everything the operator wrote in the conversation (for checking entries).
    """
    t0 = time.monotonic()
    emit = emit or (lambda *_: None)
    verdicts = (task not in INDEPENDENT) if verdicts is None else verdicts
    facts, imgs, instructions, scope = prepare(task, args, view, images=images, verdicts=verdicts,
                                               image_override=image_override)
    codes = C.sample_codes(view.analysis)
    codes_back = {v: k for k, v in codes.items()}
    redactor = view.coder
    question = redactor.message(args.get("question") or "")
    message = redactor.message(args.get("message") or "")
    user = request_text(task, instructions, facts, question, message, bool(imgs))
    system = system_prompt()
    history = [m for m in args.get("history") or [] if m.get("content")]
    messages = [{"role": "system", "content": system}] + history + \
        [{"role": "user", "content": [{"type": "text", "text": user}] + imgs}]
    all_values = dict(facts.values())
    rounds, repaired, replies = 0, False, []
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    answer, problems, reply = None, [], None
    reply_entry = args.get("reply_entry")
    local_answer = task == "chat" and (args.get("_confirmed") or args.get("_restate"))
    replying_locally = reply_entry or local_answer
    # Wait for the checked conversion before displaying a localised concentration.
    localized = task == "chat" and any(not m[0].isdecimal() for m, _, _ in E.numeric_tokens(args.get("message") or ""))
    stream = CH.AnswerStream()
    first_token = [None]

    def on_delta(partial: str):
        if task == "documents" or replying_locally or localized or scope.get("comparison") or scope.get("targets"):
            return
        piece = stream.checked_piece(partial) if task == "chat" else stream.new_piece(partial)
        if piece:
            if first_token[0] is None:
                first_token[0] = time.monotonic() - t0
            emit("delta", {"text": piece})

    locations = []

    def sent(location):
        locations.append(location)
        if options.on_request:
            options.on_request(location)

    def call(msgs, streamed=False):
        o = replace(options, on_delta=on_delta if streamed else options.on_delta, on_request=sent)
        # A repair or an additional request can replay a model response.
        # Treat its free text like all other conversation history.
        msgs = [dict(m, content=redactor.message(m["content"])) if m["role"] == "assistant"
                and i > len(history) else m for i, m in enumerate(msgs)]
        emit("sent", sent_payload(msgs, args.get("pending", ()), redactor, question or message))
        before = len(locations)
        r = provider.complete(msgs, None, ANSWER_SCHEMA, o)
        if len(locations) == before:  # A provider without transport notifications returned one reply.
            sent(provider.location())
        replies.append(r)
        _add_usage(usage_total, r.usage, budget)
        try:
            a = normalise_answer(r.json) if r.json is not None else None
        except (TypeError, ValueError, OverflowError):
            a = None
        # Document replies display locally written prose. An empty answer string
        # need not discard a structured reading. Still check the complete schema.
        empty_prose = task == "documents" and isinstance(r.json, dict) and r.json.get("answer") == ""
        pr = answer_problems(a, require_text=not empty_prose) if a is not None else (r.problems or ["No JSON object."])
        return r, a, pr

    while True:
        rounds += 1
        if budget:
            budget.check()
        emit("status", {"text": "Waiting for the model" + (f" (round {rounds})" if rounds > 1 else "") + "."})
        reply, answer, problems = call(messages, streamed=(rounds == 1))
        if task == "documents":
            break
        if problems and not repaired:
            repaired = True
            emit("status", {"text": "The reply did not match the required form; asking once more."})
            messages = messages + [
                {"role": "assistant", "content": (reply.text or "")[:6000]},
                {"role": "user", "content": "Your reply did not match the required JSON format: " +
                 redactor.message("; ".join(problems[:6])) + " Reply again with only the corrected JSON object."}]
            if budget:
                budget.check()
            reply, answer, problems = call(messages)
        if problems:
            break
        reqs = [r for r in answer.get("requests") or [] if isinstance(r, dict)][:MAX_REQUESTS_PER_ROUND]
        if not reqs or rounds >= MAX_ROUNDS:
            break
        parts, served = [], []
        for req in reqs:
            # A second round must preserve the no-picture and exchanged-picture controls.
            f, im, said = serve_request(req, view, verdicts, codes_back,
                                        allow_plots=images and image_override is None)
            all_values.update(f.values())
            served.append(said)
            text = said + ("\n" + f.block() if f else "")
            parts.append({"type": "text", "text": text})
            parts.extend(im)
        emit("status", {"text": "Serving the model's requests: " + " ".join(served)})
        last = rounds + 1 >= MAX_ROUNDS
        parts.append({"type": "text", "text": "Answer now" + (" without further requests; this is the last round."
                                                              if last else ".")})
        messages = messages + [{"role": "assistant", "content": json.dumps(reply.json)[:6000]},
                               {"role": "user", "content": parts}]
    proposals = []
    corrected = False
    if task != "documents" and answer is not None and not problems:
        proposals = _applicable(translate_proposals(answer, view.analysis, view.state, scope), view)
        rejected = [p for p in translate_proposals(answer, view.analysis, view.state, scope)
                    if not p["valid"] or p not in proposals]
        if rejected and len(answer.get("proposals") or []) > 0 and (not budget or budget.cost_limit is None or
                                                                    budget.cost < budget.cost_limit):
            corrected = True
            emit("status", {"text": "A proposal could not be applied; asking the model to correct it."})
            fix = ("These proposals cannot be applied: " + "; ".join(
                f"{p.get('action')} {p.get('well')} {p.get('bead')}: {p.get('problem') or 'not applicable'}"
                for p in rejected[:4]) + ". Correct them or leave them out, and reply again with the complete JSON "
                   "object.")
            r2, a2, pr2 = call(messages + [{"role": "assistant", "content": (reply.text or "")[:6000]},
                                           {"role": "user", "content": redactor.message(fix)}])
            if not pr2 and a2 is not None:
                proposals = _applicable(translate_proposals(a2, view.analysis, view.state, scope), view)
    if (task == "chat" and not replying_locally and answer and not problems and rounds == 1
            and not repaired and not scope.get("comparison") and not scope.get("targets")):
        final_piece = CH.strip_claims(answer["answer"][stream.sent:])
        if final_piece:
            if first_token[0] is None:
                first_token[0] = time.monotonic() - t0
            emit("delta", {"text": final_piece})
    seconds = time.monotonic() - t0
    location = OUTSIDE if OUTSIDE in locations else locations[0]
    record = {
        "id": uuid.uuid4().hex[:12], "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "task": task, "args": {k: v for k, v in args.items() if k not in ("_documents", "require_fresh", "question", "history", "said", "raw_draft", "pending", "shown_bundle", "shown_rev", "corrections")},
        "question": args.get("question") or "", "message": args.get("message") or "",
        "provider": provider.name, "model": reply.model if reply else "",
        "location": location, "location_words": LOCATION_WORDS[location], "request_locations": locations,
        "coded": redactor.active and not redactor.plain, "thinking_requested": options.thinking,
        "thinking_used": reply.thinking if reply else "", "prompt": {"name": TASKS[task]["prompt"],
                                                                     "version": prompt_version(task)},
        "images_sent": bool(imgs), "rounds": rounds, "repaired": repaired, "corrected": corrected,
        "seconds": round(seconds, 2), "first_text_seconds": round(first_token[0], 2) if first_token[0] else None,
        "usage": usage_total, "notes": sorted({n for r in replies for n in r.notes}),
        "sent": _text_of(messages), "replies": [r.text[:20000] for r in replies],
        "model_text": (answer or {}).get("answer", "") if answer else "",
    }
    if task == "documents":
        record.update(valid=not problems, problems=problems[:10], answer=design.check(
            args, view, redactor.restore(answer["fill"]) if answer and not problems else [], invalid=bool(problems),
            prose=redactor.restore(answer["answer"]) if answer and not problems else ""))
        return record
    if problems or answer is None:
        record.update({"valid": False, "problems": problems[:10], "answer": None})
        return record
    # Names are put back first (codes inside references stay), then references are filled with the values shown
    # under their names, then numbers written directly are checked. Numbers that occur in the instructions, the
    # operator's words or the text of a fact were sent to the model and are not marked.
    shown = {k: (redactor.restore(v) if isinstance(v, str) else v) for k, v in all_values.items()}
    allowed = ([instructions, prompt_text("assay"), prompt_text("app"), args.get("question") or "", args.get("message") or ""] +
               list(args.get("said") or []) + [str(v) for v in shown.values() if isinstance(v, str)])
    findings = []
    targets = scope.get("targets") or []
    target = targets[0] if len(targets) == 1 else None
    for f in answer["findings"]:
        f = CH.well_of_finding(redactor.restore(f), target or args.get("well") or (args.get("view") or {}).get("well"))
        if not f:
            continue
        if targets and (f["well"] and f["well"] not in targets or
                        _unsupported_count(f["what"], f["well"] or target, view.analysis, view.state) or
                        any(w not in targets for w in re.findall(r"\b([A-H]\d{1,2})\.(?:[AB]\d+\.|events|in_gates|dilution)", f["evidence"]))):
            continue
        f["what"], f["what_marks"] = ground_text(f["what"], shown, allowed)
        findings.append(f)
    text = redactor.restore(answer["answer"]).replace("‹", "<").replace("›", ">")
    if task == "chat":
        text = CH.strip_claims(text)       # what was prepared or applied is stated by the program, from the bundle
    if local_answer:
        local = _local_correction(args, view)
        if not args.get("_confirmed") and text and not re.search(r"[?？؟]", text):
            advice, local["marks"] = ground_text(text, shown, allowed)
            local["text"] = advice + "\n\n" + local["text"]
        record.update(valid=True, problems=[], answer=local)
        return record
    if scope.get("comparison"):
        # Keep interpretation separate from the exact name/number pairs calculated below.
        names = [s["name"] for s in redactor.raw_analysis.get("samples", []) if s.get("name")]
        text = " ".join(sentence for sentence in CH.SENTENCE.split(text)
                        if not re.search(r"\b(?:donor|sample)\s+\d|\b\d+(?![\w-])|[{}]", sentence, re.I)
                        and not any(name.casefold() in sentence.casefold() for name in names))
    if target and (_unsupported_count(text, target, view.analysis, view.state) or
                   any(w != target for w in re.findall(r"\{([A-H]\d{1,2})\.(?!curve\.)", text))):
        issues = [i["detail"] for i in view.analysis.get("review", []) if target in i.get("wells", []) and i.get("detail")]
        text = redactor.restore(" ".join(issues)) or f"Check the counts and signals for well {target} in Signals."
    if scope.get("comparison"):
        text, marks = ground_text(text, shown, allowed)
        lines = [redactor.restore(line) for line in scope["comparison"]]
        text = (text + "\n\nAdjusted results by dilution. Medians and maxima use quantifiable samples only.\n"
                + "\n".join("• " + line for line in lines)).strip()
    for p in proposals:
        p.update({k: redactor.restore(p[k]) for k in ("why", "problem") if isinstance(p.get(k), str)})
        p["why"], p["why_marks"] = ground_text(p.get("why") or "", shown, allowed)
    # Entries: names put back, every value checked against what the operator said, the files and the library.
    raw = redactor.restore(answer.get("fill") or [])
    assertion = args.get("message") or ""
    question = args.get("reply_to")
    if reply_entry:
        assertion, candidate = reply_entry
        raw = [candidate]
    elif CH.only_agrees(assertion) or args.get("clarification"):
        raw = []
    # A question selects a field, never an earlier message to parse again.
    src = CH.Sources([assertion], redactor.raw_analysis, redactor.raw_state, args.get("raw_draft"),
                     args.get("pending", ()), answering=args.get("clarification"))
    if task == "chat" and not args.get("clarification"):
        # Session assignments never have to travel to the model for interpretation.
        meta = src.meta
        raw = [item for item in raw if item.get("form") != "session"]
        if meta and not CH.only_agrees(args.get("message") or ""):
            raw.append({"form": "session", "values": [{"field": k, "value": v} for k, v in meta.items()
                                                       if k in ("name", "operator")]})
        raw = CH.complete_forms(raw, src)
    entries, asked = CH.check_entries(raw, src)
    args["_candidates"] = raw
    entries = _fresh_entries(entries, args) if task == "chat" else []
    # The model may repeat old suggestions after a local correction. A
    # different value needs fresh evidence in the new instruction.
    corrected = {key: CH.proposed_values(e["edits"]).get(key) for e in src.pending for key in e.get("corrected", [])}
    if corrected and entries:
        recent = CH.Sources([assertion], redactor.raw_analysis, redactor.raw_state)
        fresh, _ = CH.check_entries(raw, recent)
        stated = CH.proposed_values([ed for e in fresh for ed in e["edits"] if e["form"] != "labels"])
        entries = [e for e in entries if all(k not in corrected or v == corrected[k] or stated.get(k) == v
                   for k, v in CH.proposed_values(e["edits"]).items())]
    if task == "chat":
        if CH.is_question_only(args.get("message") or ""):
            entries = []
        if CH.refuses(assertion) or ((args.get("shown_bundle") or src.pending) and not question and CH.only_agrees(assertion)):
            entries, asked = [], []
    model_questions = CH.check_options(redactor.restore(answer.get("questions") or []), src)
    if src.revisions or src.withdraw_forms:
        revised = {"sample" if k == "name" else k for k in src.revisions}
        revised.update("top" if f == "panel" else "preset" for f in src.withdraw_forms)
        model_questions = [q for q in model_questions if CH.question_field(q["text"])[1] not in revised]
    if localized and (any(q.get("number") for q in asked) or
                      any(e["form"] == "panel" and e.get("check_items") for e in entries)):
        text = CH.without_top_readings(text)
        for e in entries:
            if e["form"] == "panel":
                e["why"] = CH.without_top_readings(e["why"])
        model_questions = [q for q in model_questions if not CH.reviewed_top(q["text"])]
    if not scope.get("comparison"):
        text, marks = ground_text(text, shown, allowed)
    requested = CH.ASK_ME.search(args.get("message") or "")
    if requested:
        prompt = requested[1]
        form, field = CH.question_field(prompt)
        if field:
            asked = [q for q in asked if q.get("field") != field]
            model_questions = [q for q in model_questions if CH.question_field(q["text"])[1] != field]
            options = ["Yes", "No"] if re.match(r"(?i)^(?:is|are|was|were|did|do|does)\b", prompt) else []
            asked.append({"form": form, "field": field, "text": prompt, "options": options})
    if reply_entry and entries:
        text, marks = "Review the new entry in the bar before accepting.", []
        model_questions = []
    # A free question and a checked target must never compete for the same Yes.
    inline_question = re.search(r"[?？؟]", text)
    confirmation = None
    if (task == "chat" and len(model_questions) == 1 and not asked and not CH.only_agrees(assertion)
            and (not inline_question or text.strip() == model_questions[0]["text"].strip())):
        confirmation = CH.checked_confirmation(model_questions[0], src)
        if confirmation and not _fresh_entries([confirmation[1]], args):
            confirmation = None
    if confirmation:
        prompt, args["_offer"] = confirmation
        questions = [prompt]
        if inline_question:
            text, marks = "Check the value and wells before answering.", []
    else:
        # Only the text and choices survive a missing or rejected target.
        plain = [{k: q[k] for k in ("text", "options")} for q in model_questions]
        questions = CH.merge_questions(plain, asked)
        for q in questions:
            if q["form"] == "wells" and not q.get("wells"):
                q["wells"] = CH.question_wells(q, src.session)
            q["options"] = [o for o in q["options"] if not (CH.only_agrees(o) or CH.refuses(o))]
        if model_questions or requested or inline_question:
            args["_plain_question"] = True
            text = (text.rstrip() + "\n\n" + CH.RESTATE).strip()
    go_to = CH.check_go_to(answer.get("go_to"), view.analysis)
    if target and go_to:
        go_to["well"] = target
    notes = [n for e in entries for n in e.get("notes") or []]
    if notes:
        text += "\n\nConverted to the unit of the panel: " + "; ".join(notes) + "."
    pairs = CH.pairing_check(entries, args.get("message") or "")
    if pairs:
        explanation = " A question mark means the unit was inferred." if any(p.endswith("?") for p in pairs) else ""
        text += "\n\nPlease check these values." + explanation + "\n" + "\n".join(f"- {p}" for p in pairs)
    record.update({"valid": True, "problems": [], "answer": {
        "text": text, "marks": marks, "findings": findings, "proposals": proposals, "fill": entries,
        "questions": questions, "go_to": go_to, "apply_pending": bool(answer.get("apply_pending"))}})
    if src.withdrawn:
        record["answer"]["_withdrawn"] = src.withdrawn
    if src.withdraw_forms:
        record["answer"]["_withdraw_forms"] = sorted(src.withdraw_forms)
    return record


def _applicable(proposals: list[dict], view: View) -> list[dict]:
    """Proposals that pass the checks and, where the session can preview edits, that the engine accepts."""
    out = []
    preview = getattr(view.handle, "preview", None)
    for p in proposals:
        if not p.get("valid"):
            continue
        edits = p.get("edits") or p.get("preview_edits")
        if callable(preview) and edits:
            try:
                preview(edits if p.get("edits") else edits[:1])
            except Exception:  # noqa: BLE001 - an edit the engine refuses is not offered
                continue
        out.append(p)
    return out[:4]


def _add_usage(total: dict, usage: dict, budget: Budget | None) -> None:
    for k in ("prompt_tokens", "completion_tokens"):
        total[k] = (total.get(k) or 0) + (usage.get(k) or 0)
    total["cost_usd"] = round((total.get("cost_usd") or 0.0) + float(usage.get("cost_usd") or 0.0), 6)
    if budget:
        budget.add(usage)


# --------------------------------------------------------------------------------------------------------------
# Running a task for the operator
# --------------------------------------------------------------------------------------------------------------
def options_from_settings(settings: dict, provider_name: str, cancel: CancelToken | None = None) -> Options:
    limits = settings.get("limits") or {}
    model = (settings.get(provider_name) or {}).get("model") or "auto"
    from .settings import thinking_of
    return Options(model=model, thinking=thinking_of(settings, provider_name),
                   timeout=float(limits.get("seconds_per_request") or 300), cancel=cancel)


def run(handle, task: str, args: dict, provider, settings: dict, *, emit: Callable | None = None,
        cancel: CancelToken | None = None) -> dict:
    """Run one task for the operator: the whole plate in parallel, or one exchange. Stores the record."""
    emit = emit or (lambda *_: None)
    if task not in TASKS:
        raise ProviderError(f"There is no task called '{task}'.", "bad_request")
    for need in TASKS[task]["needs"]:
        if not args.get(need):
            raise ProviderError(f"This task needs a {need}.", "bad_request")
    names = names_mode(provider, settings)
    locations = []
    pending = {"id": uuid.uuid4().hex[:12], "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "task": task, "provider": provider.name, "valid": False, "coded": names == "codes"}
    progress = getattr(handle, "record_assistant_request", None)

    def sent(location):
        # A plate review may send from several workers. Publish a snapshot before waiting for a reply.
        with session_lock(handle):
            locations.append(location)
            pending["location"] = OUTSIDE if OUTSIDE in locations else location
            pending["request_locations"] = list(locations)
            if progress:
                progress(dict(pending))

    options = options_from_settings(settings, provider.name, cancel)
    options.on_request = sent
    try:
        result = _run(handle, task, args, provider, settings, emit, cancel, names, options)
    except Exception:
        # Cancelling a follow-up or rejecting an answer cannot undo a previous send.
        if locations:
            _store_record(handle, pending)
        raise
    if result.get("provider"):  # An expired question is answered locally without a task record.
        result["request_locations"] = locations
        if locations:
            result.update(id=pending["id"], location=pending["location"],
                          location_words=LOCATION_WORDS[pending["location"]], coded=pending["coded"])
        _store_record(handle, result)
    return result


def _run(handle, task, args, provider, settings, emit, cancel, names, options):
    limits = settings.get("limits") or {}
    view = View(handle, names=names)
    args = dict(args)
    with session_lock(handle):
        conv, conv_info = open_conversation(handle, provider, bool(args.get("new_conversation")))
        prepare_args(args, conv, view)
        if args.get("expired"):
            return {"task": task, "valid": True, "answer": {
                "text": "That question has expired. Review the current entries.", "questions": [], "fill": [],
                "applied": None, "bundle": bundle_of(conv, handle.state()["session"], handle=handle)}}
        message = args.get("message") or args.get("question") or ""
        if task in ("chat", "documents") or message:
            conv["turn"] = conv.get("turn", 0) + 1
            source = args["reply_to"]["text"] if args.get("_confirmed") else message
            conv.setdefault("messages", {})[conv["turn"]] = source
            if task == "documents" or args.get("_confirmed") or args.get("reply_entry") or not (CH.only_agrees(message) or CH.refuses(message)):
                conv["current"] = conv["turn"]
                conv.pop("kept", None)
                # Revoke the old buttons before the model can fail, block or
                # answer. The recogniser may still withdraw or replace fields.
                if args["pending"]:
                    conv["bundle"] += 1
                    for e in args["pending"]:
                        P.record_form(conv, conv["pending"][e["id"]], e)
                    conv["pending"] = {e["id"]: dict(e, decided=[]) for e in args["pending"]}
                if task == "chat" and not args.get("clarification"):
                    _expire_waiting(conv, args, view)
        # Consume this prompt even if the model fails or the request is
        # cancelled. Only this turn may answer it, never a subsequent yes.
        question = conv.pop("keep_question", None)
        if question and (task != "chat" or not args.get("answer_keep")):
            question = None
            conv["bundle"] += 1
        if task == "chat":
            args["require_fresh"] = frozenset(conv.get("require_fresh", ()))
        generation = conv["bundle"], conv.get("turn")
    if conv_info["new"] and conv_info["reason"] == "provider changed":
        emit("status", {"text": "A new conversation begins, because the Assistant now uses " +
                        f"{conv_info['destination'] or conv_info['provider']}; nothing of the earlier conversation "
                        "is sent."})
    if task in ("chat", "documents"):
        from .settings import thinking_of
        options.thinking = thinking_of(settings, provider.name, chat=True)
    paid = provider.name == "openrouter"
    budget = Budget(float(limits.get("seconds_per_task") or 900),
                    float(limits.get("cost_per_task_usd") or 0.25) if paid else None)
    direct = task == "documents" and all(d["direct"] for d in args["_documents"])
    if not direct:
        emit("status", {"text": f"The request {LOCATION_WORDS[provider.location()]}" +
                    ("; names are replaced by codes." if names == "codes" else ".")})
    if direct:
        result = {"task": task, "provider": SPREADSHEET, "location": NETWORK, "model": "",
                  "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "message": message, "valid": True, "answer": design.check(args, view, [])}
    elif task == "gates_plate":
        result = review_plate(provider, view, options, budget, int(limits.get("parallel") or 4), emit, cancel)
    else:
        try:
            result = exchange(provider, task, args, view, options, budget=budget, emit=emit)
        except ProviderError as exc:
            if exc.kind == "cancelled" or task != "chat" or not (args["pending"] or args.get("reply_to")):
                raise
            local = _local_correction(args, view)
            if not local:
                raise
            result = {"task": task, "provider": provider.name, "location": provider.location(),
                      "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "message": args["message"], "valid": False, "error": exc.to_dict(), "answer": local}
        if task == "chat" and (args["pending"] or args.get("reply_to")) and not result.get("answer"):
            result["answer"] = _local_correction(args, view)
            if question:
                # The exact question and the operator's reply already
                # specify this decision, even if no model JSON was usable.
                result["answer"] = {"text": "", "questions": [], "fill": []}
    with session_lock(handle):
        if task == "documents" and hasattr(handle, "dir"):
            from .documents import listing
            present = {d["id"] for d in listing(handle)}
            if any(d["id"] not in present for d in args["_documents"]):
                raise ProviderError("An attachment was removed. Choose the documents again.", "cancelled")
        if (conv is not conversation(getattr(handle, "id", None) or "session") or
                (conv["bundle"], conv.get("turn")) != generation):
            raise ProviderError("The conversation changed while the model was answering.", "cancelled")
        if question and result.get("answer"):
            conv["keep_question"] = question
        try:
            remember(conv, task, args, result, handle, view=view)
        finally:
            if question and conv.get("keep_question") is question:
                conv.pop("keep_question")
    if task == "chat" and result.get("answer") and result.get("first_text_seconds") is None:
        emit("delta", {"text": result["answer"]["text"]})
    if result.get("answer"):
        result["answer"]["conversation"] = conv_info
    return result


def _store_record(handle, result):
    try:
        handle.append_assistant(_log_entry(result))
    except Exception:  # noqa: BLE001 - a failure to store the log must not hide the answer
        result.setdefault("notes", []).append("The exchange could not be stored in the session log.")


def _fresh_entries(entries, args):
    """Require current operator evidence for every previously displaced field."""
    required = args.get("require_fresh")
    if not required:
        return entries

    def eligible(entry):
        origins = entry["origins"]
        if entry["form"] == "standards" and "preset" in required:
            return origins.get("preset") == "you said"
        for key, value in CH.proposed_values(entry["edits"]).items():
            if key not in required or value is None:
                continue
            kind, target, field = key.split(":", 2)
            tag = field if kind == "well" else f"{target}.{field}"
            if origins.get(tag) != "you said":
                return False
        return True
    return [entry for entry in entries if eligible(entry)]


def _local_correction(args, view):
    """An absent or unreadable reply cannot preserve superseded entries or imply assent."""
    message = args.get("message") or ""
    if args.get("_confirmed") or args.get("_restate"):
        if entry := args.get("_confirmed"):
            stated = args["reply_to"]["text"].removesuffix("?")
            return {"text": f"You confirmed “{stated}”. Review the entry in the bar.", "questions": [], "fill": [entry]}
        args["_plain_question"] = True
        return {"text": "What value should I use, and for which wells?", "questions": [], "fill": []}
    if args.get("clarification"):
        if not args.get("reply_entry"):
            return None
        assertion, candidate = args["reply_entry"]
        src = CH.Sources([assertion], view.coder.raw_analysis, view.coder.raw_state,
                         pending=args["pending"], answering=True)
        rows, asked = CH.check_entries([candidate], src)
        return {"text": "Review the answer in the bar.", "questions": CH.merge_questions([], asked),
                "fill": _fresh_entries(rows, args)}
    if CH.only_agrees(message) or CH.refuses(message):
        return None
    src = CH.Sources([message], view.coder.raw_analysis, view.coder.raw_state,
                     args["raw_draft"], args["pending"])
    raw = CH.complete_forms([], src)
    if not (src.concern or src.revisions or src.withdraw_forms or any(x["form"] == "standards" for x in raw)):
        return None
    entries, questions = CH.check_entries(raw, src)
    entries = _fresh_entries(entries, args)
    return {"text": "The model did not provide a usable reply. Review the entries read from your message.",
            "fill": entries, "questions": CH.merge_questions([], questions), "marks": [], "findings": [],
            "proposals": [], "_withdrawn": src.withdrawn, "_withdraw_forms": sorted(src.withdraw_forms)}


def open_conversation(handle, provider, asked_new: bool, peek: bool = False) -> tuple[dict, dict]:
    """The conversation of the session for this provider. A conversation held with one provider or address is
    never sent to another: a change starts a new conversation (``peek`` only tells whether it would)."""
    sid = getattr(handle, "id", None) or "session"
    where = where_of(provider)
    conv = CONVERSATIONS.get(sid) if peek else conversation(sid)
    reason = None
    if asked_new:
        reason = "asked"
    elif conv is not None and conv.get("where") not in (None, where):
        reason = "provider changed"
    if not peek:
        if reason:
            conv = conversation(sid, reset=True)
        conv["where"] = where
    info = {"id": (conv or {}).get("id"), "new": bool(reason), "reason": reason, "provider": where[0],
            "location": where[1], "destination": where[2]}
    return (conv if conv is not None and not (peek and reason) else
            {"id": None, "exchanges": [], "pending": {}, "next": 1, "bundle": 0, "where": where}), info


def prepare_args(args: dict, conv: dict, view: View) -> None:
    """History, the operator's earlier messages, and the forms as they may be sent, for one request."""
    if args.get("_documents"):
        view.coder.add_withheld([d["name"] for d in args["_documents"]])
        try:
            args["_documents"] = design.relevant_pages(deepcopy(args["_documents"]), args.get("message", ""),
                                                       view.coder.raw_state["session"])
        except ValueError as exc:
            raise ProviderError(str(exc), "bad_request") from None
        if not args["_documents"]:
            raise ProviderError("Several plates are named. Type which one to use, for example ‘Use plate Green’.",
                                "bad_request")
    raw_draft = (args.get("view") or {}).get("draft") or {}
    view.coder.add_withheld(private_texts(conv, raw_draft))
    for ex in conv["exchanges"]:
        register_message(view.coder, ex.get("message") or "")
        register_message(view.coder, ex.get("text") or "")
        for entry in ex.get("fill") or []:
            register_entry(view.coder, entry)
    for entry in conv["pending"].values():
        register_entry(view.coder, entry)
    for field in ("message", "question"):
        register_message(view.coder, args.get(field) or "")
    coded_labels(view.coder, ((view.coder.raw_state.get("session") or {}).get("source") or {}).get("files") or [])
    args["raw_draft"] = raw_draft
    if args.get("view"):
        v = dict(args["view"], draft=clean_draft(raw_draft, view.coder))
        if not view.coder.plain:
            for key, allowed in (("step", CH.STEPS), ("tab", sum(CH.TABS.values(), ()))):
                if v.get(key) and v[key] not in allowed:
                    v[key] = view.coder.message(str(v[key]))
            if v.get("wells"):
                v["wells"] = [w for w in v["wells"] if CH.WELL_ID.fullmatch(str(w))]
        args["view"] = v
    args["pending"] = list(conv["pending"].values())
    if args.get("shown_bundle") == bundle_id_of(conv) and args.get("corrections"):
        args["pending"] = [corrected_entry(e, args["corrections"].get(e["id"], {})) for e in args["pending"]]
    # Only the most recent question set can supply context. The turn check
    # also invalidates the old options during a request, failure or retry.
    clicked = args.pop("answering", None)
    shown = args.pop("shown_question", None)
    for key in ("answer_keep", "reply_to", "reply_entry", "clarification", "expired", "_candidates",
                "_offer", "_confirmed", "_plain_question", "_restate"):
        args.pop(key, None)
    if args.get("_documents"):
        args["history"] = []
        args["said"] = [ex["message"] for ex in conv["exchanges"] if ex.get("message")]
        return
    last = conv["exchanges"][-1] if conv["exchanges"] else {}
    if last.get("turn") != conv.get("turn"):
        last = {}
    questions = last.get("questions") or []
    question = conv.get("keep_question")
    message = args.get("message") or ""
    agreement = CH.only_agrees(message)
    session = view.coder.raw_state.get("session") or {}
    if shown and not any(q.get("id") == shown for q in questions):
        args["expired"] = True
    elif clicked:
        # Older clients identify options by text. Repeated prompts are
        # indistinguishable without the server-issued question identifier.
        found = next((q for q in questions if q.get("id") == clicked), None)
        if not found and isinstance(clicked, str):
            first = conv.get("first_question", {}).get(clicked)
            found = next((q for q in questions if q["text"] == clicked and q.get("id") == first), None)
        if not found:
            args["expired"] = True
        else:
            args["reply_to"] = found
    elif (question and args.get("shown_bundle") == question["bundle"] and args.get("shown_rev") == question["rev"]
            and agreement and not args.get("corrections")
            and not re.search(r"(?i)\b(?:apply|accept|save|use)\b", message)):
        args["answer_keep"] = True
    elif agreement:
        if questions or last.get("plain_question"):
            args["reply_to"] = questions[0] if len(questions) == 1 else {"text": ""}
    elif not re.match(r"(?i)^\s*(?:apply|accept)\b", message):
        if questions:
            matches = [q for q in questions if message in q.get("options", ())]
            if not matches and len(questions) > 1:
                matches = [q for q in questions if CH.question_reply(q, message, session, args["pending"])]
            if len(matches) == 1:
                args["reply_to"] = matches[0]
            elif len(questions) == 1:
                args["reply_to"] = questions[0]
            else:
                args["reply_to"] = {"text": ""}
                args["clarification"] = bool(matches)
        else:
            text = last.get("text", "").removesuffix(last.get("bundle_line") or "").split("\n\nPlease check these values.", 1)[0].strip()
            if "?" in text:
                prompt = re.split(r"[.!]\s+|\n", text[:text.rfind("?")])[-1].strip()
                form, field = CH.question_field(prompt)
                args["reply_to"] = {"form": form, "field": field, "text": prompt}
    q = args.get("reply_to")
    if q and agreement:
        args["clarification"] = True
        offer = last.get("confirmation")
        if offer:
            if ((clicked or shown) != offer["id"] or args.get("shown_rev") != offer["rev"]
                    or view.coder.raw_state.get("rev") != offer["rev"] or conv["bundle"] != offer["bundle"]
                    or args.get("shown_bundle") != bundle_id_of(conv) or args.get("corrections")):
                args["expired"] = True
            else:
                args["_confirmed"] = deepcopy(offer["entry"])
        else:
            args["_restate"] = True
    elif q and message:
        reply = CH.question_reply(q, message, session, args["pending"])
        if reply:
            args["reply_entry"] = reply
        elif last.get("plain_question") and CH.needs_wells(message):
            args["_restate"] = True
        if reply or args.get("_restate") or clicked or message in q.get("options", ()):
            args["clarification"] = True
    args["history"] = history_messages(conv, view.coder)
    args["said"] = [ex["message"] for ex in conv["exchanges"] if ex.get("message")]


def outgoing(handle, task: str, args: dict, names: str = "codes", provider=None, *, options=None) -> dict:
    """What the first request of a task would send, without calling a model (for the preview in the panel): the
    instructions, the earlier messages of the conversation and the entries still waiting, all as they would go."""
    if task not in TASKS:
        raise ProviderError(f"There is no task called '{task}'.", "bad_request")
    if provider is not None and provider.location() != NETWORK:
        names = "codes"
    view = View(handle, names=names)
    shown = "gates_well" if task == "gates_plate" else task
    a = dict(args)
    conv_info = {"new": False, "reason": None}
    if provider is not None:
        conv, conv_info = open_conversation(handle, provider, bool(args.get("new_conversation")), peek=True)
    else:
        conv = CONVERSATIONS.get(getattr(handle, "id", None) or "session") or \
            {"exchanges": [], "pending": {}, "next": 1, "bundle": 0}
    prepare_args(a, conv, view)
    if task == "gates_plate" and options:
        shown = "gates_sheet"
        a = {"history": [], "pending": []}
    elif task == "gates_plate":
        a["well"] = next((w["well"] for w in view.analysis.get("wells") or []
                          if w.get("type") not in ("empty", None) and w.get("n_events")), "A1")
    facts, imgs, instructions, scope = prepare(shown, a, view, verdicts=None)
    question = view.coder.message(a.get("question") or "")
    message = view.coder.message(a.get("message") or "")
    text = request_text(shown, instructions, facts, question, message, bool(imgs))
    if task == "gates_plate" and not options:
        text = ("Every well is reviewed in a request of this form; this one shows well " + a["well"] + ".\n\n" + text)
    messages = [{"role": "system", "content": system_prompt()}, *[m for m in a["history"] if m["content"]],
                {"role": "user", "content": [{"type": "text", "text": text}, *imgs]}]
    result = dict(sent_payload(messages, a["pending"], view.coder, question or message), conversation=conv_info)
    if options:
        from .providers.base import normalise_messages
        from .review import source_words
        options.on_delta = lambda _: None  # The first request is streamed.
        result["document"] = provider.request_document(normalise_messages(messages), ANSWER_SCHEMA, options)
        result["words"] = source_words(conv, args, view.coder.raw_state.get("session") or {})
    return result


# --------------------------------------------------------------------------------------------------------------
# The conversation of a session
# --------------------------------------------------------------------------------------------------------------
HISTORY = 6                                  # exchanges sent with every message
CONVERSATIONS: dict[str, dict] = {}
_CONV_LOCK = threading.Lock()


def names_mode(provider, settings: dict) -> str:
    """Names as they are inside the own network (unless the operator chose codes); always codes outside."""
    if provider.location() != NETWORK:
        return "codes"
    return "codes" if (settings or {}).get("names") == "codes" else "plain"


def conversation(session_id: str, reset: bool = False) -> dict:
    with _CONV_LOCK:
        if reset or session_id not in CONVERSATIONS:
            CONVERSATIONS[session_id] = {"id": uuid.uuid4().hex[:10], "exchanges": [], "pending": {}, "next": 1,
                                         "bundle": 0, "where": None}
        return CONVERSATIONS[session_id]


def where_of(provider) -> list:
    """The provider and address a conversation is held with."""
    try:
        dest = provider.destination()
    except Exception:  # noqa: BLE001 - a provider without an address
        dest = ""
    return [provider.name, provider.location(), str(dest)]


def entry_summary(e: dict) -> str:
    v = e.get("values") or {}
    if e.get("form") == "panel":
        beads = "; ".join(f"{b.get('analyte') or '?'} on {b.get('id') or 'unknown bead'}, top "
                          f"{b.get('top') if b.get('top') is not None else 'unknown'}" for b in v.get("beads") or [])
        return (f"{e.get('id')} panel '{v.get('name')}', {v.get('unit')}, {v.get('levels')} levels, step "
                f"{v.get('step')}: {beads}")
    if e.get("form") == "wells":
        rest = ", ".join(f"{k} {val}" for k, val in v.items() if k != "wells")
        return f"{e.get('id')} wells {CH.compact_wells(v.get('wells') or [])}: {rest}"
    if e.get("form") == "labels":
        return (f"{e.get('id')} wells {CH.compact_wells(v.get('wells') or [])} set up from the labels: "
                f"{v.get('read')} (for example {v.get('example')})")
    if e.get("form") == "session":
        # the session name and the operator never leave, not even in the summary of an entry
        return f"{e.get('id')} session: " + " and ".join(k for k in ("name", "operator") if v.get(k)) + " (not sent)"
    return f"{e.get('id')} {e.get('form')}: " + ", ".join(f"{k} {val}" for k, val in v.items())


def private_texts(conv: dict, draft: dict | None) -> list[str]:
    """Session names and operators that the conversation or a form holds but the session does not yet: they are
    withheld for every provider, like the applied ones."""
    out = list(conv.get("document_names", ()))
    for e in list(conv["pending"].values()) + [f for ex in conv["exchanges"] for f in ex.get("fill") or []]:
        out.extend(d["name"] for d in e.get("documents", {}).values())
        if e.get("form") == "session":
            out += [(e.get("values") or {}).get(k) for k in ("name", "operator")]
    d = (draft or {}).get("session") or {}
    out += [d.get(k) for k in ("name", "operator", "notes")]
    return [t for t in out if t]


def register_entry(coder: Redactor, entry: dict) -> None:
    form = entry.get("form")
    vals = entry.get("values") or {}
    if form == "panel":
        coder.add_names("panel", [vals.get("name")])
    elif form in ("wells", "labels"):
        for k, kind in (("name", "sample"), ("group", "group"), ("matrix", "matrix"), ("set", "set")):
            coder.add_names(kind, [vals.get(k)])


def clean_draft(draft: dict | None, coder: Redactor) -> dict:
    """Only form fields used by the Assistant can enter the request, including nested values."""
    allowed = {"panel": {*CH.PANEL_FIELDS, "beads", "pending", "standards", "top_confirmed"},
               "wells": {"values", "wells", *CH.WELL_FIELDS}, "channels": set(CH.CHANNEL_FIELDS),
               "standards": {"preset", "levels", "step"}, "values": set(CH.WELL_FIELDS),
               "pending": {"analyte", "top"}, "beads": {"analyte", "id", "size", "top", "concentrations"}}
    d = draft or {}
    for form in ("panel", "wells"):
        v = d.get(form) or {}
        register_entry(coder, {"form": form, "values": v.get("values") or v})

    def hide(x, field):
        if isinstance(x, dict):
            return {k: hide(v, k) for k, v in x.items() if k in allowed.get(field, ())}
        if isinstance(x, list):
            return [hide(v, field) for v in x]
        if not coder.plain and field in ("name", "group", "matrix", "set", "analyte") and x is not None:
            return coder.message(str(x))
        return coder.message(x) if isinstance(x, str) else x
    return {k: hide(v, k) for k, v in d.items() if k in ("panel", "wells", "channels", "standards")}


def history_messages(conv: dict, coder: Redactor, limit: int = HISTORY) -> list[dict]:
    """The last exchanges as messages, coded for the provider of this request, with the entries still waiting."""
    out = []
    for ex in conv["exchanges"][-limit:]:
        user = ex.get("message") or f"(Quick task: {ex.get('title', ex.get('task'))})"
        text = ex.get("text") or ""
        # Historical counts can be stale after a correction. Send the checked entries and live bundle below.
        said = coder.message(text.removesuffix(ex.get("bundle_line") or "").rstrip())
        if ex.get("entries"):
            said += "\nEntries prepared: " + " | ".join(coder.message(s) for s in ex["entries"])
        if ex.get("applied"):
            said += "\nApplied at the scientist's word: " + ", ".join(ex["applied"])
        if ex.get("questions"):
            said += "\nAsked: " + " / ".join(coder.message(q["text"]) for q in ex["questions"])
        out += [{"role": "user", "content": coder.message(user)}, {"role": "assistant", "content": said}]
    pending = [entry_summary(e) for e in conv["pending"].values()]
    if pending and out:
        out[-1]["content"] += "\nStill waiting for the scientist's agreement: " + " | ".join(coder.message(p)
                                                                                         for p in pending)
    return out


def bundle_id_of(conv: dict) -> str | None:
    if conv["pending"]:
        return f"B{conv.get('id')}-{conv['bundle']}"
    return None


def bundle_of(conv: dict, session: dict, corrections=None, *, handle=None) -> dict | None:
    """All entries still waiting, as one bundle, with the fields the operator changed since they were prepared."""
    if not conv["pending"]:
        return None
    entries = [dict(corrected_entry(e, (corrections or {}).get(e["id"], {}))) for e in conv["pending"].values()]
    if handle and conv.get("keep_question") and conv["keep_question"]["rev"] != handle.state()["rev"]:
        for e in entries:
            e.pop("decided", None)
    conflicts, edits, owners = [], [], {}
    for e in entries:
        checked, skipped = CH.without_conflicts(e, session)
        conflicts.extend(skipped)
        edits.extend(checked)
        owners.update(dict.fromkeys(CH.proposed_values(checked), e))
    # Show the engine's normalised change, including default fields, cleared
    # levels and replicate numbers affected outside the directly edited wells.
    from ..engine import session as engine_session
    trial = engine_session.new_state(session.get("name"))
    trial["session"].update(session)
    before = trial["session"]
    edits = merged_edits(edits)
    try:
        if hasattr(handle, "preview_session"):
            after = handle.preview_session(edits)
        else:
            for edit in edits:
                trial = engine_session.apply(trial, edit)
            after = trial["session"]
    except (ValueError, KeyError, TypeError):
        # An incomplete draft may still be corrected in the form.
        pass
    else:
        before_values = CH.current_values(edits, session)
        after_values = CH.current_values(edits, after)
        if any(ed["type"] == "set_wells" for ed in edits):
            for values, state in [(before_values, session), (after_values, after)]:
                for w, fields in state.get("wells", {}).items():
                    values.update({f"well:{w}:{key}": val for key, val in fields.items()})
        # Changing channels, bead membership or well type may invalidate
        # earlier choices. Include those side effects at their actual scope.
        for group in ("gates", "bands", "exclusions", "populations", "resolved"):
            if before.get(group) == after.get(group):
                continue
            for values, state in ((before_values, before), (after_values, after)):
                for key, value in (state.get(group) or {}).items():
                    if key == "wells" and isinstance(value, dict):
                        for w, records in value.items():
                            values[f"well:{w}:{group}"] = records
                    elif key == "plate" and group in ("gates", "bands"):
                        for label, record in value.items():
                            # Report editable geometry, not the event density arrays
                            # and fitting diagnostics cached next to each oval.
                            values[f"{group}:{group} {label}"] = {
                                k: record[k] for k in ("cx", "cy", "rx", "ry", "angle", "lo", "hi", "provenance")
                                if k in record}
                    elif group != "gates" or key != "constants":
                        values[f"{group}:{group} {key}"] = value
        for e in entries:
            e["replaces"] = []
        for key in dict.fromkeys([*after_values, *before_values]):
            old, new = before_values.get(key), after_values.get(key)
            if old == new:
                continue
            owner = owners.get(key) or owners.get("panel:beads" if not key.startswith("well:") else key.rsplit(":", 1)[0] + ":type")
            owner = owner or next((e for e in entries if e["form"] in ("wells", "labels", "standards")), entries[0])
            owner["replaces"].append(dict(CH._place(key), old=old, new=new))
    earlier = P.listing(entries, conv)
    for e in entries:
        # The old badge alone would suggest that the new message supplied it.
        older_fields = {P.badge(key) for key in P.earlier(e, conv.get("current"))}
        if older_fields:
            e["origins"] = {k: ("earlier" if v == "you said" and k in older_fields else v)
                            for k, v in e["origins"].items()}
    question = conv.get("keep_question")
    asking = bool(question and not corrections and question["bundle"] == bundle_id_of(conv)
                  and earlier == question["items"] and (handle is None or question["rev"] == handle.state()["rev"]))
    if asking:
        panels = {e["id"]: e for e in entries if e["form"] == "panel"}
        for item in earlier:
            panel = panels.get(item["entry"])
            if panel and len(P.values(panel)) > 1 and P.panel_without(panel, {item["key"]}, session) is None:
                item["remove_panel"] = True
    return {"id": bundle_id_of(conv), "entries": entries, "conflicts": conflicts, "preview": True,
            "earlier": earlier, "keep_question": asking, "current": conv.get("current"),
            "latest": P.listing(entries, conv, latest=True) if earlier else [],
            "messages": {n: conv["messages"][n] for n in {row["source_message"] for row in earlier}}}


def operator_of(handle) -> str:
    try:
        meta = (handle.state().get("session") or {}).get("meta") or {}
        return str(meta.get("operator") or "").strip()
    except Exception:  # noqa: BLE001 - a session without a state
        return ""


def session_lock(handle):
    """The same reentrant lock as manual edits and Undo. Never hold it waiting for the model."""
    return getattr(handle, "lock", None) or nullcontext()


def apply_bundle(handle, conv: dict, bundle_id: str | None = None, *, corrections=None,
                 keep=None, remove=None) -> dict:
    with session_lock(handle):
        return _apply_bundle(handle, conv, bundle_id, corrections, keep=keep, remove=remove)


def _numeric_fields(values: dict, keys) -> dict:
    """Read a single form input independently. Leave bounds and the series to engine validation."""
    out = values.copy()
    for key in keys:
        value = out.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = E.read_words(value)[0]
    return out


def _well_correction(changes, before):
    patch = _numeric_fields(changes, ("dilution", "level", "replicate"))
    matrix = patch.get("matrix")
    if matrix and matrix != before.get("matrix"):
        patch["matrix"] = CH.matrix_value(matrix, matrix)
        if not patch["matrix"]:
            raise ValueError("Choose a known matrix or use quotation marks for another matrix.")
    return patch


def corrected_entry(entry: dict, patch: dict) -> dict:
    """Overlay only fields of the displayed entry. Never take edits or target wells from the client."""
    if not isinstance(patch, dict):
        raise ValueError("Invalid corrections.")
    if not patch:
        return entry
    e = deepcopy(entry)
    form = e["form"]
    v = e["values"]
    if form in ("labels", "standards", "wells") and "by_well" in patch:
        if not patch.keys() <= {"by_well", "preset"} or not isinstance(patch["by_well"], dict):
            raise ValueError("Invalid well corrections.")
        if "preset" in patch:
            e = corrected_entry(e, {"preset": patch["preset"]})
        fields = e["edits"][0]["wells"]
        for w, changes in patch["by_well"].items():
            if w not in fields or not isinstance(changes, dict) or not changes.keys() <= fields[w].keys():
                raise ValueError("A correction must belong to a displayed well and field.")
            fields[w].update(_well_correction(changes, fields[w]))
            e["origins"].update(dict.fromkeys(changes, "in the form"))
        if form == "labels":
            e["values"] = CH.label_values(fields)
        if form == "wells":
            for key in v.keys() - {"wells"}:
                values = [row.get(key) for row in fields.values()]
                v[key] = values[0] if all(x == values[0] for x in values) else None
        patch = {}
    elif form == "wells" and patch.keys() <= (set(CH.WELL_FIELDS) & v.keys()):
        patch = _well_correction(patch, v)
        for ed in e["edits"]:
            for values in ed["wells"].values():
                values.update({k: value for k, value in patch.items() if k in values})
    elif form in ("channels", "session") and patch.keys() <= v.keys():
        for ed in e["edits"]:
            ed.update({k: val for k, val in patch.items() if k in ed and k != "type"})
    elif form == "panel" and patch.keys() <= {"name", "unit", "levels", "step", "beads", "top_confirmed"}:
        panel = e["edits"][0]["panel"]
        patch = _numeric_fields(patch, ("levels", "step"))
        for key, value in patch.items():
            if key in ("levels", "step"):
                panel["standards"][key] = value
            elif key == "beads":
                if not isinstance(value, list) or not all(isinstance(b, dict) and set(b) <= {
                        "id", "analyte", "top", "concentrations"} for b in value):
                    raise ValueError("Invalid bead values.")
                existing = {b.get("id") or b["analyte"]: b for b in panel["beads"]}
                panel["beads"] = []
                for b in value:
                    b = _numeric_fields(b, ("top",))
                    if isinstance(b.get("concentrations"), list):
                        b["concentrations"] = [E.read_words(c)[0] if isinstance(c, str) else c for c in b["concentrations"]]
                    old = existing.get(b.get("id") or b["analyte"], {})
                    row = {**old, **b}
                    if row.get("id"):
                        row.setdefault("size", row["id"][:1])
                    if patch.get("step") is not None and "concentrations" not in b:
                        row.pop("concentrations", None)
                    elif row.get("concentrations") and "concentrations" not in b and "top" in b:
                        row["concentrations"][-1] = b["top"]
                    panel["beads"].append(row)
                for b in value:
                    for k in ("id", "analyte", "top"):
                        field = f"{b.get('id') or b.get('analyte')}.{k}"
                        before = next((x for x in v["beads"] if x.get("id") == b.get("id")), {})
                        if not CH._same(b.get(k), before.get(k)):
                            e["origins"][field] = "in the form"
            else:
                panel[key] = value
        if {"beads", "unit"} & patch.keys() and "top_confirmed" not in patch:
            panel["top_confirmed"] = v["top_confirmed"] = False
        if "top_confirmed" in patch and not isinstance(patch["top_confirmed"], bool):
            raise ValueError("Confirmation must be a checkbox value.")
        # Convert text from the form once, before this draft can be used as
        # the basis for another turn. The engine is authoritative for series.
        from ..engine import panels
        normal = panels.validate(panel)
        rows = normal["beads"] + normal.get("pending", [])
        for row in panel["beads"]:
            match = next((b for b in rows if (b.get("id") or b["analyte"]) ==
                          (row.get("id") or row["analyte"])), None)
            if match:
                row.update(match)
        panel["standards"] = normal["standards"]
        patch = {**patch, **{k: normal["standards"][k] for k in ("levels", "step") if k in patch}}
        if "beads" in patch:
            patch["beads"] = [{k: b[k] for k in ("id", "analyte", "top", "concentrations") if k in b}
                              for b in panel["beads"]]
    elif form == "standards" and patch.keys() == {"preset"}:
        from ..engine import plate
        e["edits"] = [{"type": "set_wells", "wells": plate.preset_wells(patch["preset"], e["levels"])}]
    else:
        raise ValueError("A correction may only change the prepared fields.")
    v.update(patch)
    e.pop("check_items", None)
    e.pop("check", None)
    e["notes"] = []
    e["origins"].update({k: "in the form" for k in patch})
    new = CH.proposed_values(e["edits"])
    old = CH.proposed_values(entry["edits"])
    for key, value in new.items():
        if (key.startswith("well:") and key.endswith((":name", ":group", ":matrix"))
                and value and old.get(key) != value and not CH.usable_text(value)):
            raise ValueError("Enter a name, group or matrix for the displayed well.")
        if key.endswith(":name") and value and value != old.get(key) and not CH.usable_text(value):
            raise ValueError("Enter a name.")
    if "sources" in e:
        # A correction is still part of the displayed proposal. It cannot
        # promote an older field, even via a new code or a different layout.
        e["sources"] = {k: entry["sources"].get(k, entry["source_message"]) for k in P.values(e)}
        e["source_message"] = min(e["sources"].values(), default=entry["source_message"])
        e.pop("decided", None)
    if "documents" in entry:
        e["documents"] = {}
        for key, value in P.values(e).items():
            prev = P._prior_key(key, old, new)
            if prev in entry["documents"] and P.identity(entry, prev, P.values(entry)[prev]) == P.identity(e, key, value):
                e["documents"][key] = entry["documents"][prev]
        if e["documents"]:
            e["check"] = "please check"
        e["corrected_sources"] = list(entry["documents"].values())
    e["corrected"] = sorted(set(entry.get("corrected", ())) | {k for k in new if old.get(k) != new[k]})
    now = e["against"] if form == "panel" else {k: e["against"].get(k) for k in new}
    e["replaces"] = CH.replacements(now, new)
    return e


def _apply_bundle(handle, conv, bundle_id, corrections=None, *, keep=None, remove=None):
    """The only commit path. Ordinary acceptance and Keep have disjoint scopes."""
    if CONVERSATIONS.get(getattr(handle, "id", None) or "session") is not conv:
        raise ValueError("The conversation changed. Review the current entries.")
    current_id = bundle_id_of(conv)
    if not current_id or (bundle_id is not None and bundle_id != current_id):
        raise ValueError("The prepared entries changed. Review them again.")
    state = handle.state() or {}
    session = state.get("session") or {}
    if (not conv.get("current") or any(n > conv["current"] and not (CH.only_agrees(text) or CH.refuses(text))
                                       for n, text in conv["messages"].items())):
        raise ValueError("Review the entries for the latest message.")
    corrections = {} if corrections is None else corrections
    if not isinstance(corrections, dict) or corrections.keys() - conv["pending"].keys():
        raise ValueError("The corrected entries are no longer pending.")
    waiting = []
    grants = set(conv.get("kept", ()))
    for i, entry in conv["pending"].items():
        P.verify(entry, conv)
        e = corrected_entry(entry, corrections.get(i, {}))
        if e.get("decided") and conv.get("keep_question") and conv["keep_question"]["rev"] != state.get("rev"):
            e = dict(e, decided=[])
        waiting.append(e)
    old = P.listing(waiting, conv)
    question = conv.get("keep_question")
    deciding = keep is not None or remove is not None
    selected = keep if keep is not None else remove
    if deciding:
        if (not question or question.get("current") != conv["current"]
                or bundle_id != question["bundle"] or old != question["items"]
                or question["rev"] != state.get("rev") or corrections or (keep is not None and remove is not None)
                or not isinstance(selected, list) or not selected or not all(isinstance(i, str) for i in selected)
                or not set(selected) <= {item["id"] for item in old}):
            raise ValueError("Review the exact values in the Keep question again.")
    elif question and not corrections and question["rev"] == state.get("rev"):
        raise ValueError("Choose Keep or Remove for the earlier values.")

    edits, skipped, entries, remaining = [], [], [], {}
    for e in waiting:
        i = e["id"]
        P.record_form(conv, conv["pending"][i], e)
        earlier = P.earlier(e, conv["current"])
        keys = P.values(e).keys()
        chosen = ({row["key"] for row in old if row["entry"] == i and row["id"] in selected}
                  if deciding else keys - earlier)
        if keep:
            for key in chosen:
                fact = P.identity(e, key, P.values(e)[key])
                grants.add((i, fact, e["sources"][key], conv["current"], state["rev"]))
        rest = keys - chosen
        if e["form"] == "panel":
            # A set_panel replaces the whole object. Withhold dependencies
            # until the engine can store the accepted fields by themselves.
            if deciding and not chosen:
                remaining[i] = e
                continue
            if remove is not None:
                e = P.panel_without(e, chosen, session) if rest else None
                if not e:
                    continue
                rest = P.earlier(e, conv["current"])
            else:
                rest -= set(e.get("decided", ()))
            if rest:
                part = P.panel_without(e, rest, session) if keys - rest else None
                if not part or not P.values(part) or set(P.values(part)) - (keys - rest):
                    remaining[i] = dict(e, decided=sorted(P.values(e).keys() - rest))
                    continue
                remaining[i] = dict(e, decided=[])
            else:
                part = e
        else:
            if rest:
                remaining[i] = P.subset(e, rest)
            part = P.subset(e, chosen) if remove is None else None
        if not part:
            continue
        accepted, conflicts = CH.without_conflicts(part, session)
        if accepted:
            entries.append(dict(part, edits=accepted))
            edits.extend(accepted)
        skipped.extend(conflicts)
    edits = merged_edits(edits)
    who = operator_of(handle)
    reason = f"Prepared by the Assistant, accepted by {who or 'the operator'}"
    for label in dict.fromkeys(design.citation(d) for e in entries for k, d in e.get("documents", {}).items()
                                if k in P.values(e)):
        reason += ". " + label
    corrections_from = dict.fromkeys(design.citation(d) for e in entries if e.get("corrected")
                                     for d in e.get("corrected_sources", ()))
    if corrections_from:
        reason += ". Corrected in the form after reading " + ", ".join(corrections_from)
    if deciding:
        reason += ", confirmed by the operator after a later message"
    rev = None
    if edits:
        # Recheck the actual conflict-filtered edits at the only write site.
        for part in entries:
            P.verify(part, conv, grants, state)
        out = handle.apply(edits, by=who or "operator", reason=reason, source="assistant")
        rev = out["state"]["rev"]
        # Saving a dilution on an unassigned well creates an empty record
        # with defaults. Those defaults are not conflicting manual edits.
        assigned = handle.state()["session"].get("wells", {})
        created = assigned.keys() - session.get("wells", {}).keys()
        for rest in remaining.values():
            for w in created:
                if assigned[w].get("type") == "empty":
                    for key, value in assigned[w].items():
                        field = f"well:{w}:{key}"
                        if field in rest["against"] and rest["against"][field] is None:
                            rest["against"][field] = value
        # A partial panel write establishes the new baseline only for
        # fields actually committed. Other manual changes remain conflicts.
        for part in entries:
            if part["form"] == "panel" and part["id"] in remaining:
                rest = remaining[part["id"]]
                baseline = CH.current_values(rest["edits"], handle.state()["session"])
                rest["against"] = {k: rest["against"].get(k) if any(c["key"] == k for c in skipped)
                                   else v for k, v in baseline.items()}
    conv["kept"] = grants if remaining and rev is None else set()
    if rev is not None:
        for e in remaining.values():
            e.pop("decided", None)
    conv["pending"] = remaining
    conv["bundle"] += 1
    conv.pop("keep_question", None)
    if remaining:
        items = P.listing(remaining.values(), conv)
        if items:
            conv["keep_question"] = dict(bundle=bundle_id_of(conv), items=deepcopy(items),
                                         rev=handle.state()["rev"], current=conv["current"])
    return {"bundle": current_id, "ids": [e["id"] for e in entries], "rev": rev, "skipped": skipped,
            "reason": reason, "entries": entries, "kept": keep or []}


def superseded(old: dict, new: dict) -> dict | None:
    """What remains of a waiting entry when a new entry sets some of the same fields: those fields are dropped
    from it (None when nothing remains). Panels and presets are replaced as a whole."""
    if old.get("form") != new.get("form") and not ({old.get("form"), new.get("form")} <= {"wells", "labels",
                                                                                          "standards"}):
        return old
    if old.get("form") in ("panel", "standards") and old.get("form") == new.get("form"):
        return None
    taken = set(CH.proposed_values(new.get("edits") or []))
    keep = {k: v for k, v in CH.proposed_values(old.get("edits") or []).items() if k not in taken}
    if keep == CH.proposed_values(old.get("edits") or []):
        return old
    if not keep:
        return None
    edits = []
    for ed in old.get("edits") or []:
        if ed.get("type") == "set_wells":
            wells = {}
            for w, vals in (ed.get("wells") or {}).items():
                v = {k: x for k, x in (vals or {}).items() if f"well:{w}:{k}" in keep}
                if v:
                    wells[w] = v
            if wells:
                edits.append(dict(ed, wells=wells))
        elif ed.get("type") in ("set_channels", "set_meta"):
            prefix = "channel" if ed["type"] == "set_channels" else "meta"
            v = {k: x for k, x in ed.items() if k != "type" and f"{prefix}:{k}" in keep}
            if v:
                edits.append(dict(v, type=ed["type"]))
    if not edits:
        return None
    rest = dict(old, edits=edits)
    if "sources" in rest:
        rest["sources"] = {k: n for k, n in rest["sources"].items() if k in keep or k == "preset"}
    if rest.get("sources"):
        rest["source_message"] = min(rest["sources"].values())
    vals = dict(old.get("values") or {})
    if "wells" in vals:
        vals["wells"] = [w for w in vals["wells"] if any(w in (ed.get("wells") or {}) for ed in edits)]
        if old["form"] == "labels":
            vals = CH.label_values(edits[0]["wells"])
    for k in list(vals):
        if k not in ("wells", "preset", "read", "example") and not any(key.endswith(":" + k) for key in keep):
            vals.pop(k)
    rest["values"] = vals
    if old["form"] == "wells":
        rest["why"] = ""
        rest["origins"] = {k: v for k, v in old["origins"].items() if k in vals}
        # Rebuild the displayed scope of every check from the remaining
        # edit. A corrected well cannot still appear in the old reading.
        checks = []
        for line in old.get("check_items", ()):
            if ": dilution " in line:
                if "dilution" not in vals:
                    continue
                line = CH.compact_wells(vals["wells"]) + ": dilution " + line.split(": dilution ", 1)[1]
            checks.append(line)
        if checks:
            rest["check_items"] = checks
        else:
            rest.pop("check", None)
            rest.pop("check_items", None)
    rest["replaces"] = [r for r in old.get("replaces", []) if any(
        key.endswith(":" + r["field"]) and (not r.get("well") or key.startswith("well:" + r["well"] + ":"))
        for key in keep)]
    rest["against"] = {k: v for k, v in (old.get("against") or {}).items() if k in keep}
    return rest


def _remaining_entries(old, new):
    """One displayed row can only describe wells with identical remaining fields."""
    rest = superseded(old, new)
    if rest is None:
        return
    if rest is old or rest["form"] != "wells":
        yield rest
        return
    wells = rest["edits"][0]["wells"]
    groups = {}
    for well, values in wells.items():
        groups.setdefault(tuple(sorted(values)), []).append(well)
    for group in groups.values():
        other = {w: v for w, v in wells.items() if w not in group}
        yield superseded(rest, {"form": "wells", "edits": [{"type": "set_wells", "wells": other}]})


def merged_edits(edits: list[dict]) -> list[dict]:
    """The edits of a bundle with one edit per kind where the kinds allow it (all wells in one set_wells, one
    set_channels, one set_meta; the last panel wins), in the order panel, channels, wells, meta."""
    panel, chans, wells, meta, other = None, {}, {}, {}, []
    for ed in edits:
        t = ed.get("type")
        if t == "set_panel":
            panel = ed
        elif t == "set_channels":
            chans.update({k: v for k, v in ed.items() if k != "type"})
        elif t == "set_wells":
            for w, vals in (ed.get("wells") or {}).items():
                wells.setdefault(w, {}).update(vals or {})
        elif t == "set_meta":
            meta.update({k: v for k, v in ed.items() if k != "type"})
        else:
            other.append(ed)
    out = [panel] if panel else []
    if chans:
        out.append(dict({"type": "set_channels"}, **chans))
    if wells:
        out.append({"type": "set_wells", "wells": wells})
    if meta:
        out.append(dict({"type": "set_meta"}, **meta))
    return out + other


def dismiss(conv: dict, ids: list | None = None) -> None:
    conv.pop("keep_question", None)
    for i in list(ids if ids else conv["pending"]):
        conv["pending"].pop(str(i), None)
    conv["bundle"] += 1


def _subtract(conv, entry):
    for pid, pe in list(conv["pending"].items()):
        parts = list(_remaining_entries(pe, entry))
        if not parts:
            del conv["pending"][pid]
        else:
            conv["pending"][pid] = parts[0]
            for extra in parts[1:]:
                extra["id"] = f"F{conv['next']}"
                conv["next"] += 1
                conv["pending"][extra["id"]] = extra


def _expire_waiting(conv, args, view):
    """Revoke old acceptance under the session lock, before waiting for the provider.
    Keep the snapshot in args for reading scope, units and the original baselines.
    """
    message = args["message"]
    if not args["pending"] or CH.only_agrees(message) or CH.refuses(message):
        return
    scope = CH.Concern(message, args["pending"])
    if not scope.remove and not scope.forms:
        return
    # Keep field identifiers only. Later replies cannot recover a withdrawn
    # value from a label, a draft, a stale question or a former model answer.
    fresh = conv.setdefault("require_fresh", set())
    fresh.update(f"well:{w}:{k}" for w, row in scope.remove.items() for k in row)
    fresh.update(f"bead:{key}:top" for key in scope.tops)
    if "standards" in scope.forms:
        fresh.add("preset")
    conv["pending"] = {i: e for i, e in conv["pending"].items() if e["form"] not in scope.forms}
    if scope.remove:
        _subtract(conv, {"form": "wells", "edits": [{"type": "set_wells", "wells": scope.remove}]})
    conv["bundle"] += 1


def remember(conv: dict, task: str, args: dict, result: dict, handle=None, *, view=None) -> None:
    """Store the exchange and prepare new entries. A reply to a question never accepts the bundle.

    Plain agreement accepts the latest readings or answers a matching Keep prompt.
    Information supplied in this turn always waits for a separate decision."""
    ans = result.get("answer") or {}
    applied = None
    message = args.get("message") or ""
    shown = args.get("shown_bundle")
    turn = conv.get("turn")
    if task == "documents":
        conv.setdefault("document_names", set()).update(d["name"] for d in args["_documents"])
        for entry in ans.get("fill", ()):
            for key, v in P.values(entry).items():
                fact = P.identity(entry, key, v)
                page = entry.get("documents", {}).get(key)
                if page:
                    conv.setdefault("document_readings", {})[fact, turn] = page
                elif key in entry.get("earlier_spoken", ()):
                    # Keep the original message number. A new document cannot
                    # renew the operator's agreement to a previous value.
                    continue
                elif key not in entry.get("spoken", ()) and key not in entry.get("defaults", ()):
                    continue
                conv.setdefault("readings", {})[fact] = (turn, conv["messages"][turn])
    if task == "chat" and args.get("_confirmed"):
        entry = args["_confirmed"]
        source = conv["messages"][turn]
        if handle.state()["rev"] != args["shown_rev"]:
            raise ValueError("The plate changed. Review the current values before agreeing.")
        entry["origins"] = {args["reply_to"]["field"]: "confirmed"}
        facts = [P.identity(entry, key, value) for key, value in P.values(entry).items()]
        conv.setdefault("readings", {}).update(dict.fromkeys(facts, (turn, source)))
    elif task == "chat" and turn and turn == conv.get("current") and message == conv["messages"][turn]:
        # The recorded text is authoritative, including on retries and empty replies.
        read = P.readings(message, view.coder.raw_state if view else handle.state(), args.get("pending", ()),
                          args.get("_candidates"), args.get("reply_to") if args.get("clarification") else None,
                          view.coder.raw_analysis if view else {})
        conv.setdefault("readings", {}).update(dict.fromkeys(read, (turn, message)))
    if (ans and task == "chat" and (shown or conv["pending"]) and CH.only_agrees(message)
            and not args.get("reply_to") and handle is not None):
        ans["fill"] = []
        try:
            if any(d.get("picture") for e in conv["pending"].values() for d in e.get("documents", {}).values()):
                raise ValueError("Check the values read from pictures and use the buttons to decide.")
            if not shown or shown != bundle_id_of(conv) or args.get("shown_rev") is None or args["shown_rev"] != handle.state().get("rev"):
                raise ValueError("The entries or the plate changed. Review the current values before agreeing.")
            keep = None
            if args.get("answer_keep"):
                keep = [row["id"] for row in conv["keep_question"]["items"]]
            applied = apply_bundle(handle, conv, shown, corrections=args.get("corrections"), keep=keep)
            if conv.get("keep_question"):
                ans["questions"] = []
                ans["marks"] = []
                ans["text"] = "Review the earlier values in the bar. Choose Keep or Remove for each one."
        except Exception as exc:  # noqa: BLE001 - shown in the answer, nothing changed
            conv.pop("keep_question", None)
            applied = {"bundle": None, "ids": [], "rev": None, "skipped": [], "error": str(exc)}
    if ans:
        changed = False
        if not applied and shown and shown == bundle_id_of(conv) and args.get("corrections") and not CH.only_agrees(message):
            for e in args["pending"]:
                P.record_form(conv, conv["pending"][e["id"]], e)
                conv["pending"][e["id"]] = e
            changed = True
        withdrawn = ans.pop("_withdrawn", {})
        forms = ans.pop("_withdraw_forms", ())
        for pid, entry in list(conv["pending"].items()):
            if entry["form"] in forms or (task == "documents" and "documents" in entry):
                del conv["pending"][pid]
                changed = True
        if withdrawn:
            _subtract(conv, {"form": "wells", "edits": [{"type": "set_wells", "wells": withdrawn}]})
            changed = True
        added = set()
        for candidate in ans.get("fill") or []:
            entry = P.stamp(candidate, conv)
            if not entry:
                continue
            _subtract(conv, entry)
            entry["id"] = f"F{conv['next']}"
            added.add(entry["id"])
            conv["next"] += 1
            conv["pending"][entry["id"]] = entry
        if changed or added:
            conv["bundle"] += 1
        ans["fill"] = [e for e in conv["pending"].values() if e["id"] in added]
        try:
            session = (handle.state() or {}).get("session") or {} if handle is not None else {}
        except Exception:  # noqa: BLE001
            session = {}
        ans["bundle"] = bundle_of(conv, session, handle=handle)
        ans["applied"] = applied
        lines = []
        if applied and applied.get("ids"):
            lines.append("Applied: " + CH.bundle_line(applied["entries"]) + ". One Undo restores the previous values.")
        elif applied and applied.get("error"):
            lines.append(f"Nothing was applied. {applied['error']}")
        elif applied:
            lines.append("Nothing was applied.")
        if applied and applied.get("skipped"):
            lines.append(f"Kept your changes to {len(applied['skipped'])} field(s).")
        if ans["bundle"] and args.get("_restate"):
            lines.append("No new entries. The waiting values are unchanged.")
        elif ans["bundle"]:
            lines.append("Prepared: " + CH.bundle_line(ans["bundle"]["entries"]) + ".")
        elif not applied:
            lines.append("Nothing prepared or applied.")
        ans["bundle_line"] = " ".join(lines)
        if ans["bundle_line"]:
            ans["text"] = ((ans.get("text") or "").rstrip() + "\n\n" + ans["bundle_line"]).strip()
        ans.pop("apply", None)
        ans.pop("apply_pending", None)
    for q in ans.get("questions") or []:
        q["id"] = uuid.uuid4().hex
        conv.setdefault("first_question", {}).setdefault(q["text"], q["id"])
    conv["exchanges"].append({
        "plain_question": args.get("_plain_question", False),
        "task": task, "turn": conv.get("turn"), "title": TASKS.get(task, {}).get("title", task), "message": args.get("message") or "",
        "bundle_line": ans.get("bundle_line"), "text": ans.get("text") if ans else "", "entries": [entry_summary(e) for e in (ans or {}).get("fill") or []],
        "fill": (ans or {}).get("fill") or [], "questions": (ans or {}).get("questions") or [],
        "go_to": (ans or {}).get("go_to"), "applied": (applied or {}).get("ids") or [],
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    if args.get("_offer") and ans.get("questions"):
        conv["exchanges"][-1]["confirmation"] = dict(id=ans["questions"][0]["id"], entry=args["_offer"],
                                                    rev=view.coder.raw_state["rev"], bundle=conv["bundle"])
    del conv["exchanges"][:-20]


def _log_entry(result: dict) -> dict:
    """The record for the session log. Images are kept by kind, arguments and checksum, not as bytes, and the
    general instructions, which are the same in every exchange, are kept once with their version."""
    entry = json.loads(json.dumps(result, default=str))
    entry["system_prompt"] = {"version": prompt_version(entry.get("task") or "question"), "text": system_prompt()}

    def compact(rec):
        for m in rec.get("sent") or []:
            if m.get("role") == "system":
                m["text"] = "(the general instructions recorded in system_prompt)"
        for part in (rec.get("parts") or {}).values():
            compact(part)

    compact(entry)
    return entry


def review_plate(provider, view: View, options: Options, budget: Budget, parallel: int,
                 emit: Callable, cancel: CancelToken | None) -> dict:
    """Review the contact sheet, then every well in parallel, and combine the answers."""
    t0 = time.monotonic()
    a = view.analysis
    wells = [w["well"] for w in a.get("wells") or [] if w.get("type") not in ("empty", None) and w.get("n_events")]
    total = len(wells) + 1
    emit("progress", {"done": 0, "total": total, "text": "Looking at the contact sheet."})
    records = {}
    try:
        records["sheet"] = exchange(provider, "gates_sheet", {}, view, options, budget=budget, emit=emit)
    except ProviderError as exc:
        records["sheet"] = {"valid": False, "error": exc.to_dict(), "task": "gates_sheet"}
    done = 1
    emit("progress", {"done": done, "total": total, "text": "Contact sheet reviewed."})
    workers = max(1, min(parallel, provider.parallel()))
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for w in wells:
            futures[pool.submit(_one_well, provider, w, view, options, budget, stop, emit)] = w
        for fut in as_completed(futures):
            w = futures[fut]
            rec = fut.result()
            records[w] = rec
            done += 1
            verdicts = [f.get("verdict") for f in ((rec.get("answer") or {}).get("findings") or [])]
            emit("progress", {"done": done, "total": total, "well": w,
                              "verdict": _worst(verdicts) if rec.get("valid") else "no answer"})
            if rec.get("error", {}).get("kind") in ("refused", "timeout", "no_key", "not_signed_in", "cancelled"):
                stop.set()
            if cancel is not None and cancel.cancelled:
                stop.set()
    findings, proposals, problems_wells, check_wells, failed = [], [], [], [], []
    for key, rec in records.items():
        if not rec.get("valid"):
            failed.append(key)
            continue
        ans = rec["answer"]
        for f in ans["findings"]:
            if f.get("verdict") != "ok":
                findings.append(f)
        proposals.extend(p for p in ans["proposals"])
        worst = _worst([f.get("verdict") for f in ans["findings"]])
        if key != "sheet":
            (problems_wells if worst == "problem" else check_wells if worst in ("check", "cannot_tell") else []).append(key)
    reviewed = len([k for k in records if k != "sheet" and records[k].get("valid")])
    text = f"The model reviewed {reviewed} of {len(wells)} wells."
    if problems_wells:
        text += " It sees a problem in " + ", ".join(sorted(problems_wells)) + "."
    if check_wells:
        text += " Worth a look, or not judged: " + ", ".join(sorted(check_wells)) + "."
    if not problems_wells and not check_wells and reviewed:
        text += " All reviewed wells look right to the model."
    if failed:
        text += " No usable answer for: " + ", ".join(sorted(failed)) + "."
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    for rec in records.values():
        for k in usage:
            usage[k] = round(usage[k] + float((rec.get("usage") or {}).get(k) or 0), 6)
    any_rec = next((r for r in records.values() if r.get("model")), {})
    return {"id": uuid.uuid4().hex[:12], "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "task": "gates_plate", "args": {}, "provider": provider.name, "model": any_rec.get("model", ""),
            "location": provider.location(), "location_words": LOCATION_WORDS[provider.location()],
            "coded": view.coder.active and not view.coder.plain, "thinking_requested": options.thinking,
            "thinking_used": any_rec.get("thinking_used", ""),
            "prompt": {"name": "gates_well", "version": prompt_version("gates_well")},
            "seconds": round(time.monotonic() - t0, 2), "usage": usage, "valid": reviewed > 0,
            "answer": {"text": text, "marks": [], "findings": findings, "proposals": proposals},
            "parts": records}


def _one_well(provider, well, view, options, budget, stop, emit):
    if stop.is_set():
        return {"valid": False, "error": {"message": "Not reviewed: the review was stopped.", "kind": "cancelled"},
                "task": "gates_well", "args": {"well": well}}
    try:
        return exchange(provider, "gates_well", {"well": well}, view, options, budget=budget, emit=emit)
    except ProviderError as exc:
        return {"valid": False, "error": exc.to_dict(), "task": "gates_well", "args": {"well": well}}


def _worst(verdicts: list[str]) -> str:
    order = {"problem": 3, "check": 2, "cannot_tell": 1, "ok": 0}
    return max(verdicts, key=lambda v: order.get(v, 0)) if verdicts else "ok"


