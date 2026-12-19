"""The state of an analysis and the one function that changes it.

Every change (a dragged gate, a standard left out, a plate-map entry, an accepted proposal, a line of a batch file)
is an *edit*: a JSON object with a `type`. `apply(state, edit)` returns a new state and appends the edit to the
decision log with who made it, when, why, from where, and the parts of the session before and after. `apply` is
pure: it never reads event data. Edits whose result depends on the data (automatic gates, refitted gates and
bands, closing a review item) are first completed by the engine (`analysis.Engine.resolve`), which adds the
computed numbers; the session therefore always stores explicit geometry with its provenance, and opening a saved
session never recomputes a gate.

The state is a JSON-serialisable dict: {"rev": int, "session": {...}, "log": [...]}.
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import math
import os
import uuid
from pathlib import Path

from . import GATING_ALGORITHM, panels as _panels, plate as _plate
from .fcs import normalize_well
from .gating import DYE_FOREIGN, DYE_MEDIAN

FORMAT = "legendplex-analyzer-session/3"   # sessions of any other format are refused
MODELS = ("auto", "4PL", "5PL")
WEIGHTINGS = ("relative", "none", "1/y", "1/y2")
POPULATIONS = ("main", "lower", "upper", "all")


class EditError(ValueError):
    """An edit that cannot be applied, with the reason in plain words."""


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


DEFAULT_GATING = {"tightness": 0.20, "margin": 1.05, "follow": True, "max_shift": 0.15, "max_shift_sd": 4.0,
                  "swap_sizes": False, "singlets": False, "identity_foreign": DYE_FOREIGN, "identity_median": DYE_MEDIAN}
DEFAULT_SIGNAL = {"method": "main_median", "main_within": 3.2, "peak_for_broad": True, "broad_cv": 45.0, "min_beads": 30}
DEFAULT_CURVES = {"all": {"model": "auto", "weighting": "relative", "blank": True}}
DEFAULT_LIMITS = {"preset": "exploratory", "method": "replicates", "k": 3.0, "recovery": [75.0, 125.0],
                  "recovery_ends": [75.0, 125.0], "max_cv": 20.0, "min_levels": 2}
DEFAULT_QUANT = {"combine": "geometric", "replicate_cv": 30.0, "dilution_fold": 1.5, "control_tolerance": 30.0}


def new_state(name: str, source: dict | None = None) -> dict:
    """A new, empty analysis. `source` describes where the files come from (kind, path, files, channel names)."""
    src = copy.deepcopy(source or {})
    src.setdefault("kind", "folder")
    src.setdefault("path", "")
    src.setdefault("files", [])
    src.setdefault("channel_names", [])
    session = {
        "format": FORMAT, "id": uuid.uuid4().hex[:12], "name": str(name or "Untitled plate"), "created": _now(),
        "meta": {"operator": "", "notes": ""}, "source": src,
        "channels": {"fsc": None, "ssc": None, "classification": None, "reporter": None, "time": None,
                     "classification_height": None, "fsc_height": None},
        "channel_detection": {}, "panel": None, "wells": {}, "suggestions": {"wells": {}, "notes": []},
        "gating": dict(DEFAULT_GATING), "gates": {"plate": {}, "wells": {}}, "bands": {"plate": {}, "wells": {}},
        "signal": dict(DEFAULT_SIGNAL), "populations": {}, "exclusions": {}, "curves": copy.deepcopy(DEFAULT_CURVES),
        "limits": dict(DEFAULT_LIMITS), "quant": dict(DEFAULT_QUANT), "resolved": {},
    }
    return {"rev": 0, "session": session, "log": []}


# --------------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------------
def _finite(v, what: str) -> float:
    from .numbers import read_number

    try:
        return read_number(v, what)
    except ValueError as exc:
        raise EditError(str(exc)) from None


def _ellipse(d: dict, what: str = "The oval") -> dict:
    if not isinstance(d, dict):
        raise EditError(f"{what} needs a centre, two semi-axes and an angle.")
    e = {k: _finite(d.get(k), f"{what}: {k}") for k in ("cx", "cy", "rx", "ry")}
    e["angle"] = _finite(d.get("angle", 0.0), f"{what}: angle")
    if e["rx"] <= 0 or e["ry"] <= 0:
        raise EditError(f"{what} needs positive semi-axes.")
    return e


def _well(w) -> str:
    n = normalize_well(w)
    if not n:
        raise EditError(f"{w!r} is not a well of a 96-well plate (A1 to H12).")
    return n


def _panel(s: dict) -> dict:
    if not _panels.usable(s.get("panel")):
        raise EditError("Choose the bead panel first, with the code of at least one bead.")
    return s["panel"]


def _size(s: dict, size) -> str:
    classes = _panels.classes(_panel(s))
    size = str(size or "").upper()
    if size not in classes:
        raise EditError(f"The panel has no beads of size class {size!r}; it has {', '.join(classes)}.")
    return size


def _bead(s: dict, bead, allow_all: bool = False) -> str:
    if allow_all and bead == "all":
        return "all"
    ids = [b["id"] for b in _panel(s)["beads"]]
    if bead not in ids:
        raise EditError(f"The panel has no bead {bead!r}.")
    return bead


def effective_bands(s: dict, scope: str) -> dict[str, tuple[float, float]]:
    """Bands in force at a scope ("plate" or a well), as (lower, upper) per bead."""
    out = {b: (v["lo"], v["hi"]) for b, v in s["bands"]["plate"].items() if v}
    if scope != "plate":
        for b, v in s["bands"]["wells"].get(scope, {}).items():
            if v:
                out[b] = (v["lo"], v["hi"])
    return out


def check_bands(s: dict) -> None:
    """Bands in force at the plate and in every well with its own bands: in the order of the beads, disjoint."""
    panel = s.get("panel")
    if not panel:
        return
    scopes = ["plate"] + sorted(s["bands"]["wells"])
    for scope in scopes:
        bands = effective_bands(s, scope)
        for size, order in _panels.classes(panel).items():
            present = [b for b in order if b in bands]
            for a, b in zip(present, present[1:]):
                if bands[a][1] > bands[b][0]:
                    where = "on the plate" if scope == "plate" else f"in well {scope}"
                    if bands[a][0] >= bands[b][0]:
                        raise EditError(f"The band of {a} would lie above the band of {b} {where}; bands follow the order of the beads.")
                    raise EditError(f"The band of {a} would overlap the band of {b} {where}; bands of neighbouring beads must not overlap.")


def _clear_gates(s: dict, classes: set[str] | None = None, beads: set[str] | None = None) -> list[str]:
    """Remove gates of size classes and bands of beads that no longer apply. Returns plain notes."""
    notes = []
    if classes is None:
        if s["gates"]["plate"] or s["gates"]["wells"]:
            notes.append("The size gates were cleared because they no longer apply.")
        s["gates"] = {"plate": {}, "wells": {}}
    else:
        for c in list(s["gates"]["plate"]):
            if c in classes:
                del s["gates"]["plate"][c]
                notes.append(f"The size gate of class {c} was cleared because it no longer applies.")
        for w in list(s["gates"]["wells"]):
            for c in list(s["gates"]["wells"][w]):
                if c in classes:
                    del s["gates"]["wells"][w][c]
            if not s["gates"]["wells"][w]:
                del s["gates"]["wells"][w]
    if beads is None:
        if s["bands"]["plate"] or s["bands"]["wells"]:
            notes.append("The identity bands were cleared because they no longer apply.")
        s["bands"] = {"plate": {}, "wells": {}}
    else:
        gone = [b for b in s["bands"]["plate"] if b in beads]
        for b in gone:
            del s["bands"]["plate"][b]
        for w in list(s["bands"]["wells"]):
            for b in list(s["bands"]["wells"][w]):
                if b in beads:
                    del s["bands"]["wells"][w][b]
            if not s["bands"]["wells"][w]:
                del s["bands"]["wells"][w]
        if gone:
            notes.append("The identity bands of " + ", ".join(sorted(gone)) + " were cleared because they no longer apply.")
    return notes


# --------------------------------------------------------------------------------------------------
# Edit handlers: each changes the session in place and returns (summary, keys touched)
# --------------------------------------------------------------------------------------------------
def _set_channels(s, e):
    names = set(s["source"].get("channel_names") or [])
    new = dict(s["channels"])
    for role in ("fsc", "ssc", "classification", "reporter", "time", "classification_height", "fsc_height"):
        if role in e:
            v = e[role]
            if v is not None and names and v not in names:
                raise EditError(f"There is no channel named {v!r} in these files.")
            new[role] = v
    used = [new[r] for r in ("fsc", "ssc", "classification", "reporter") if new[r]]
    if len(set(used)) != len(used):
        raise EditError("One channel cannot play two roles; choose different channels.")
    changed_geometry = any(new[r] != s["channels"].get(r) for r in ("fsc", "ssc", "classification"))
    s["channels"] = new
    notes = _clear_gates(s) if changed_geometry else []
    return "Channels set: " + ", ".join(f"{r} {new[r]}" for r in ("fsc", "ssc", "classification", "reporter", "time") if new[r]) + "." + \
        (" " + " ".join(notes) if notes else ""), ["channels", "gates", "bands"]


def _convert_expected(well, panel, previous=None):
    """Keep targets in the panel unit, including layouts and older unitless records."""
    if not well.get("expected") or not panel:
        return
    unit = panel.get("unit") or "pg/mL"
    source = well.get("expected_unit") or (previous or {}).get("unit") or unit
    try:
        factor = _panels.unit_factor(source, unit)
    except _panels.PanelError as exc:
        raise EditError(str(exc)) from None
    values = {b: v * factor for b, v in well["expected"].items()}
    if not all(v > 0 and math.isfinite(v) for v in values.values()):
        raise EditError("The expected concentration is outside the numeric range in this unit.")
    well.update(expected=values, expected_unit=unit)


def _set_panel(s, e):
    try:
        p = _panels.validate(e.get("panel"))
    except _panels.PanelError as exc:
        raise EditError(str(exc)) from None
    old = s.get("panel")
    for well in s["wells"].values():
        _convert_expected(well, p, old)
    s["panel"] = p
    notes = []
    if old:
        oc, nc = _panels.classes(old), _panels.classes(p)
        gone_classes = {c for c in oc if c not in nc}
        changed = {c for c in nc if oc.get(c) != nc[c]}
        notes += _clear_gates(s, classes=gone_classes, beads=set())
        beads_gone = {b for c in changed | gone_classes for b in oc.get(c, [])} | {b for c in changed for b in nc.get(c, [])}
        notes += _clear_gates(s, classes=set(), beads=beads_gone)
        ids = {b["id"] for b in p["beads"]}
        for w in list(s["exclusions"]):
            for b in list(s["exclusions"][w]):
                if b != "all" and b not in ids:
                    del s["exclusions"][w][b]
            if not s["exclusions"][w]:
                del s["exclusions"][w]
        for w in list(s["populations"]):
            s["populations"][w] = {b: v for b, v in s["populations"][w].items() if b in ids}
            if not s["populations"][w]:
                del s["populations"][w]
    pend = _panels.pending_names(p)
    return f"Panel set to {p['name']} ({len(p['beads'])} bead{'s' if len(p['beads']) != 1 else ''}" \
        + (f"; without bead code: {', '.join(pend)}" if pend else "") + ")." + (" " + " ".join(notes) if notes else ""), \
        ["panel", "gates", "bands", "exclusions", "populations", "wells"]


def _layout_info(info: dict) -> dict:
    """What a layout file said about itself: its name, how its columns were understood, the columns that were not
    used and the wells whose dilution should be confirmed."""
    strs = lambda v: [str(x) for x in v] if isinstance(v, (list, tuple)) else []
    cols = info.get("columns") if isinstance(info.get("columns"), dict) else {}
    return {"file": str(info.get("file") or ""), "columns": {str(k): (None if v is None else str(v)) for k, v in cols.items()},
            "unused": strs(info.get("unused")), "questions": [_well(w) for w in strs(info.get("questions"))], "notes": strs(info.get("notes"))}


def _set_wells(s, e):
    wells = e.get("wells")
    if not isinstance(wells, dict):
        raise EditError("set_wells needs a mapping from wells to their content.")
    if isinstance(e.get("layout"), dict):
        s["source"]["layout"] = _layout_info(e["layout"])
    cur = copy.deepcopy(s["wells"])
    named: dict[str, str] = {}
    for w0 in wells:
        w = _well(w0)
        if w in named:
            raise EditError(f"Well {w} is given twice in one change (as {named[w]!r} and {w0!r}); give each well once.")
        named[w] = str(w0)
    for w, entry in wells.items():
        w = _well(w)
        if entry is None:
            cur.pop(w, None)
            continue
        if not isinstance(entry, dict):
            raise EditError(f"The content of well {w} must be a set of named fields.")
        base = cur.get(w) or _plate.blank_well()
        merged = dict(base)
        for k, v in entry.items():
            if k not in _plate.FIELDS:
                raise EditError(f"{k!r} is not a field of a well; the fields are {', '.join(_plate.FIELDS)}.")
            merged[k] = _plate.blank_well()[k] if v is None else v
        if "type" in entry and entry["type"] not in ("standard", "blank") and "level" not in entry:
            merged["level"] = None
        try:
            cur[w] = _plate.normalise_entry(merged)
        except (ValueError, TypeError) as exc:
            raise EditError(f"Well {w}: {_plate.plain_error(exc)}") from None
        _convert_expected(cur[w], s.get("panel"))
        lv = cur[w].get("level")
        if lv is not None:
            levels = int(s["panel"]["standards"]["levels"] or 16) if s.get("panel") else 16
            if not 0 <= lv <= levels - 1:
                raise EditError(f"Well {w}: the standard level must lie between 0 (the blank) and {levels - 1} (the top standard).")
        # A dilution or matrix can be accepted before the sample assignment for this well.
        if cur[w]["type"] == "empty" and not any(cur[w][k] for k in ("name", "group", "note", "dilution", "matrix")):
            cur.pop(w)
    s["wells"] = _plate.number_replicates(cur)
    n = len(wells)
    lay = s["source"].get("layout") if isinstance(e.get("layout"), dict) else None
    extra = (" " + " ".join(lay["notes"])) if lay and lay.get("notes") else ""
    return f"Plate map changed for {n} well{'s' if n != 1 else ''}." + extra, ["wells", "source"] if lay else ["wells"]


def _assign_file(s, e):
    name = e.get("file")
    target = e.get("well")
    target = None if target in (None, "") else _well(target)
    files = s["source"]["files"]
    rec = next((f for f in files if f.get("file") == name), None)
    if rec is None:
        raise EditError(f"There is no file named {name!r} in this session.")
    old_well = rec.get("well")
    if target:
        for f in files:
            if f is not rec and f.get("well") == target:
                f["well"] = None
                f["set_aside"] = f"another file ({name}) was assigned to well {target} by the operator"
    rec["well"] = target
    rec["set_aside"] = None if target else "set aside by the operator"
    # choices of a population were made for the beads of the file that was in the well; they do not carry over
    cleared = sorted(({target, old_well} - {None}) & set(s["populations"])) if old_well != target else []
    for w in cleared:
        del s["populations"][w]
    note = f" The population choices of well {', '.join(cleared)} were cleared, because they were made for another file." if cleared else ""
    return ((f"File {name} assigned to well {target}." if target else f"File {name} set aside.") + note), ["source", "populations"]


def _gate_record(e: dict, prov: str, extra: dict | None = None) -> dict:
    rec = _ellipse(e)
    rec.update({"provenance": prov, "algorithm": GATING_ALGORITHM})
    if extra:
        rec.update(extra)
    return rec


def _set_gate(s, e):
    size = _size(s, e.get("size"))
    ell = _ellipse(e.get("ellipse"))
    scope = e.get("scope", "plate")
    if scope == "plate":
        old = s["gates"]["plate"].get(size) or {}
        rec = dict(old)
        rec.update(ell)
        rec.update({"provenance": "operator", "algorithm": GATING_ALGORITHM})

        s["gates"]["plate"][size] = rec
        return f"Plate oval of size class {size} drawn by the operator; each well's oval keeps following its cluster.", ["gates"]
    wells = scope if isinstance(scope, list) else [scope]
    wells = [_well(w) for w in wells]
    for w in wells:
        s["gates"]["wells"].setdefault(w, {})[size] = dict(ell, provenance="operator", algorithm=GATING_ALGORITHM)
    return (f"Oval of size class {size} set by the operator for well{'s' if len(wells) > 1 else ''} {', '.join(wells)}; "
            "it stays where it was placed."), ["gates"]


def _refit_gate(s, e):
    note = (" " + str(e["message"])) if e.get("message") else ""
    if str(e.get("size", "")).lower() == "all" and isinstance(e.get("ellipses_by_size"), dict):
        names = []
        for sz, ells in e["ellipses_by_size"].items():
            sz = _size(s, sz)
            for w, ell in ells.items():
                w = _well(w)
                s["gates"]["wells"].setdefault(w, {})[sz] = dict(_ellipse(ell), provenance="fitted", algorithm=GATING_ALGORITHM)
                names.append(w)
        moved = _store_well_bands(s, e.get("bands_by_well"))
        return (f"Ovals of every size class fitted to the own clusters of well {', '.join(sorted(set(names)))}"
                + (f"; the identity bands of well {', '.join(sorted(moved))} were moved with the classification signal" if moved else "")
                + "." + note), ["gates", "bands"] if moved else ["gates"]
    size = _size(s, e.get("size"))
    scope = e.get("scope", "plate")
    if scope == "plate":
        rec = e.get("gate")
        if not isinstance(rec, dict):
            raise EditError("The refitted plate gate must be computed by the engine before it is applied.")
        rec = dict(_gate_record(rec, "automatic"), **{k: v for k, v in rec.items() if k not in ("cx", "cy", "rx", "ry", "angle")})
        rec["provenance"] = "automatic"
        s["gates"]["plate"][size] = rec
        return f"Plate oval of size class {size} fitted again to the dense core of the clusters.", ["gates"]
    ells = e.get("ellipses")
    if not isinstance(ells, dict):
        raise EditError("The refitted gate must be computed by the engine before it is applied.")
    for w, ell in ells.items():
        w = _well(w)
        s["gates"]["wells"].setdefault(w, {})[size] = dict(_ellipse(ell), provenance="fitted", algorithm=GATING_ALGORITHM)
    moved = _store_well_bands(s, e.get("bands_by_well"))
    return (f"Oval of size class {size} fitted to the own cluster of well {', '.join(sorted(ells))}"
            + (f"; its bands were moved with it" if moved else "") + "." + note), ["gates", "bands"] if moved else ["gates"]


def _store_well_bands(s, by_well) -> list[str]:
    moved = []
    for w, bands in (by_well or {}).items():
        w = _well(w)
        for b, v in bands.items():
            b = _bead(s, b)
            lo, hi = _band_values(v)
            s["bands"]["wells"].setdefault(w, {})[b] = {"lo": lo, "hi": hi, "provenance": "fitted", "algorithm": GATING_ALGORITHM}
        moved.append(w)
    if moved:
        check_bands(s)
    return moved


def _clear_well_gate(s, e):
    w = _well(e.get("well"))
    size = _size(s, e.get("size"))
    if size in s["gates"]["wells"].get(w, {}):
        del s["gates"]["wells"][w][size]
        if not s["gates"]["wells"][w]:
            del s["gates"]["wells"][w]
    return f"Well {w} follows the plate oval of size class {size} again.", ["gates"]


def _band_values(e) -> tuple[float, float]:
    lo, hi = _finite(e.get("lo"), "The lower edge of the band"), _finite(e.get("hi"), "The upper edge of the band")
    if not 0 < lo < hi:
        raise EditError("A band needs a positive lower edge below its upper edge.")
    return lo, hi


def _set_band(s, e):
    bead = _bead(s, e.get("bead"))
    lo, hi = _band_values(e)
    scope = e.get("scope", "plate")
    scope = "plate" if scope == "plate" else _well(scope)
    rec = {"lo": lo, "hi": hi, "provenance": "operator", "algorithm": GATING_ALGORITHM}
    if scope == "plate":
        s["bands"]["plate"][bead] = rec
    else:
        s["bands"]["wells"].setdefault(scope, {})[bead] = rec
    check_bands(s)
    return f"Band of {bead} set by the operator ({'plate' if scope == 'plate' else 'well ' + scope}).", ["bands"]


def _refit_band(s, e):
    bead = _bead(s, e.get("bead"))
    band = e.get("band")
    if not isinstance(band, dict):
        raise EditError("The refitted band must be computed by the engine before it is applied.")
    lo, hi = _band_values(band)
    scope = e.get("scope", "plate")
    scope = "plate" if scope == "plate" else _well(scope)
    rec = {"lo": lo, "hi": hi, "provenance": "automatic" if scope == "plate" else "fitted", "algorithm": GATING_ALGORITHM}
    if scope == "plate":
        s["bands"]["plate"][bead] = rec
        check_bands(s)
        return f"Plate band of {bead} derived again from the data.", ["bands"]
    s["bands"]["wells"].setdefault(scope, {})[bead] = rec
    check_bands(s)
    return f"Band of {bead} centred on the own classification peak of well {scope}.", ["bands"]


def _clear_well_band(s, e):
    w = _well(e.get("well"))
    bead = _bead(s, e.get("bead"))
    if bead in s["bands"]["wells"].get(w, {}):
        del s["bands"]["wells"][w][bead]
        if not s["bands"]["wells"][w]:
            del s["bands"]["wells"][w]
    check_bands(s)
    return f"Well {w} uses the plate band of {bead} again.", ["bands"]


def _install_auto(s, e) -> None:
    gates, bands = e.get("gates"), e.get("bands")
    if not isinstance(gates, dict) or not isinstance(bands, dict):
        raise EditError("The automatic gates must be computed by the engine before they are applied.")
    keep = bool(e.get("keep_operator"))
    s["gates"]["plate"] = {c: dict(g, provenance="operator" if keep and g.get("provenance") == "operator" else "automatic")
                           for c, g in gates.items() if g}
    s["bands"]["plate"] = {b: dict(v, provenance=v.get("provenance", "automatic")) for b, v in bands.items() if v}
    if isinstance(e.get("constants"), dict):
        s["gates"]["constants"] = dict(e["constants"])


def _auto_gate(s, e):
    _panel(s)
    _install_auto(s, e)
    check_bands(s)
    msg = e.get("message") or ""
    kept = sorted(c for c, g in s["gates"]["plate"].items() if g.get("provenance") == "operator") if e.get("keep_operator") else []
    return "Automatic gates derived for the plate; ovals and bands drawn by the operator for single wells are kept." + \
        (f" The plate oval{'s' if len(kept) > 1 else ''} of size class{'es' if len(kept) > 1 else ''} {', '.join(kept)} drawn by the "
         "operator, with the bands of their beads, are kept." if kept else "") + (" " + msg if msg else ""), ["gates", "bands"]


def _set_gating(s, e):
    g = dict(s["gating"])
    for k in ("tightness", "margin", "max_shift", "max_shift_sd"):
        if k in e:
            g[k] = _finite(e[k], k)
    for k in ("identity_foreign", "identity_median"):
        if k in e:
            g[k] = _finite(e[k], k)
            if not 0 < g[k] <= 1:
                raise EditError(f"{k} must be a fraction above zero and at most 1.")
    for k in ("follow", "swap_sizes", "singlets"):
        if k in e:
            g[k] = bool(e[k])
    if not 0.02 <= g["tightness"] <= 0.8:
        raise EditError("The tightness must lie between 0.02 and 0.80 of the peak density.")
    if not 1.0 <= g["margin"] <= 1.5:
        raise EditError("The margin must lie between 1.0 and 1.5.")
    if not 0.01 <= g["max_shift"] <= 0.6 or not 0.5 <= g["max_shift_sd"] <= 20:
        raise EditError("The bound on following the cluster is out of range.")
    structural = any(k in e and e[k] != s["gating"].get(k) for k in ("tightness", "margin", "swap_sizes"))
    s["gating"] = g
    if structural:
        if "gates" not in e:
            raise EditError("This change of the gating settings must be completed by the engine, which derives the new ovals.")
        _install_auto(s, {"gates": e["gates"], "bands": e.get("bands", s["bands"]["plate"])})
    words = ", ".join(f"{k} {e[k]}" for k in e if k in g)
    return f"Gating settings changed: {words}." + (" The plate ovals were derived again." if structural else ""), ["gating", "gates", "bands"]


def _set_signal(s, e):
    st = dict(s["signal"])
    if "method" in e:
        if e["method"] not in ("main_median", "median", "geometric_mean", "trimmed_mean"):
            raise EditError("The signal statistic must be main_median, median, geometric_mean or trimmed_mean.")
        st["method"] = e["method"]
    if "main_within" in e:
        st["main_within"] = _finite(e["main_within"], "The width of the main population")
        if not 1.2 <= st["main_within"] <= 20:
            raise EditError("The main population must be defined as lying within 1.2-fold to 20-fold of the median.")
    if "peak_for_broad" in e:
        st["peak_for_broad"] = bool(e["peak_for_broad"])
    if "broad_cv" in e:
        st["broad_cv"] = _finite(e["broad_cv"], "The coefficient of variation of a broad distribution")
    if "min_beads" in e:
        st["min_beads"] = int(_finite(e["min_beads"], "The reporting minimum"))
        if not 1 <= st["min_beads"] <= 1000:
            raise EditError("The reporting minimum must lie between 1 and 1,000 beads.")
    s["signal"] = st
    return "Signal settings changed: " + ", ".join(f"{k} {e[k]}" for k in e if k in st) + ".", ["signal"]


def _choose_population(s, e):
    w = _well(e.get("well"))
    which = e.get("which", "main")
    if which not in POPULATIONS:
        raise EditError("The population must be main, lower, upper or all.")
    if isinstance(e.get("beads"), list):
        beads = [_bead(s, b) for b in e["beads"]]
        bead = ", ".join(beads) if beads else "no analyte"
    else:
        bead = _bead(s, e.get("bead"), allow_all=True)
        if bead == "all":
            raise EditError("Name the analytes whose population is chosen; the engine lists the ones that are split.")
        beads = [bead]
    for b in beads:
        if which == "main":
            s["populations"].get(w, {}).pop(b, None)
        else:
            s["populations"].setdefault(w, {})[b] = which
    if w in s["populations"] and not s["populations"][w]:
        del s["populations"][w]
    words = {"main": "the main population", "lower": "the lower group", "upper": "the upper group", "all": "all gated beads"}[which]
    return f"Well {w}, {bead}: the signal is taken from {words}.", ["populations"]


def _exclude_standard(s, e, reason: str, by: str):
    w = _well(e.get("well"))
    entry = s["wells"].get(w)
    if not entry or entry.get("type") not in ("standard", "blank"):
        raise EditError(f"Well {w} is not a standard well.")
    bead = _bead(s, e.get("bead", "all"), allow_all=True)
    s["exclusions"].setdefault(w, {})[bead] = {"reason": e.get("reason") or reason or "", "by": by}
    return f"Standard well {w} left out of the curve of {'every analyte' if bead == 'all' else bead}.", ["exclusions"]


def _include_standard(s, e):
    w = _well(e.get("well"))
    bead = _bead(s, e.get("bead", "all"), allow_all=True)
    ex = s["exclusions"].get(w, {})
    if bead == "all":
        s["exclusions"].pop(w, None)
    elif "all" in ex:
        rec = ex.pop("all")
        for b in s["panel"]["beads"]:
            if b["id"] != bead:
                ex[b["id"]] = rec
        s["exclusions"][w] = ex
    else:
        ex.pop(bead, None)
    if w in s["exclusions"] and not s["exclusions"][w]:
        del s["exclusions"][w]
    return f"Standard well {w} put back into the curve of {'every analyte' if bead == 'all' else bead}.", ["exclusions"]


def _set_curve(s, e):
    key = e.get("bead", "all")
    if key != "all":
        bead = key.split("@")[0]
        _bead(s, bead)
    cur = dict(s["curves"].get(key, {}))
    if "model" in e:
        if e["model"] not in MODELS:
            raise EditError("The model must be auto, 4PL or 5PL.")
        cur["model"] = e["model"]
    if "weighting" in e:
        if e["weighting"] not in WEIGHTINGS:
            raise EditError("The weighting must be relative, none, 1/y or 1/y2.")
        cur["weighting"] = e["weighting"]
    if "blank" in e:
        cur["blank"] = bool(e["blank"])
    s["curves"][key] = cur
    if key == "all":
        # "every analyte" means every analyte: per-analyte settings of the same kind are removed
        for k2 in list(s["curves"]):
            if k2 != "all":
                for field in ("model", "weighting", "blank"):
                    if field in e:
                        s["curves"][k2].pop(field, None)
                if not s["curves"][k2]:
                    del s["curves"][k2]
    return f"Curve settings of {'every analyte' if key == 'all' else key} changed: " + \
        ", ".join(f"{k} {cur[k]}" for k in cur) + ".", ["curves"]


def _set_limits(s, e):
    from .curves import LIMIT_PRESETS

    lim = dict(s["limits"])
    if "preset" in e:
        if e["preset"] not in LIMIT_PRESETS:
            raise EditError("The limits preset must be exploratory or stricter.")
        lim.update(LIMIT_PRESETS[e["preset"]])
        lim["preset"] = e["preset"]
    if "method" in e:
        if e["method"] not in ("replicates", "blank_sd"):
            raise EditError("The limit of detection is derived from replicate wells (replicates) or from the blanks (blank_sd).")
        lim["method"] = e["method"]
    if "k" in e:
        lim["k"] = _finite(e["k"], "The number of standard deviations")
        if lim["k"] not in (2.0, 3.0):
            raise EditError("The limit of detection is the mean of the blanks plus 2 or 3 standard deviations.")
    for key in ("recovery", "recovery_ends"):
        if key in e:
            r = e[key]
            if not (isinstance(r, (list, tuple)) and len(r) == 2 and 0 < float(r[0]) < 100 < float(r[1])):
                raise EditError("The recovery range is given as two percentages around 100, for example [75, 125].")
            lim[key] = [float(r[0]), float(r[1])]
            lim["preset"] = "custom"
    if "max_cv" in e:
        lim["max_cv"] = _finite(e["max_cv"], "The largest coefficient of variation")
        lim["preset"] = "custom"
    if "min_levels" in e:
        lim["min_levels"] = int(_finite(e["min_levels"], "The smallest number of levels"))
    s["limits"] = lim
    return ("Limit settings changed: " + ", ".join(f"{k} {e[k]}" for k in e if k != "type") + ". The predicted CV and the "
            "recoveries are compared with these criteria after rounding to whole percent, as they are displayed."), ["limits"]


def _set_quant(s, e):
    q = dict(s["quant"])
    if "combine" in e:
        if e["combine"] not in ("geometric", "arithmetic"):
            raise EditError("Replicates are combined by the geometric or the arithmetic mean.")
        q["combine"] = e["combine"]
    for k in ("replicate_cv", "dilution_fold", "control_tolerance"):
        if k in e:
            q[k] = _finite(e[k], k)
    s["quant"] = q
    return "Settings of the quantities changed: " + ", ".join(f"{k} {e[k]}" for k in e if k in q) + ".", ["quant"]


def _resolve_item(s, e, by: str):
    item = str(e.get("item", ""))
    if not item:
        raise EditError("Name the review item to resolve.")
    s["resolved"][item] = {"resolution": str(e.get("resolution", "accepted")), "note": str(e.get("note", "")), "by": by,
                           "at": _now(), "evidence": e.get("evidence")}
    return f"Review item resolved: {e.get('resolution', 'accepted')}." + (f" Note: {e['note']}" if e.get("note") else ""), ["resolved"]


def _reopen_item(s, e):
    item = str(e.get("item", ""))
    s["resolved"].pop(item, None)
    return "Review item opened again.", ["resolved"]


def _set_meta(s, e):
    if "name" in e:
        s["name"] = str(e["name"]).strip() or s["name"]
    for k in ("operator", "notes"):
        if k in e:
            s["meta"][k] = str(e[k])
    return "Session details changed.", ["name", "meta"]


HANDLERS = {
    "set_channels": _set_channels, "set_panel": _set_panel, "set_wells": _set_wells, "assign_file": _assign_file,
    "set_gate": _set_gate, "refit_gate": _refit_gate, "clear_well_gate": _clear_well_gate, "set_band": _set_band,
    "refit_band": _refit_band, "clear_well_band": _clear_well_band, "auto_gate": _auto_gate, "set_gating": _set_gating,
    "set_signal": _set_signal, "choose_population": _choose_population, "exclude_standard": _exclude_standard,
    "include_standard": _include_standard, "set_curve": _set_curve, "set_limits": _set_limits, "set_quant": _set_quant,
    "resolve_item": _resolve_item, "reopen_item": _reopen_item, "set_meta": _set_meta,
}
EDIT_TYPES = tuple(HANDLERS)


def apply(state: dict, edit: dict, *, by: str = "", reason: str = "", source: str = "operator") -> dict:
    """Return the state after one edit, with the edit appended to the decision log. Raises EditError."""
    if not isinstance(edit, dict) or "type" not in edit:
        raise EditError("An edit is a set of named fields with a 'type'.")
    kind = edit["type"]
    if kind not in HANDLERS:
        raise EditError(f"{kind!r} is not a known kind of edit.")
    s = copy.deepcopy(state["session"])
    h = HANDLERS[kind]
    if kind == "exclude_standard":
        summary, keys = h(s, edit, reason, by)
    elif kind == "resolve_item":
        summary, keys = h(s, edit, by)
    else:
        summary, keys = h(s, edit)
    # A refit is a new evaluation, even if its optimum is unchanged.
    # An earlier decision to keep the assignments must not pre-approve it.
    if kind in ("refit_gate", "refit_band"):
        scope = edit.get("scope", "plate")
        wells = scope if isinstance(scope, list) else [scope]
        for iid in list(s.get("resolved", {})):
            if ((iid.startswith("identity:") or iid.endswith(":band-loss"))
                    and (scope == "plate" or iid.split(":")[1] in wells)):
                del s["resolved"][iid]
                if "resolved" not in keys:
                    keys.append("resolved")
    old = state["session"]
    before = {k: copy.deepcopy(old.get(k)) for k in keys if old.get(k) != s.get(k)}
    after = {k: copy.deepcopy(s.get(k)) for k in before}
    entry = {"rev": int(state.get("rev", 0)) + 1, "at": _now(), "by": by, "source": source, "reason": reason,
             "edit": copy.deepcopy(edit), "summary": summary, "before": before, "after": after}
    return {"rev": int(state.get("rev", 0)) + 1, "session": s, "log": list(state.get("log", [])) + [entry]}


# --------------------------------------------------------------------------------------------------
# Undo and redo, saving and loading
# --------------------------------------------------------------------------------------------------
class History:
    """The current state with the states before it (undo) and after it (redo), and a journal of every action."""

    def __init__(self, state: dict, undo: list | None = None, redo: list | None = None, journal: list | None = None):
        self.state = state
        self._undo: list[dict] = list(undo or [])
        self._redo: list[dict] = list(redo or [])
        self.journal: list[dict] = list(journal or [])
        self._rev = max([int(state.get("rev", 0))] + [int(x.get("rev", 0)) for x in self._undo + self._redo])

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def _stamp(self, st: dict) -> dict:
        self._rev += 1
        out = dict(st)
        out["rev"] = self._rev
        return out

    def push(self, state: dict) -> dict:
        self._undo.append(self.state)
        if len(self._undo) > 200:
            self._undo.pop(0)
        self._redo.clear()
        self.state = state
        self._rev = max(self._rev, int(state.get("rev", 0)))
        last = state["log"][-1] if state.get("log") else {}
        self.journal.append({"at": _now(), "action": "edit", "rev": state.get("rev"), "summary": last.get("summary", "")})
        return self.state

    def undo(self) -> dict:
        if not self._undo:
            raise EditError("There is nothing to undo.")
        self._redo.append(self.state)
        undone = self.state["log"][-1]["summary"] if self.state.get("log") else ""
        self.state = self._stamp(self._undo.pop())
        self.journal.append({"at": _now(), "action": "undo", "rev": self.state["rev"], "summary": undone})
        return self.state

    def redo(self) -> dict:
        if not self._redo:
            raise EditError("There is nothing to redo.")
        self._undo.append(self.state)
        self.state = self._stamp(self._redo.pop())
        redone = self.state["log"][-1]["summary"] if self.state.get("log") else ""
        self.journal.append({"at": _now(), "action": "redo", "rev": self.state["rev"], "summary": redone})
        return self.state


def _clean(o):
    """Replace numbers that are not finite by None, so that the file is valid JSON."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def save(history: History, folder: str | Path) -> Path:
    """Write the session (current state, undo and redo states, journal) to `folder/session.json`."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    data = {"format": FORMAT, "state": history.state, "undo": history._undo[-50:], "redo": history._redo[-50:],
            "journal": history.journal}
    tmp = folder / "session.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_clean(data), f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, folder / "session.json")
    return folder / "session.json"


def load(folder: str | Path) -> History:
    """Read a session written by `save` (the folder or the file itself)."""
    p = Path(folder)
    if p.is_dir():
        p = p / "session.json"
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    fmt = data.get("format") if isinstance(data, dict) else None
    if not isinstance(fmt, str) or not fmt.startswith("legendplex-analyzer-session/"):
        raise ValueError(f"{p.name} is not a session of this application.")
    if fmt != FORMAT:
        raise ValueError(f"{p.name} was written in an earlier session format ({fmt}); this version reads only {FORMAT}. "
                         "Open the folder of event files again to start the analysis anew.")
    for what, lst in (("undo", data.get("undo")), ("redo", data.get("redo"))):
        if lst is not None and not isinstance(lst, list):
            raise ValueError(f"{p.name}: the {what} history is not a list of states.")
    states = [("the current state", data.get("state"))] + \
        [(f"step {i + 1} of the undo history", st) for i, st in enumerate(data.get("undo") or [])] + \
        [(f"step {i + 1} of the redo history", st) for i, st in enumerate(data.get("redo") or [])]
    for where, st in states:
        try:
            validate_state(st)
        except ValueError as exc:
            raise ValueError(f"{p.name}: {where} cannot be used: {exc}") from None
    # every state names the same files with the same checksums as the present one, and every file has its checksum
    files = _file_sums(data["state"])
    if any(not v for v in files.values()):
        raise ValueError(f"{p.name}: the files of the session carry no checksums, so it cannot be shown that they are the "
                         "files that were analysed; open the folder of event files again.")
    for where, st in states[1:]:
        if _file_sums(st) != files:
            raise ValueError(f"{p.name}: {where} names other files or checksums than the present state; the session cannot be used.")
    return History(data["state"], data.get("undo"), data.get("redo"), data.get("journal"))


def _file_sums(state: dict) -> dict:
    return {str(f.get("file")): f.get("sha256") or "" for f in state["session"]["source"].get("files", [])}


def validate_state(state) -> None:
    """Check one state of a saved session (the current one or one of its history): the format, every part of the
    session with its type, and the content that edits would also check (wells, panel, bands, ovals). Raises ValueError."""
    if not isinstance(state, dict) or not isinstance(state.get("session"), dict):
        raise ValueError("it is not a state of this application.")
    s = state["session"]
    if s.get("format") != FORMAT:
        raise ValueError(f"it was written in another session format ({s.get('format')}).")
    ref = new_state("x", {})["session"]
    for k, v in ref.items():
        if k not in s:
            raise ValueError(f"the part {k!r} is missing.")
        if isinstance(v, dict) and not isinstance(s[k], dict) or isinstance(v, list) and not isinstance(s[k], list):
            raise ValueError(f"the part {k!r} has the wrong form.")
    if not isinstance(s["source"].get("files", []), list):
        raise ValueError("the list of files has the wrong form.")
    if s.get("panel") is not None:
        try:
            _panels.validate(s["panel"])
        except Exception as exc:
            raise ValueError(f"the panel is not valid: {exc}") from None
    for w, e in s["wells"].items():
        if _well(w) != w:
            raise ValueError(f"{w!r} is not a well of a 96-well plate.")
        try:
            _plate.normalise_entry(e)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"well {w}: {_plate.plain_error(exc)}") from None
    for scope in ("plate", "wells"):
        if not isinstance(s["gates"].get(scope, {}), dict) or not isinstance(s["bands"].get(scope, {}), dict):
            raise ValueError("the gates or bands have the wrong form.")
    recs = list(s["gates"]["plate"].values()) + [g for ws in s["gates"]["wells"].values() for g in (ws or {}).values()]
    for g in recs:
        if g:
            for k in ("cx", "cy", "rx", "ry"):
                v = g.get(k)
                if not isinstance(v, (int, float)) or not math.isfinite(v) or (k in ("rx", "ry") and v <= 0):
                    raise ValueError("an oval has a missing or impossible size or position.")
    try:
        check_bands(s)
    except EditError as exc:
        raise ValueError(str(exc)) from None
