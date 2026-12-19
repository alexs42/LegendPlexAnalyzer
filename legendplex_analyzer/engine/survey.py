"""What the event files show, before and after a panel is chosen.

The bead clusters on forward against side scatter tell how many bead sizes the kit uses, and the peaks of the
classification channel inside each cluster tell how many bead identities (analytes) each size carries. Because the
classification levels of the bead codes rise along a known ladder (gating.REFERENCE_LADDER), several peaks of one size
can be matched to the codes whose spacing fits them best; a single peak carries no spacing, so its code cannot be told.
The description is compared with the panels of the library and with the chosen panel.

`survey(wells)` does the part that depends only on the events (it is cached with the plate's events);
`describe(raw, library, panel)` adds the bead codes that fit, the library panels that fit, and the plain text.
"""
from __future__ import annotations

import itertools
import math

import numpy as np

from . import gating as _gating, panels as _panels

# Bead codes considered when the panel is not known: those of the reference ladder, whose classification levels were
# measured (codes between them, such as A9 or B8, would only be interpolated).
CODES = {s: sorted(v) for s, v in _gating.REFERENCE_LADDER.items()}
SAME_CLUSTER = 0.06          # log10 scatter units: candidate clusters whose robust centres lie this close are one cluster
MIN_CLUSTER_SHARE = 0.05     # a scatter cluster with fewer bead events than this share is not counted as a bead size
MIN_PEAK_SHARE = 0.02        # a classification peak with fewer events of its cluster than this share is not counted
STRETCH_LIMITS = (0.6, 1.6)  # spacings of the ladder outside this range are not considered at all
PANEL_TOLERANCE = 3.0        # a panel fits when no peak lies further than this many LADDER_SD from its bead's place
MAX_CANDIDATES = 3
REPORT_SHIFT = 0.035         # decades (8%): a well whose classification signal is shifted at least this much is named


def survey(wells: dict[str, dict], swap: bool = False, per_well: int = 3000) -> dict:
    """Bead clusters on scatter and classification peaks inside each, from all wells together.

    `wells` maps a well to arrays `fsc`, `ssc`, `cls`. Returns {"clusters": [{size, share, fsc, ssc, n, peaks: [{log,
    share}]}], "n_wells"}; clusters run from small to large beads; `size` is "A" and "B" when two sizes are seen and None
    when only one is (its size class cannot be told from the scatter alone).
    """
    if not wells:
        return {"clusters": [], "n_wells": 0}
    # more candidate clusters than sizes are asked for, because the density of one large cluster can have a second
    # maximum in its tail; candidates whose robust centres coincide are one cluster
    st = _gating.structure(wells, 4, swap=swap, per_well=per_well)
    thr = float(st.get("threshold") or 0.0)
    found = []
    centres: list[tuple[float, float]] = []
    for k, loc in enumerate(st.get("locators") or []):
        if loc is None:
            continue
        lc = (math.log10(max(loc["cx"], 1e-300)), math.log10(max(loc["cy"], 1e-300)))
        if any(abs(lc[0] - a) <= SAME_CLUSTER and abs(lc[1] - b) <= SAME_CLUSTER for a, b in centres):
            continue
        centres.append(lc)
        cov = np.asarray(loc["cov"], dtype=float)
        inv = np.linalg.pinv(cov)
        per_well_logc, n, names = [], 0, []
        for i, w in enumerate(sorted(wells)):
            d = wells[w]
            centre = st["medians"][k].get(w) if k < len(st.get("medians") or []) else None
            c = np.asarray(centre if centre is not None else (loc["cx"], loc["cy"]), dtype=float)
            sel = d["cls"] >= thr
            x, y, cl = (np.asarray(d[a][sel], dtype=np.float64) for a in ("fsc", "ssc", "cls"))
            dx, dy = x - c[0], y - c[1]
            inside = inv[0, 0] * dx * dx + 2 * inv[0, 1] * dx * dy + inv[1, 1] * dy * dy <= float(loc.get("d2", _gating.LOCATOR_D2))
            v = cl[inside]
            v = np.log10(v[v > 0])
            n += len(v)
            if len(v) > per_well:
                v = v[np.random.default_rng(700 + i).choice(len(v), per_well, replace=False)]
            per_well_logc.append(v)
            names.append(w)
        per_well_logc, moved = _align(per_well_logc, names)
        found.append({"fsc": float(loc["cx"]), "ssc": float(loc["cy"]), "n": int(n), "peaks": _peaks(per_well_logc), "moved": moved})
    total = sum(c["n"] for c in found) or 1
    clusters = [dict(c, share=c["n"] / total) for c in found if c["n"] / total >= MIN_CLUSTER_SHARE and c["peaks"]]
    if len(clusters) > 2:
        # LEGENDplex beads come in two sizes: keep the two largest clusters, in their order from small to large
        big = sorted(range(len(clusters)), key=lambda i: -clusters[i]["n"])[:2]
        clusters = [c for i, c in enumerate(clusters) if i in big]
    total = sum(c["n"] for c in clusters) or 1
    for c in clusters:
        c["share"] = c["n"] / total
    sizes = ["A", "B"] if len(clusters) == 2 else [None] * len(clusters)
    for c, s in zip(clusters, sizes):
        c["size"] = s
    # wells whose classification signal is shifted against the others (the same shift in every size class it is seen in)
    by_well: dict[str, list[float]] = {}
    for c in clusters:
        for w, sh in c.pop("moved", {}).items():
            by_well.setdefault(w, []).append(sh)
    for c in found:
        c.pop("moved", None)
    # small differences between wells (a few per cent) are common: they are taken out but not reported
    shifted = [{"well": w, "shift": float(np.mean(v))} for w, v in by_well.items() if abs(float(np.mean(v))) >= REPORT_SHIFT]
    return {"clusters": clusters, "n_wells": len(wells), "shifted": sorted(shifted, key=lambda x: -abs(x["shift"]))}


def _align(per_well_logc: list[np.ndarray], names: list[str]) -> tuple[list[np.ndarray], dict[str, float]]:
    """Wells whose classification signal is shifted against the plate, moved back before the wells are pooled.

    A well whose dye reads 20% higher would otherwise add a second, smaller copy of every peak and be counted as further
    analytes. The reference peaks are those that most wells show (within 0.03 decades); each well's common shift against
    them is found from its own peaks (gating.well_dye_shift), and shifts of at least 0.02 decades are taken out.
    Returns (the aligned values, {well: shift in decades}).
    """
    pk = _gating.classification_peaks(per_well_logc)
    pos = np.asarray(pk["positions"], dtype=float)
    if len(pos) == 0 or len(per_well_logc) < 3:
        return per_well_logc, {}
    support = np.zeros(len(pos))
    for v in per_well_logc:
        if len(v) < 20:
            continue
        share = np.array([np.mean(np.abs(v - p) <= 0.03) for p in pos])
        support += share >= 0.25 / len(pos)
    used = sum(1 for v in per_well_logc if len(v) >= 20) or 1
    ref = pos[support >= 0.5 * used]
    if not len(ref):
        return per_well_logc, {}
    gaps = np.diff(np.sort(ref))
    hw = float(min(0.05, 0.45 * gaps.min())) if len(gaps) else 0.05
    bands = {f"p{i}": (10 ** (p - hw), 10 ** (p + hw)) for i, p in enumerate(ref)}
    out, moved = [], {}
    for v, w in zip(per_well_logc, names):
        chk = _gating.well_dye_shift(v, bands) if len(v) >= 30 else None
        if chk and abs(chk["shift"]) >= 0.02:
            moved[w] = float(chk["shift"])
            v = v - chk["shift"]
        out.append(v)
    return out, moved


def _peaks(per_well_logc: list[np.ndarray]) -> list[dict]:
    """Classification peaks of one cluster with the share of its events in each (every well weighted equally)."""
    pk = _gating.classification_peaks(per_well_logc)
    pos = np.asarray(pk["positions"], dtype=float)
    if not len(pos):
        return []
    lv, w = np.asarray(pk["pooled"], dtype=float), np.asarray(pk["weights"], dtype=float)
    nearest = np.argmin(np.abs(lv[:, None] - pos[None, :]), axis=1)
    near = np.abs(lv - pos[nearest]) <= 0.15
    shares = np.array([w[(nearest == j) & near].sum() for j in range(len(pos))]) / max(w.sum(), 1e-300)
    keep = shares >= MIN_PEAK_SHARE
    pos, shares = pos[keep], shares[keep]
    if len(pos):
        shares = shares / shares.sum()
    return [{"log": float(p), "share": float(s)} for p, s in zip(pos, shares)]


# ----------------------------------------------------------------------------------------------------------------------
# Bead codes and panels that fit
# ----------------------------------------------------------------------------------------------------------------------
def _fit(pos: np.ndarray, codes: list[str], size: str) -> tuple[float, float | None, float]:
    """Least-squares placement of the ladder of `codes` on the peak positions `pos` (both ascending).

    Returns (cost, stretch, largest distance of a peak from its place, log10 units). The cost is the squared misfit in
    units of LADDER_SD plus the cost of an unusual stretch; one code alone has no spacing and costs nothing.
    """
    if len(codes) < 2:
        return 0.0, None, 0.0
    e = _gating.expected_positions(codes, size)
    ve = float(np.var(e))
    if ve <= 0:
        return math.inf, None, math.inf
    stretch = float(np.cov(e, pos, bias=True)[0, 1] / ve)
    if not STRETCH_LIMITS[0] <= stretch <= STRETCH_LIMITS[1]:
        return math.inf, stretch, math.inf
    shift = float(np.mean(pos) - stretch * np.mean(e))
    res = pos - (shift + stretch * e)
    return float(np.sum((res / _gating.LADDER_SD) ** 2) + _gating._stretch_prior(stretch)), stretch, float(np.max(np.abs(res)))


def _candidates(pos: np.ndarray, sizes: list[str]) -> tuple[list[list[dict]], list[str]]:
    """For every peak the codes that fit, and the best set of codes as a whole.

    Every ordered choice of as many codes as there are peaks, within each possible size class, is placed on the peaks
    and weighted by exp(-cost/2) relative to the best choice. The fit of a code at a peak is the weight of the best choice
    that puts it there (1 for the codes of the best choice, so that the first candidate of every peak belongs to the set
    the text names). With a single peak nothing can be told and the lists stay empty.
    """
    m = len(pos)
    if m < 2:
        return [[] for _ in range(m)], []
    tally = [dict() for _ in range(m)]
    best, best_cost = [], math.inf
    choices = []
    for size in sizes:
        for combo in itertools.combinations(CODES[size], m):
            codes = [f"{size}{n}" for n in combo]
            cost, _st, _worst = _fit(pos, codes, size)
            if math.isfinite(cost):
                choices.append((cost, codes))
    if not choices:
        return [[] for _ in range(m)], []
    lowest = min(c for c, _ in choices)
    for cost, codes in sorted(choices, key=lambda x: x[0]):
        wgt = math.exp(-0.5 * (cost - lowest))
        for j, code in enumerate(codes):
            tally[j][code] = max(tally[j].get(code, 0.0), wgt)
        if cost < best_cost:
            best, best_cost = codes, cost
    out = []
    for j in range(m):
        ranked = sorted(tally[j].items(), key=lambda kv: (-kv[1], kv[0] != best[j], _gating.bead_numbers([kv[0]])[0]))
        out.append([{"bead": b, "fit": round(v, 3)} for b, v in ranked[:MAX_CANDIDATES] if v >= 0.05])
    return out, best


def _class_fits(cluster: dict, codes: list[str], size: str | None) -> bool:
    """Whether the coded beads of one size class of a panel fit the peaks of one cluster."""
    pos = np.array([p["log"] for p in cluster["peaks"]])
    if len(codes) != len(pos):
        return False
    if len(codes) < 2:
        return True
    order = sorted(codes, key=lambda b: _gating.bead_numbers([b])[0])
    _cost, stretch, worst = _fit(pos, order, size or order[0][:1])
    return stretch is not None and worst <= PANEL_TOLERANCE * _gating.LADDER_SD


def panel_fits(panel: dict, clusters: list[dict]) -> bool | None:
    """Whether the size classes, bead numbers and codes of a panel fit what the files show; None without clusters.

    Analytes of the panel without a bead code count towards the number of peaks but not towards the ladder.
    """
    if not clusters:
        return None
    classes = _panels.classes(panel) if panel.get("beads") else {}
    pending = (panel.get("pending") or [])
    n_peaks = sum(len(c["peaks"]) for c in clusters)
    if len(panel.get("beads") or []) + len(pending) != n_peaks:
        return False
    if pending:
        # the coded beads must fit the clusters as far as they go
        if len(clusters) == 2:
            return all(len(classes.get(s, [])) <= len(c["peaks"]) for c, s in zip(clusters, ("A", "B")))
        return len(classes) <= 1
    if len(clusters) == 2:
        return set(classes) == {"A", "B"} and all(_class_fits(c, classes[s], s) for c, s in zip(clusters, ("A", "B")))
    if len(classes) != 1:
        return False
    (size, codes), = classes.items()
    return _class_fits(clusters[0], codes, size)


_LIBRARY: dict = {}


def library() -> list[dict]:
    """The panels of the library, read again only when a file of the library folder changes."""
    folder = _panels.LIBRARY_DIR
    stamp = tuple(sorted((f.name, f.stat().st_mtime_ns) for f in folder.glob("*.y*ml"))) if folder.is_dir() else ()
    if _LIBRARY.get("stamp") != stamp:
        _LIBRARY.update(stamp=stamp, panels=_panels.load_library())
    return _LIBRARY["panels"]


def _list(xs: list[str]) -> str:
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _count(n: int, one: str, many: str) -> str:
    words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}
    return f"{words.get(n, str(n))} {one if n == 1 else many}"


def describe(raw: dict, library: list[dict], panel: dict | None = None) -> dict:
    """The description of the files for the analysis: clusters with peaks and fitting codes, panels, text."""
    clusters = []
    best_by_cluster = []
    for c in raw.get("clusters") or []:
        pos = np.array([p["log"] for p in c["peaks"]])
        cands, best = _candidates(pos, [c["size"]] if c["size"] else ["A", "B"])
        best_by_cluster.append(best)
        clusters.append({"size": c["size"], "share": round(float(c["share"]), 3), "fsc": float(c["fsc"]), "ssc": float(c["ssc"]),
                         "peaks": [{"level": float(10 ** p["log"]), "share": round(float(p["share"]), 3), "candidates": cand}
                                   for p, cand in zip(c["peaks"], cands)]})
    fits = [p.get("name", "") for p in library if p.get("beads") and panel_fits(p, raw.get("clusters") or [])]
    chosen = panel_fits(panel, raw.get("clusters") or []) if panel else None
    shifted = [{"well": x["well"], "pct": round(100.0 * (10 ** x["shift"] - 1.0), 1)} for x in raw.get("shifted") or []]
    text = _text(raw.get("clusters") or [], best_by_cluster, panel, chosen)
    if shifted:
        ws = [x["well"] for x in shifted]
        text += (f" The classification signal of well{'s' if len(ws) > 1 else ''} {_list(ws[:4])}{' and more' if len(ws) > 4 else ''} is "
                 f"shifted against the other wells ({_list([f'{x['pct']:+.0f}%' for x in shifted[:4]])}); "
                 f"{'they were' if len(ws) > 1 else 'it was'} aligned before the peaks were counted.")
    return {"clusters": clusters, "panels": fits, "panel_fits": chosen, "text": text, "shifted": shifted}


def _text(clusters: list[dict], best: list[list[str]], panel: dict | None, chosen: bool | None) -> str:
    if not clusters:
        return "No cluster of beads was found on the scatter plot of the files; check the scatter channels."
    n_peaks = [len(c["peaks"]) for c in clusters]
    if len(clusters) == 1:
        m = n_peaks[0]
        first = (f"The files show one bead size with {'a single classification peak' if m == 1 else _count(m, 'classification peak', 'classification peaks')}.")
        if m == 1:
            second = "This fits a single-analyte kit; the bead code cannot be told from one peak."
        else:
            second = (f"This fits a kit of {m} analytes on beads of one size; the codes that fit the spacing of the peaks best are "
                      f"{_list(best[0])}." if best[0] else f"This fits a kit of {m} analytes on beads of one size.")
    else:
        first = (f"The files show two bead sizes, with {_count(n_peaks[0], 'classification peak', 'classification peaks')} among the small beads (A) "
                 f"and {_count(n_peaks[1], 'peak', 'peaks')} among the large beads (B): {sum(n_peaks)} analytes in all.")
        parts = []
        for c, b in zip(clusters, best):
            if len(c["peaks"]) == 1:
                parts.append(f"the code of the single {c['size']} peak cannot be told")
            elif b:
                parts.append(f"{_list(b)} fit the {c['size']} peaks best")
        second = (parts[0][0].upper() + parts[0][1:] + ("; " + "; ".join(parts[1:]) if len(parts) > 1 else "") + ".") if parts else ""
    if panel is not None and chosen is not None:
        n_b, n_p = len(panel.get("beads") or []), len(panel.get("pending") or [])
        if chosen:
            second = "The chosen panel fits these files."
        else:
            second = (f"The chosen panel, with {n_b + n_p} analyte{'s' if n_b + n_p != 1 else ''}, does not fit what the files show; "
                      "check the panel.")
    return (first + " " + second).strip()
