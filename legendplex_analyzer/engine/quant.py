"""Concentrations: in the well, adjusted for dilution, combined over replicates and over dilutions.

The status of a value is decided in this order: enough beads contributed to the signal; a usable curve exists;
the limits exist and are ordered; then the signal is compared with them.

- `not reportable`: fewer beads than the reporting minimum contributed, or no usable curve.
- `limits unavailable`: the limit of detection or the quantifiable range could not be determined.
- `below LOD`: the signal lies below the limit of detection; the value is reported as "< LOD".
- `detected, below LLOQ`: above the limit of detection but below the lower limit of quantification; the value
  read from the curve is reported and marked.
- `quantifiable`: inside the quantifiable range.
- `above ULOQ`: above the upper limit of quantification; the value is reported as "> ULOQ".

Values below the limit of detection or above the upper limit are bounds, never numbers inside an average. The
adjusted concentration is the in-well concentration multiplied by the dilution factor; bounds are multiplied too.
"""
from __future__ import annotations

import math

import numpy as np

from .curves import curve, inverse

STATUSES = ("quantifiable", "detected, below LLOQ", "below LOD", "above ULOQ", "limits unavailable", "not reportable",
            "identity uncertain")
# "identity uncertain": the result of a well whose classification signal is shifted so far that beads of one identity
# enter the band of another; it is withheld until the operator decides (fits the bands to the well or keeps them)
NUMERIC = ("quantifiable", "detected, below LLOQ", "limits unavailable")
NICE_DILUTIONS = [1, 2, 4, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]


def fmt(x) -> str:
    """A concentration or signal for reading: three significant figures, thousands separated."""
    if x is None or not np.isfinite(x):
        return "–"
    ax = abs(x)
    if ax >= 1000:
        return f"{x:,.0f}"
    if ax >= 100:
        return f"{x:.0f}"
    if ax >= 10:
        return f"{x:.1f}"
    if ax >= 1:
        return f"{x:.2f}"
    return f"{x:.3g}"


def status(signal, n_used: int, min_beads: int, curve_ok: bool, p, lod_signal, lod, lloq, uloq, *, top_signal=None, signal_hi=None) -> tuple[str, float | None, float | None]:
    """Status, in-well value and bound of one well. The bound is the LOD or ULOQ concentration for censored values.

    The limits are used only when they exist and make sense: a limit of detection above the fitted blank signal with a
    positive concentration, and a quantifiable range that starts at or above it. A signal at or below the fitted blank
    never gives a number.
    """
    if signal is None or not np.isfinite(signal) or n_used < min_beads:
        return "not reportable", None, None
    if not curve_ok or p is None:
        return "not reportable", None, None
    # At the last measured standard there is no higher calibration point to
    # support interpolation. Guard against a fit above the observed plateau.
    at_top = top_signal is not None and max(signal, signal_hi or signal) >= top_signal
    if uloq is not None and np.isfinite(uloq) and uloq > 0:
        if signal >= float(curve(uloq, p)) or at_top:
            return "above ULOQ", None, uloq
    elif at_top:
        return "limits unavailable", None, None
    a = float(p[0])
    conc = float(inverse(np.array([signal]), p)[0]) if signal > a else 0.0
    conc_v = conc if (np.isfinite(conc) and conc > 0) else None
    lod_ok = (lod_signal is not None and np.isfinite(lod_signal) and lod_signal > a and lod is not None and np.isfinite(lod) and lod > 0)
    if not lod_ok:
        return "limits unavailable", conc_v, None
    if signal < lod_signal:
        return "below LOD", None, lod
    if lloq is None or uloq is None or not (np.isfinite(lloq) and np.isfinite(uloq)) or not (lod <= lloq < uloq):
        return "limits unavailable", conc_v, None
    if conc_v is None and not np.isinf(conc):
        return "limits unavailable", None, None
    if not np.isfinite(conc) or conc >= uloq:
        return "above ULOQ", None, uloq
    if conc < lloq:
        return "detected, below LLOQ", conc_v, None
    return "quantifiable", conc_v, None


def interval_draws(signal: float, own_lo, own_hi, s_all: float, boots: np.ndarray, z: np.ndarray) -> np.ndarray:
    """Concentrations of one well under each resampled curve, with the well's own variability.

    The signal of a single well varies between wells by the between-well standard deviation (log10), or by its own
    confidence interval where that is wider. `z` holds one standard normal number per resampled curve.
    """
    s_lo = s_hi = s_all if np.isfinite(s_all) else 0.0
    if own_lo is not None and own_lo > 0 and signal > 0:
        s_lo = max(s_lo, math.log10(signal / own_lo) / 1.96)
    if own_hi is not None and own_hi > 0 and signal > 0:
        s_hi = max(s_hi, math.log10(own_hi / signal) / 1.96)
    ystar = signal * 10 ** np.where(z < 0, z * s_lo, z * s_hi)
    return inverse(ystar, boots)


def percentile_interval(draws: np.ndarray) -> tuple[float | None, float | None]:
    if draws is None or len(draws) == 0:
        return None, None
    lo, hi = np.percentile(draws, [2.5, 97.5], method="nearest")
    lo = float(lo) if np.isfinite(lo) else None
    hi = float(hi) if np.isfinite(hi) else None
    return lo, hi


def classify(value: float, lim: dict | None) -> str:
    """Status of a combined concentration against the limits of its curve."""
    lim = lim or {}
    lod, lloq, uloq = lim.get("lod"), lim.get("lloq"), lim.get("uloq")
    if lloq is None or uloq is None or not (lloq < uloq):
        return "limits unavailable"
    if value > uloq:
        return "above ULOQ"
    if value < lloq:
        return "detected, below LLOQ"
    return "quantifiable"


def combine(entries: list[dict], how: str = "geometric", limits: dict | None = None) -> dict:
    """Combine replicate wells after each was converted to a concentration.

    `entries`: dicts with `status`, `value`, `bound`, `draws` (array or None). Censored values are never averaged.
    When more replicates carry a number than are censored, the combined value is the mean of the numbers and its status
    follows from comparing it with the limits; the censored replicates are named in a note. When more replicates are
    censored in one direction than carry a number, the result is that bound. A tie between numbers and bounds (one
    number and one bound, for example) and replicates censored in opposite directions are contradictory: no combined
    value is given, each well keeps its own result, and the reason is stated (`conflict` marks opposite directions, the
    one case in which the replicates contradict each other). A replicate whose limits are unavailable
    cannot be compared with the limits, so a combination that includes it is never reported as censored. The outcome
    does not depend on the order of the entries.
    """
    rep = [e for e in entries if e["status"] not in ("not reportable", "identity uncertain")]
    out = {"n": len(rep), "n_numeric": 0, "status": "not reportable", "value": None, "bound": None, "lo": None, "hi": None,
           "cv": None, "note": "", "n_wells": len(entries), "wells_used": [], "conflict": False}
    if not rep:
        if any(e["status"] == "identity uncertain" for e in entries):
            out.update(status="identity uncertain", note="No replicate with a reportable result remains after withholding.")
            return out
        out["note"] = "no replicate well gave a reportable signal"
        return out
    num = [e for e in rep if e["status"] in NUMERIC and e["value"] is not None]
    below = [e for e in rep if e["status"] == "below LOD"]
    above = [e for e in rep if e["status"] == "above ULOQ"]
    unavailable = [e for e in rep if e["status"] == "limits unavailable"]
    out["n_numeric"] = len(num)
    if below and above:
        out["note"] = "the replicates read both below the limit of detection and above the upper limit"
        out["conflict"] = True
        return out
    if unavailable and (below or above or any(e["value"] is None for e in unavailable)):
        out["status"] = "limits unavailable"
        out["note"] = (f"the limits of {len(unavailable)} of {len(rep)} replicates are not available, so the replicates cannot be "
                       "compared with the limits and are not combined; each well keeps its own result")
        return out
    n_cens = len(below) + len(above)
    if num and len(num) == n_cens:
        side = "lie below the limit of detection" if below else "lie above the upper limit of quantification"
        out["note"] = (f"{len(num)} replicate{'s give numbers' if len(num) > 1 else ' gives a number'} and {n_cens} "
                       f"{side}; a number and a bound are reported as such, not averaged")
        return out
    if num and len(num) > n_cens:
        vals = np.array(sorted(e["value"] for e in num), dtype=float)
        value = float(vals.mean()) if how == "arithmetic" else float(np.exp(np.mean(np.log(vals))))
        if len(vals) >= 2:
            out["cv"] = float(100 * np.std(vals, ddof=1) / np.mean(vals))
        if unavailable or limits is None:
            st = sorted(e["status"] for e in num)
            out["status"] = "limits unavailable" if "limits unavailable" in st else min(set(st), key=lambda x: (-st.count(x), STATUSES.index(x)))
        else:
            out["status"] = classify(value, limits)
        draws = [e["draws"] for e in num if e.get("draws") is not None and len(e["draws"])]
        if len(draws) == len(num):
            d = np.vstack(draws)
            with np.errstate(all="ignore"):
                comb = d.mean(axis=0) if how == "arithmetic" else np.exp(np.mean(np.log(np.where(d > 0, d, np.nan)), axis=0))
            out["lo"], out["hi"] = percentile_interval(comb[~np.isnan(comb)])
        out["value"] = value
        out["wells_used"] = sorted(e.get("well", "") for e in num)
        if below or above:
            out["note"] = f"{len(below) + len(above)} of {len(rep)} replicates lie outside the limits and are not part of the mean"
        return out
    out["wells_used"] = sorted(e.get("well", "") for e in (below if len(below) >= len(above) else above))
    if num:
        out["note"] = f"{len(num)} of {len(rep)} replicates carry a number, which is not part of the bound"
    if len(below) >= len(above):
        out.update({"status": "below LOD", "bound": min(e["bound"] for e in below if e["bound"] is not None) if any(e["bound"] is not None for e in below) else None})
    else:
        out.update({"status": "above ULOQ", "bound": max(e["bound"] for e in above if e["bound"] is not None) if any(e["bound"] is not None for e in above) else None})
    return out


def nice_dilution(x: float, up: bool) -> float:
    """The next convenient dilution factor at or above (up) or at or below x."""
    if up:
        for d in NICE_DILUTIONS:
            if d >= x:
                return float(d)
        return float(NICE_DILUTIONS[-1])
    best = 1.0
    for d in NICE_DILUTIONS:
        if d <= x:
            best = float(d)
    return best


def suggest_dilution(points: list[dict], lloq, uloq) -> float | None:
    """A dilution for a repeat when no dilution of a sample lies inside the quantifiable range.

    Aims at the geometric middle of the range. Points are dicts with `dilution`, `status`, `value` (in the well).
    """
    if lloq is None or uloq is None or not (lloq > 0 and uloq > lloq):
        return None
    pts = [p for p in points if p["status"] != "not reportable"]
    if not pts or any(p["status"] == "quantifiable" for p in pts):
        return None
    mid = math.sqrt(lloq * uloq)
    if all(p["status"] == "above ULOQ" for p in pts):
        d = max(p["dilution"] or 1.0 for p in pts)
        return nice_dilution(d * max(uloq / mid, 1.0) * 4.0, up=True)
    if all(p["status"] in ("below LOD", "detected, below LLOQ") for p in pts):
        if not any(p["status"] == "detected, below LLOQ" for p in pts):
            return None  # not detected at any dilution: a repeat at a lower dilution is unlikely to help
        d = min(p["dilution"] or 1.0 for p in pts)
        if d <= 1:
            return None
        est = [p["value"] * (p["dilution"] or 1.0) for p in pts if p["value"]]
        if est:
            target = max(1.0, min(est) / mid)
            return nice_dilution(target, up=False) if target < d else None
        return nice_dilution(d / 10.0, up=False) if d >= 2 else None
    return None
