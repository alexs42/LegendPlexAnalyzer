"""Provenance and selection of prepared values. No model fields are trusted here."""
from __future__ import annotations

import json
from copy import deepcopy

from . import chat as CH
from . import evidence as E


def values(entry):
    """Independently editable values, including the targets of a grouped well edit.

    A preset is one choice. Bead size, membership and the end of an explicit
    series follow the code and top. Existing panel fields are not proposals.
    """
    form = entry["form"]
    if form == "standards":
        return {"preset": entry["values"]["preset"]}
    fields = CH.proposed_values(entry["edits"])
    if form != "panel":
        return fields
    before = entry["against"]
    return {k: v for k, v in fields.items()
            if k != "panel:beads" and not k.endswith(":size") and before.get(k) != v
            and not ("documents" in entry and v in ("", None) and before.get(k) in ("", None))
            and (k != "panel:top_confirmed" or v or before.get(k))}


def _prior_key(key, old, new):
    """A pending analyte may acquire a code without acquiring a new top."""
    if not key.startswith("bead:"):
        return key
    bead, field = key[5:].rsplit(":", 1)
    name = new.get(f"bead:{bead}:analyte")
    if name:
        for k, value in old.items():
            if k.endswith(":analyte") and CH.fold(value) == CH.fold(name):
                return k.rsplit(":", 1)[0] + ":" + field
    return key


def badge(key):
    if key == "preset":
        return key
    place = CH._place(key)
    return (place["bead"] + "." if "bead" in place else "") + place["field"]


def identity(entry, key, value):
    """Immutable field and value, independent of the displayed entry and its source badges."""
    if key == "preset":
        value = [value, entry["levels"]]
    if key.startswith("bead:"):
        bead, field = key[5:].rsplit(":", 1)
        panel = entry["edits"][0]["panel"]
        row = next(b for b in panel["beads"] if (b.get("id") or b["analyte"]) == bead)
        # A pending analyte can acquire or lose its code. A unit conversion
        # changes the displayed number, never the source of the concentration.
        key = f"bead:{row['analyte']}:{field}"
        if field in ("top", "concentrations") and value is not None:
            factor = E.UNIT_FACTORS[E.unit_key(panel["unit"])]
            value = [x * factor for x in (value if isinstance(value, list) else [value])]
    # Engine validation can normalise an integer input to an equal float.
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return key, json.dumps(value, sort_keys=True)


def readings(message, state, previous=(), candidates=None, question=None, analysis=None):
    """Check candidates against one operator message, never history or the model's badges.

    Waiting entries supply targets (e.g. 'both wells') and panel units, but
    cannot supply evidence. Do not inherit their origins or read the UI draft.
    """
    context = [dict(e, origins={}) for e in previous]
    field = None
    if question:
        reply = CH.question_reply(question, message, state["session"], context)
        if not reply:
            return set()
        message, candidate = reply
        candidates = [candidate]
        field = question["field"]
    src = CH.Sources([message], analysis or {}, state, pending=context, answering=bool(question))
    rows, _ = CH.check_entries(candidates or CH.complete_forms([], src), src)
    read = set()
    for row in rows:
        origins = row["origins"]
        for key, value in values(row).items():
            origin = origins.get(badge(key))
            if question and key != "preset" and CH._place(key)["field"] != ("name" if field == "sample" else field):
                continue
            # The application expands an explicit choice of labels, a kit or
            # a new panel into its file values and defaults only on that choice.
            if (origin == "you said" or
                    (row["form"] == "labels" and "label" in src.latest) or
                    (origin == "from the library" and src.named) or
                    (origin == "from the files" and key.endswith(":id") and
                     origins.get(key[5:-3] + ".analyte") == "you said") or
                    (row["form"] == "panel" and origin == "usual value" and "you said" in origins.values()) or
                    (row["form"] == "panel" and (value is None or key == "panel:top_confirmed" and not value)) or
                    (key.endswith(":concentrations") and origins.get(badge(key).rsplit(".", 1)[0] + ".top") == "you said")):
                read.add(identity(row, key, value))
    if not question and src.dilutions:
        # Also record explicitly named dilutions when no form was proposed.
        # Here a bare ratio must not expand to all the waiting wells.
        named = CH._dilution_statements(src, {}) if context else src.dilutions
        for well, fact in named.items():
            if well and fact[0] is not None:
                read.add(identity(None, f"well:{well}:dilution", fact[0]))
    return read


def source_of(conv, fact):
    record = conv.get("readings", {}).get(fact) or conv.get("form_inputs", {}).get(fact)
    if record and conv["messages"].get(record[0]) == record[1]:
        return record[0]


def stamp(entry, conv):
    """No default source. Even a first proposal must have a matching reading."""
    fields = values(entry)
    if not fields:
        return None
    sources = {k: source_of(conv, identity(entry, k, v)) for k, v in fields.items()}
    if None in sources.values():
        if entry["form"] == "panel":
            return None
        sources = {k: n for k, n in sources.items() if n is not None}
        if not sources:
            return None
    # A later question can prepare an earlier value afresh. Preserve the
    # page and the need to inspect a picture across changes to the bundle.
    if conv.get("document_readings"):
        for k, n in sources.items():
            page = conv["document_readings"].get((identity(entry, k, fields[k]), n))
            if page:
                entry.setdefault("documents", {})[k] = page
                entry["origins"][badge(k)] = "from the document"
                entry["check"] = "please check"
    entry["sources"] = sources
    entry["source_message"] = min(sources.values())
    return subset(entry, sources.keys()) if len(sources) != len(fields) else entry


def record_form(conv, original, corrected):
    """Only an explicit operator patch may change the value tied to a displayed field.
    The patch retains the proposal's age for Keep. It is not a new chat reading.
    """
    if corrected is original:
        return
    if corrected["form"] == "standards":
        conv.setdefault("edited_layouts", {})[corrected["id"]] = deepcopy(corrected["edits"][0]["wells"])
    before = values(original)
    for key, value in values(corrected).items():
        fact = identity(corrected, key, value)
        if key not in before or identity(original, key, before[key]) != fact:
            n = corrected["sources"][key]
            conv.setdefault("form_inputs", {})[fact] = (n, conv["messages"][n])


def verify(entry, conv, grants=None, state=None):
    """Check the actual values about to be written. A UI decision flag is not a Keep."""
    kinds = {"standards": "set_wells", "labels": "set_wells", "wells": "set_wells",
             "panel": "set_panel", "channels": "set_channels", "session": "set_meta"}
    edits = entry.get("edits") or []
    if len(edits) != 1 or edits[0].get("type") != kinds[entry["form"]]:
        raise ValueError("The prepared edit changed. Review the entries again.")
    edit = edits[0]
    if edit["type"] == "set_wells" and (edit.keys() != {"type", "wells"} or
                                        any(not row for row in edit["wells"].values())):
        raise ValueError("The prepared well assignments changed. Review the entries again.")
    if entry["form"] == "panel":
        if state is not None:
            entry = dict(entry, against=CH.current_values(edits, state["session"]))
        panel = edit["panel"]
        if edit.keys() != {"type", "panel"} or CH.panel_members(panel) != CH.panel_members(entry["values"]):
            raise ValueError("The prepared panel changed. Review the entries again.")
        for row in panel["beads"]:
            code = row.get("id") or ""
            saved = entry["against"].get(f"bead:{code or row['analyte']}:size")
            if (row.get("size") or code[:1]) != (saved or code[:1]):
                raise ValueError("The prepared bead size changed. Review the entries again.")
    if entry["form"] == "standards":
        # A preset is one decision, but only its own (possibly narrowed)
        # well assignments may pass under that decision.
        from ..engine import plate
        layout = (conv.get("edited_layouts", {}).get(entry["id"]) or
                  plate.preset_wells(entry["values"]["preset"], entry["levels"]))
        if any(w not in layout or not row.items() <= layout[w].items()
               for w, row in entry["edits"][0]["wells"].items()):
            raise ValueError("The prepared layout changed. Review the entries again.")
    if entry.get("decided") and entry["form"] != "panel":
        raise ValueError("Only dependent panel fields can have deferred decisions.")
    sources = entry.get("sources") or {}
    if not sources or any(type(n) is not int for n in sources.values()) or entry.get("source_message") != min(sources.values()):
        raise ValueError("Review the source messages of the prepared values.")
    for key, value in values(entry).items():
        fact = identity(entry, key, value)
        source = source_of(conv, fact)
        if (source is None or source != sources.get(key) or
                source not in conv["messages"] or source > conv["current"]):
            raise ValueError("The source of a prepared value changed. Review the entries again.")
        if (grants is not None and source != conv["current"]
                and (entry["id"], fact, source, conv["current"], state["rev"]) not in grants):
            raise ValueError("An earlier value needs its own Keep decision.")


def earlier(entry, current):
    return {k for k in values(entry) if entry["sources"].get(k) != current} - set(entry.get("decided", ()))


def listing(entries, conv, *, latest=False):
    """The same value identities are used to render, check and apply a decision."""
    items = []
    for e in entries:
        old = earlier(e, conv.get("current"))
        for k, v in values(e).items():
            if (k in old) == latest or k in e.get("decided", ()):
                continue
            n = e["sources"][k]
            item = dict(CH._place(k), entry=e["id"], key=k, value=v, source_message=n,
                        before=e["against"].get(k), id=e["id"] + "/" + k)
            if k in e.get("documents", {}):
                item["document"] = e["documents"][k]
            if k == "preset":
                item.update(form="standards", field="preset", wells=e["edits"][0]["wells"])
            if k.endswith((":top", ":concentrations")):
                item["unit"] = e["values"]["unit"]
            items.append(item)
    return items


def subset(e, keys):
    """Slice a well, channel or session edit. Never use a display summary as an edit."""
    if not keys:
        return None
    if keys == values(e).keys():
        return e
    ed = e["edits"][0]
    if e["form"] in ("wells", "labels"):
        rows = {}
        for w, row in ed["wells"].items():
            part = {k: v for k, v in row.items() if f"well:{w}:{k}" in keys}
            if part:
                rows[w] = part
        if e["form"] == "labels":
            display = CH.label_values(rows)
        else:
            display = {"wells": list(rows)}
            for k in CH.WELL_FIELDS:
                vals = [row.get(k) for row in rows.values() if k in row]
                if vals:
                    display[k] = vals[0] if all(v == vals[0] for v in vals) else None
        edit = dict(type="set_wells", wells=rows)
    else:
        assert e["form"] in ("channels", "session")
        display = {k.split(":", 1)[1]: v for k, v in values(e).items() if k in keys}
        edit = dict(display, type=ed["type"])
    if "documents" in e:
        e = dict(e, documents={k: d for k, d in e["documents"].items() if k in keys})
    return dict(e, edits=[edit], values=display, sources={k: e["sources"][k] for k in keys},
                source_message=min(e["sources"][k] for k in keys),
                against={k: e["against"].get(k) for k in keys})


def panel_without(entry, excluded, session):
    """Revert excluded panel fields to their saved values, never a waiting draft.

    Return None if the remaining fields need an identity or unit that has
    not been accepted yet. In that case the single panel edit must wait.
    """
    e = deepcopy(entry)
    panel = e["edits"][0]["panel"]
    saved = session.get("panel") or {}
    rows = {r.get("id") or r["analyte"]: r for r in
            (saved.get("beads") or []) + (saved.get("pending") or [])}
    offered = {r.get("id") or r["analyte"]: r for r in panel["beads"]}
    for key in excluded:
        if key.startswith("panel:"):
            field = key[6:]
            obj, base = panel, saved
            if field in ("levels", "step"):
                obj, base = panel["standards"], saved.get("standards") or {}
        else:
            bead, field = key[5:].rsplit(":", 1)
            obj, base = offered[bead], rows.get(bead, {})
        if field in base:
            obj[field] = deepcopy(base[field])
        else:
            obj.pop(field, None)
        if field == "top" and obj.get("concentrations"):
            if base.get("top") is None:
                obj.pop("concentrations")
            else:
                obj["concentrations"][-1] = base["top"]
        if field == "id" and not obj.get("id"):
            obj.pop("size", None)
    if "unit" not in panel or not all(
            k in panel["standards"] for k in ("step", "levels")):
        return None
    if any(not r.get("analyte") for r in panel["beads"]) or not CH.engine_accepts(e["edits"]):
        return None
    if "panel:unit" in excluded and any(k.endswith(":top") for k in values(entry).keys() - excluded):
        return None
    if any(k.endswith((":top", ":concentrations", ":id", ":analyte")) for k in excluded):
        panel["top_confirmed"] = False
    e["values"] = {**panel["standards"], "name": panel.get("name", ""), "unit": panel["unit"],
                   "top_confirmed": panel.get("top_confirmed", False),
                   "beads": [{k: r.get(k) for k in ("id", "analyte", "top", "concentrations")
                              if k != "concentrations" or k in r} for r in panel["beads"]]}
    # Removing a code moves the analyte and its top to the pending list.
    # Carry their original message numbers and any individual decisions.
    old = CH.proposed_values(entry["edits"])
    new = CH.proposed_values(e["edits"])
    previous = {k: _prior_key(k, old, new) for k in values(e)}
    e["sources"] = {k: entry["sources"].get(prev, entry["source_message"]) for k, prev in previous.items()}
    e["source_message"] = min(e["sources"].values(), default=entry["source_message"])
    if "documents" in entry:
        e["documents"] = {k: entry["documents"][prev] for k, prev in previous.items() if prev in entry["documents"]}
    e["decided"] = [k for k, prev in previous.items() if prev in entry.get("decided", ())]
    return e
