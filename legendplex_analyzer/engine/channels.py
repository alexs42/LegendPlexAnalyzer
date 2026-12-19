"""Which recorded channel plays which role.

Five roles are needed: forward scatter and side scatter (bead size), the classification channel (the dye that
tells bead identities apart, usually APC), the reporter channel (the signal that measures the analyte, usually
PE) and time. Candidates are scored by their names and stain labels and by the data: the classification channel
shows several narrow peaks among bead-sized events, and the reporter channel varies most between wells because
the standards span several orders of magnitude. The choice is returned with the runners-up and the reason in words.
"""
from __future__ import annotations

import re

import numpy as np
from scipy.ndimage import gaussian_filter1d

ROLES = ("fsc", "ssc", "classification", "reporter", "time")
ROLE_WORDS = {"fsc": "forward scatter", "ssc": "side scatter", "classification": "classification (bead identity)",
              "reporter": "reporter", "time": "time"}

_SUFFIX = re.compile(r"[-_ ]?([AHW])$", re.I)

_NAME_RULES = {
    "fsc": [(re.compile(r"^(fsc|fs|forward)", re.I), 10, "the name says forward scatter")],
    "ssc": [(re.compile(r"^(ssc|ss|side)(?![-_ ]?[bv])", re.I), 10, "the name says side scatter"),
            (re.compile(r"^(ssc|ss|side)", re.I), 7, "the name says side scatter (second side-scatter detector)")],
    "time": [(re.compile(r"^(time|hdr-t)$", re.I), 10, "the name says time")],
    "classification": [
        (re.compile(r"(?<![a-z])apc(?![-_ ]?(cy|h7|fire|r700|vio|eflu|alexa))", re.I), 10, "the stain or name is APC"),
        (re.compile(r"^(rl1|r660|r670|r1|red[-_ ]?r|fl4|r4)(?![0-9])", re.I), 9, "the detector usually reads APC"),
        (re.compile(r"(alexa ?fluor ?647|af ?647)", re.I), 8, "the stain emits in the APC range"),
    ],
    "reporter": [
        (re.compile(r"(?<![a-z])pe(?![-_ ]?(cy|dazzle|cf|texas|vio|eflu|fire|alexa|/|[0-9]))(?!r)", re.I), 10, "the stain or name is PE"),
        (re.compile(r"^(yl1|y585|yg586|yg1|b585|fl2|b4)(?![0-9])", re.I), 9, "the detector usually reads PE"),
    ],
}


def base_name(name: str) -> str:
    return _SUFFIX.sub("", name.strip())


def pulse(name: str) -> str:
    m = _SUFFIX.search(name.strip())
    return m.group(1).upper() if m else ""


def _name_score(role: str, name: str, stain: str) -> tuple[float, str]:
    best, why = 0.0, ""
    for text in (stain, name):
        if not text:
            continue
        for rx, s, w in _NAME_RULES[role]:
            if rx.search(text) and s > best:
                best, why = float(s), w
    if best and role != "time":
        p = pulse(name)
        if p == "A":
            best += 2
            why += "; pulse area"
        elif p == "W":
            best -= 6
            why += "; pulse width, not intensity"
    return best, why


def _narrow_peaks(values: np.ndarray) -> int:
    """Number of narrow peaks in the distribution of log10 of positive values."""
    v = values[values > 0]
    if len(v) < 500:
        return 0
    lv = np.log10(v)
    lo, hi = np.percentile(lv, [1, 99.5])
    if hi - lo < 0.2:
        return 0
    edges = np.arange(lo, hi + 0.01, 0.01)
    h, _ = np.histogram(lv, bins=edges)
    hs = gaussian_filter1d(h.astype(float), 2.0)
    pk = np.where((hs[1:-1] > hs[:-2]) & (hs[1:-1] >= hs[2:]))[0] + 1
    pk = [p for p in pk if hs[p] >= 0.05 * hs.max()]
    narrow = 0
    for p in pk:
        half = hs[p] / 2
        left = p
        while left > 0 and hs[left] > half:
            left -= 1
        right = p
        while right < len(hs) - 1 and hs[right] > half:
            right += 1
        if (right - left) * 0.01 <= 0.15:
            narrow += 1
    return narrow


def detect(files) -> dict:
    """Propose the channel for each role from a list of read files (objects of `fcs.EventFile`).

    Returns {"choice": {role: name}, "candidates": {role: [{"name", "score", "why"}]}, "confident": bool,
    "reason": text, "heights": {"classification": name or None, "fsc": name or None}, "heights_only": bool}.
    """
    files = [f for f in files if f.data is not None and len(f.channels)]
    if not files:
        return {"choice": {r: None for r in ROLES}, "candidates": {r: [] for r in ROLES}, "confident": False,
                "reason": "No readable files were found.", "heights": {}, "heights_only": False}
    counts: dict[str, int] = {}
    stains: dict[str, str] = {}
    for f in files:
        for c in f.channels:
            counts[c.name] = counts.get(c.name, 0) + 1
            if c.stain and c.name not in stains:
                stains[c.name] = c.stain
    names = [n for n, k in counts.items() if k >= 0.9 * len(files)]
    scores = {r: {n: _name_score(r, n, stains.get(n, "")) for n in names} for r in ROLES}

    # data: a sample of files and events
    sample = files[:: max(1, len(files) // 12)][:12]
    rng = np.random.default_rng(0)

    def pooled(name: str) -> list[np.ndarray]:
        out = []
        for f in sample:
            if name in f.channel_names():
                col = f.column(name)
                if len(col) > 3000:
                    col = col[np.sort(rng.choice(len(col), 3000, replace=False))]
                out.append(np.asarray(col, dtype=float))
        return out

    fsc_name = max(names, key=lambda n: scores["fsc"][n][0]) if names else None
    fluor = [n for n in names if scores["fsc"][n][0] < 5 and scores["ssc"][n][0] < 5 and scores["time"][n][0] < 5]
    for n in fluor:
        per = pooled(n)
        if not per:
            continue
        allv = np.concatenate(per)
        k = _narrow_peaks(allv)
        s, w = scores["classification"][n]
        if k >= 3:
            scores["classification"][n] = (s + min(k, 10), (w + "; " if w else "") + f"{k} narrow peaks in the data, as expected for bead identities")
        meds = [np.median(p[p > 0]) for p in per if (p > 0).sum() > 50]
        if len(meds) >= 3:
            spread = float(np.log10(np.max(meds)) - np.log10(np.min(meds)))
            s, w = scores["reporter"][n]
            if spread >= 1.0 and k < 3:
                scores["reporter"][n] = (s + min(4.0, 2 * spread), (w + "; " if w else "") + f"its median varies {10 ** spread:,.0f}-fold between wells")
    choice: dict[str, str | None] = {}
    candidates: dict[str, list] = {}
    taken: set[str] = set()
    confident = True
    reasons = []
    for role in ("time", "fsc", "ssc", "classification", "reporter"):
        ranked = sorted(((n, s, w) for n, (s, w) in scores[role].items() if s > 0), key=lambda t: (-t[1], t[0]))
        candidates[role] = [{"name": n, "score": round(s, 1), "why": w} for n, s, w in ranked[:4]]
        pick = next(((n, s, w) for n, s, w in ranked if n not in taken), None)
        if pick is None:
            choice[role] = None
            if role != "time":
                confident = False
                reasons.append(f"No channel looks like {ROLE_WORDS[role]}.")
            continue
        choice[role] = pick[0]
        taken.add(pick[0])
        rest = [s for n, s, _w in ranked if n != pick[0] and base_name(n) != base_name(pick[0])]
        if rest and pick[1] - rest[0] < 2 and role in ("classification", "reporter"):
            confident = False
            other = next(n for n, s_, _w in ranked if n != pick[0] and base_name(n) != base_name(pick[0]))
            reasons.append(f"For {ROLE_WORDS[role]}, {pick[0]} and {other} are nearly equally likely.")
        else:
            reasons.append(f"{ROLE_WORDS[role].capitalize()}: {pick[0]} ({pick[2]}).")
    heights = {}
    for role, key in (("classification", "classification"), ("fsc", "fsc")):
        nm = choice.get(role)
        h = None
        if nm and pulse(nm) == "A":
            for cand in names:
                if base_name(cand) == base_name(nm) and pulse(cand) == "H":
                    h = cand
        heights[key] = h
    heights_only = bool(choice.get("fsc") and pulse(choice["fsc"]) == "H" and not any(pulse(n) == "A" for n in names))
    if heights_only:
        reasons.append("The instrument recorded pulse heights only; heights are used for every channel.")
    out_choice = {"fsc": choice.get("fsc"), "ssc": choice.get("ssc"), "classification": choice.get("classification"),
                  "reporter": choice.get("reporter"), "time": choice.get("time")}
    return {"choice": out_choice, "candidates": candidates, "confident": confident, "reason": " ".join(reasons),
            "heights": heights, "heights_only": heights_only}
