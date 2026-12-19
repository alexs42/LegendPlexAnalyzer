"""Collect independent readings before making any form edit."""
from __future__ import annotations

import math
import re
from collections import defaultdict

from ..engine import plate
from . import chat as CH
from . import evidence as E

USER = {"operator": True}


def citation(d):
    if d == USER:
        return "your message"
    if d.get("model"):
        return d["model"]
    return f'{d["name"]}, {d["unit"]} {d["page"]}' + (
        f', read from picture {d["picture"]}' if d.get("picture") else "")


def location(d):
    return citation(d) + (", " + d["place"] if d.get("place") else "")


def same_page(d, other):
    return (d.get("id"), d.get("page")) == (other.get("id"), other.get("page"))


def identity(text):
    """Keep distinctions such as X+ and X−. Accept Greek letters written out."""
    text = text.strip().casefold().replace("‐", "-").replace("‑", "-")
    for letter, word in zip("αβγδκλ", ("alpha", "beta", "gamma", "delta", "kappa", "lambda")):
        text = text.replace(letter, word)
    return re.sub(r"\s+", " ", text).replace(":", "꞉")


def equivalent(key, a, b):
    if isinstance(a, (float, int)) and isinstance(b, (float, int)):
        return math.isclose(a, b, rel_tol=1e-12)
    return a == b or (key.endswith(":analyte") and identity(a) == identity(b))


def describe(key, value):
    if key.endswith(":top") and isinstance(value, (int, float)):
        return f"{value:g} pg/mL"
    return str(value)


def alternatives(key, rows):
    return ", ".join(dict.fromkeys(f"{describe(key, v)} ({location(d)})" for v, d in rows))


class Agreement:
    """Only facts can establish a field. A proposed reading can only prevent a write."""

    def __init__(self, state):
        self.session = state["session"]
        self.panel = self.session.get("panel") or {}
        self.unit = self.panel.get("unit") or "pg/mL"
        self.facts = defaultdict(list)
        self.claims = defaultdict(list)
        self.observations = defaultdict(list)
        self.names = {}
        self.links = []
        self.conflicts = set()
        self.blocked = {}
        self.previous = set()
        self.matrix_rules = []
        self.level_labels = {}
        self.grid_labels = {}
        self.notes, self.queries, self.labels = [], [], []
        self.values, self.origins = {}, {}
        self.ambiguous = {}
        self.mapped = set()

    def ask(self, field, text, form="wells", wells=None, *, cause="missing", targets=(), analyte=None):
        q = dict(form=form, field=field, text=text, options=[], wells=wells or [],
                 cause=cause, targets=list(targets))
        if analyte:
            q["analyte"] = analyte
        self.queries.append(q)

    def add(self, key, value, source):
        if value is not None and value != "":
            self.facts[key].append((value, source))

    def link(self, name, code, source):
        if name and code:
            k = identity(name)
            self.names.setdefault(k, name)
            self.links.append((k, code.strip().upper(), source))

    def bead(self, row, unit, source):
        name = row["analyte"].strip()
        if not name:
            return
        token = identity(name)
        self.names.setdefault(token, name)
        prefix = "bead:" + token + ":"
        self.add(prefix + "analyte", name, source)
        code = row.get("id")
        if code:
            self.link(name, code, source)
            if CH.BEAD_ID.fullmatch(code):
                self.add(prefix + "id", code, source)
        factor = E.UNIT_FACTORS.get(E.unit_key(unit))
        if factor and row.get("top"):
            self.add(prefix + "top", row["top"] * factor, source)
        if factor and row.get("concentrations"):
            self.add(prefix + "concentrations", [x * factor for x in row["concentrations"]], source)

    def damage(self, well, reason, source, cause="damage"):
        self.blocked.setdefault(well, (reason, source, cause))

    def _matching(self):
        # Audit edges even from rows that could not become valid panel entries.
        # Distinct node types prevent an analyte spelling from acting as a code.
        graph = defaultdict(set)
        seen_pairs, edges = set(), []
        for a, b, d in self.links:
            if (a, b) not in seen_pairs:
                seen_pairs.add((a, b))
                edges.append((a, b, location(d)))
        for a, b, _ in edges:
            graph["name", a].add(("code", b))
            graph["code", b].add(("name", a))
        seen = set()
        for root in graph:
            if root in seen or len(graph[root]) < 2:
                continue
            stack, component = [root], set()
            while stack:
                node = stack.pop()
                if node not in component:
                    component.add(node)
                    stack.extend(graph[node] - component)
            seen.update(component)
            names = sorted(a for kind, a in component if kind == "name")
            locations = defaultdict(list)
            for name, code, place in edges:
                if name in names:
                    locations[place].append(f"{code} with {self.names[name]}")
            details = ". ".join(f"{', '.join(pairs)} ({place})" for place, pairs in locations.items())
            spoken = {a: code for a, code, src in self.links if a in names and src == USER}
            if len(spoken) != len(set(spoken.values())):
                spoken = {}
            if spoken:
                self.notes.append(f"The bead readings disagree. I used your words. {details}.")
            held = [a for a in names if a not in spoken]
            if not held:
                continue
            targets = [f"bead:{a}:{field}" for a in held for field in ("id", "analyte", "top", "concentrations")]
            self.conflicts.update(targets)
            self.ask("id", f"The bead pairings disagree. {details}. Which codes belong to "
                     + ", ".join(self.names[a] for a in held) + "?",
                     "panel", cause="matching", targets=targets)

    def _question(self, key, rows, cause):
        field = key.split(":")[-1]
        target = key.split(":")[1] if ":" in key else ""
        label = {"id": "bead code", "top": "top concentration", "preset": "standard layout",
                 "levels": "number of standard levels", "step": "dilution step",
                 "fsc": "forward scatter channel", "ssc": "side scatter channel"}.get(field, field)
        form = {"well": "wells", "bead": "panel", "panel": "panel", "meta": "session",
                "channel": "channels", "preset": "standards"}.get(key.split(":")[0], "wells")
        name = self.names.get(target) if key.startswith("bead:") else None
        if name and field == "analyte":
            subject = f"panel entry for {name}"
        elif name or form == "wells":
            subject = f"{label} for {name or target or 'the proposed wells'}"
        else:
            subject = f"{label} in {form.capitalize()}"
        why = {"unsupported": "I found no matching printed assignment", "disagreement": "The readings disagree",
               "picture": "The model read this from a picture without matching text",
               "citation": "The model did not cite a matching page"}[cause]
        self.ask(field, f"Check the {subject}. {why}. {alternatives(key, rows)}. Which value should I use?",
                 form, [target] if form == "wells" and target else [], targets=[key], cause=cause, analyte=name)

    def resolve(self, matches):
        """Decide once, after collecting every source, including repeated and uncited claims."""
        self._matching()
        for w, (reason, source, cause) in self.blocked.items():
            prefix = "well:" + w + ":"
            keys = [prefix + f for f in CH.WELL_FIELDS if not any(d == USER for _, d in self.facts.get(prefix + f, ()))]
            self.conflicts.update(keys)
            suggestions = [f"{k.split(':')[-1]} {v} ({location(d)})" for k in keys for v, d in self.claims.get(k, ())]
            hint = " The model suggested " + ", ".join(dict.fromkeys(suggestions)) + "." if suggestions else ""
            if keys and (prefix + "type" in keys or suggestions):
                self.ask("type", f"Check {w} in {location(source)}. {reason}{hint} What belongs in {w}?",
                         wells=[w], targets=keys, cause=cause)
        absent = defaultdict(list)
        for key in dict.fromkeys([*self.facts, *self.claims]):
            if key in self.conflicts:
                continue
            facts = self.facts.get(key, [])
            claims = self.claims.get(key, [])
            spoken = [r for r in facts if r[1] == USER]
            if not facts:
                observed = self.observations.get(key, ())
                if all(any(matches(key, c, v) for v, _ in observed) for c, _ in claims):
                    continue
                self.conflicts.add(key)
                if key.startswith("well:") and all(d.get("missing") for _, d in claims):
                    absent[citation(claims[0][1])].append(key)
                    continue
                cause = "picture" if any(d.get("picture") for _, d in claims) else "unsupported"
                self._question(key, claims, cause)
                continue
            value, source = spoken[-1] if spoken else facts[0]
            disagree = any(not equivalent(key, v, value) for v, _ in facts)
            disagree |= any(not matches(key, claim, value) for claim, _ in claims)
            if disagree and spoken:
                self.notes.append(f"The readings for {key.replace(':', ' ')} disagree. I used your words. "
                                  f"{alternatives(key, facts + claims)}.")
            elif disagree:
                self.conflicts.add(key)
                self._question(key, facts + claims, "disagreement")
                continue
            self.values[key], self.origins[key] = value, source
        for source, keys in absent.items():
            wells = plate.sort_wells({k.split(":")[1] for k in keys})
            fields = ", ".join(dict.fromkeys(k.split(":")[-1] for k in keys))
            self.ask("", f"I could not find the picture cited here ({source}). "
                     f"Check {fields} for {', '.join(wells)}. Which assignments belong there?",
                     wells=wells, targets=keys, cause="citation")
        count = self.values.get("panel:levels") or (self.panel.get("standards") or {}).get("levels")
        if count:
            for key, value in list(self.values.items()):
                if key.startswith("well:") and key.endswith(":level") and value >= count:
                    w = key.split(":")[1]
                    ref = location(self.origins["panel:levels"]) if "panel:levels" in self.origins else "saved panel"
                    self.ask("level", f"The level C{value} for {w} ({location(self.origins[key])}) exceeds "
                             f"the {count} levels in the panel ({ref}). Which series should I use?",
                             wells=[w], targets=[key, "panel:levels"], cause="disagreement")
                    self.conflicts.add(key)
                    self.values.pop(key)
            if any("panel:levels" in q["targets"] and q["wells"] for q in self.queries):
                if self.origins.get("panel:levels") != USER:
                    self.values.pop("panel:levels", None)
                    self.conflicts.add("panel:levels")
        # Standard roles and levels must be valid together. A disagreement
        # about the role also makes sample-specific fields unsafe to write.
        for key in list(self.values):
            if key.startswith("well:") and self.origins[key] != USER:
                prefix = key.rsplit(":", 1)[0] + ":"
                if (prefix + "type" in self.conflicts and prefix + "type" in self.facts or
                        (self.values.get(prefix + "type") in ("standard", "blank")
                         and prefix + "level" in self.conflicts)):
                    self.values.pop(key)
                    self.conflicts.add(key)
