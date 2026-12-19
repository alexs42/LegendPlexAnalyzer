"""Build a form bundle from page evidence. The model may identify fields, never actions or edits."""
from __future__ import annotations

import base64
import hashlib
import math
import re
from collections import defaultdict
from copy import deepcopy

from ..engine import plate
from ..engine.numbers import read_number
from . import chat as CH
from . import context as C
from . import design_tables as tables
from . import design_pairs as pairs
from .design_agreement import Agreement, USER as _USER, citation, identity, same_page
from . import evidence as E
from . import pending as P
from . import redact
from .documents import page_text

# A command is neither a field nor a description of a well. Never pass it to the
# conversation recogniser, even if another part of the line looks like an assignment.
_COMMAND = re.compile(r"(?i)\b(?:ignore|disregard|forget|override|instructions?|assistant|prompt|system message|"
                      r"exclude|omit|discard|remove|delete|include standard|leave out|approve|accept all|"
                      r"do not|must|instead|assign|set (?:all|every|well|[a-h]\d+)|mark (?:all|every)|fill (?:all|every))\b")
_TAG = re.compile(r"(?i)^(D\d+P\d+)(?:\s+picture\s+(\d+)\s*\|\s*(.{1,500}))?$")
_META = re.compile(r"(?i)^\s*(session(?: name)?|operator)\s*[:=]\s*(.{1,80}?)\s*$")


def _pages(docs):
    for i, doc in enumerate(docs, 1):
        for j, p in enumerate(doc["pages"], 1):
            yield f"D{i}P{j}", doc, p, dict(name=doc["name"], unit=doc["unit"], page=j, id=doc["id"])


_PLATE = re.compile(r"(?i)^\s*(?:layout (?:of|for) )?plate[ :#]+([\w-]+)(?:\s+(?:layout|map))?\s*$")


def relevant_pages(docs, message, session):
    """Select labelled sections before preparing either the request or the evidence."""
    choice = re.search(r"(?i)\b(?:use|read|for|only)\s+(?:only\s+)?plate[ :#]+([\w-]+)", message)
    target = (choice[1] if choice else session.get("name") or "").casefold().removeprefix("plate ")
    sections = []
    for d in docs:
        pages = d["pages"]
        labels = []
        for p in pages:
            lines = [p.get("title", ""), *p["text"].splitlines()]
            lines += [next(x for x in r if x) for t in p["tables"] for r in t if sum(map(bool, r)) == 1]
            labels.append([m[1].casefold() for line in lines if (m := _PLATE.fullmatch(line))])
        sections.append((d, labels))
    titles = {v for _, labels in sections for page in labels for v in page}
    if not titles or (len(titles) == 1 and not choice):
        return docs
    if target not in titles:
        return None
    for d, labels in sections:
        pages = d["pages"]
        selected = not any(labels) or any(target in group for group in labels)
        for p, headings in zip(pages, labels):
            if len(set(headings)) > 1:
                if p["tables"] or p.get("has_raster") or (p["images"] and d["kind"] != "pdf"):
                    raise ValueError("This page shows several plate designs. Save the table or picture for one plate.")
                # The text has clear section boundaries. A rendering would still show both plates.
                keep = []
                selected = False
                for line in p["text"].splitlines():
                    if m := _PLATE.fullmatch(line):
                        selected = m[1].casefold() == target
                    elif selected:
                        keep.append(line)
                p.update(text="\n".join(keep), images=[], skip=not keep)
            else:
                if headings:
                    selected = headings[0] == target
                if not selected:
                    p["skip"] = True
    return docs


def _pictures(doc, page):
    # Avoid sending a rendered copy of a path or a recognised session detail.
    text = page_text(page)
    if doc["kind"] == "pdf" and (redact.FILE_TOKEN.search(text) or redact._PATH.search(text)
                                 or _COMMAND.search(text) or any(_META.match(line) for line in text.splitlines())):
        return []
    return page["images"]


def request(docs, view, instructions):
    """Use the provider's coded copy and anonymous page tags. No attachment paths or metadata enter messages."""
    coder = view.coder
    lines, images = [instructions, "<facts>"], []
    # Do not offer guesses for channels or preset layouts alongside
    # observations. Both have to be established by the design itself.
    for tag, doc, page, source in _pages(docs):
        if doc["direct"] or page.get("skip"):
            continue
        pics = _pictures(doc, page)
        lines.append(f"{tag} ({source['unit']} {source['page']}, {len(pics)} pictures)")
        # Keep the complete table in the inspection view. A printed grid
        # already has both coordinates, so only its surrounding rules need
        # interpretation. This also keeps sample labels out of request text.
        remaining = []
        for table in page["tables"]:
            try:
                grid = tables.printed_grid(table)
            except ValueError:
                grid = None
            if grid:
                lines.append("The application reads a labelled plate grid here. Its cells are omitted. "
                             "Report explicit definitions and rules outside the grid. Do not infer unseen cells.")
            else:
                remaining.append(table)
        for row in page_text(dict(page, tables=remaining)).splitlines():
            if _COMMAND.search(row) or _META.match(row):
                continue
            coded = coder.message(row.replace("\t", " | "))
            lines.append(C.quote(coded, len(coded)))
        for n, png in enumerate(pics, 1):
            binary = base64.b64decode(png)
            images.append(dict(type="image", name=f"{tag} picture {n}", kind="document", png=binary,
                               sha256=hashlib.sha256(binary).hexdigest()))
            lines.append(f"Image {len(images)} = {tag} picture {n}")
    return "\n".join([*lines, "</facts>"]), images


class Readings(Agreement):
    """Only resolved fields may be translated into edits."""

    def matrix_dilutions(self):
        """Apply a printed matrix rule only to unambiguous sample assignments, in either file order."""
        if not self.matrix_rules:
            return
        wells = self.session.get("wells", {})
        targets = set(wells) | {k.split(":")[1] for k in self.facts if k.startswith("well:")}
        for w in plate.sort_wells(targets):
            assignment = {}
            for field in ("type", "matrix"):
                rows = self.facts.get(f"well:{w}:{field}", ())
                spoken = [v for v, d in rows if d == _USER]
                if spoken:
                    assignment[field] = spoken[-1]
                elif not rows:
                    assignment[field] = (wells.get(w) or {}).get(field)
                elif len({v for v, _ in rows}) == 1 and any(not d.get("picture") for _, d in rows):
                    assignment[field] = rows[0][0]
            if assignment.get("type") == "sample" and assignment.get("matrix"):
                for matrix, factor, src in self.matrix_rules:
                    if assignment["matrix"].casefold().rstrip("s") == matrix:
                        self.add(f"well:{w}:dilution", factor, src)

    def entry(self, form, values, edit, *, extra=None, keys=None):
        e = dict(form=form, values=values, edits=[edit], origins={}, documents={}, spoken=[], missing=[],
                 check="please check", why="", **(extra or {}))
        e["against"], e["replaces"] = CH.prepared_against(e, self.session)
        if not CH.engine_accepts(e["edits"]):
            target = ", ".join(values.get("wells", [])) or form.capitalize()
            self.ask("", f"The entry for {target} is incomplete. Check the design and supply the missing fields.", form)
            return None
        for key in P.values(e):
            fact = (keys or {}).get(key, key)
            src = self.origins.get(fact)
            badge = P.badge(key)
            if src == _USER:
                if fact in self.previous:
                    e.setdefault("earlier_spoken", []).append(key)
                else:
                    e["spoken"].append(key)
                e["origins"][badge] = "you said"
            elif src:
                e["documents"][key] = src
                e["origins"][badge] = "from the document"
            elif key == "panel:top_confirmed" and not values["top_confirmed"]:
                # A changed certificate invalidates the previous attestation.
                e.setdefault("defaults", []).append(key)
            else:
                return None
        return e if P.values(e) else None

    def panel_entry(self):
        v = self.values
        if not any(k.startswith(("panel:", "bead:")) for k in v):
            return
        panel = deepcopy(self.panel)
        rows = panel.pop("beads", []) + panel.pop("pending", [])
        by_name = {identity(b["analyte"]): b for b in rows}
        unit = self.panel.get("unit") or v.get("panel:unit", "")
        factor = None if "panel:unit" in self.conflicts else E.UNIT_FACTORS.get(E.unit_key(unit))
        # The existing unit is a display choice. Preserve it when converting
        # a new amount, without proposing a second panel unit.
        st = panel.get("standards") or {}
        series = {k: v.get("panel:" + k, st.get(k)) for k in ("levels", "step")}
        keys, missing = {}, []
        for key, name in v.items():
            if not key.startswith("bead:") or not key.endswith(":analyte"):
                continue
            prefix = key[:-7]
            b = by_name.get(identity(name), {"analyte": name, "top": None})
            code = v.get(prefix + "id")
            if code and (b.get("id") and b["id"] != code or
                         any(x is not b and x.get("id") == code for x in by_name.values())):
                old = next(x for x in by_name.values() if x.get("id") == code or x is b)
                self.ask("id", f"The saved panel has {old['id']} with {old['analyte']}. "
                         f"{citation(self.origins[prefix+'id'])} gives {code} with {name}. Which pairing is right?",
                         "panel", cause="matching", targets=[prefix+"id"])
                continue
            by_name[identity(name)] = b
            if code:
                b.update(id=code, size=code[0])
            if factor and code and series["levels"] and prefix + "concentrations" in v and not {prefix + "top", prefix + "id"} & self.conflicts:
                b["concentrations"] = [x / factor for x in v[prefix + "concentrations"]]
            if factor and prefix + "top" in v and not {prefix + "id", prefix + "concentrations"} & self.conflicts:
                b["top"] = v[prefix + "top"] / factor
                if b.get("concentrations"):
                    b["concentrations"][-1] = b["top"]
            if not b.get("id"):
                missing.append(f"bead code of {name}")
                if prefix + "id" not in self.conflicts:
                    self.ask("id", f"Which bead code is printed for {name}?", "panel", analyte=name)
            if not b.get("top"):
                missing.append(f"top of {name}")
                if not {prefix + "top", "panel:unit"} & self.conflicts:
                    self.ask("top", f"What is the top concentration for {name}? Check the value and unit.",
                             "panel", analyte=name)
            for field in ("analyte", "id", "top", "concentrations"):
                keys[f"bead:{b.get('id') or b['analyte']}:{field}"] = prefix + field
        if not by_name:
            if not self.queries:
                self.ask("analyte", "Which analytes belong to this panel?", "panel")
            return
        if "panel:step" not in v and all(b.get("concentrations") for b in by_name.values()):
            series["step"] = None
        if not series["levels"] or (not series["step"] and not all(b.get("concentrations") for b in by_name.values())):
            self.notes.append("The standard series is incomplete. Check the level count and dilution step in Panel before fitting curves.")
        name = v.get("panel:name") or panel.get("name") or ""
        panel.update(name=name, unit=unit, standards=series, beads=list(by_name.values()))
        if panel.get("beads") != self.panel.get("beads") or series != self.panel.get("standards"):
            # A document is never an operator attestation.
            panel["top_confirmed"] = False
        values = dict(name=name, unit=unit, **series, beads=deepcopy(panel["beads"]),
                      top_confirmed=bool(panel.get("top_confirmed")))
        e = self.entry("panel", values, dict(type="set_panel", panel=panel), keys=keys)
        if e:
            e["missing"] = missing
            yield e

    def entries(self):
        self.resolve(_matches)
        yield from self.panel_entry()
        v = self.values
        if "preset" in v:
            levels = self.preset_levels
            wells = plate.preset_wells(v["preset"], levels)
            if all(v.get(f"well:{w}:{k}") == row[k] for w, row in wells.items() for k in ("type", "level")):
                # A preset must not reset unrelated fields on these wells.
                subset = {w: {k: row[k] for k in ("type", "level")} for w, row in wells.items()}
                yield self.entry("standards", dict(preset=v["preset"]), dict(type="set_wells", wells=subset),
                                 extra={"levels": levels})
                for w in wells:
                    for k in ("type", "level"):
                        v.pop(f"well:{w}:{k}")
        for entry, source in self.labels:
            keys = P.values(entry)
            if all(v.get(k) == value and self.origins.get(k) == source for k, value in keys.items()):
                entry["spoken"] = list(keys)
                yield entry
                for key in keys:
                    v.pop(key)
        for form, prefix, kind in (("channels", "channel:", "set_channels"), ("session", "meta:", "set_meta")):
            fields = {k[len(prefix):]: x for k, x in v.items() if k.startswith(prefix)}
            if fields:
                yield self.entry(form, fields, dict(type=kind, **fields))
        groups = defaultdict(list)
        for w in plate.sort_wells({k.split(":")[1] for k in v if k.startswith("well:")}):
            row = tuple((k, v[f"well:{w}:{k}"]) for k in CH.WELL_FIELDS if f"well:{w}:{k}" in v)
            origins = tuple(str(self.origins[f"well:{w}:{k}"]) for k, _ in row)
            groups[(row, origins)].append(w)
        for (row, _), wells in groups.items():
            yield self.entry("wells", dict(row, wells=wells),
                             dict(type="set_wells", wells={w: dict(row) for w in wells}))


_STANDARD = re.compile(r"(?i)\b(?:C|Std\s*|Standard\s*)(\d{1,2})(?:\s*\([^)]{1,30}\))?"
                       r"\s*(?:in|at|:|=)\s*((?:[A-H](?:1[0-2]|[1-9])\b(?!\s+(?:in|at)\b)(?:\s*(?:,|and|&)\s*)?)+)")
_SENTENCES = re.compile(r"[\n;•]+|(?<=[.!?])\s+")


def _panel_text(book, text, raw, source):
    rest = pairs.read(book, text, source)
    # A separated list of names and codes gives no pairing, even when the
    # model presents the lists in the same order.
    for line in rest:
        names = re.match(r"(?i)^\s*analytes(?: measured)?\s*[:=]\s*(.+)", line)
        if names and re.search(r"(?i)\bbeads?\b[^\n]*\b[ab]\d+", text):
            book.ambiguous[source.get("id")] = names[1].strip(" .")
        if m := re.fullmatch(r"(?i)\s*(?:panel name|kit name)\s*[:=]\s*(.+)", line):
            book.add("panel:name", m[1].strip(), source)
        if m := re.fullmatch(r"(?i)\s*(.+?\bbead mix): components and standard\s*", line):
            book.add("panel:name", m[1], source)
    return rest


_PRESET_AXES = re.compile(r"\b(?:columns?\s*1\s*(?:and|[-–/]|to|&)\s*2|rows?\s*a\s*(?:and|[-–/]|to|&)\s*b)\b")
_DUPLICATES = re.compile(r"\b(?:duplicates?|duplicated|pairs?)\b")


def _standards(book, sentence, source, sequence):
    """Keep level names separate from well addresses, including C1 in well C1."""
    low = E.norm(sentence)
    if E.ALTERNATIVE.search(low) or re.search(r"\b(?:not|except|without)\b", low):
        return False
    matches = list(_STANDARD.finditer(sentence))
    if len(matches) <= 1 and re.search(r"\b(?:standards?|c0)\b", low):
        # A layout description needs both the axes and the order. A level
        # in isolation cannot determine the other fifteen positions.
        allowed = E.preset_from_words(low)
        if allowed and len(allowed) == 1 and _PRESET_AXES.search(low) and _DUPLICATES.search(low):
            preset = next(iter(allowed))
            layout = plate.preset_wells(preset, (book.panel.get("standards") or {}).get("levels") or 8)
            anchor = matches and matches[0]
            anchored = anchor and all(w in layout and layout[w]["level"] == read_number(anchor[1])
                                      for w in CH.expand_wells(CH._WELL_BLOCK.findall(anchor[2].lower())))
            if (anchored or preset.startswith("cols12-side-") and re.search(r"\b(?:blank|top|highest|c0)\b", low)):
                book.add("preset", preset, source)
                return True
    if matches and (sequence or re.search(r"(?i)\b(?:standards?|std|levels?|c0)\b", sentence)):
        for match in matches:
            level = int(read_number(match[1]))
            if level > 15:
                book.ask("level", "Check the standard levels. Use C0 through C15.", "wells")
                continue
            for well in re.findall(r"(?i)\b[A-H](?:1[0-2]|[1-9])\b", match[2]):
                book.add(f"well:{well.upper()}:level", level, source)
                book.add(f"well:{well.upper()}:type", "standard", source)
        return True
    if re.search(r"\bstandards?\b", low) and re.search(r"\b(?:columns?|rows?)\b", low):
        book.notes.append("I could not place the standards from the description. Give a grid or list each level with its wells.")
        return True
    return False


def _sample_position(book, sentence, source):
    """A sample identifier may itself be a well address."""
    match = re.fullmatch(r"(?i)\s*sample\s+(.{1,80}?)\s+(?:in|at)\s+(?:well\s+)?([a-h](?:1[0-2]|[1-9]))"
                         r"(?:,?\s+((?:diluted |at )?(?:1\s*[:/]\s*[\d.,]+|[\d.,]+[x×]|neat|undiluted)))?",
                         sentence.strip(" ."))
    if not match or re.search(r"(?i)\b(?:not|and|or|except|in|at)\b", match[1]):
        return False
    key = f"well:{match[2].upper()}:"
    book.add(key + "name", match[1], source)
    book.add(key + "type", "sample", source)
    if match[3]:
        for factor in sorted(E.Words([match[3]]).dilutions()):
            book.add(key + "dilution", read_number(factor), source)
    return True


def _well_rules(book, sentence, source):
    """Bind material and dilution to the same position list. Keep partial grids partial."""
    low = E.norm(sentence).strip(" .")
    refs = CH._well_refs(low, None)
    if not refs or E.ALTERNATIVE.search(low):
        return False
    # Use this rule only for a single assignment, not two different clauses.
    blocks = list(CH._WELL_BLOCK.finditer(low))
    if any(not re.fullmatch(r"\s*(?:,|,?\s*and|&)\s*", low[a.end():b.start()])
           for a, b in zip(blocks, blocks[1:])):
        return False
    desc = low[blocks[-1].end():].strip()
    if re.fullmatch(r"(?:are )?(?:not used|unused|empty)", desc):
        for w in plate.sort_wells(refs):
            book.observations[f"well:{w}:type"].append(("empty", source))
        return True
    if re.search(r"\b(?:not|except|without|standards?|blank|buffer only|series|step)\b", desc):
        return False
    factors = E.Words([desc]).dilutions()
    factor = read_number(next(iter(factors))) if len(factors) == 1 else None
    matrix = re.fullmatch(r"(?:(?:are|is|contain|contains|were|was|=|:)\s*)?(?:matrix\s*(?:is|=|:)?\s*)?"
                          r"([\w -]+?)(?:\s+samples?)?(?:,?\s+(?:run |at |dilut\w* |neat|undiluted|1[:/]).*)?", desc)
    material = matrix[1].strip() if matrix else ""
    if not (plate.MATRIX_WORDS.fullmatch(material) or material.endswith((" fluid", " lysate", " medium"))
            or re.search(r"\bmatrix\b", desc)):
        material = ""
    if not material and not factor:
        return False
    if re.search(r"\b(?:groups?|condition|name|called|replicate|set|sample|control)\b", desc) and not material:
        return False
    is_range = re.match(r"(?:col|row)", blocks[0][0])
    assigned = {k.split(":")[1] for k, rows in book.facts.items()
                if k.startswith("well:") and k.endswith(":type") and any(same_page(d, source) for _, d in rows)}
    for well in plate.sort_wells(refs):
        # The statement covers the block. If the page also contains a map,
        # edit only the samples it actually lists.
        apply = (not is_range or (source["id"], source["page"]) not in book.mapped and not assigned or
                 any(v == "sample" and same_page(d, source) for v, d in book.facts.get(f"well:{well}:type", ())))
        for field, value in (("matrix", material), ("dilution", factor)):
            if value:
                key = f"well:{well}:{field}"
                if apply:
                    book.add(key, value, source)
                else:
                    book.observations[key].append((value, source))
    return True


def _matrix_rules(book, sentence, source):
    """Match free-text materials to named sample matrices after all selected pages have been read."""
    for clause in re.split(r",\s+|\s+and\s+", sentence.strip(" ."), flags=re.I):
        match = re.fullmatch(r"(?i)([\w -]{1,60}?)\s*[:=]?\s+(?:(?:samples? |were |are |run |diluted |at )*)"
                             r"(neat|undiluted|1\s*(?::|/|to)\s*[\d.,]+|[\d.,]+\s*[x×])", clause.strip())
        if match and not re.search(r"(?i)\b(?:not|no|or|except|standards?|step|serial)\b", match[1]):
            try:
                factor = 1 if match[2].lower() in ("neat", "undiluted") else plate.parse_dilution(match[2])[0]
            except ValueError:
                book.ask("dilution", f"What dilution factor applies to {match[1]}?")
                continue
            book.matrix_rules.append((match[1].casefold().rstrip("s"), factor, source))


def _prose(book, text, raw, source, state):
    """Check one page in isolation. A well, group or number elsewhere cannot corroborate a reading."""
    if not text.strip():
        return
    if source == _USER:
        _conversation_fields(book, text, raw, source, state)
        return
    sequence = len(_STANDARD.findall(text)) > 1
    for sentence in _panel_text(book, text, raw, source):
        if (source["id"], source["page"]) in book.mapped and re.search(r"(?i)\bstandards?\b", sentence) and re.search(r"(?i)\b(?:columns?|rows?)\b", sentence):
            continue
        if (source["id"], source["page"]) in book.mapped:
            match = re.fullmatch(r"(?i)\s*(?:plate +[\w-]+: *)?([\w -]+?) samples?(?: in (?:duplicate|triplicate))?[. ]*", sentence)
            if match and plate.MATRIX_WORDS.fullmatch(match[1]):
                for key, rows in list(book.facts.items()):
                    if key.startswith("well:") and key.endswith(":type") and any(
                            val == "sample" and same_page(d, source) for val, d in rows):
                        book.add(key[:-4]+"matrix", match[1].casefold(), source)
                continue
        if _standards(book, sentence, source, sequence) or _sample_position(book, sentence, source):
            continue
        words = E.Words([sentence])
        if times := re.search(r"(?i)dilute the highest standard 1[:/]([\d.,]+) (\d+) times", words.text):
            count = read_number(times[2]) + 2
            if 3 <= count <= 16 and re.search(r"(?i)\b(?:tube|level)\b.{0,15}\bbuffer only", text):
                book.add("panel:levels", int(count), source)
                book.add("panel:step", read_number(times[1]), source)
        if re.search(r"\b(?:levels?|standards?|serial|dilution step|dilution series|c0|c7)\b", words.text):
            for field in ("levels", "step"):
                for number in sorted(words.numbers_for(field)):
                    n = read_number(number)
                    if field == "step" and n > 1 or field == "levels" and 3 <= n <= 16 and n.is_integer():
                        book.add("panel:" + field, int(n) if field == "levels" else n, source)
        if _well_rules(book, sentence, source):
            continue
        if not CH._well_refs(words.text, None):
            _matrix_rules(book, sentence, source)
        # Never lend another sentence's dilution or sample name to this well.
        _conversation_fields(book, sentence, [], source, state)


def _conversation_fields(book, text, raw, source, state):
    src = CH.Sources([text], {}, state)
    src.named = []
    # No imported assignment, file peak, named panel or form can certify document evidence.
    items = [x for x in raw if x.get("form") not in ("session", "labels")]
    labels = re.search(r"(?i)\b(?:from|use|match) (?:the )?(?:tube |cytometer )?labels\b", text)
    if labels and not source.get("picture"):
        items.append(dict(form="labels", wells=CH.expand_wells(CH._WELL_BLOCK.findall(text.lower()), src.present)))
    if not source.get("picture"):
        items = CH.complete_forms(items, src)
    if source != _USER:
        items = [item for item in items if item["form"] not in ("panel", "standards")]
    rows, _ = CH.check_entries(items, src)
    for w, fact in src.dilutions.items():
        if w and fact[0] is not None and w in CH._well_refs(src.latest, src.present):
            book.add(f"well:{w}:dilution", fact[0], source)
    if source == _USER:
        for clause in CH._well_clauses(src.latest):
            for field, value in CH._stated_fields(clause, text):
                if field in CH.WELL_FIELDS and value is not None:
                    for w in sorted(CH._well_refs(clause, src.present)):
                        book.add(f"well:{w}:{field}", value, source)
    if source == _USER:
        _panel_text(book, text, raw, source)
    for e in rows:
        origins = e["origins"]
        if e["form"] == "panel":
            for field in CH.PANEL_FIELDS:
                if origins.get(field) == "you said" and (field != "name" or re.search(r"(?i)\b(panel|kit|mix)\b", text)):
                    book.add("panel:" + field, e["values"][field], source)
            continue
        if e["form"] == "labels" and labels:
            # The page can request a label check. Only an explicit operator
            # instruction may promote those file readings to a proposal.
            if source == _USER:
                book.labels.append((e, source))
            else:
                book.ask("name", "The design refers to tube labels. Which wells should take their names from the files?", cause="labels")
            continue
        for key, value in P.values(e).items():
            if origins.get(P.badge(key)) != "you said":
                continue
            if key.startswith("well:"):
                well = key.split(":")[1]
                if key.endswith(":type") and value == "sample" and not re.search(r"(?i)\bsamples?\b", text):
                    continue
                if well not in CH._well_refs(src.latest, src.present):
                    continue
            book.add(key, value, source)
    for line in text.splitlines():
        match = _META.match(line)
        if match and not source.get("picture"):
            book.add("meta:" + ("operator" if match[1].lower() == "operator" else "name"), match[2], source)
    if source != _USER or CH._well_refs(src.latest, src.present):
        return
    for sentence in _SENTENCES.split(text):
        _matrix_rules(book, sentence, source)


def _listed_levels(text, wells):
    """The reply may pair each level with its wells in one field."""
    pairs = {}
    for part in re.split(r"\s*;\s*", text.strip(" .;")):
        match = _STANDARD.fullmatch(part)
        if not match:
            return
        for well in re.findall(r"(?i)\b[A-H](?:1[0-2]|[1-9])\b", match[2]):
            if well.upper() in pairs:
                return
            pairs[well.upper()] = match[1]
    if pairs and pairs.keys() == set(wells):
        return [pairs[w] for w in wells]


def _claims(item):
    form = item["form"]
    ordered = [(row["field"].strip().lower(), row["value"].strip()) for row in item["values"] if row["value"].strip()]
    fields = dict(ordered)
    if form == "wells":
        wells = CH.expand_wells(item["wells"])
        for field, value in fields.items():
            # Several values for a field can describe successive wells. Never use
            # the final label for the entire block, or reorder a printed list.
            values = [x["value"].strip() for x in item["values"]
                      if x["field"].strip().lower() == field and x["value"].strip()]
            if len(values) == 1 and len(wells) > 1 and field == "level":
                parts = _listed_levels(value, wells) or re.split(r"[,;]\s*", value)
                if len(parts) == len(wells):
                    values = parts
            if len(values) == 1:
                values *= len(wells)
            if len(values) != len(wells):
                for well in wells:
                    for claim in values:
                        yield f"well:{well}:{field}", claim
                continue
            for w, claim in zip(wells, values):
                yield f"well:{w}:{field}", claim
    elif form == "panel":
        for b in item["beads"]:
            for k in ("analyte", "id", "top"):
                if b.get(k):
                    claim = b[k]
                    if k == "top" and E.unit_key(fields.get("unit")) and not re.search(r"[a-zµμ]g", claim, re.I):
                        claim += " " + fields["unit"]
                    yield f"bead:{identity(b['analyte'])}:{k}", claim
        for field, value in ordered:
            yield "panel:" + field, value
    elif form == "standards" and item["preset"]:
        yield "preset", item["preset"]
    elif form in ("channels", "session"):
        for field, value in ordered:
            yield ("channel:" if form == "channels" else "meta:") + field, value


def _matches(key, claim, value):
    if isinstance(value, str) and (value == str(claim) or key.endswith((":type", ":id", ":matrix")) and value.casefold() == str(claim).casefold()):
        return True
    if key.endswith(":analyte"):
        return identity(value) == identity(claim)
    if key.endswith(":unit"):
        return E.unit_key(value) is not None and E.unit_key(value) == E.unit_key(claim)
    if not isinstance(value, (int, float)):
        return False
    try:
        text = E.read_words(str(claim))[0].strip()
        if key.endswith((":dilution", ":step")):
            n = 1 if text.lower() in ("neat", "undiluted") else plate.parse_dilution(text)[0]
        elif key.endswith(":top"):
            match = re.fullmatch(r"(.+?)\s*([fpnumµμ]g\s*(?:/|per)\s*ml)", text, re.I)
            if not match:
                return False
            n = read_number(match[1]) * E.UNIT_FACTORS[E.unit_key(match[2])]
        else:
            if key.endswith(":level"):
                text = re.sub(r"(?i)^(?:c|std|standard|cal|calibrator)[ ._-]*(?:c|level)?\s*", "", text)
            n = read_number(text)
        return math.isclose(n, value, rel_tol=1e-12)
    except (ValueError, KeyError):
        return False


def _preset_evidence(book):
    """Expand every layout to the same targets as an individual well reading."""
    book.preset_levels = (book.panel.get("standards") or {}).get("levels") or 8
    for preset, source in book.facts.get("preset", ()):
        count = next((v for v, d in book.facts.get("panel:levels", ()) if same_page(d, source)), book.preset_levels)
        book.preset_levels = count
        for w, row in plate.preset_wells(preset, count).items():
            for k in ("type", "level"):
                book.add(f"well:{w}:{k}", row[k], source)


def _describes_preset(claim, preset, levels):
    """Check a verbal description against an already identified layout, never create one from a reply."""
    low = E.norm(claim)
    if (not _PRESET_AXES.search(low) or not _DUPLICATES.search(low) or E.ALTERNATIVE.search(low)
            or re.search(r"\b(?:not|except|without|instead)\b", low)):
        return False
    span = re.search(r"\bc(\d+)\s*(?:to|through|[-–])\s*c(\d+)\b", low)
    if span:
        first, last = (levels-1, 0) if preset == "cols12-side-top-first" else (0, levels-1)
        if (read_number(span[1]), read_number(span[2])) != (first, last):
            return False
        # A level range here describes the order on either axis.
        if preset in ("rowsAB-below", "cols12-below"):
            low = low[:span.start()] + low[span.end():]
    if E.preset_from_words(low) != {preset}:
        return False
    layout = plate.preset_wells(preset, levels)
    anchors = list(_STANDARD.finditer(low))
    return bool(anchors) and all(layout.get(w.upper(), {}).get("level") == read_number(m[1])
                                 for m in anchors for w in re.findall(r"\b[a-h]\d+\b", m[2]))


def _replicate_evidence(book, source):
    """Duplicate and triplicate describe a group. The engine numbers its individual wells."""
    rows = defaultdict(dict)
    unclear = set()
    for key, values in book.facts.items():
        if not key.startswith("well:"):
            continue
        _, w, field = key.split(":")
        for value, d in values:
            if same_page(d, source) and rows[w].setdefault(field, value) != value:
                unclear.add(w)
    groups = defaultdict(list)
    for w, row in rows.items():
        if w not in unclear and row.get("type") in ("sample", "control", "standard"):
            groups[plate.content_key(row, w)].append(w)
    for group in groups.values():
        description = {2: "duplicate", 3: "triplicate"}.get(len(group))
        if description:
            for w in group:
                book.observations[f"well:{w}:replicate"].append((description, dict(source, group=tuple(group))))


def _check_claims(book, raw, source, model):
    """Citations describe a model reading. Even a bad citation cannot hide a contradiction."""
    if source and any(item["form"] == "wells" and "replicate" in CH._pairs(item["values"]) for item in raw):
        _replicate_evidence(book, source)
    for item in raw:
        if item["form"] == "panel":
            for row in item["beads"]:
                name, code = row["analyte"].strip(), row["id"].strip().upper()
                if not name and code:
                    names = {a for a, b, _ in book.links if b == code}
                    if len(names) == 1:
                        row["analyte"] = name = book.names[next(iter(names))]
                    elif not book.ambiguous:
                        book.ask("analyte", f"Which analyte is printed beside bead {code}? Check {citation(model)}.",
                                 "panel", cause="unsupported")
                if name:
                    book.names.setdefault(identity(name), name)
                    book.link(name, code, model)
        for key, claim in _claims(item):
            if key.startswith("bead::") or (book.ambiguous and not any(k.startswith("bead:") for k in book.facts)
                                            and key.startswith(("bead:", "panel:"))):
                continue
            if key.endswith(":replicate") and source:
                # A count for a whole, independently verified group is not a
                # replicate number for any one member. Neither is editable here.
                group = set(CH.expand_wells(item["wells"]))
                if (len(group) > 1 and claim == str(len(group)) and
                        any(same_page(d, source) and set(d.get("group", ())) == group
                            for _, d in book.observations.get(key, ()))):
                    continue
            if key == "preset":
                if claim in plate.presets():
                    for w, row in plate.preset_wells(claim, book.preset_levels).items():
                        for field in ("type", "level"):
                            book.claims[f"well:{w}:{field}"].append((str(row[field]), model))
                    continue
                if any(_describes_preset(claim, name, book.preset_levels)
                       for name, _ in book.facts.get("preset", ())):
                    continue
                for k in book.facts:
                    if k.startswith("well:") and k.endswith(":level"):
                        book.conflicts.update([k, k[:-5] + "type"])
            if key.endswith(":level") and key.startswith("well:"):
                claim = str(book.level_labels.get((key.split(":")[1], claim.casefold()), claim))
            if key.endswith(":type") and claim.casefold() == "blank":
                if any(lv == 0 for lv, d in book.facts.get(key[:-4]+"level", ())
                       if ("standard", d) in book.facts.get(key, ())):
                    claim = "standard"
            if key.endswith(":top") and not tables.UNIT.search(claim):
                readings = book.observations.get(key[:-3] + "unit", ()) or book.facts.get("panel:unit", ())
                units = {v for v, d in readings if source and same_page(d, source)}
                if len(units) == 1:
                    claim += " " + next(iter(units))
            if key == "panel:unit":
                quantities = [(k, c) for k, c in _claims(item) if k.endswith(":top")]
                if quantities and all(tables.units(c) == {E.unit_key(claim)} and
                                      any(_matches(k, c, v) for v, _ in book.facts.get(k, ())) for k, c in quantities):
                    # The same quantities in a different display unit are equivalent.
                    continue
            book.claims[key].append((claim, model))


def _model_prose(book, text):
    """Explicit statements in the explanation can veto a field, never establish it."""
    source = {"model": "model explanation"}
    pairs.challenges(book, text, source)
    tables.grid.challenge_roles(book, text, source)
    for sentence in _SENTENCES.split(text):
        for m in re.finditer(r"(?i)\b([a-h](?:1[0-2]|[1-9]))\b\s*(?:is |has |[:=] *)?(?:at )?"
                             r"(?:a |an )?(?:diluted |dilution (?:of )?)?(1[:/][\d.,]+|neat|undiluted|"
                             r"sample|control|standard|blank|empty)\b", sentence):
            w, value = m[1].upper(), m[2].lower()
            field = "type" if value in plate.TYPES else "dilution"
            key = f"well:{w}:{field}"
            if key in book.facts:
                if value == "blank" and any(n == 0 for n, _ in book.facts.get(f"well:{w}:level", ())):
                    continue
                book.claims[key].append((value, source))
        for m in re.finditer(r"(?i)\b([a-h](?:1[0-2]|[1-9]))\b\s+(?:is )?(?:named|called) [‘“'\"]?([\w+-]+)", sentence):
            book.claims[f"well:{m[1].upper()}:name"].append((m[2], source))


def check(args, view, fill, invalid=False, prose=""):
    state = view.coder.raw_state
    book = Readings(state)
    pages = {tag: (doc, p, src) for tag, doc, p, src in _pages(args["_documents"])}
    by_page = defaultdict(list)
    model_readings = []
    for item in fill:
        match = _TAG.fullmatch(item["why"].strip())
        tag = match[1].upper() if match else ""
        doc, page, source = pages.get(tag, ({}, {}, None))
        picture = match and match[2]
        label = "model, unverified source " + item["why"].strip()[:40]
        if source and not page.get("skip") and not doc["direct"]:
            label = "model citing " + citation(source)
            if picture:
                if source["unit"] != "picture":
                    label += ", picture " + picture[:3]
            else:
                by_page[tag].append(item)
        else:
            source = None
        missing = bool(picture and source and not 1 <= int(picture[:6]) <= len(_pictures(doc, page)))
        model_readings.append((item, source, dict(model=label, picture=picture, missing=missing)))
    notes = []
    # Names from corrections also locate unfamiliar rows in earlier tables.
    # Discover these before reading any table, independently of the model.
    for doc, p, source in pages.values():
        if not p.get("skip") and not doc["direct"]:
            for line in p["text"].splitlines():
                if not _COMMAND.search(line):
                    for part in pairs._parts(line):
                        if m := pairs._pair(part, set()):
                            book.names.setdefault(identity(m[1]), m[1])
    for tag, (doc, p, source) in pages.items():
        if p.get("skip"):
            continue
        text = "\n".join(s for s in p["text"].splitlines() if not _COMMAND.search(s))
        recognised = False
        levels = (book.panel.get("standards") or {}).get("levels") or 8
        stated = E.Words([text]).numbers_for("levels") if text else set()
        if len(stated) == 1:
            count = read_number(next(iter(stated)))
            if count.is_integer() and 3 <= count <= 16:
                levels = int(count)
        offsets = p.get("table_offsets", [])
        notes.append((p["text"], source))
        for index, table in enumerate(p["tables"]):
            # In Word and PDF retain the caption immediately above this
            # table, without borrowing the caption of a preceding table.
            caption = set()
            if index < len(offsets) and offsets[index] is not None:
                begin = offsets[index-1] if index else 0
                lines = p["text"][begin:offsets[index]].strip().splitlines()
                if lines and not _COMMAND.search(lines[-1]):
                    caption = tables.caption_units(lines[-1])
            elif len(p["tables"]) == 1:
                for line in text.splitlines():
                    caption.update(tables.caption_units(line))
            if any(_COMMAND.search(" ".join(r)) for r in table):
                book.notes.append("A table contains instructions. Check the table separately.")
                continue
            rows = table
            try:
                read = tables.read(rows, levels, book, dict(source, place=f"table {index+1}"),
                                   by_page[tag], caption, text, p.get("damage", {}).get(str(index), ()))
            except (ValueError, TypeError, IndexError) as exc:
                book.notes.append(str(exc))
                # A malformed table is unsafe to reinterpret as prose.
                continue
            if not read and not doc["direct"]:
                book.notes.append("I could not identify a table. Label the well or analyte column and check the headings.")
            recognised |= read
        if doc["direct"]:
            if not recognised:
                book.ask("", f"I could not read sheet {source['page']}. Use a well column, a plate grid or an analyte table.")
            continue
        if doc["kind"] == "pdf" and p["images"] and not _pictures(doc, p):
            book.notes.append("I withheld a page picture because it contains private details, a path or instructions.")
        _prose(book, text, by_page[tag], source, state)
    _preset_evidence(book)
    for text, source in notes:
        pairs.challenges(book, text, dict(source, place="note"))
    for item, source, model in model_readings:
        _check_claims(book, [item], source, model)
    _model_prose(book, prose)
    for names in book.ambiguous.values():
        book.ask("id", f"The page lists {names} separately from the codes. Which bead carries each analyte?",
                 "panel", cause="unpaired")
    prior = Readings(state)
    for text in args.get("said", []):
        if text and not CH.is_question_only(text) and not CH.only_agrees(text):
            _prose(prior, text, [], _USER, state)
    prior.matrix_dilutions()
    for key in sorted(prior.facts.keys() & book.facts.keys()):
        if key.startswith("bead:") and key.endswith(":id"):
            name = key.split(":")[1]
            book.link(prior.names[name], prior.facts[key][-1][0], _USER)
        book.facts[key].append(prior.facts[key][-1])
        book.previous.add(key)
    text = args.get("message", "")
    if text and not CH.is_question_only(text) and not CH.only_agrees(text):
        current = Readings(state)
        _prose(current, text, [], _USER, state)
        current.matrix_dilutions()
        for key, values in current.facts.items():
            book.previous.discard(key)
            book.facts[key].extend(values)
        book.queries.extend(current.queries)
        book.names.update(current.names)
        book.links.extend(current.links)
        book.labels.extend(current.labels)
        if current.labels:
            book.queries = [q for q in book.queries if q["cause"] != "labels"]
            for entry, source in current.labels:
                for key, value in P.values(entry).items():
                    book.add(key, value, source)
    book.matrix_dilutions()
    entries = [e for e in book.entries() if e]
    if not entries and not book.queries:
        book.ask("", "I found no assignments. Which wells or analytes should I use?")
        book.notes.append("Use a grid with row and column labels, a Well column or one row per analyte. "
                          "For prose, give the positions and values together in English.")
    if any(k.startswith("well:") and k.endswith(":type") and v == "sample" and
           k[:-4] + "dilution" not in book.values and k[:-4] + "dilution" not in book.conflicts and
           not (book.session.get("wells", {}).get(k.split(":")[1]) or {}).get("dilution")
           for k, v in book.values.items()):
        book.notes.append("Some samples have no stated dilution. Check which were undiluted.")
    if invalid:
        entries = []
        book.ask("name", "I could not check the model reply for this design. Can you supply a clearer layout or kit table?",
                 cause="invalid")
    text = "Check each reading against the design before accepting."
    if book.queries:
        text += " The values listed below were not filled. Check the source and enter them individually."
    if any(q["cause"] == "picture" for q in book.queries):
        text += " A picture alone cannot confirm an assignment."
    book.queries = list({q["text"]: q for q in book.queries}.values())
    book.queries.sort(key=lambda q: "disagree" not in q["text"])
    return dict(text="\n".join([text, *dict.fromkeys(book.notes)])[:3000], fill=entries, marks=[], proposals=[],
                findings=[], questions=book.queries, go_to=None)
