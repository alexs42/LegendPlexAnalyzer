"""What deserves the operator's attention, as one ordered list, and a short guidance text per step.

Every item states what was seen, why it matters and what can be done, and offers actions that are edits. Three
severities: `decide` (a result is in question until the operator decides), `look` (a result may be affected; have a
look), `note` (an observation). Flags are raised only when a result is called into question: a bead count above the
reporting minimum, for example, raises none. Each item carries a hash of its evidence; an item resolved by the
operator opens again when its evidence changes.
"""
from __future__ import annotations

import hashlib
import json
import math
import re

import numpy as np

from . import GATING_ALGORITHM, curves as _curves, gating as _gating, panels as _panels, plate as _plate, quant as _quant
from . import signals as _signals

STAGE_ORDER = {"plate": 0, "gates": 1, "signals": 2, "curves": 3, "results": 4}
SEV_ORDER = {"decide": 0, "look": 1, "note": 2}


def _ev(obj) -> str:
    def rnd(o):
        if isinstance(o, float):
            if not math.isfinite(o):
                return None
            return float(f"{o:.2g}")
        if isinstance(o, dict):
            return {k: rnd(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [rnd(v) for v in o]
        return o

    return hashlib.sha1(json.dumps(rnd(obj), sort_keys=True, default=str).encode()).hexdigest()[:12]


_KINDS = {"count": "few_beads", "split": "split", "drift": "drift", "saturation": "saturation", "class-shift": "class_shift",
          "order": "acquisition_order", "carryover": "carryover", "std-order": "standard_pending", "std-rep": "standard_replicates",
          "curve": "curve", "rep-conflict": "replicate_conflict", "rep": "replicates", "dil-order": "dilution_order",
          "above": "above_range", "control": "control", "model": "model_dependent", "results": "no_calibration_set",
          "identity": "identity_uncertain"}


_re_dil = re.compile(r"dil|fold|factor", re.I)


def _kind(id_: str) -> str:
    """The kind of an item, from its id: one word that the interface can rely on whatever the wording of the item."""
    parts = id_.split(":")
    head = parts[0]
    if head == "gate":
        last = parts[-1]
        return {"displaced": "displaced", "missing": "cluster_missing", "overlap": "overlap", "capture": "capture",
                "none": "no_oval"}.get(last, "gate")
    if head == "band":
        return {"ladder": "ladder_spacing" if len(parts) == 2 else "ladder", "few": "sparse_identities"}.get(parts[-1], "band")
    if head == "dil":
        return "dilution_plate" if parts[1:] == ["plate"] else "dilution"
    if head == "plate":
        return "plate_" + parts[1].replace("-", "_") if len(parts) > 1 else "plate"
    return _KINDS.get(head, head.replace("-", "_"))


def _item(id_, severity, stage, title, detail, wells=(), beads=(), actions=(), evidence=None) -> dict:
    return {"id": id_, "kind": _kind(id_), "severity": severity, "stage": stage, "title": title, "detail": detail, "wells": list(wells),
            "beads": list(beads), "actions": list(actions), "resolved": False, "evidence": _ev(evidence if evidence is not None else [title, detail])}


def _join(xs) -> str:
    xs = [str(x) for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _next_without_panel(files: dict, panel: dict | None) -> str:
    """What is needed next on the Plate step while no bead of the panel has a code (E2)."""
    pend = _panels.pending_names(panel)
    peaks = sum(len(c.get("peaks") or []) for c in files.get("clusters") or [])
    if pend:
        tops = [x["analyte"] for x in panel.get("pending") or [] if x.get("top") is None]
        return (f"Enter the bead code of {_join(pend)}" + (" and the top standard concentration of the lot" if tops else "")
                + " from the documentation of the kit" + ("; the files cannot tell the code of a single bead." if peaks == 1 else "."))
    if peaks == 1:
        return ("Enter the analyte, its bead code and the top standard concentration of the lot from the documentation of the kit, "
                "or choose a single-analyte panel of the library.")
    fit = list(files.get("panels") or [])
    if fit:
        shown = fit[:3]
        return (f"Choose the panel of the kit; {_join(shown)}{' and more' if len(fit) > 3 else ''} "
                f"{'fits' if len(fit) == 1 else 'fit'} the files.")
    if peaks:
        return "No panel of the library fits; enter the beads of the kit (code, analyte and top standard concentration)."
    return "Choose the bead panel of the kit so that the beads can be identified."


def _names(panel, beads) -> str:
    out = []
    for b in beads:
        try:
            out.append(_panels.bead(panel, b)["analyte"])
        except KeyError:
            out.append(b)
    if len(out) > 4:
        return ", ".join(out[:4]) + f" and {len(out) - 4} more"
    return ", ".join(out)


def _wl(ws) -> str:
    ws = list(ws)
    if len(ws) > 6:
        return ", ".join(ws[:6]) + f" and {len(ws) - 6} more"
    return ", ".join(ws)


def _resolve_action(id_, label="Keep as it is"):
    return {"label": label, "edit": {"type": "resolve_item", "item": id_, "resolution": "accepted", "note": ""}}


# --------------------------------------------------------------------------------------------------
def build(s: dict, ctx: dict, an: dict, engine) -> list[dict]:
    items: list[dict] = []
    panel = s.get("panel")
    src = s["source"]
    # ---------------------------------------------------------------- plate
    for i, err in enumerate(src.get("errors", [])):
        name = next((u for u in src.get("unreadable", []) if str(err).startswith(u)), None)
        items.append(_item(f"plate:error:{i}", "look", "plate", f"The file {name} could not be read" if name else "A file could not be used",
                           err, evidence=[err]))
    lay = src.get("layout") or {}
    smp_wells = [e for e in s["wells"].values() if e.get("type") in ("sample", "control")]
    # no sample or control well has a dilution, whether the plate map came from a layout file (whose dilution columns may
    # have been left out when it was accepted), from a plate map accepted in the interface, or from the file names
    no_dilution = bool(smp_wells) and all(e.get("dilution") in (None, "") for e in smp_wells)
    if lay.get("unused"):
        # an unused column whose heading speaks of a dilution may hold the dilution factors: a decision, not a remark
        dil_like = [c for c in lay["unused"] if _re_dil.search(str(c)) or _plate.understand_columns([str(c)]).get(str(c)) == "dilution"]
        it = _item("plate:layout-columns", "decide" if dil_like else "look", "plate",
                   "A column of the layout that may hold dilutions was not used" if dil_like else "Columns of the layout were not used",
                   " ".join(f"The column '{c}' of the layout was not used." for c in lay["unused"])
                   + (" No dilution factors were read; all samples are treated as undiluted." if no_dilution else "")
                   + (f" The heading{'s' if len(dil_like) > 1 else ''} {', '.join(repr(c) for c in dil_like)} suggest{'' if len(dil_like) > 1 else 's'} "
                      "dilution factors: assign the column to the dilution, or confirm that it holds something else." if dil_like else
                      " Rename a column if it describes the wells (for example 'dilution' for the dilution factor), or ignore it."),
                   actions=[_resolve_action("plate:layout-columns", "The column does not hold dilutions")] if dil_like else [],
                   evidence=sorted(lay["unused"]))
        it["kind"] = "column_not_used"     # the contract with the interface names this kind explicitly
        it["columns"] = list(lay["unused"])
        items.append(it)
    elif no_dilution:
        items.append(_item("plate:no-dilution", "look", "plate", "No dilution factors were read",
                           "No dilution factors were read; all samples are treated as undiluted. Give the dilution of the samples in the "
                           "plate map if they were diluted.", evidence=[lay.get("file") or "plate map"]))
    if lay.get("questions"):
        items.append(_item("plate:layout-dilution", "look", "plate", "Dilutions written as fractions",
                           f"The dilution of well{'s' if len(lay['questions']) > 1 else ''} {_wl(lay['questions'])} was written as a number "
                           "below 1 and was read as its inverse (0.1 as 1:10). Check that this is meant.", wells=lay["questions"],
                           evidence=sorted(lay["questions"])))
    aside = [f for f in src.get("files", []) if f.get("set_aside")]
    repeated = [f for f in aside if "another acquisition" in str(f.get("set_aside"))]
    for f in repeated:
        w = f.get("well_keyword") or f.get("well_from_name")
        used = next((g["file"] for g in src["files"] if g.get("well") == w), None)
        acts = [{"label": f"Use {f['file']} for well {w}", "edit": {"type": "assign_file", "file": f["file"], "well": w}}]
        items.append(_item(f"plate:repeat:{f['file']}", "decide", "plate", f"Well {w} was acquired more than once",
                           f"The files {f['file']} and {used} both belong to well {w}. The later acquisition ({used}) is used; "
                           "choose the other one if the later acquisition was a mistake.", wells=[w] if w else [], actions=acts + [_resolve_action(f"plate:repeat:{f['file']}", "Keep the later acquisition")],
                           evidence=[f["file"], used]))
    placed = [f for f in src.get("files", []) if f.get("well") and str(f.get("well_origin", "")).startswith("position in the order")]
    if placed:
        items.append(_item("plate:positions", "decide", "plate", "The files record no well positions",
                           f"None of the {len(placed)} files names its well, so the files were placed on the plate in the order of "
                           "acquisition, column by column from A1. Check the plate map against the sample labels, or assign the files "
                           "to their wells.", wells=[f["well"] for f in placed], evidence=len(placed)))
    import re as _re

    remarks = []
    for f in src.get("files", []):
        for text in (f.get("label", ""), f.get("file", "")):
            m = _re.search(r"\b(bad|not good|repeat(ed)?|redo|clog(ged)?|spill(ed)?|error|failed|discard)\b", str(text), _re.I)
            if m:
                remarks.append((f.get("well") or f.get("file"), m.group(0)))
                break
    if remarks:
        items.append(_item("plate:remarks", "look", "plate", "File names carry remarks",
                           " ".join(f"The file name of {w} carries the note '{t}'." for w, t in remarks[:8])
                           + (" More files carry notes." if len(remarks) > 8 else "")
                           + " Check these wells before you use their results.", wells=[w for w, _t in remarks if w in _plate.WELLS],
                           evidence=remarks))
    other = [f for f in aside if f not in repeated]
    if other:
        items.append(_item("plate:set-aside", "note", "plate", f"{len(other)} file{'s were' if len(other) > 1 else ' was'} set aside",
                           "These files were not assigned to a well: " + "; ".join(f"{f['file']} ({f['set_aside']})" for f in other[:8]) +
                           (" and more." if len(other) > 8 else ".") + " Assign a file to a well if it belongs to the plate.",
                           evidence=sorted(f["file"] for f in other)))
    conflicts = [f for f in src.get("files", []) if f.get("well") and any("keywords name well" in n for n in f.get("notes", []))]
    if conflicts:
        items.append(_item("plate:well-conflict", "look", "plate", "Well names disagree between keywords and file names",
                           " ".join(n for f in conflicts for n in f["notes"] if "keywords name well" in n) +
                           " Check that the files sit in the right wells.", wells=[f["well"] for f in conflicts],
                           evidence=sorted(f["file"] for f in conflicts)))
    multi = [f for f in src.get("files", []) if f.get("datasets", 1) > 1 or any("Two channels" in n for n in f.get("notes", []))]
    if multi:
        items.append(_item("plate:file-structure", "look", "plate", "Some files have an unusual structure",
                           " ".join(f"{f['file']}: " + " ".join(f.get("notes", [])) for f in multi[:6]), wells=[f["well"] for f in multi if f.get("well")]))
    # instrument settings that differ between wells
    used_files = [f for f in src.get("files", []) if f.get("well")]
    roles = [s["channels"].get(r) for r in ("fsc", "ssc", "classification", "reporter", "time")] + ["$TIMESTEP"]
    diff = []
    for ch in roles:
        if not ch:
            continue
        vals = {}
        for f in sorted(used_files, key=lambda f: _plate.WELLS.index(f["well"])):
            st = (f.get("settings") or {}).get(ch)
            if st is not None:
                vals.setdefault(json.dumps(st, sort_keys=True), []).append(f["well"])
        if len(vals) > 1:
            major = max(vals.values(), key=lambda ws: (len(ws), -_plate.WELLS.index(ws[0])))
            minor = [w for ws in vals.values() if ws is not major for w in ws]
            diff.append((ch, minor))
    if diff:
        ws = sorted({w for _c, m in diff for w in m}, key=_plate.WELLS.index)
        items.append(_item("plate:settings", "decide", "plate", "Instrument settings differ between wells",
                           "The gain, voltage, range or amplification of " + ", ".join("the time step" if c == "$TIMESTEP" else c for c, _m in diff)
                           + f" differs in well{'s' if len(ws) > 1 else ''} "
                           f"{_wl(ws)} from the rest of the plate. Signals of these wells cannot be compared with the standards without care; "
                           "check the acquisition settings.", wells=ws, evidence=[[c, m] for c, m in diff]))
    det = s.get("channel_detection") or {}
    if det and not det.get("confident", True):
        items.append(_item("plate:channels", "look", "plate", "The choice of channels is uncertain", det.get("reason", "") +
                           " Check the classification and reporter channels.", evidence=s["channels"]))
    if s["gating"].get("singlets") and not (s["channels"].get("classification_height") or s["channels"].get("fsc_height")):
        items.append(_item("plate:singlets", "look", "gates", "The single-bead filter has no effect",
                           "The filter for single beads is switched on, but no pulse height was recorded for the classification channel or forward "
                           "scatter, so aggregates of two beads cannot be told apart and the filter does nothing. Switch it off, or choose the "
                           "height channels if the instrument recorded them."))
    if src.get("heights_only"):
        items.append(_item("plate:heights", "note", "plate", "Only pulse heights were recorded",
                           "The instrument recorded pulse heights only; heights are used for scatter and fluorescence."))
    if not panel:
        items.append(_item("plate:no-panel", "decide", "plate", "No bead panel is chosen",
                           "The beads can be identified only when the panel is known. Choose the panel of the kit."))
    else:
        missing = _panels.missing_tops(panel)
        if missing:
            items.append(_item("plate:no-top", "decide", "plate", "Top standard concentrations are missing",
                               f"The panel does not state the concentration of the top standard for {_names(panel, missing)}. Enter the values from "
                               "the certificate of the kit lot; until then no concentration can be read for these analytes.", beads=missing,
                               evidence=missing))
        if not panel.get("top_confirmed") and len(missing) < len(panel["beads"]):
            items.append(_item("plate:top-unconfirmed", "look", "plate", "Confirm the top standard concentrations",
                               "The concentrations of the top standard differ between kit lots. Compare the values of the panel with the certificate "
                               "of your kit and confirm them.", evidence=[(b["id"], b.get("top")) for b in panel["beads"]]))
    pend = _panels.pending_names(panel)
    if pend:
        usable = _panels.usable(panel)
        items.append(_item("plate:pending", "decide", "plate",
                           f"The bead code of {_join(pend)} is missing" if len(pend) == 1 else f"The bead codes of {_join(pend)} are missing",
                           f"The panel names {_join(pend)} without {'its' if len(pend) == 1 else 'their'} bead code. Enter the code from the "
                           "documentation of the kit" + ("; until then the beads cannot be identified and no gate or curve is derived."
                                                         if not usable else "; until then the analysis leaves " + ("it" if len(pend) == 1 else "them") + " out."),
                           evidence=pend))
    std = [w for w, e in s["wells"].items() if e.get("type") == "standard"]
    if panel and _panels.needs_series(panel):
        items.append(_item("plate:series", "decide", "plate", "The standard series is incomplete",
                           "Enter the number of levels and the dilution step or the individual concentrations "
                           "in Panel. Curves need a complete series.", evidence=panel["standards"]))
    if panel and not std:
        items.append(_item("plate:no-standards", "decide", "plate", "No standard wells are assigned",
                           "Without standards no curve can be fitted. Assign the standard wells or choose a preset layout."))
    elif panel and panel["standards"]["levels"]:
        lv_present = {int(s["wells"][w]["level"]) for w in std}
        lv_all = set(range(1, int(panel["standards"]["levels"])))
        gone = sorted(lv_all - lv_present)
        if gone:
            items.append(_item("plate:levels-missing", "look", "plate", "Standard levels without wells",
                               "No well is assigned to level " + ", ".join(f"C{x}" for x in gone) + ". Check the plate map.", evidence=gone))
    if panel and std and panel["standards"]["levels"]:
        # every level of each calibration set should carry the same number of wells (the blank included)
        by_set: dict[str, dict[int, list[str]]] = {}
        for w in std:
            e = s["wells"][w]
            by_set.setdefault(e.get("set", "1"), {}).setdefault(int(e["level"]), []).append(w)
        uneven = []
        for set_, lv in sorted(by_set.items()):
            counts = [len(v) for v in lv.values()]
            usual = max(set(counts), key=lambda c: (counts.count(c), c))
            for level in range(int(panel["standards"]["levels"])):
                ws_ = sorted(lv.get(level, []), key=_plate.WELLS.index)
                if ws_ and len(ws_) != usual:
                    uneven.append((set_, level, ws_, usual))
        if uneven:
            parts = [f"C{lv_}{'' if set_ == '1' else f' of set {set_}'} has {len(ws_)} well{'s' if len(ws_) != 1 else ''} ({', '.join(ws_)})"
                     for set_, lv_, ws_, _u in uneven]
            items.append(_item("plate:levels-count", "look", "plate", "Standard levels with an unusual number of wells",
                               f"The levels of the standard series have {uneven[0][3]} wells each, but " + "; ".join(parts) + ". A standard "
                               "labelled with the wrong level reads like this; check the plate map.",
                               wells=[w for _s, _l, ws_, _u in uneven for w in ws_], evidence=[(a, b, c) for a, b, c, _u in uneven]))
    no_file = [w for w, e in s["wells"].items() if e.get("type") not in (None, "empty") and w not in {f["well"] for f in used_files}]
    if no_file:
        items.append(_item("plate:no-file", "note", "plate", "Wells in the plate map without a file",
                           f"Well{'s' if len(no_file) > 1 else ''} {_wl(sorted(no_file, key=_plate.WELLS.index))} "
                           "are described in the plate map but no file was found for them.", wells=no_file))
    if not ctx.get("ready"):
        return _sort(items)
    gating = ctx["gating"]
    classes = list(_panels.classes(panel))
    min_beads = int(s["signal"]["min_beads"])
    swap = _swap_item(s, ctx)
    if swap:
        items.append(swap)
    rev = _reversed_item(s, ctx, panel)
    if rev:
        items.append(rev)
    # ---------------------------------------------------------------- gates
    outdated = _outdated_item(s)
    if outdated:
        items.append(outdated)
    displaced: dict[str, set] = {}
    for c in classes:
        if not s["gates"]["plate"].get(c):
            items.append(_item(f"gate:{c}:none", "decide", "gates", f"No oval for size class {c}",
                               f"No bead cluster of size class {c} could be outlined on the scatter plot. Draw the oval by hand around the cluster "
                               "of the " + ("smaller" if c == "A" else "larger") + " beads.", beads=_panels.classes(panel)[c]))
            continue
        info = s["gates"]["plate"][c].get("bands_info") or {}
        if info.get("ambiguous"):
            alt = info.get("alternative") or {}
            asg = info.get("assignment") or {}
            fmt = lambda d: "; ".join(f"{b} at {10 ** v:,.0f}" if v is not None else f"{b} not found" for b, v in d.items())
            items.append(_item(f"band:{c}:ladder", "decide", "gates", f"Bead identities of size class {c} are not certain",
                               f"{info.get('message', '')} Assigned: {fmt(asg)}." + (f" Alternative: {fmt(alt)}." if alt else "") +
                               " Check the classification histogram and move the bands if the peaks are assigned to the wrong beads.",
                               beads=_panels.classes(panel)[c], actions=[_resolve_action(f"band:{c}:ladder", "The assignment is right")],
                               evidence=[asg, alt]))
        for w, g in gating.items():
            gg = g["gates"].get(c, {})
            ob = gg.get("outside") or {}
            jt = g.get("joint") or {}
            if gg.get("withheld") or gg.get("holds"):
                displaced.setdefault(w, set()).add(c)
                continue
            pos = (jt.get("positions") or {}).get(c)
            if pos and (jt.get("n") or {}).get(c, 0) >= 50 and not _in_own_oval(gg, pos):
                displaced.setdefault(w, set()).add(c)
                continue
            if jt.get("class_shift_pct") is not None and gg.get("n", 0) < 0.5 * max(1, (jt.get("n") or {}).get(c, 0)):
                displaced.setdefault(w, set()).add(c)
                continue
            if gg.get("placement") in ("fitted", "operator") and pos:
                # an oval placed on this well's main cluster: beads at a second, smaller position do not call it into question
                continue
            if ob.get("share", 0) >= 0.35 and ob.get("compact") and ob.get("n", 0) >= 50 and _away_from_ovals(g, ob.get("where")):
                displaced.setdefault(w, set()).add(c)
                continue
            if gg.get("placement") == "plate":
                if gg.get("displaced"):
                    displaced.setdefault(w, set()).add(c)
                elif gg.get("followed", True) and not gg.get("located", True) and g["n_events"] > 0:
                    nb = sum(1 for b in _panels.classes(panel)[c] if ctx["signals"].get((w, b), {}).get("n_used", 0) >= min_beads)
                    if nb < len(_panels.classes(panel)[c]):
                        displaced.setdefault(w, set()).add(c)
                        items.append(_item(f"gate:{c}:{w}:missing", "look", "gates", f"Well {w}: no bead cluster {c} found",
                                           f"Well {w} has too few bead-like events near the oval of size class {c} to locate its cluster; "
                                           "the oval stays at the plate position. Check whether the well was acquired properly.",
                                           wells=[w], beads=_panels.classes(panel)[c], evidence=[w, c, _coarse(g["n_events"]), g.get("file_hash")]))
    for c in classes:
        sp = ((s["gates"]["plate"].get(c) or {}).get("bands_info") or {}).get("sparse")
        if sp:
            pairs = [f"{a} to {b}: {o:.2f} decades, where the kit's ladder has {t:.2f}" for a, b, o, t in
                     zip(sp["beads"], sp["beads"][1:], sp["observed"], sp["typical"])]
            items.append(_item(f"band:{c}:few", "note", "gates", f"Identities of size class {c} rest on few peaks",
                               f"Size class {c} has {len(_panels.classes(panel)[c])} beads in this panel, and the distances between its "
                               f"classification peaks ({'; '.join(pairs)}) are {sp['stretch']:.2f} times the usual ones. With so few beads the "
                               "spacing cannot confirm which bead is which. Compare the bead codes of the kit with the panel.",
                               beads=_panels.classes(panel)[c], evidence=[c, round(sp["stretch"], 2)]))
    for c in classes:
        info = (s["gates"]["plate"].get(c) or {}).get("bands_info") or {}
        crowd = info.get("crowded") or []
        # A consistently wide, isolated peak can lose a substantial part
        # of its count without ever departing from the plate. Group these
        # wells once per bead. Moving the band need not improve capture.
        crowded = {b for pair in crowd for b in pair["beads"]}
        for b in _panels.classes(panel)[c]:
            if b in crowded or (info.get("assignment") or {}).get(b, True) is None:
                continue
            losses = {}
            for w, g in gating.items():
                chk = g.get("dye", {}).get(c)
                if (chk and b not in chk["affected"] and chk["loss"].get(b, 0) >= .15
                        and c not in displaced.get(w, ()) and ctx["signals"].get((w, b), {}).get("n_used", 0) >= min_beads):
                    losses[w] = chk["loss"][b]
            if losses:
                ws = _plate.sort_wells(losses)
                items.append(_item(f"gate:tails:{b}", "look", "gates", f"The band cuts off part of the {b} peak",
                                   f"An estimated 15% or more of the {b} beads fall outside their band in "
                                   f"well{'s' if len(ws) > 1 else ''} {_wl(ws)}. Inspect the tails of the peak when judging the counts.",
                                   wells=ws, beads=[b], evidence=[b, losses]))
        if crowd:
            mixed = any(v > 0.02 for x in crowd for v in x["foreign"].values())
            parts = []
            for x in crowd:
                a, b = x["beads"]
                parts.append(f"{a} and {b} lie {x['distance']:.3f} decades apart, about {x['distance'] / max(np.mean(x['sd']), 1e-9):.1f} "
                             f"times the spread of a peak: about {100 * x['loss'][a]:.0f}% of the {a} beads and {100 * x['loss'][b]:.0f}% of "
                             f"the {b} beads fall outside their bands, and about {100 * x['foreign'][a]:.0f}% of the events in the {a} band "
                             f"and {100 * x['foreign'][b]:.0f}% in the {b} band belong to the other bead")
            beads_c = sorted({b for x in crowd for b in x["beads"]}, key=lambda b: _panels.classes(panel)[c].index(b))
            items.append(_item(f"band:{c}:crowded", "look" if mixed else "note", "gates",
                               f"Classification peaks of {_join(beads_c)} overlap",
                               "; ".join(parts)[:1].upper() + "; ".join(parts)[1:] + ". The counts of these beads are lower than the beads "
                               "in the wells" + (", and their signals are mixed with those of the neighbouring bead, which matters when the "
                                                 "two analytes differ much in concentration" if mixed else "; their median signals are not "
                                                 "affected") + ". Check the bead codes of the panel: codes this close are not usually "
                               "combined in one kit.", beads=beads_c,
                               evidence=[c, [[x["beads"], round(x["worst"], 2)] for x in crowd]]))
    unusual = {c: (s["gates"]["plate"].get(c) or {}).get("bands_info", {}).get("unusual") for c in classes}
    unusual = {c: u for c, u in unusual.items() if u}
    if unusual:
        items.append(_item("band:ladder", "look", "gates", "Confirm the bead identities once for this plate",
                           "The classification peaks do not lie where the reference ladder of the kit places them: "
                           + "; ".join(f"for size class {c}, {u['message']}" for c, u in sorted(unusual.items()))
                           + ". The identities were assigned by the best fit of the ladder. On an instrument or setting that spaces the "
                           "peaks differently this is expected, but a bead can then be taken for its neighbour: check once in the "
                           "classification histograms that each band sits on the peak of its own bead.",
                           beads=[b for c in unusual for b in _panels.classes(panel)[c]],
                           actions=[_resolve_action("band:ladder", "The identities are right")],
                           evidence={c: [round(u["stretch"], 1) if u.get("stretch") else None, round(u.get("worst", 0.0), 1)]
                                     for c, u in unusual.items()}))
    ov = sorted((w for w, g in gating.items() if g.get("overlap_ovals") or g.get("overlap", 0) > 0), key=_plate.WELLS.index)
    if ov:
        n_ev = sum(gating[w].get("overlap", 0) for w in ov)
        items.append(_item("gate:overlap", "decide", "gates", "Ovals of the two size classes overlap",
                           f"In well{'s' if len(ov) > 1 else ''} {_wl(ov)} the ovals of the two size classes overlap. "
                           + (f"The {n_ev:,} events that lie inside both are counted for neither, so that no bead is counted twice. " if n_ev
                              else "No event lies in the shared area yet, but a bead there would be counted for neither class. ")
                           + "Move the ovals apart or make them smaller.", wells=ov, evidence=[ov, _coarse(n_ev)]))
    for w, cs in sorted(displaced.items(), key=lambda kv: _plate.WELLS.index(kv[0])):
        items.extend(_displaced_item(w, sorted(cs), gating[w], classes, panel))
    dye_wells = set()
    for w in sorted(gating, key=_plate.WELLS.index):
        for loss_only in (False, True):
            it = _dye_item(w, gating[w], classes, panel, loss_only=loss_only)
            if not it:
                continue
            # A displaced cluster already has the joint oval-and-band action.
            if loss_only and not any(ch.get("capture") for ch in gating[w]["dye"].values()) and any(t["id"] == f"gate:{w}:displaced" and
                                 set(it["beads"]) <= set(t["beads"]) for t in items):
                continue
            items.append(it)
            dye_wells.add(w)
    low_capture = {c: v for c, v in (an.get("plate", {}).get("capture") or {}).items() if v is not None and v < 0.7}
    if low_capture:
        items.append(_item("gate:capture", "look", "gates", "The ovals cut through the dense core of the clusters",
                           "In the median well the ovals hold only " + "; ".join(f"{100 * v:.0f}% of the single beads in the central half of "
                                                                              f"the cluster of size class {c}" for c, v in sorted(low_capture.items()))
                           + " (an oval that encloses the core holds all of them). Widen the ovals (lower the tightness) or draw them by "
                           "hand; a wide fringe of scattered events around the clusters does not call for this.",
                           beads=[b for c in low_capture for b in _panels.classes(panel)[c]], evidence={c: round(v, 1) for c, v in low_capture.items()}))
    # ---------------------------------------------------------------- signals
    sig = ctx["signals"]
    # an analyte without enough beads in most wells points to its band or bead, not to the wells: one item for the plate
    n_wells = sum(1 for w in gating if s["wells"].get(w, {}).get("type") not in (None, "empty"))
    short: dict[str, list[str]] = {}
    for (w, b), r in sig.items():
        if s["wells"].get(w, {}).get("type") not in (None, "empty") and r["n_used"] < min_beads:
            short.setdefault(b, []).append(w)
    unplaced = {b for b, v in s["bands"]["plate"].items() if v.get("found") is False}
    plate_wide = sorted((b for b, ws in short.items() if n_wells and len(ws) > 0.5 * n_wells and b not in unplaced),
                        key=lambda b: [x["id"] for x in panel["beads"]].index(b))
    if plate_wide:
        items.append(_item("count:plate", "decide", "gates", f"{_names(panel, plate_wide)}: too few beads in most wells",
                           f"{_names(panel, plate_wide)} ha{'ve' if len(plate_wide) > 1 else 's'} fewer than {min_beads} beads in most wells "
                           f"(for example {len(short[plate_wide[0]])} of {n_wells} wells). The identity band probably does not sit on the "
                           "beads of this analyte, or the bead is missing from the kit. Check the classification histogram and move the band.",
                           beads=plate_wide, evidence=plate_wide))
    by_well: dict[str, list[str]] = {}
    for (w, b), r in sig.items():
        if s["wells"].get(w, {}).get("type") in (None, "empty") or b in plate_wide or b in unplaced:
            continue
        if r["n_used"] < min_beads and _panels.bead(panel, b)["size"] not in displaced.get(w, set()):
            by_well.setdefault(w, []).append(b)
    for w, bs in sorted(by_well.items(), key=lambda kv: _plate.WELLS.index(kv[0])):
        ns = [sig[(w, b)]["n_used"] for b in bs]
        items.append(_item(f"count:{w}", "look", "signals", f"Well {w}: fewer than {min_beads} beads",
                           f"{len(bs)} analyte{'s' if len(bs) > 1 else ''} ({_names(panel, bs)}) of well {w} have fewer than {min_beads} beads "
                           f"(between {min(ns)} and {max(ns)}), so their concentrations are not reported. Any measured signals remain visible. Too few beads usually come from a short "
                           "acquisition or from beads lost in washing; acquire the well again if possible.", wells=[w], beads=bs,
                           evidence=[w, sorted(bs), min_beads, sorted(_coarse(n) for n in ns), _fh(gating, [w])]))
    split: dict[str, list[str]] = {}
    for (w, b), r in sig.items():
        if r["split"] and r["n"] >= min_beads and s["populations"].get(w, {}).get(b) is None:
            split.setdefault(w, []).append(b)
    for w, bs in sorted(split.items(), key=lambda kv: _plate.WELLS.index(kv[0])):
        r0 = sig[(w, bs[0])]
        lower, upper = r0.get("lower") or {}, r0.get("upper") or {}
        iid = f"split:{w}"
        acts = [{"label": "Keep the main population", "edit": {"type": "resolve_item", "item": iid, "resolution": "main population kept", "note": ""}},
                {"label": "Use the lower group", "edit": {"type": "choose_population", "well": w, "beads": list(bs), "which": "lower"}},
                {"label": "Use the upper group", "edit": {"type": "choose_population", "well": w, "beads": list(bs), "which": "upper"}},
                {"label": "Use all beads", "edit": {"type": "choose_population", "well": w, "beads": list(bs), "which": "all"}}]
        items.append(_item(iid, "decide", "signals", f"Well {w}: the beads split into two populations",
                           f"For {len(bs)} analyte{'s' if len(bs) > 1 else ''} ({_names(panel, bs)}) at least 30% of the beads of well {w} read far "
                           f"from the rest (for {_names(panel, bs[:1])}: {100 * (lower.get('share') or 0):.0f}% near {lower.get('signal') or 0:,.0f} and "
                           f"{100 * (upper.get('share') or 0):.0f}% near {upper.get('signal') or 0:,.0f}; the smaller group holds "
                           f"{100 * (r0.get('minority') or 0):.0f}% of the beads). This can come from carry-over, aggregates or "
                           "mixing of wells. The main population is reported until you decide.", wells=[w], beads=bs, actions=acts,
                           evidence=[w, sorted(bs), sorted(_coarse(sig[(w, b)].get("minority"), "share") for b in bs), _fh(gating, [w])]))
    drift, sat, shift = {}, {}, {}
    for (w, b), r in sig.items():
        if r["n_used"] < min_beads:
            continue
        if r.get("drift_p") is not None and r["drift_p"] < 0.001 and abs(r["drift_pct"] or 0) > 25:
            drift.setdefault(w, []).append((b, r["drift_pct"]))
        if (r.get("saturated") or 0) >= 0.05:
            sat.setdefault(w, []).append((b, r["saturated"]))
        if r.get("class_shift_pct") is not None and abs(r["class_shift_pct"]) > 5 and gating[w]["band_source"].get(b) != "well":
            shift.setdefault(w, []).append((b, r["class_shift_pct"]))
    for w, lst in drift.items():
        if len(lst) >= 2 or len(lst) == len(panel["beads"]):
            items.append(_item(f"drift:{w}", "look", "signals", f"Well {w}: the signal changed during the acquisition",
                               f"For {len(lst)} analytes the second half of the acquisition reads {np.median([d for _b, d in lst]):+.0f}% (median) "
                               "against the first half. Settling beads, a clog or a temperature change can cause this; look at the reporter "
                               "against time.", wells=[w], beads=[b for b, _d in lst],
                               evidence=[w, sorted(b for b, _d in lst), _coarse(1 + np.median([d for _b, d in lst]) / 100.0, "fold"), _fh(gating, [w])]))
    for w, lst in sat.items():
        items.append(_item(f"saturation:{w}", "look", "signals", f"Well {w}: the detector is saturated",
                           "Beads at the top of the detector range: " + "; ".join(f"{_names(panel, [b])} {100 * x:.0f}%" for b, x in sorted(lst))
                           + ". Their signal is underestimated. Dilute the sample further or reduce the detector gain.",
                           wells=[w], beads=[b for b, _x in lst],
                           evidence=[w, sorted((b, _coarse(x, "share")) for b, x in lst), _fh(gating, [w])]))
    for w, lst in shift.items():
        if w not in dye_wells and len(lst) >= max(2, len(panel["beads"]) // 3):
            items.append(_item(f"class-shift:{w}", "note", "signals", f"Well {w}: classification level shifted",
                               f"The classification signal of well {w} lies {np.median([x for _b, x in lst]):+.0f}% (median over {len(lst)} beads) "
                               "from the plate. The bands still hold the beads; if beads are lost at the band edges, centre the bands on this well.",
                               wells=[w], beads=[b for b, _x in lst],
                               evidence=[w, len(lst), _coarse(1 + np.median([x for _b, x in lst]) / 100.0, "fold"), _fh(gating, [w])]))
    items.extend(_order_items(s, ctx, engine))
    # ---------------------------------------------------------------- curves
    items.extend(_standard_items(s, ctx, an))
    def waits(o):
        return bool(o.get("waits_for")) and (o.get("without_pending") or {}).get("quality") == "good"

    unplaced_b = {b for b, v in s["bands"]["plate"].items() if v.get("found") is False}
    none_ = [o for k, (o, _i) in ctx["curves"].items() if o["quality"] == "none" and not _panels.bead(panel, o["bead"]).get("top") is None
             and not waits(o) and o["bead"] not in unplaced_b]
    if none_:
        bs = [o["bead"] for o in none_]
        items.append(_item("curve:none", "decide", "curves", f"No curve for {_names(panel, bs)}",
                           " ".join(o["message"] for o in none_[:4]) + " Check the standard wells of " + ("this analyte." if len(bs) == 1 else "these analytes."),
                           beads=bs, evidence=sorted(bs)))
    chk = [o for k, (o, _i) in ctx["curves"].items() if o["quality"] == "check" and not waits(o)]
    if chk:
        bs = [o["bead"] for o in chk]
        items.append(_item("curve:check", "look", "curves", f"The curve{'s' if len(bs) > 1 else ''} of {_names(panel, bs)} need{'' if len(bs) > 1 else 's'} checking",
                           " ".join(o["message"] for o in chk[:5]) + (" Similar remarks apply to the other analytes listed." if len(chk) > 5 else ""),
                           beads=bs, evidence=sorted((o["bead"], o["message"].split(":")[0]) for o in chk)))
    # ---------------------------------------------------------------- results
    items.extend(_result_items(s, ctx, an))
    return _sort(_without_left_out(s, items))


def _fh(gating: dict, wells) -> list:
    """The hashes of the event files of some wells, for the evidence of items about them: a replaced file reopens them."""
    return [(gating.get(w) or {}).get("file_hash") for w in wells]


def _coarse(v, kind: str = "count"):
    """A value in coarse steps for the evidence of an item, so that a resolved item opens again when the evidence changes
    materially and stays resolved when it changes a little: counts and fold changes on a scale of factors of two,
    shares in steps of 20 percentage points."""
    if v is None:
        return None
    v = float(v)
    if not math.isfinite(v):
        return None
    if kind == "share":
        return int(round(v * 5))
    if kind == "fold":
        return int(round(math.log2(max(abs(v), 1e-9))))
    return int(round(math.log2(1 + max(v, 0.0))))


def _displaced_item(w: str, cs: list[str], g: dict, classes: list[str], panel: dict) -> list[dict]:
    """One item for a well whose clusters do not sit in its ovals: displaced, moved during the acquisition, exchanged
    between the size classes, or read with a shifted classification signal."""
    g_w = g["gates"]
    jt = g.get("joint") or {}
    pos = jt.get("positions") or {}
    n_j = jt.get("n") or {}
    shift_pct = jt.get("class_shift_pct")
    mv = jt.get("moved")

    def away(c):
        gg, ob = g_w[c], g_w[c].get("outside") or {}
        return bool(gg.get("displaced") or gg.get("holds")
                    or (pos.get(c) and n_j.get(c, 0) >= 50 and not _in_own_oval(gg, pos[c]))
                    or (ob.get("share", 0) >= 0.35 and _away_from_ovals(g, ob.get("where"))))

    if not any(away(c) for c in cs) and shift_pct is None:
        return []
    parts = []
    exchanged = [c for c in classes if g_w.get(c, {}).get("holds")]
    shown = set()
    for c in classes:
        gg, ob = g_w.get(c, {}), g_w.get(c, {}).get("outside") or {}
        holder = [x for x in exchanged if g_w[x]["holds"] == c]
        if pos.get(c) and n_j.get(c, 0) >= 30 and (holder or not _in_own_oval(gg, pos[c])):
            where = f"inside the oval of size class {holder[0]}" if holder else "outside its oval"
            parts.append(f"the cluster of size class {c} lies near forward scatter {pos[c][0]:,.0f} and side scatter {pos[c][1]:,.0f}, {where}")
            shown.add(c)
        elif c in cs and ob.get("share", 0) >= 0.35 and ob.get("where") and _away_from_ovals(g, ob["where"]):
            parts.append(f"{100 * ob['share']:.0f}% of the beads of size class {c} lie outside the oval, near forward scatter "
                         f"{ob['where'][0]:,.0f} and side scatter {ob['where'][1]:,.0f}")
        elif c in cs and gg.get("shift") and not gg.get("holds"):
            sh = gg["shift"]
            parts.append(f"cluster {c} sits {100 * sh[0]:+.0f}% in forward and {100 * sh[1]:+.0f}% in side scatter from its plate position")
    withheld = [c for c in exchanged if g_w[c].get("withheld")]
    tail = ""
    if exchanged:
        tail = (" The plate's distance between the size classes shows which cluster is which"
                + (f"; size class {', '.join(withheld)} reports no result from this well until the ovals are fitted, so that it never "
                   f"reports the beads of another size class." if withheld else "."))
    if mv and mv.get("other"):
        def where(d):
            return "; ".join(f"size class {c} near forward scatter {p[0]:,.0f} and side scatter {p[1]:,.0f}" for c, p in d.items() if p)

        def held(d):
            return any(p and _in_own_oval(g_w.get(c, {}), p) for c, p in d.items())
        first, second = (mv["other"], mv["here"]) if mv.get("earlier") else (mv["here"], mv["other"])
        share_first = (1 - mv["share_here"]) if mv.get("earlier") else mv["share_here"]
        if mv.get("in_time"):
            parts = [p for p in parts if "outside the oval" not in p and "outside its oval" not in p]
            ovals = (" The ovals hold the earlier position" if held(first) else " The ovals hold the later position" if held(second) else "")
            parts.append(f"the beads moved during the acquisition: the first {100 * share_first:.0f}% were acquired at one position "
                         f"({where(first)}), the rest at another ({where(second)})")
            tail = (tail + ovals + ".") if ovals else tail
        else:
            parts.append(f"{100 * (1 - mv['share_here']):.0f}% of the beads lie at a second position ({where(mv['other'])})")
    if shift_pct is not None:
        parts.append(f"the classification signal reads {shift_pct:+.0f}% against the plate, so only "
                     f"{100 * (jt.get('inside_plate_bands') or 0):.0f}% of the beads of the clusters lie inside the identity bands")
    both = len(cs) > 1
    if exchanged:
        title = f"Well {w}: the oval of size class {exchanged[0]} holds the beads of size class {g_w[exchanged[0]]['holds']}"
    elif mv and mv.get("in_time"):
        title = f"Well {w}: the beads moved during the acquisition"
    else:
        title = (f"Well {w}: the bead cluster{'s lie' if both else ' lies'} away from the oval{'s' if both else ''}"
                 + (" and the classification signal is shifted" if shift_pct is not None else ""))
    multi = len(classes) > 1
    fit_words = ("Fit the ovals of every size class to this well's clusters" if multi else "Fit the oval to this well's cluster") + \
        (" and move its identity bands with the classification signal" if shift_pct is not None else "")
    detail = (f"In well {w}, " + "; ".join(parts) + "." + tail + " " + fit_words
              + (" (the fit keeps the smaller beads nearer the origin, at the plate's distance from the larger beads)" if multi else "")
              + ", or keep the plate position if the well is not usable.")
    iid = f"gate:{w}:displaced"
    label = (f"Fit the ovals to the clusters of {w}" if multi else f"Fit the oval to the cluster of {w}") + (" and move the bands" if shift_pct is not None else "")
    return [_item(iid, "decide", "gates", title, detail, wells=[w], beads=[b for c in cs for b in _panels.classes(panel)[c]],
                  actions=[{"label": label, "edit": dict({"type": "refit_gate", "scope": w, "size": "all" if multi else cs[0]},
                                                       **({"bands": True} if shift_pct is not None else {}))},
                           _resolve_action(iid, "Keep the plate position")],
                  evidence=[w, cs, sorted(exchanged), None if shift_pct is None else _coarse(1 + shift_pct / 100.0, "fold"),
                            {c: _coarse((g_w[c].get("outside") or {}).get("share"), "share") for c in cs},
                            bool(mv and mv.get("in_time")), g.get("file_hash")])]


def _in_own_oval(gg: dict, where) -> bool:
    """Whether a cluster centre lies inside the class's own oval enlarged by half (the oval outlines the dense core)."""
    from .gating import Ellipse

    if not where or gg.get("cx") is None or not gg.get("rx"):
        return False
    return bool(Ellipse.from_dict(gg).scaled(1.5).contains(where[0], where[1]))


def _away_from_ovals(g: dict, where) -> bool:
    """Whether a position lies outside every oval of a well enlarged twofold (the tails of the clusters lie within)."""
    from .gating import Ellipse

    if not where:
        return False
    for gg in g["gates"].values():
        if gg.get("cx") is not None and gg.get("rx"):
            if Ellipse.from_dict(gg).scaled(2.0).contains(where[0], where[1]):
                return False
    return True


def on_clusters(g: dict) -> bool:
    """Whether the ovals of a well sit on its bead clusters: placed on the cluster (followed, fitted or drawn), no events
    in two ovals, most single beads near each oval inside it, and no compact group of the class's beads elsewhere."""
    if g.get("overlap", 0) > 0:
        return False
    for gg in g["gates"].values():
        if gg.get("placement") not in ("cluster", "operator", "fitted"):
            return False
        ob = gg.get("outside") or {}
        if ob.get("capture") is not None and ob["capture"] < 0.6:
            return False
        if ob.get("share", 0) >= 0.35 and ob.get("compact") and ob.get("n", 0) >= 50 and _away_from_ovals(g, ob.get("where")):
            return False
    return True


def _without_left_out(s: dict, items: list[dict]) -> list[dict]:
    """Items about standard wells that the operator has left out are not raised again: an item whose every well is a
    left-out standard (for every analyte, or for every analyte the item concerns) is dropped, and so is an item about the
    standards (out of order, replicates that disagree) once one of its wells is left out."""
    ex = s.get("exclusions") or {}
    if not ex:
        return items

    def out_for(w, beads):
        e = ex.get(w) or {}
        return "all" in e or (beads and all(b in e for b in beads))
    keep = []
    for it in items:
        ws = it.get("wells") or []
        if ws and all(out_for(w, it.get("beads")) for w in ws):
            continue
        # an item about the standards themselves is answered once one of its wells is left out
        if it["id"].startswith(("std-order:", "std-rep:")) and any(out_for(w, it.get("beads")) for w in ws):
            continue
        keep.append(it)
    return keep


OUTDATED_ID = "gate:algorithm"
OUTDATED_TITLE = "The gates of this plate were placed by an earlier version of the program"


def _outdated_item(s: dict) -> dict | None:
    """The automatic plate ovals and bands of a saved session that an earlier version of the gating placed."""
    cur = GATING_ALGORITHM
    plate_g = {c: g for c, g in (s["gates"]["plate"] or {}).items() if g}
    plate_b = {b: v for b, v in (s["bands"]["plate"] or {}).items() if v}
    old_g = sorted(c for c, g in plate_g.items() if g.get("provenance") == "automatic" and g.get("algorithm") != cur)
    old_b = sorted(b for b, v in plate_b.items() if v.get("provenance", "automatic") == "automatic" and v.get("algorithm") != cur)
    if not old_g and not old_b:
        return None
    versions = sorted({str(x.get("algorithm") or "an unrecorded version") for x in [plate_g[c] for c in old_g] + [plate_b[b] for b in old_b]})
    op = sorted(c for c, g in plate_g.items() if g.get("provenance") == "operator")
    own = sorted({w for w, d in (s["gates"]["wells"] or {}).items() if d} | {w for w, d in (s["bands"]["wells"] or {}).items() if d},
                 key=_plate.WELLS.index)
    what = []
    if old_g:
        what.append(f"the automatic oval{'s' if len(old_g) > 1 else ''} of size class{'es' if len(old_g) > 1 else ''} {_join(old_g)}")
    if old_b:
        what.append(f"the automatic bands of {len(old_b)} bead identit{'ies' if len(old_b) > 1 else 'y'}")
    kept = []
    if op:
        kept.append(f"the plate oval{'s' if len(op) > 1 else ''} of size class{'es' if len(op) > 1 else ''} {_join(op)} drawn by the operator, "
                    "with the bands of its beads")
    if own:
        kept.append(f"the ovals and bands set for single wells ({_wl(own)})")
    detail = (f"{_join(what)[:1].upper()}{_join(what)[1:]} were placed by {_join(versions)}; this version places them with {cur}. The current "
              "method finds a small size class beside a large one, keeps beads of low codes that are much dimmer than the other size class "
              "instead of taking them for debris, places the edge of the ovals more exactly when a class has few beads, and reports "
              "classification peaks that lie too close together. Every result of this plate is computed with the stored gates until "
              "they are placed again. Place the gates again to use the current method"
              + (f". These stay as they are: {_join(kept)}." if kept else ". Nothing on this plate was drawn by hand."))
    return _item(OUTDATED_ID, "decide", "gates", OUTDATED_TITLE, detail,
                 beads=[b for c in old_g for b in _panels.classes(s["panel"]).get(c, [])] if _panels.usable(s.get("panel")) else [],
                 actions=[{"label": "Place the gates again", "edit": {"type": "auto_gate", "keep_operator": True}},
                          _resolve_action(OUTDATED_ID, "Keep the earlier gates")],
                 evidence=[versions, old_g, old_b, op])


def _height_partner(s: dict, name: str | None) -> str | None:
    """The pulse-height channel recorded beside an area channel ("APC-H" beside "APC-A"), if the files have it."""
    names = set(s["source"].get("channel_names") or [])
    if not name:
        return None
    for a, h in (("-A", "-H"), ("A", "H")):
        if name.endswith(a) and name[: -len(a)] + h in names:
            return name[: -len(a)] + h
    return None


def _swap_item(s: dict, ctx: dict) -> dict | None:
    """The reporter channel shows the narrow peaks of the bead codes and the classification channel does not."""
    cc = ctx.get("channel_check") or {}
    c, r = cc.get("classification"), cc.get("reporter")
    if c is None or r is None or not (c < 0.6 and r >= 0.75):
        return None
    ch = s["channels"]
    edit = {"type": "set_channels", "classification": ch.get("reporter"), "reporter": ch.get("classification"),
            "classification_height": _height_partner(s, ch.get("reporter"))}
    return _item("plate:channels-swapped", "decide", "plate", "The classification and reporter channels seem exchanged",
                 f"Among the beads in the ovals the reporter channel {ch.get('reporter')} shows the narrow peaks of the bead codes, the same in "
                 f"every well ({100 * r:.0f}% of the beads lie close to a peak), while the classification channel {ch.get('classification')} "
                 f"does not ({100 * c:.0f}%). The classification dye marks the bead codes and the reporter measures the analyte, which differs "
                 "from well to well, so the two channels were probably chosen the wrong way round. Exchange them; every gate, band and "
                 "result depends on this choice.",
                 actions=[{"label": "Exchange the two channels", "edit": edit}, _resolve_action("plate:channels-swapped", "The channels are right")],
                 evidence=[ch.get("classification"), ch.get("reporter")])


def _reversed_item(s: dict, ctx: dict, panel: dict) -> dict | None:
    """Standards whose signal falls as their level rises, for most analytes: the levels were entered in reverse order."""
    std = {w: int(e["level"]) for w, e in s["wells"].items() if e.get("type") == "standard" and e.get("level") not in (None, "", 0, "0")}
    levels = sorted(set(std.values()))
    if len(levels) < 3:
        return None
    falling, judged = [], 0
    for b in panel["beads"]:
        pts = [(lv, (ctx["signals"].get((w, b["id"])) or {}).get("signal")) for w, lv in std.items()]
        pts = [(lv, v) for lv, v in pts if v]
        if len({lv for lv, _ in pts}) < 3:
            continue
        judged += 1
        x = np.array([lv for lv, _ in pts], dtype=float)
        y = np.array([v for _, v in pts], dtype=float)
        rx, ry = np.argsort(np.argsort(x)), np.argsort(np.argsort(y))
        rho = float(np.corrcoef(rx, ry)[0, 1]) if np.std(rx) and np.std(ry) else 0.0
        if rho <= -0.8:
            falling.append(b["id"])
    if not judged or len(falling) < max(1, (judged + 1) // 2):
        return None
    if not panel["standards"]["levels"]:
        return None
    top = int(panel["standards"]["levels"]) - 1
    flip = {w: {"level": top + 1 - lv} for w, lv in std.items() if 1 <= lv <= top}
    return _item("plate:standards-reversed", "decide", "plate", "The standard series reads in reverse",
                 f"For {len(falling)} of {judged} analytes the signal of the standards falls from level C1 to C{top} instead of rising "
                 f"({_names(panel, falling[:6])}{' and more' if len(falling) > 6 else ''}). The levels were probably entered in reverse order, "
                 f"with C{top} on the most dilute standard. Reverse the levels (C1 becomes C{top}, C{top} becomes C1; the blanks stay); the "
                 "curves and every result depend on it.", wells=sorted(std, key=_plate.WELLS.index), beads=falling,
                 actions=[{"label": "Reverse the standard levels", "edit": {"type": "set_wells", "wells": flip}},
                          _resolve_action("plate:standards-reversed", "The levels are right")],
                 evidence=[sorted(std.items()), sorted(falling)])


def _dye_item(w: str, g: dict, classes: list[str], panel: dict, *, loss_only=False) -> dict | None:
    """Keep loss-only beads out of identity items, even in a well that has both problems."""
    dye = g.get("dye") or {}
    shown = {}
    for c in classes:
        if c in dye:
            overlap = dye[c]["review"]
            beads = [b for b in dye[c]["affected"] if b not in overlap] if loss_only else overlap
            if beads:
                shown[c] = beads
    if not shown:
        return None
    cs = sorted(shown)
    mixed = not loss_only and any(_gating.dye_verdict(dye[c]) == "mixed" for c in cs)
    pct = {c: 100.0 * (10 ** dye[c]["shift"] - 1.0) for c in cs}
    main = max(cs, key=lambda c: abs(pct[c]))
    parts = []
    for c in cs:
        chk = dye[c]
        bl = max(shown[c], key=chk["loss"].get)
        p = f"size class {c} shows a change in capture"
        if abs(chk["shift"]) >= _gating.DYE_MIN_SHIFT or abs(chk["stretch"] - 1) >= .01:
            p = f"the classification signal of size class {c} shifts {pct[c]:+.0f}% at the centre of the ladder"
            if len(chk["loss"]) > 1:
                p += f" and its log spacing scales by {chk['stretch']:.3f}"
        if chk.get("transient"):
            p += ". The events support a second position of the classification peaks during acquisition"
        if chk["varied"]:
            p += ". The distribution changes between slices of the acquisition"
        for b in shown[c]:
            capture = chk.get("capture", {}).get(b)
            if capture:
                p += (f". Check capture of {b} after the gate change. The plate comparison gives {capture['plate']} events "
                      f"and the new gate gives {capture['count']}. The result is withheld pending review")
                if capture["transferred"]:
                    p += ". Events previously in this band have moved into a different band"
                if capture["change"] > chk["median_limit"]:
                    p += f". The median reporter signal changed by {100*capture['change']:.1f}%"
            if loss_only or b not in chk["from"]:
                continue
            if b in chk["shared"]:
                p += (f". A peak spans the bands of {b} and {chk['shared'][b]}. Neither band contains a peak centre, "
                      f"so up to {100 * chk['foreign'][b]:.1f}% of the events in {b} could belong to {chk['shared'][b]}")
                continue
            p += (f". About {100 * chk['foreign'][b]:.1f}% of events in the {b} band may come from other beads, "
                  f"mainly {chk['from'][b]} beads")
            if chk["effect"][b] is not None:
                p += f". The estimated change in median signal is {100 * chk['effect'][b]:.1f}%"
        if chk["loss"][bl] >= _gating.DYE_LOSS:
            p += f". About {100 * chk['loss'][bl]:.0f}% of the {bl} beads fall outside its band"
        parts.append(p)
    beads = [b for c in cs for b in shown[c]]
    uncertain = [b for c in cs for b in dye[c]["uncertain"]] if mixed else []
    iid = f"gate:{w}:band-loss" if loss_only else f"identity:{w}"
    text = f"In well {w}, " + ". ".join(parts) + ". "
    if mixed:
        text += (f"The limits are {100 * dye[main]['foreign_limit']:g}% foreign events or "
                 f"{100 * dye[main]['median_limit']:g}% change in median signal. "
                 f"Until you decide, the results of {_names(panel, uncertain)} in this well are withheld (identity uncertain) "
                 "and any affected standard measurements are left out of the curves. ")
    text += "Check the classification peaks before fitting the ovals and bands to this well or keeping its current bands."
    title = (f"Well {w}: bead identities uncertain, classification signal shifted {pct[main]:+.0f}%" if mixed else
             f"Well {w}: beads fall outside their classification bands")
    if not loss_only and not mixed:
        title = f"Well {w}: check the overlap between neighbouring bands and peaks"
    if mixed and any(dye[c]["varied"] or abs(pct[c]) < 2 for c in cs):
        title = f"Well {w}: bead identities uncertain, neighbouring peaks overlap the bands"
    return _item(iid, "decide" if mixed else "look", "gates", title, text, wells=[w], beads=beads,
                 actions=[{"label": f"Fit ovals and bands to {w}",
                           "edit": {"type": "refit_gate", "scope": w, "size": "all" if len(classes) > 1 else classes[0], "bands": True}},
                          _resolve_action(iid, "Keep the plate bands")],
                 evidence=[w, beads, uncertain, json.dumps([g["bands"], g["gates"], dye], sort_keys=True, default=str),
                            g.get("file_hash")])


def _sort(items):
    return sorted(items, key=lambda i: (SEV_ORDER[i["severity"]], STAGE_ORDER[i["stage"]],
                                        _plate.WELLS.index(i["wells"][0]) if i["wells"] and i["wells"][0] in _plate.WELLS else 999, i["id"]))


def _order_items(s, ctx, engine) -> list[dict]:
    """Abrupt changes along the order of acquisition, and carry-over from a bright well into the next."""
    out = []
    files = [f for f in s["source"].get("files", []) if f.get("well") and f.get("order") and f["well"] in ctx["gating"]]
    files.sort(key=lambda f: f["order"])
    if len(files) < 8:
        return out
    panel = s["panel"]
    classes = list(_panels.classes(panel))
    min_beads = int(s["signal"]["min_beads"])
    series = {"bead count": [], "forward scatter of the beads": [], "classification level": []}
    wl = []
    first_bead = panel["beads"][0]["id"]
    for f in files:
        g = ctx["gating"][f["well"]]
        wl.append(f["well"])
        series["bead count"].append(g["n_in_gates"])
        gg = g["gates"].get(classes[0], {})
        series["forward scatter of the beads"].append(gg.get("cx") if gg.get("placement") == "cluster" else None)
        r = ctx["signals"].get((f["well"], first_bead))
        series["classification level"].append(r.get("class_median") if r else None)
    for name, vals in series.items():
        v = np.array([x if x is not None else np.nan for x in vals], dtype=float)
        if np.isfinite(v).sum() < 8:
            continue
        lv = np.log(np.where(v > 0, v, np.nan))
        d = np.diff(lv)
        dd = d[np.isfinite(d)]
        if len(dd) < 6:
            continue
        scale = 1.4826 * np.median(np.abs(dd - np.median(dd)))
        thr = max(6 * scale, math.log(1.08) if name != "bead count" else math.log(1.6))
        for i in range(2, len(lv) - 3):
            if not np.isfinite(d[i]) or abs(d[i]) <= thr:
                continue
            before = np.nanmedian(lv[max(0, i - 3):i + 1])
            after = np.nanmedian(lv[i + 1:i + 4])
            if abs(after - before) > 0.7 * thr and np.sign(after - before) == np.sign(d[i]):
                pct = 100 * (math.exp(after - before) - 1)
                out.append(_item(f"order:{name}:{wl[i + 1]}", "look", "signals", f"Abrupt change of the {name} between wells {wl[i]} and {wl[i + 1]}",
                                 f"In the order of acquisition, the {name} changes by {pct:+.0f}% from well {wl[i]} (acquired {i + 1}.) to well {wl[i + 1]} "
                                 "and stays there. A clog, a change of instrument settings or an interruption of the run can cause this; compare the "
                                 "wells before and after.", wells=[wl[i], wl[i + 1]],
                                 evidence=[name, wl[i + 1], _coarse(1 + pct / 100.0, "fold"), _fh(ctx["gating"], [wl[i], wl[i + 1]])]))
                break
    # carry-over
    w_cof = ctx.get("cofactor", 1.0)
    wf = {f["well"]: f["file"] for f in files}
    for i in range(1, len(files)):
        p, w = files[i - 1]["well"], files[i]["well"]
        g = ctx["gating"][w]
        a = engine.provider.arrays(wf[w])
        hits = []
        for b in panel["beads"]:
            rp, rw = ctx["signals"].get((p, b["id"])), ctx["signals"].get((w, b["id"]))
            if not rp or not rw or rp["n_used"] < min_beads or rw["n_used"] < min_beads or not rp["signal"] or not rw["signal"]:
                continue
            if rp["signal"] < 10 * max(rw["signal"], 1e-9):
                continue
            v = a["rep"][g["bead"] == ctx["bead_index"][b["id"]]].astype(np.float64)
            tv = _signals.transform(v, w_cof)
            near = np.abs(tv - float(_signals.transform(rp["signal"], w_cof))) <= 0.25
            c = int(near.sum())
            if c >= 3 and c / max(len(v), 1) >= 0.01:
                rest = v[~near]
                eff = abs(float(np.median(rest)) / rw["signal"] - 1.0) * 100 if len(rest) else 0.0
                hits.append((b["id"], c, eff))
        if len(hits) >= 2:
            eff = max(h[2] for h in hits)
            out.append(_item(f"carryover:{w}", "look" if eff > 5 else "note", "signals", f"Well {w}: beads at the level of the previous well",
                             f"Well {w} was acquired right after {p}, which reads much brighter, and holds a few beads at {p}'s level for "
                             f"{len(hits)} analytes ({_names(panel, [h[0] for h in hits])}). This is typical of carry-over between wells. "
                             f"It moves the reported signal by at most {eff:.1f}%.", wells=[w, p], beads=[h[0] for h in hits],
                             evidence=[w, p, len(hits), _coarse(eff / 100.0, "share"), _fh(ctx["gating"], [w, p])]))
    return out


def _rng_words(lv) -> str:
    return f"C{lv[0]} to C{lv[1]}" if lv else "no range"


def _standard_items(s, ctx, an) -> list[dict]:
    """Standard wells awaiting a decision, with the effect of leaving each out; disagreeing replicate standards; a
    plate turned or mirrored."""
    out = []
    panel = s["panel"]
    curves = ctx["curves"]
    pend = ctx.get("pending", {})
    effects = ctx.get("effects", {})
    ok_curves = [(k, o, it) for k, (o, it) in curves.items() if it.get("ok")]
    n_curves = len(ok_curves)
    for w, info in sorted(pend.items(), key=lambda kv: _plate.WELLS.index(kv[0])):
        beads = info["beads"]
        e = s["wells"][w]
        mine = {key: eff for (ww, key), eff in effects.items() if ww == w}
        for key in mine:
            for q in curves[key][0]["points"]:
                if q["well"] == w:
                    q["pending"] = True
        good_with = sum(1 for k, o, it in ok_curves if o.get("quality_with", o["quality"]) == "good")
        good_without = sum(1 for k, o, it in ok_curves if (mine[k]["quality"] if k in mine else o.get("quality_with", o["quality"])) == "good")
        no_range_with = sum(1 for k, o, it in ok_curves if not it.get("range_levels"))
        no_range_without = sum(1 for k, o, it in ok_curves if not (mine[k]["range_levels"] if k in mine else it.get("range_levels")))
        changed, range_words = [], []
        for k, eff in sorted(mine.items()):
            lc = eff.get("largest_change")
            if eff["with_range"] != eff["range_levels"] or eff["with_quality"] != eff["quality"] or (lc and abs(lc["pct"]) >= 5):
                changed.append(eff["bead"])
            if eff["with_range"] != eff["range_levels"]:
                range_words.append(f"{_names(panel, [eff['bead']])} from {_rng_words(eff['with_range'])} to {_rng_words(eff['range_levels'])}")
        lcs = [(eff["bead"], eff["largest_change"]) for k, eff in sorted(mine.items()) if eff.get("largest_change")]
        big = max(lcs, key=lambda t: (abs(t[1]["pct"]), t[0])) if lcs else None
        n = len(beads)
        what = "out of order in the dilution series" if info["kind"] == "order" else "out of line with the other standards"
        detail = (f"Standard well {w} (C{e.get('level')}) reads {what} for {n} analyte{'s' if n > 1 else ''} ({_names(panel, sorted(beads))}); "
                  f"for example, {beads[sorted(beads)[0]]}. It stays in the curves until you decide. ")
        if no_range_with != no_range_without:
            detail += (f"With {w} in the fit, {no_range_with} of {n_curves} analyte{'s' if n_curves != 1 else ''} "
                       f"ha{'ve' if no_range_with != 1 else 's'} no quantifiable range; without it, "
                       + ("every analyte has one. " if no_range_without == 0 else f"{no_range_without} ha{'ve' if no_range_without != 1 else 's'} none. "))
        elif good_with != good_without:
            detail += (f"With {w} in the fit, {good_with} of {n_curves} curve{'s are' if n_curves != 1 else ' is'} well determined; without it, "
                       + (f"{'all ' if n_curves > 1 else ''}{n_curves} {'are' if n_curves != 1 else 'is'}. " if good_without == n_curves else f"{good_without} are. "))
        if changed:
            detail += f"Leaving it out changes the curve or the range of {_names(panel, changed)}"
            detail += (" (range of " + "; ".join(range_words[:3]) + ")" if range_words else "") + ". "
        if big:
            detail += (f"Sample concentrations within the quantifiable range change by at most {abs(big[1]['pct']):.0f}% "
                       f"({_names(panel, [big[0]])}, well {big[1]['well']}). ")
        detail += "A well pipetted with the wrong standard, or exchanged with another well, reads like this."
        iid = f"std-order:{w}"
        it_ = _item(iid, "decide", "curves", f"Standard well {w} reads {'out of order' if info['kind'] == 'order' else 'out of line'}", detail,
                    wells=[w], beads=sorted(beads),
                    actions=[{"label": f"Leave {w} out of every curve", "edit": {"type": "exclude_standard", "well": w, "bead": "all",
                                                                                 "reason": f"reads {what}"}},
                             _resolve_action(iid, "Keep it in the curves")])
        it_["evidence"] = info["evidence"]
        it_["effect"] = {"no_range_with": no_range_with, "no_range_without": no_range_without, "curves": n_curves,
                         "good_with": good_with, "good_without": good_without, "changed": changed,
                         "largest_change": big[1] if big else None, "largest_change_bead": big[0] if big else None}
        out.append(it_)
    # replicate standards that disagree beyond what the plate's replicates show, where it matters for the range
    min_beads = int(s["signal"]["min_beads"])
    by_level: dict[tuple, list] = {}
    for k, o, it in ok_curves:
        groups = {}
        for q in o["points"]:
            r = ctx["signals"].get((q["well"], o["bead"]))
            if q["level"] > 0 and r and r["n_used"] >= min_beads and r["signal"] and r["signal"] > 0 and q["well"] not in pend:
                groups.setdefault(q["level"], []).append((q["well"], r["signal"]))
        spreads = [math.log10(max(v for _w, v in g) / min(v for _w, v in g)) for g in groups.values() if len(g) >= 2]
        if len(spreads) < 3:
            continue
        med = float(np.median(spreads))
        mad = 1.4826 * float(np.median(np.abs(np.array(spreads) - med)))
        lim_ = max(math.log10(1.5), med + 4 * max(mad, 0.01))
        rl = it.get("range_levels")
        for lv, g in groups.items():
            if len(g) < 2:
                continue
            spread = math.log10(max(v for _w, v in g) / min(v for _w, v in g))
            level = next((x for x in o["levels"] if x["level"] == lv), None)
            matters = level is not None and (not level["passes"]) and (rl is None or rl[0] - 1 <= lv <= rl[1] + 1)
            if spread > lim_ and matters:
                by_level.setdefault((lv, tuple(sorted(w_ for w_, _v in g))), []).append((o["bead"], 10 ** spread))
    for (lv, ws), lst in sorted(by_level.items()):
        fold = max(f for _b, f in lst)
        out.append(_item(f"std-rep:{'-'.join(ws)}", "look", "curves", f"Replicate standards of C{lv} disagree",
                         f"The wells {_wl(ws)} of standard C{lv} read up to {fold:.1f}-fold apart for {_names(panel, [b for b, _f in lst])}, "
                         "more than the replicates of this plate usually differ, and the level fails its recovery. One of the wells may be "
                         "pipetted wrongly; compare them with the neighbouring levels.", wells=list(ws), beads=[b for b, _f in lst],
                         evidence=[lv, list(ws), [_coarse(f, "fold") for _b, f in lst], _fh(ctx["gating"], list(ws))]))
    # plate turned or mirrored, judged on the standards directly
    def inversions(wmap):
        n_inv = n_pairs = 0
        for key, o, it in ok_curves:
            pts = []
            for w_, e_ in wmap.items():
                if e_.get("type") not in ("standard", "blank") or e_.get("set", "1") != o["set"]:
                    continue
                r = ctx["signals"].get((w_, o["bead"]))
                if r and r["signal"] and r["signal"] > 0:
                    pts.append((int(e_.get("level") or 0), r["signal"]))
            # judged on the data alone: pairs above twice the lowest standard signal, where the order is not noise
            floor = 2.0 * min((v for _l, v in pts), default=0.0)
            pts = [(l_, v) for l_, v in pts if v > floor]
            for i in range(len(pts)):
                for j in range(len(pts)):
                    if pts[i][0] < pts[j][0]:
                        n_pairs += 1
                        if pts[i][1] > 1.2 * pts[j][1]:
                            n_inv += 1
        return n_inv, n_pairs

    base, base_pairs = inversions(s["wells"])
    if base >= 4:
        best = None
        for kind, words in _plate.TRANSFORMS.items():
            moved = _plate.remap(s["wells"], kind)
            n_inv, n_pairs = inversions(moved)
            if n_pairs < 0.8 * base_pairs:  # the remapped standards must land on measured wells
                continue
            if best is None or n_inv < best[1]:
                best = (kind, n_inv, words, moved)
        if best and best[1] <= 0.25 * base:
            kind, n_inv, words, moved = best
            edit_wells = {w_: (moved.get(w_) if moved.get(w_) else None) for w_ in sorted(set(s["wells"]) | set(moved), key=_plate.WELLS.index)}
            out.append(_item("plate:orientation", "decide", "curves", "The plate map may be turned or mirrored",
                             f"As labelled, pairs of standard wells read in the wrong order {base} times. With {words} they do so "
                             f"{n_inv} times. Check how the plate was placed in the reader and how the standards were labelled; apply the "
                             "remapping only if you are sure.",
                             actions=[{"label": f"Remap the plate: {words}", "edit": {"type": "set_wells", "wells": edit_wells}}],
                             evidence=[kind, base, n_inv]))
    return out


def _std_cols(wells):
    cols = sorted({_plate.well_index(w)[1] for w, e in wells.items() if e.get("type") in ("standard", "blank")})
    return (cols[0], cols[1]) if len(cols) == 2 else None


def _result_items(s, ctx, an) -> list[dict]:
    out = []
    panel = s["panel"]
    q = s["quant"]
    summary = ctx["summary"]
    samples = {x["key"]: x for x in ctx["samples"]}
    # replicate disagreement
    rep: dict[str, list[str]] = {}
    for (k, b), r in summary.items():
        if r.get("signal_cv") is not None and _curves.whole_percent(r["signal_cv"]) > float(q["replicate_cv"]) \
                and r["status"] in ("quantifiable", "detected, below LLOQ"):
            rep.setdefault(k, []).append(b)
    contra: dict[str, list[str]] = {}
    for (k, b), r in summary.items():
        if r.get("conflict") and r.get("n", 0) >= 2:
            contra.setdefault(k, []).append(b)
    for k, bs in contra.items():
        ws = samples[k]["wells"]
        out.append(_item(f"rep-conflict:{k}", "look", "results", f"Replicates of {_sample_label(samples[k])} contradict each other",
                         f"For {_names(panel, bs)} the replicate wells {_wl(ws)} cannot be combined: {summary[(k, bs[0])]['note']}. No combined "
                         "value is given; look at the wells.", wells=ws, beads=bs, evidence=[k, sorted(bs), _fh(ctx["gating"], ws)]))
    for k, bs in rep.items():
        ws = samples[k]["wells"]
        cvs = [summary[(k, b)]["signal_cv"] for b in bs]
        out.append(_item(f"rep:{k}", "look", "results", f"Replicates of {_sample_label(samples[k])} disagree",
                         f"The signals of the replicate wells {_wl(ws)} differ by a coefficient of variation of up to {_curves.whole_percent(max(cvs)):.0f}% for {_names(panel, bs)} "
                         f"(limit {q['replicate_cv']:g}%). Look at the wells for a gating or pipetting problem before using the mean.",
                         wells=ws, beads=bs, evidence=[k, sorted(bs), _coarse(max(cvs) / 100.0, "fold"), _fh(ctx["gating"], ws)]))
    # dilutions
    fold = float(q["dilution_fold"])
    dis: dict[tuple, list] = {}
    rising: dict[tuple, list] = {}
    for d in ctx["dilutions"]:
        if d.get("disagree"):
            dis.setdefault((d["name"], d["group"], d.get("matrix", "")), []).append((d["bead"], d["max_fold"]))
        pts = d["points"]
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                a_, b_ = pts[i], pts[j]
                ka, kb = d["keys"][i], d["keys"][j]
                sa, sb = summary.get((ka, d["bead"])), summary.get((kb, d["bead"]))
                if not sa or not sb:
                    continue
                cw = ctx["curves"].get(sa.get("curve") or "", (None, {}))[1]
                blank = cw.get("p")[0] if cw.get("p") is not None else None
                sig_a = _mean_signal(ctx, samples[ka]["wells"], d["bead"])
                sig_b = _mean_signal(ctx, samples[kb]["wells"], d["bead"])
                if sig_a and sig_b and blank and sig_b > 1.5 * sig_a and sig_b > 2 * blank and b_["dilution"] > a_["dilution"]:
                    rising.setdefault((d["name"], d["group"], d.get("matrix", "")), []).append(d["bead"])
    eff = ctx.get("dilution_effect")
    if eff:
        ws = sorted({w for x in samples.values() for w in x["wells"]}, key=_plate.WELLS.index)
        out.append(_dilution_plate_item(eff, ws))
        dis, rising = {}, {}
    for (name, group, matrix), lst in dis.items():
        key = f"{name}|{group}" + (f"|{matrix}" if matrix else "")
        ws = [w for k, x in samples.items() if x["name"] == name and x["group"] == group and x.get("matrix", "") == matrix for w in x["wells"]]
        lab = _sample_label({"name": name, "group": group, "matrix": matrix})
        out.append(_item(f"dil:{key}", "look", "results", f"Dilutions of {lab} disagree",
                         f"After correction for dilution, the dilutions of {lab} that lie inside the quantifiable range differ up to "
                         f"{max(f for _b, f in lst):.1f}-fold for {_names(panel, [b for b, _f in lst])}. Interference by the sample matrix or "
                         "an error in the dilution factor can cause this; no combined value is given.", wells=ws, beads=[b for b, _f in lst],
                         evidence=[key, sorted(b for b, _f in lst), _coarse(max(f for _b, f in lst), "fold"), _fh(ctx["gating"], ws)]))
    for (name, group, matrix), bs in rising.items():
        key = f"{name}|{group}" + (f"|{matrix}" if matrix else "")
        ws = [w for k, x in samples.items() if x["name"] == name and x["group"] == group and x.get("matrix", "") == matrix for w in x["wells"]]
        lab = _sample_label({"name": name, "group": group, "matrix": matrix})
        out.append(_item(f"dil-order:{key}", "look", "results", f"{lab}: the higher dilution reads a higher signal",
                         f"For {_names(panel, sorted(set(bs)))} the more diluted wells of {lab} read a clearly higher signal than the less "
                         "diluted ones. The usual causes are interference by the sample matrix at low dilution, antigen excess at very high "
                         "concentrations (the hook effect), or exchanged wells.", wells=ws, beads=sorted(set(bs)),
                         evidence=[key, sorted(set(bs)), _fh(ctx["gating"], ws)]))
    # most samples above the curve (not while the curve waits for a decision on a standard well)
    for key, (o, it) in ctx["curves"].items():
        if o.get("waits_for"):
            continue
        rows = [r for (w, b), r in ctx["conc"].items() if b == o["bead"] and r.get("curve") == key and s["wells"][w]["type"] == "sample"
                and r["status"] != "not reportable"]
        if len(rows) >= 4:
            above = sum(1 for r in rows if r["status"] == "above ULOQ")
            if above > 0.5 * len(rows):
                out.append(_item(f"above:{key}", "look", "results", f"Most samples read above the curve of {_names(panel, [o['bead']])}",
                                 f"{above} of {len(rows)} sample wells read above the upper limit of quantification. Repeat them at a higher dilution "
                                 "(see the suggested dilutions).", beads=[o["bead"]], evidence=[key, _coarse(above / len(rows), "share")]))
    # results that depend on the curve model
    unit = panel.get("unit", "")
    for key, md in sorted((ctx.get("model_dependence") or {}).items()):
        smp = md["samples"]
        words = {"4PL": "four-parameter", "5PL": "five-parameter"}

        def other(x):
            if x["other_value"] is None:
                return f"lies beyond the {words[x['other_model']]} curve"
            return f"{_quant.fmt(x['other_value'])} {unit}".strip() + f" with the {words[x['other_model']]} curve"
        ex = "; ".join(f"{_sample_label(samples[x['key']])} in well {x['wells'][0]} reads {_quant.fmt(x['value'])} {unit}".rstrip()
                       + f" with the {words[x['model']]} curve and {other(x)}" for x in smp[:4])
        n = len(smp)
        mwells = sorted({w for x in smp for w in x["wells"]}, key=_plate.WELLS.index)
        it = _item(f"model:{key}:{'-'.join(mwells)}", "look", "results", f"{_names(panel, [md['bead']])}: results that depend on the curve model",
                   f"For {_names(panel, [md['bead']])} {n} well{'s' if n > 1 else ''} inside the quantifiable range read{'' if n > 1 else 's'} more than 1.5-fold "
                   f"apart with the two curve models: {ex}" + (f"; and {n - 4} more" if n > 4 else "") + ". Such results lie where "
                   "the curve flattens and are not determined by the standards; measure these samples at a higher dilution.",
                   wells=sorted({w for x in smp for w in x["wells"]}, key=_plate.WELLS.index), beads=[md["bead"]],
                   evidence=[key, mwells, sorted(x["key"] for x in smp), _fh(ctx["gating"], mwells),
                             [_coarse(x["value"]) for x in smp], [_coarse(x["other_value"]) for x in smp]])
        it["samples"] = [dict(x) for x in smp]
        out.append(it)
    # controls
    for (w, b), r in ctx["conc"].items():
        if r.get("expected") and r.get("bound") is not None and r["status"] in ("below LOD", "above ULOQ"):
            # A detection limit can exclude the entire target interval
            # without providing a measured concentration or recovery.
            tol = s["wells"][w].get("tolerance") or float(q["control_tolerance"])
            bound = r["bound"] * r["dilution"]
            below = r["status"] == "below LOD"
            if (bound < r["expected"]*(1-tol/100) if below else bound > r["expected"]*(1+tol/100)):
                out.append(_item(f"control:{w}:{b}", "look", "results",
                                 f"Control {w} for {_names(panel, [b])} is outside the expected range",
                                 f"The control reads {r['status']}. Its adjusted limit of {bound:g} {r['expected_unit']} "
                                 f"excludes the target range of {r['expected']:g} {r['expected_unit']} ±{tol:g}%. "
                                 "Hold results for this analyte until the cause is known.",
                                 wells=[w], beads=[b], evidence=[w, b, bound, r["expected"], tol, _fh(ctx["gating"], [w])]))
        if r.get("expected") and r.get("recovery") is not None:
            tol = s["wells"][w].get("tolerance") or float(q["control_tolerance"])
            if abs(r["recovery"] - 100) > tol:
                out.append(_item(f"control:{w}:{b}", "look", "results", f"Control {w}: {_names(panel, [b])} recovered {r['recovery']:.0f}%",
                                 f"The control in well {w} reads {r['recovery']:.0f}% of its expected value for {_names(panel, [b])} "
                                 f"(tolerance ±{tol:g}%). Results of this run for this analyte should be held until the cause is known.",
                                 wells=[w], beads=[b], evidence=[w, b, int(round(r["recovery"] / 10.0)), _fh(ctx["gating"], [w])]))
    # wells whose calibration set has no curve
    nc = sorted({w for (w, b), r in ctx["conc"].items() if r.get("no_curve")}, key=_plate.WELLS.index)
    if nc:
        out.append(_item("results:no-set", "decide", "results", "Wells without standards of their calibration set",
                         f"Well{'s' if len(nc) > 1 else ''} {_wl(nc)} belong to a calibration set that has no standard wells, so no concentration "
                         "can be read. Assign them to the set of the standards they were measured with.", wells=nc))
    return out


def _standards_rise(ctx) -> bool:
    """Whether the median signal of the standards rises from level to level for every analyte with a curve."""
    for key, (o, it) in ctx.get("curves", {}).items():
        by = {}
        for q in o["points"]:
            if q["used"] and q["signal"]:
                by.setdefault(q["level"], []).append(q["signal"])
        meds = [float(np.median(by[lv])) for lv in sorted(by)]
        if any(b <= a for a, b in zip(meds, meds[1:])):
            return False
    return True


def _dilution_plate_item(eff: dict, ws: list[str]) -> dict:
    """The plate-wide dependence of the adjusted concentrations on the dilution, with the samples that go against it."""
    def lab(x):
        return (f"{x['name']} ({x['group']})" if x["group"] else x["name"]) if x["name"] else "an unnamed sample"

    def wells(lst):
        return f"well{'s' if len(lst) > 1 else ''} {', '.join(lst)}"

    word = eff["direction"]
    rs, ra = eff["range_sample"], eff["range_analyte"]
    text = (f"In {eff['n']} of {eff['of']} samples with at least two dilutions inside the quantifiable range, the higher dilution gives "
            f"{word} adjusted concentrations than the lower dilution: {rs[0]:.1f} to {rs[1]:.1f} times per sample (the median over its "
            f"analytes) and {ra[0]:.1f} to {ra[1]:.1f} times per analyte, counting only values inside the quantifiable range.")
    for x in eff["exceptions"]:
        lo, hi = f"1:{x['lo_dilution']:g}", f"1:{x['hi_dilution']:g}"
        if x["cause"] == "exchanged":
            text += (f" {lab(x)[:1].upper() + lab(x)[1:]} does not follow this pattern: before correction for dilution its {hi} {wells(x['hi_wells'])} "
                     f"read higher signals than its {lo} {wells(x['lo_wells'])} for {x['n_higher']} of {x['n_compared']} analytes (median "
                     f"{x['signal_fold']:.1f} times), so these wells were probably exchanged.")
        else:
            inw = f"differ {x['inwell_fold']:.1f}-fold" if x.get("inwell_fold") else "differ"
            text += (f" {lab(x)[:1].upper() + lab(x)[1:]} goes the other way (adjusted concentrations {x['ratio']:.2f} times at the higher "
                     f"dilution): its in-well concentrations {inw} between {lo} ({', '.join(x['lo_wells'])}) and {hi} "
                     f"({', '.join(x['hi_wells'])}), where the plate map gives a {x['nominal']:g}-fold dilution, so a dilution in the plate "
                     "map is probably wrong.")
    nj = eff.get("not_judged") or []
    if nj:
        text += (f" {len(nj)} further sample{'s' if len(nj) > 1 else ''} ({', '.join(nj[:4])}{' and more' if len(nj) > 4 else ''}) "
                 f"{'have' if len(nj) > 1 else 'has'} fewer than two dilutions inside the quantifiable range and {'are' if len(nj) > 1 else 'is'} not counted.")
    text += (" Concentrations that depend on the dilution in the same way across the plate usually come from interference by the sample "
             "matrix at the low dilution, from antigen excess, or from signals near the upper plateau of the curves. No combined value is "
             "given; report each dilution separately, or repeat with a matrix-matched standard series.")
    return _item("dil:plate", "look", "results", "Dilutions disagree throughout the plate", text, wells=ws,
                 evidence=[eff["direction"], eff["n"], eff["of"], sorted((x["name"], x["group"], x["cause"]) for x in eff["exceptions"]),
                           _coarse(rs[0], "fold"), _coarse(rs[1], "fold"), _coarse(ra[1], "fold")])


def _dilutions_in_use(s: dict) -> str:
    """The dilution factors of the sample and control wells with the number of wells, in one sentence."""
    from collections import Counter

    ws = [e for e in s["wells"].values() if e.get("type") in ("sample", "control")]
    if not ws:
        return ""
    c = Counter(float(e.get("dilution") or 1.0) for e in ws)
    if set(c) == {1.0}:
        return f"All {len(ws)} sample well{'s are' if len(ws) != 1 else ' is'} undiluted (factor 1)."
    parts = [("undiluted" if d == 1.0 else f"1:{d:g}") + f" in {n} well{'s' if n != 1 else ''}" for d, n in sorted(c.items())]
    return "Dilution factors in use: " + ", ".join(parts) + "."


def _sample_label(x: dict) -> str:
    """A sample for reading: its name, then its group and dilution in brackets ("Donor 07 (LPS, 1:2)"); an unnamed
    sample is named by its wells."""
    name = x.get("name") or ("unnamed sample in " + ", ".join(x.get("wells", [])) if x.get("wells") else "an unnamed sample")
    extra = [str(x[k]) for k in ("group", "matrix") if x.get(k)]
    d = x.get("dilution")
    if d and float(d) != 1.0:
        extra.append(f"1:{float(d):g}")
    return f"{name} ({', '.join(extra)})" if extra else name


def _mean_signal(ctx, wells, bead):
    v = [ctx["signals"][(w, bead)]["signal"] for w in wells if (w, bead) in ctx["signals"] and ctx["signals"][(w, bead)]["signal"]]
    return float(np.mean(v)) if v else None


# --------------------------------------------------------------------------------------------------
def _render(pieces, panel) -> str:
    out = []
    for p in pieces:
        if isinstance(p, str):
            out.append(p)
        elif "well" in p:
            out.append(p["well"])
        elif "bead" in p:
            out.append(_names(panel, [p["bead"]]) if panel else p["bead"])
        elif "stage" in p:
            out.append(p.get("label", p["stage"]))
    return "".join(out)


def _refs_list(kind, values, panel, limit=4):
    """Pieces naming wells or analytes as references, joined in plain English."""
    values = list(values)
    shown = values[:limit]
    out = []
    for i, v in enumerate(shown):
        if i:
            out.append(" and " if i == len(shown) - 1 and len(values) <= limit else ", ")
        out.append({kind: v})
    if len(values) > limit:
        out.append(f" and {len(values) - limit} more")
    return out


def _lead(it: dict) -> str:
    """The title of an item and the first sentence of its detail, without saying the same thing twice."""
    first = it["detail"].split(". ")[0].rstrip(".") + "."
    return first if first.lower().startswith(it["title"].lower()) else it["title"] + ". " + first


def guidance(s: dict, ctx: dict, an: dict) -> dict:
    """One or two sentences per step: what was found and what to do next.

    Each step's guidance is {"pieces": [...], "action": {...} or None, "plain": text}. A piece is plain text or a
    reference to a well ({"well": "D2"}), an analyte ({"bead": "A8"}) or a step ({"stage": "curves"}), so that the
    interface never has to guess whether "B4" names a well or a bead. The action, if any, is {label, edit} or {label, view}.
    """
    items = [i for i in an["review"] if not i.get("resolved")]
    by = lambda st, sev=None: [i for i in items if i["stage"] == st and (sev is None or i["severity"] == sev)]
    panel = s.get("panel")
    g: dict[str, dict] = {}

    def put(stage, pieces, action=None):
        g[stage] = {"pieces": pieces, "action": action, "plain": _render(pieces, panel)}

    n_files = sum(1 for f in s["source"].get("files", []) if f.get("well"))
    n_std = sum(1 for e in s["wells"].values() if e.get("type") == "standard")
    n_smp = sum(1 for e in s["wells"].values() if e.get("type") in ("sample", "control"))
    bad = list(s["source"].get("unreadable", []))
    if not s["source"].get("files"):
        # nothing to analyse: the guidance speaks of the files, not of the panel
        text = (f"None of the {len(bad)} files could be read ({', '.join(bad[:4])}{' and more' if len(bad) > 4 else ''}); see the items "
                "of this step for the reason. Open a folder with FCS or event CSV files." if bad else
                "No event files were found. Open a folder with FCS or event CSV files.")
        put("plate", [text])
        for k in ("gates", "signals", "curves", "results"):
            put(k, ["This step starts once event files can be read."])
        return g
    files = an.get("files") or {}
    pend = _panels.pending_names(panel)
    if not _panels.usable(panel):
        # what the files show, then what is needed next (the files tell the number of sizes and analytes, not the codes)
        refused = next((e for e in s.get("source", {}).get("errors", []) if str(e).startswith("The panel file ")), None)
        put("plate", [f"{n_files} wells were read. " + (f"{str(refused).rstrip('.')}. " if refused else "")
                      + (f"{files['text'].rstrip('.')}. " if files.get("text") and files.get("clusters") else "")
                      + _next_without_panel(files, panel)],
            {"label": "Enter the bead code" if pend else "Choose the panel", "view": {"stage": "plate", "panel": True}})
    elif _panels.needs_series(panel):
        put("plate", ["Enter the missing standard levels or dilution step in Panel before fitting curves."],
            {"label": "Complete the series", "view": {"stage": "plate", "panel": True}})
    elif not n_std:
        put("plate", [f"{n_files} wells were read with the panel {panel['name']}. Assign the standard wells, or apply a preset layout, to fit the curves."],
            {"label": "Assign standards", "view": {"stage": "plate"}})
    else:
        d = by("plate", "decide")
        if d:
            put("plate", [f"{n_files} wells were read: {n_std} standard wells and {n_smp} sample wells. ", _lead(d[0])], {"label": "Show", "view": {"stage": "plate", "item": d[0]["id"]}})
        elif by("plate", "look"):
            lk = by("plate", "look")[0]
            put("plate", [f"{n_files} wells were read: {n_std} standard wells and {n_smp} sample wells. ", _lead(lk)], {"label": "Show", "view": {"stage": "plate", "item": lk["id"]}})
        elif not panel.get("top_confirmed"):
            put("plate", [f"{n_files} wells were read: {n_std} standard wells and {n_smp} sample wells, with the panel {panel['name']}. "
                          "Check the top standard concentrations against the certificate of the kit and confirm them."],
                {"label": "Confirm top concentrations", "view": {"stage": "plate", "panel": True}})
        else:
            put("plate", [f"{n_files} wells were read: {n_std} standard wells and {n_smp} sample wells, with the panel {panel['name']}. "
                          "The plate map is complete; continue with the ", {"stage": "gates", "label": "gates"}, "."],
                {"label": "Go to the gates", "view": {"stage": "gates"}})
    if pend and _panels.usable(panel) and "plate" in g and "plate:pending" not in str(g["plate"].get("action")):
        g["plate"]["pieces"] = list(g["plate"]["pieces"]) + [f" The bead code of {_join(pend)} is still missing; enter it to include "
                                                             + ("this analyte." if len(pend) == 1 else "these analytes.")]
        g["plate"]["plain"] = _render(g["plate"]["pieces"], panel)
    # a safeguard for the reader: the dilution factors in use, always
    dil_text = _dilutions_in_use(s)
    if panel and panel.get("standards") and not _panels.needs_series(panel):
        st_ = panel["standards"]
        series = (f"1:{float(st_['step']):g}" if st_.get("step") else "concentrations listed per level")
        dil_text = (dil_text + " " if dil_text else "") + f"Standards: {int(st_['levels'])} levels, {series}."
    if dil_text and "plate" in g:
        g["plate"]["pieces"] = list(g["plate"]["pieces"]) + [" " + dil_text]
        g["plate"]["plain"] = _render(g["plate"]["pieces"], panel)
    if not ctx.get("ready"):
        for k in ("gates", "signals", "curves", "results"):
            put(k, ["This step starts once the channels and the panel are set."])
        return g
    classes = list(_panels.classes(panel))
    gating = ctx["gating"]
    follow = sum(1 for w, x in gating.items() if on_clusters(x))
    d = by("gates", "decide")
    ws = sorted({w for i in d for w in i["wells"]}, key=_plate.WELLS.index)
    if ws:
        put("gates", [f"The ovals follow the bead clusters in {follow} of {len(gating)} wells. Well{'s' if len(ws) > 1 else ''} "]
            + _refs_list("well", ws, panel) + [f" need{'s' if len(ws) == 1 else ''} your decision: fit the oval to the cluster, or keep it."],
            {"label": f"Open {ws[0]}", "view": {"stage": "gates", "well": ws[0]}})
    elif d:
        put("gates", [d[0]["title"] + ". " + d[0]["detail"].split(". ")[0] + "."], {"label": "Show", "view": {"stage": "gates", "item": d[0]["id"]}})
    else:
        put("gates", [(f"Both ovals sit on their clusters in {follow} of {len(gating)} wells and every bead identity has its band. "
                       if len(classes) > 1 else f"The oval sits on the bead cluster in {follow} of {len(gating)} wells. ")
                      + "Scan the contact sheet once, then continue with the ", {"stage": "signals", "label": "signals"}, "."],
            {"label": "Go to the signals", "view": {"stage": "signals"}})
    old = next((i for i in items if i["id"] == OUTDATED_ID), None)
    if old and "gates" in g:
        # the guidance of the gates begins with gates that an earlier version placed
        rest = [] if g["gates"]["plain"].startswith(OUTDATED_TITLE) else [" "] + list(g["gates"]["pieces"])
        put("gates", [OUTDATED_TITLE + ". Every result is computed with these gates until they are placed again with the current method; "
                      "ovals drawn by hand are kept."] + rest, {"label": "Place the gates again", "edit": old["actions"][0]["edit"]})
    sig_items = by("signals")
    if sig_items:
        first = sig_items[0]
        fw = first["wells"][0] if first["wells"] else None
        # the action opens the well of the first item, which the sentence names first
        ws = ([fw] if fw else []) + sorted({w for i in sig_items for w in i["wells"][:1]} - {fw}, key=_plate.WELLS.index)
        lead = ([f"The first, in well ", {"well": fw}, ": "] if fw else ["The first: "])
        put("signals", lead + [first["title"].split(": ", 1)[-1].lower() + ". "]
            + ([f"{len(sig_items) - 1} more observation{'s' if len(sig_items) > 2 else ''} on the signals, in well{'s' if len(ws) > 2 else ''} "]
               + _refs_list("well", ws[1:], panel) + [". "] if len(ws) > 1 else [])
            + ["Look at the reporter distributions of " + ("this well." if len(ws) == 1 else "these wells.")],
            {"label": f"Open {fw}", "view": {"stage": "signals", "well": fw}} if fw else None)
    else:
        min_b = int(s["signal"]["min_beads"])
        short = sorted({w for (w, b), r in ctx["signals"].items() if r["n_used"] < min_b and s["wells"].get(w, {}).get("type") not in (None, "empty")},
                       key=_plate.WELLS.index)
        rising = _standards_rise(ctx)
        text = ("Every well has enough beads and a single reporter population. " if not short else
                f"{len(short)} well{'s have' if len(short) > 1 else ' has'} too few beads for some analytes; see the gates. ")
        if rising:
            text += "The standards rise level by level; continue with the "
        else:
            text += "Look at the standards on the curves: they do not rise level by level for every analyte. Continue with the "
        put("signals", [text, {"stage": "curves", "label": "curves"}, "."], {"label": "Go to the curves", "view": {"stage": "curves"}})
    curves = an["curves"]
    good = sum(1 for c in curves.values() if c["quality"] == "good")
    pend = [i for i in items if i["id"].startswith("std-order:")]
    if pend:
        i0_ = pend[0]
        w = i0_["wells"][0]
        eff = i0_.get("effect") or {}
        pieces = ["Decide first on standard well ", {"well": w}, f": it reads {i0_['title'].split(' reads ', 1)[-1]}. "]
        nc = eff.get("curves", 0)
        if eff.get("no_range_with", 0) != eff.get("no_range_without", 0):
            pieces.append(f"With it in the fit, {eff['no_range_with']} of {nc} analyte{'s' if nc != 1 else ''} "
                          f"ha{'ve' if eff['no_range_with'] != 1 else 's'} no quantifiable range; without it, "
                          + ("every analyte has one." if eff["no_range_without"] == 0 else f"{eff['no_range_without']} ha{'ve' if eff['no_range_without'] != 1 else 's'} none."))
        elif eff.get("good_with", 0) != eff.get("good_without", 0):
            pieces.append(f"With it in the fit, {eff['good_with']} of {nc} curve{'s' if nc != 1 else ''} {'are' if eff['good_with'] != 1 else 'is'} "
                          "well determined; without it, " + (("the curve is." if nc == 1 else f"all {nc} are.") if eff["good_without"] == nc
                                                             else f"{eff['good_without']} {'are' if eff['good_without'] != 1 else 'is'}."))
        elif eff.get("largest_change"):
            pieces += ["Leaving it out changes sample concentrations by at most ", f"{abs(eff['largest_change']['pct']):.0f}% (",
                       {"bead": eff["largest_change_bead"]}, ")."]
        if len(pend) > 1:
            pieces.append(f" {len(pend) - 1} more standard well{'s await' if len(pend) > 2 else ' awaits'} a decision.")
        put("curves", pieces, {"label": f"Compare with and without {w}", "view": {"stage": "curves", "well": w, "compare": True}})
    else:
        chk = [c for c in curves.values() if c["quality"] in ("check", "none")]
        if chk:
            put("curves", [f"{good} of {len(curves)} curve{'s' if len(curves) != 1 else ''} {'are' if good != 1 else 'is'} well determined. Check "] + _refs_list("bead", [c["bead"] for c in chk], panel)
                + [": " + chk[0]["message"].split(": ", 1)[-1].split(". ")[0].rstrip(".") + "."],
                {"label": "Open the curve", "view": {"stage": "curves", "bead": chk[0]["bead"]}})
        else:
            put("curves", [("The curve is well determined" if len(curves) == 1 else f"All {len(curves)} curves are well determined")
                           + ". Continue with the ", {"stage": "results", "label": "results"}, "."],
                {"label": "Go to the results", "view": {"stage": "results"}})
    def breakdown(statuses: list[str], what: str) -> str:
        order = [("quantifiable", "quantifiable"), ("detected, below LLOQ", "detected below the lower limit of quantification"),
                 ("below LOD", "below the limit of detection"), ("above ULOQ", "above the upper limit"),
                 ("limits unavailable", "without limits"), ("not reportable", "not reportable"),
                 ("identity uncertain", "with uncertain identity")]
        parts = [f"{statuses.count(k)} {words}" for k, words in order if statuses.count(k)]
        return f"Of {len(statuses)} {what}, " + (", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]) + "."

    conc = an["concentrations"]
    cols = conc["columns"]
    st = [dict(zip(cols, r))["status"] for r in conc["rows"] if s["wells"].get(dict(zip(cols, r))["well"], {}).get("type") == "sample"]
    if st:
        sample_keys = {x["key"] for x in ctx.get("samples", []) if x["type"] == "sample"}
        scols = an["summary"]["columns"]
        sm = [dict(zip(scols, r))["status"] for r in an["summary"]["rows"] if dict(zip(scols, r))["key"] in sample_keys]
        txt = breakdown(st, "sample results in single wells") + (" " + breakdown(sm, "replicate means") if sm else "")
        sug = [d_ for d_ in an["dilutions"] if d_.get("suggested_dilution")]
        if pend:
            txt += " These numbers change with the decision on the pending standard well."
        elif sug:
            txt += f" {len(sug)} sample–analyte pair{'s have' if len(sug) != 1 else ' has'} no dilution inside the range; repeat at the suggested dilution."
        else:
            txt += " Export the results when the open items are resolved."
        put("results", [txt], {"label": "Export", "view": {"stage": "results", "export": True}} if not pend and not sug else None)
    else:
        put("results", ["No sample wells are assigned yet."])
    return g
