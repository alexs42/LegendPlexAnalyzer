"""The reporter signal of one bead identity in one well, and the observations that qualify it.

Default statistic (`main_median`): the median of the main population, that is the beads whose reporter signal lies
within 3.2-fold of the median of all gated beads; when the distribution is broad (robust coefficient of variation
of all gated beads above 45%, at least 50 beads in the main population, signal well above the noise of the detector)
the highest peak of the main population's distribution is reported instead (setting `peak_for_broad`, on by default). Alternatives: `median` (all gated
beads), `geometric_mean`, `trimmed_mean` (10% removed from each end).

Distances between signals are measured on a scale that is logarithmic for signals well above the noise of the
detector and linear near zero (an inverse hyperbolic sine with a cofactor estimated from the negative values that
some instruments record). For instruments without negative values the scale equals log10.

When the beads of a well split into two groups of comparable size, the operator chooses which group is reported
(`main`, `lower`, `upper` or `all`). The reporting minimum (default 30 beads) applies to the beads that contribute
to the reported value.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.stats import binom

METHODS = {
    "main_median": "median of the main population",
    "median": "median of all gated beads",
    "geometric_mean": "geometric mean",
    "trimmed_mean": "trimmed mean (10% removed from each end)",
}
BASIS_PEAK = "peak of a broad distribution"

DEFAULTS = {"method": "main_median", "main_within": 3.2, "peak_for_broad": True, "broad_cv": 45.0, "broad_min_beads": 50,
            "min_beads": 30, "peak_bandwidth": 0.25, "drift_pct": 25.0, "drift_p": 0.001, "minority_split": 0.30}


def transform(v, w: float):
    """Scale for distances between reporter values: about log10(v) well above `w`, linear near zero."""
    v = np.asarray(v, dtype=np.float64)
    return math.log10(w) + np.arcsinh(v / (2.0 * w)) / math.log(10.0)


def untransform(t, w: float):
    t = np.asarray(t, dtype=np.float64)
    return 2.0 * w * np.sinh((t - math.log10(w)) * math.log(10.0))


def noise_cofactor(values: np.ndarray) -> float:
    """Cofactor of the reporter scale: twice the spread of the noise seen in negative values, at least 1."""
    v = np.asarray(values, dtype=np.float64)
    neg = v[v < 0]
    if len(neg) < max(20, 0.001 * len(v)):
        return 1.0
    sigma = float(np.sqrt(np.mean(neg ** 2)))
    return max(1.0, 2.0 * sigma)


_CI: dict[int, tuple[int, int]] = {}


def median_ci(sorted_v: np.ndarray) -> tuple[float, float]:
    """Distribution-free 95% interval of a median from order statistics (needs at least 6 values)."""
    n = len(sorted_v)
    if n < 6:
        return float("nan"), float("nan")
    if n not in _CI:
        lo = max(int(binom.ppf(0.025, n, 0.5)), 1)
        _CI[n] = (lo - 1, n - lo)
    i, j = _CI[n]
    return float(sorted_v[i]), float(sorted_v[j])


def robust_cv(v: np.ndarray) -> float:
    """Robust coefficient of variation in percent: 1.4826 times the median absolute deviation over the median."""
    if not len(v):
        return float("nan")
    med = float(np.median(v))
    if med <= 0:
        return float("nan")
    return float(100 * 1.4826 * np.median(np.abs(v - med)) / med)


def _peak(tv: np.ndarray, bandwidth: float, rng: np.random.Generator | None, n_boot: int = 300):
    """Highest peak of a kernel density estimate (binned), and a bootstrap 95% interval of its position."""
    n = len(tv)
    sd = float(np.std(tv))
    if n < 30 or sd <= 0:
        return float("nan"), float("nan"), float("nan")
    lo, hi = float(tv.min()), float(tv.max())
    nb = 256
    width = (hi - lo) / nb if hi > lo else 1.0
    counts, edges = np.histogram(tv, bins=nb, range=(lo, hi))
    mid = 0.5 * (edges[:-1] + edges[1:])
    sig = max(bandwidth * sd / width, 0.5)
    dens = gaussian_filter1d(counts.astype(float), sig, mode="constant")
    peak = float(mid[int(np.argmax(dens))])
    if rng is None:
        return peak, float("nan"), float("nan")
    boots = rng.multinomial(n, counts / n, size=n_boot).astype(float)
    sm = gaussian_filter1d(boots, sig, axis=1, mode="constant")
    pk = mid[np.argmax(sm, axis=1)]
    return peak, float(np.percentile(pk, 2.5)), float(np.percentile(pk, 97.5))


def split_point(tv: np.ndarray) -> float:
    """Threshold between two groups of values on the signal scale (two-means in one dimension)."""
    s = np.sort(tv)
    n = len(s)
    if n < 4:
        return float(np.median(s)) if n else float("nan")
    cs = np.cumsum(s)
    cs2 = np.cumsum(s * s)
    k = np.arange(1, n)
    left = cs2[:-1] - cs[:-1] ** 2 / k
    right = (cs2[-1] - cs2[:-1]) - (cs[-1] - cs[:-1]) ** 2 / (n - k)
    i = int(np.argmin(left + right))
    return float(0.5 * (s[i] + s[i + 1]))


def median(a: np.ndarray) -> float:
    """Median of a one-dimensional array (a lighter form of numpy.median for the many small arrays of a plate)."""
    n = len(a)
    if n == 0:
        return float("nan")
    k = n // 2
    if n % 2:
        return float(np.partition(a, k)[k])
    p = np.partition(a, [k - 1, k])
    return float(0.5 * (p[k - 1] + p[k]))


def _med_sorted(sv: np.ndarray) -> float:
    n = len(sv)
    return float(sv[n // 2]) if n % 2 else float(0.5 * (sv[n // 2 - 1] + sv[n // 2]))


def summarize(v: np.ndarray, order: np.ndarray | None, settings: dict, w: float | None = None, top: float | None = None,
              choice: str = "main", seed: int = 0, noise: float | None = None) -> dict:
    """The reported signal and its qualifiers for one bead identity in one well.

    `v` holds the reporter values of the gated beads in the order of acquisition (`order`, if given, re-orders them);
    `w` is the cofactor of the reporter scale and `noise` the standard deviation of the detector noise (half the cofactor
    when not given).

    With the default method the signal is the median of the main population. When the distribution is broad (robust
    coefficient of variation of all gated beads above `broad_cv` percent, with at least `broad_min_beads` beads in the
    main population) the highest peak of the main population is reported instead. The coefficient of variation is the
    observed one. For signals within five noise widths of zero the detector noise is removed from the spread first, and
    the distribution counts as broad only when the remaining spread is also more than twice the noise, because there the
    noise and not the beads makes the distribution broad.
    """
    st = {**DEFAULTS, **(settings or {})}
    v = np.asarray(v, dtype=np.float64)
    if order is not None and len(order) == len(v):
        v = v[np.argsort(order, kind="stable")]
    n = int(len(v))
    out = {"n": n, "n_used": 0, "signal": None, "lo": None, "hi": None, "basis": "", "cv": None, "minority": None,
           "minority_above": None, "minority_below": None, "drift_pct": None, "drift_p": None, "median_all": None,
           "saturated": None, "split": False, "lower": None, "upper": None, "choice": choice}
    if n == 0:
        return out
    sv = np.sort(v)
    if w is None:
        # no plate-wide noise level given: a cofactor far below the signals, so that the scale is logarithmic at any range
        pos = sv[sv > 0]
        w = max(float(np.percentile(pos, 5)) * 1e-3, 1e-12) if len(pos) else 1.0
    med_all = _med_sorted(sv)
    ref = float(transform(med_all, w))
    width = math.log10(float(st["main_within"]))
    # the transform is monotonic: the main population is a contiguous run of the sorted values
    lo_v, hi_v = float(untransform(ref - width, w)), float(untransform(ref + width, w))
    i0 = int(np.searchsorted(sv, lo_v, "left"))
    i1 = int(np.searchsorted(sv, hi_v, "right"))
    vm = sv[i0:i1]
    minority = float(1.0 - len(vm) / n)
    mad = median(np.abs(sv - med_all))
    out.update({"median_all": med_all, "minority": minority, "minority_above": float((n - i1) / n), "minority_below": float(i0 / n),
                "cv": float(100 * 1.4826 * mad / med_all) if med_all > 0 else None})
    if top and top > 0:
        out["saturated"] = float((n - np.searchsorted(sv, 0.98 * top, "left")) / n)
    # two populations: judged by the separation of the two groups of a two-means split, not by the main window
    cut = None
    if n >= 10:
        tsv = transform(sv, w)
        cut = split_point(tsv)
        k = int(np.searchsorted(tsv, cut, "left"))
        if 0 < k < n:
            lo_g, hi_g = tsv[:k], tsv[k:]
            share = min(k, n - k) / n
            gap = _med_sorted(hi_g) - _med_sorted(lo_g)
            spread = 1.4826 * math.sqrt(0.5 * (median(np.abs(lo_g - _med_sorted(lo_g))) ** 2 + median(np.abs(hi_g - _med_sorted(hi_g))) ** 2))
            if share >= float(st["minority_split"]) and gap >= max(math.log10(1.5), 4.0 * spread):
                out["split"] = True
    if n >= 10 and (out["split"] or choice in ("lower", "upper")) and cut is not None:
        lower, upper = sv[:k], sv[k:]
        out["lower"] = {"n": int(len(lower)), "signal": _med_sorted(lower) if len(lower) else None, "share": float(len(lower) / n)}
        out["upper"] = {"n": int(len(upper)), "signal": _med_sorted(upper) if len(upper) else None, "share": float(len(upper) / n)}
        if out["split"]:
            # one number everywhere for a well whose beads split: the share of the smaller group
            out["minority"] = float(min(len(lower), len(upper)) / n)
            out["minority_below"] = float(len(lower) / n) if len(lower) <= len(upper) else 0.0
            out["minority_above"] = float(len(upper) / n) if len(upper) < len(lower) else 0.0
    method = st["method"]
    if choice in ("lower", "upper") and out.get(choice) and cut is not None:
        k = out["lower"]["n"]
        grp = sv[:k] if choice == "lower" else sv[k:]
        lo, hi = median_ci(grp)
        out.update({"signal": _med_sorted(grp) if len(grp) else None, "lo": lo, "hi": hi, "n_used": int(len(grp)),
                    "basis": f"median of the {choice} group (chosen by the operator)"})
    elif choice == "all" or method == "median":
        lo, hi = median_ci(sv)
        out.update({"signal": med_all, "lo": lo, "hi": hi, "n_used": n,
                    "basis": METHODS["median"] + (" (chosen by the operator)" if choice == "all" else "")})
    elif method == "geometric_mean":
        pos = sv[sv > 0]
        out["nonpositive"] = float(1.0 - len(pos) / n)
        if len(pos) * 2 < n or len(pos) < 2:
            out.update({"signal": None, "n_used": int(len(pos)),
                        "basis": "geometric mean undefined: more than half of the beads read zero or below"})
        else:
            lp = np.log10(pos)
            m = float(np.mean(lp))
            se = float(np.std(lp, ddof=1) / math.sqrt(len(lp)))
            out.update({"signal": float(10 ** m), "lo": float(10 ** (m - 1.96 * se)), "hi": float(10 ** (m + 1.96 * se)),
                        "n_used": int(len(pos)), "basis": METHODS["geometric_mean"] + (
                            f" of the positive values ({100 * out['nonpositive']:.0f}% of the beads read zero or below)" if len(pos) < n else "")})
    elif method == "trimmed_mean":
        g = int(0.1 * n)
        core = sv[g:n - g] if n - 2 * g > 0 else sv
        m = float(np.mean(core))
        wins = np.clip(sv, core[0], core[-1])
        se = float(np.std(wins, ddof=1) / ((1 - 0.2) * math.sqrt(n))) if n > 2 else float("nan")
        out.update({"signal": m, "lo": m - 1.96 * se if n > 2 else None, "hi": m + 1.96 * se if n > 2 else None,
                    "n_used": int(len(core)), "basis": METHODS["trimmed_mean"]})
    else:
        broad = False
        if st["peak_for_broad"] and len(vm) >= int(st["broad_min_beads"]) and med_all > 0:
            sd = 1.4826 * mad
            sigma = (w / 2.0) if noise is None else float(noise)
            if sigma > 0 and med_all <= 5.0 * sigma:
                # near zero the detector noise makes the distribution broad: only a spread well beyond the noise counts
                excess = math.sqrt(max(sd * sd - sigma * sigma, 0.0))
                broad = 100.0 * excess / med_all > float(st["broad_cv"]) and excess > 2.0 * sigma
            else:
                broad = 100.0 * sd / med_all > float(st["broad_cv"])
        if broad:
            pk, plo, phi = _peak(transform(vm, w), float(st["peak_bandwidth"]), np.random.default_rng(seed))
            if np.isfinite(pk):
                out.update({"signal": float(untransform(pk, w)), "lo": float(untransform(plo, w)), "hi": float(untransform(phi, w)),
                            "n_used": int(len(vm)), "basis": BASIS_PEAK})
            else:
                broad = False
        if not broad:
            lo, hi = median_ci(vm)
            out.update({"signal": _med_sorted(vm) if len(vm) else None, "lo": lo, "hi": hi, "n_used": int(len(vm)),
                        "basis": METHODS["main_median"]})
    for k in ("lo", "hi"):
        if out[k] is not None and not np.isfinite(out[k]):
            out[k] = None
    # change during the acquisition: second half against first half, in the order of acquisition
    if n >= 16:
        half = n // 2
        a, b = v[:half], v[half:]
        ma, mb = median(a), median(b)
        if ma > 0:
            out["drift_pct"] = 100.0 * (mb / ma - 1.0)
            if abs(out["drift_pct"]) > float(st["drift_pct"]):
                from scipy.stats import mannwhitneyu

                out["drift_p"] = float(mannwhitneyu(a, b).pvalue)
    return out
